"""Power safety and HA wake integration; all TV traffic stays on loopback."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aiohttp import web

from custom_components.philips_saphi.commands import SaphiCommands, VolumeAction
from custom_components.philips_saphi.const import (
    CONF_DEVICE_ID,
    CONF_WAKE_MAC,
    DEFAULT_WAKE_ADDRESS,
)
from custom_components.philips_saphi.exceptions import (
    CommandNotReady,
    CooldownActive,
    TransportError,
    UnsupportedProfile,
    WriteOutcomeUnknown,
)
from custom_components.philips_saphi.models import SystemInfo
from custom_components.philips_saphi.poller import SaphiPoller
from custom_components.philips_saphi.wake import (
    async_send_wake,
    magic_packet,
    normalize_mac,
    normalize_wake_address,
)

from .conftest import SYSTEM, Clock, VolumeTv

MAC = "02:11:22:33:44:55"


@pytest.fixture(autouse=True)
def short_delays(monkeypatch):
    monkeypatch.setattr("custom_components.philips_saphi.commands.WAKE_DELAY", 0)
    monkeypatch.setattr("custom_components.philips_saphi.commands.POWER_SETTLE_DELAY", 0)


class PowerTv(VolumeTv):
    def __init__(self):
        super().__init__()
        self.apply_power = True

    async def handler(self, request):
        if request.method == "POST" and request.path == "/6/powerstate":
            payload = await request.json()
            self.requests.append(("POST", request.path, payload))
            if self.apply_power:
                self.power = payload["powerstate"]
            return web.Response(status=self.post_status)
        return await super().handler(request)

    @property
    def power_posts(self):
        return [r for r in self.requests if r[0] == "POST" and r[1] == "/6/powerstate"]


def make_commands(api):
    poller = SaphiPoller(api, SystemInfo.parse(SYSTEM).device_id)
    return poller, SaphiCommands(poller)


@pytest.mark.parametrize("value", [MAC.lower(), "021122334455", "02-11-22-33-44-55"])
def test_mac_normalization_and_packet(value):
    assert normalize_mac(value) == MAC
    assert magic_packet(value) == b"\xff" * 6 + bytes.fromhex("021122334455") * 16


@pytest.mark.parametrize(
    "value",
    [
        "",
        "00:00:00:00:00:00",
        "FF:FF:FF:FF:FF:FF",
        "01:11:22:33:44:55",
        "02:11-22:33:44:55",
        "not-a-mac",
    ],
)
def test_invalid_mac(value):
    with pytest.raises(ValueError):
        normalize_mac(value)


@pytest.mark.parametrize(
    "value", ["8.8.8.8", "224.0.0.1", "127.0.0.1", "0.0.0.0", "::1", "https://tv", "192.168.1.1:9"]
)
def test_invalid_wake_destination(value):
    with pytest.raises(ValueError):
        normalize_wake_address(value)


def test_local_wake_destinations():
    assert normalize_wake_address("192.168.1.255") == "192.168.1.255"
    assert normalize_wake_address(DEFAULT_WAKE_ADDRESS) == DEFAULT_WAKE_ADDRESS


async def test_udp_sends_exactly_one_packet_and_closes_socket():
    sock = MagicMock()
    sock.__enter__.return_value = sock
    send = AsyncMock()
    with (
        patch("custom_components.philips_saphi.wake.socket.socket", return_value=sock),
        patch(
            "custom_components.philips_saphi.wake.asyncio.get_running_loop",
            return_value=SimpleNamespace(sock_sendto=send),
        ),
    ):
        await async_send_wake(MAC, "192.168.1.255")
    send.assert_awaited_once_with(sock, magic_packet(MAC), ("192.168.1.255", 9))
    sock.__exit__.assert_called_once()


@pytest.mark.parametrize("error", [OSError(), asyncio.CancelledError()])
async def test_udp_failure_or_cancel_closes_socket_without_retry(error):
    sock = MagicMock()
    sock.__enter__.return_value = sock
    send = AsyncMock(side_effect=error)
    with (
        patch("custom_components.philips_saphi.wake.socket.socket", return_value=sock),
        patch(
            "custom_components.philips_saphi.wake.asyncio.get_running_loop",
            return_value=SimpleNamespace(sock_sendto=send),
        ),
        pytest.raises(
            asyncio.CancelledError if isinstance(error, asyncio.CancelledError) else TransportError
        ),
    ):
        await async_send_wake(MAC, DEFAULT_WAKE_ADDRESS)
    send.assert_awaited_once()
    sock.__exit__.assert_called_once()


async def test_repeated_off_on_are_idempotent_and_confirmed(tv_server):
    tv = PowerTv()
    async with tv_server(tv.handler) as (api, _):
        poller, commands = make_commands(api)
        off = await commands.async_power(False, wake_address=DEFAULT_WAKE_ADDRESS)
        assert off.power == "Standby" and off.volume is None
        assert len(tv.power_posts) == 1
        await commands.async_power(False, wake_address=DEFAULT_WAKE_ADDRESS)
        assert len(tv.power_posts) == 2
        on = await commands.async_power(True, wake_address=DEFAULT_WAKE_ADDRESS)
        assert on.power == "On" and on.volume is not None
        await commands.async_power(True, wake_address=DEFAULT_WAKE_ADDRESS)
        assert len(tv.power_posts) == 4
        assert not api.needs_verification
        await commands.async_close()
        await poller.async_close()


async def test_wake_from_standby_sends_one_packet_then_one_explicit_target(tv_server):
    tv = PowerTv()
    tv.power = "Standby"
    async with tv_server(tv.handler) as (api, _):
        api.available = False
        poller, commands = make_commands(api)
        with patch(
            "custom_components.philips_saphi.commands.async_send_wake", new=AsyncMock()
        ) as wake:
            snapshot = await commands.async_power(True, wake_mac=MAC, wake_address="192.168.1.255")
        wake.assert_awaited_once_with(MAC, "192.168.1.255")
        assert snapshot.power == "On"
        assert len(tv.power_posts) == 1
        assert tv.requests[:3] == [
            ("GET", "/6/system", None),
            ("POST", "/6/powerstate", {"powerstate": "On"}),
            ("GET", "/6/powerstate", None),
        ]
        await commands.async_close()
        await poller.async_close()


async def test_wake_when_already_on_sends_only_explicit_on(tv_server):
    tv = PowerTv()
    async with tv_server(tv.handler) as (api, _):
        poller, commands = make_commands(api)
        with patch("custom_components.philips_saphi.commands.async_send_wake", new=AsyncMock()):
            await commands.async_power(True, wake_mac=MAC, wake_address=DEFAULT_WAKE_ADDRESS)
        assert [r[2] for r in tv.power_posts] == [{"powerstate": "On"}]
        await commands.async_close()
        await poller.async_close()


async def test_long_cooldown_does_not_send_udp_or_http(tv_server):
    tv = PowerTv()
    async with tv_server(tv.handler, clock=Clock()) as (api, _):
        poller, commands = make_commands(api)
        api._not_before = 300
        with patch(
            "custom_components.philips_saphi.commands.async_send_wake", new=AsyncMock()
        ) as wake:
            with pytest.raises(CooldownActive):
                await commands.async_power(True, wake_mac=MAC, wake_address=DEFAULT_WAKE_ADDRESS)
        wake.assert_not_awaited()
        assert not tv.requests
        await commands.async_close()


async def test_short_cooldown_is_honored_before_wake_http(tv_server):
    tv, clock = PowerTv(), Clock()
    async with tv_server(tv.handler, clock=clock) as (api, _):
        poller, commands = make_commands(api)
        api._not_before = 20
        delays = []
        original_sleep = asyncio.sleep

        async def advance(delay):
            delays.append(delay)
            clock.advance(delay)
            await original_sleep(0)

        with (
            patch("custom_components.philips_saphi.commands.async_send_wake", new=AsyncMock()),
            patch("custom_components.philips_saphi.commands.asyncio.sleep", side_effect=advance),
        ):
            await commands.async_power(True, wake_mac=MAC, wake_address=DEFAULT_WAKE_ADDRESS)
        assert delays[0] >= 20
        assert [r[2] for r in tv.power_posts] == [{"powerstate": "On"}]
        await commands.async_close()


async def test_wrong_device_never_gets_a_toggle(tv_server):
    async def handler(request):
        assert request.path == "/6/system"
        return web.json_response({**SYSTEM, "deviceid_encrypted": "a-different-tv"})

    async with tv_server(handler) as (api, _):
        _, commands = make_commands(api)
        with pytest.raises(UnsupportedProfile):
            await commands.async_power(False, wake_address=DEFAULT_WAKE_ADDRESS)
        assert api.request_count == 1
        await commands.async_close()


async def test_explicit_power_needs_identity_and_rejects_toggles(tv_server):
    tv = PowerTv()
    async with tv_server(tv.handler) as (api, _):
        with pytest.raises(CommandNotReady):
            await api.async_set_power(True)
        await api.async_get_system()
        for payload in ({"powerstate": "Off"}, {"powerstate": "On", "other": 1}):
            with pytest.raises(ValueError):
                await api._post("powerstate", payload)
        await api.async_get_power()
        await api.async_get_volume()
        with pytest.raises(ValueError):
            await api._post("input/key", {"key": "Standby"})
        # A stale Standby report must not prevent an explicit Standby request.
        tv.power = "Standby"
        await api.async_get_power()
        await api.async_set_power(False)
        assert [r[2] for r in tv.power_posts] == [{"powerstate": "Standby"}]


async def test_unconfirmed_transition_blocks_another_toggle(tv_server):
    tv = PowerTv()
    tv.apply_power = False
    async with tv_server(tv.handler) as (api, _):
        _, commands = make_commands(api)
        snapshot = await commands.async_power(False, wake_address=DEFAULT_WAKE_ADDRESS)
        assert snapshot.power == "On" and api.needs_verification
        with pytest.raises(CommandNotReady):
            await commands.async_power(False, wake_address=DEFAULT_WAKE_ADDRESS)
        assert len(tv.power_posts) == 1
        await commands.async_close()


async def test_cancel_during_wake_stops_waiters_and_never_toggles(tv_server):
    tv = PowerTv()
    entered, finish = asyncio.Event(), asyncio.Event()

    async def wake(*args):
        entered.set()
        await finish.wait()

    async with tv_server(tv.handler) as (api, _):
        _, commands = make_commands(api)
        with patch("custom_components.philips_saphi.commands.async_send_wake", side_effect=wake):
            first = asyncio.create_task(
                commands.async_power(True, wake_mac=MAC, wake_address=DEFAULT_WAKE_ADDRESS)
            )
            await entered.wait()
            second = asyncio.create_task(commands.async_execute(VolumeAction.UP))
            await asyncio.sleep(0)
            await commands.async_close()
            results = await asyncio.gather(first, second, return_exceptions=True)
        assert all(isinstance(r, asyncio.CancelledError) for r in results)
        assert commands.pending == 0 and not tv.requests


async def test_power_post_timeout_is_not_repeated(tv_server):
    tv = PowerTv()

    async def handler(request):
        if request.method == "POST":
            await tv.handler(request)
            await asyncio.sleep(0.1)
            return web.Response()
        return await tv.handler(request)

    async with tv_server(handler, request_timeout=0.02) as (api, _):
        _, commands = make_commands(api)
        with pytest.raises(WriteOutcomeUnknown):
            await commands.async_power(False, wake_address=DEFAULT_WAKE_ADDRESS)
        with pytest.raises(CommandNotReady):
            await commands.async_power(False, wake_address=DEFAULT_WAKE_ADDRESS)
        assert len(tv.power_posts) == 1
        await commands.async_close()


async def test_options_validate_without_sending_anything(local_hass):
    from homeassistant.data_entry_flow import FlowResultType

    from custom_components.philips_saphi.config_flow import SaphiOptionsFlow

    from .ha_helpers import make_entry

    entry = make_entry(local_hass)
    flow = SaphiOptionsFlow()
    flow.hass = local_hass
    flow.handler = entry.entry_id
    bad = await flow.async_step_init({"wake_mac": "bad", "wake_address": "8.8.8.8"})
    assert bad["type"] is FlowResultType.FORM
    assert set(bad["errors"]) == {"wake_mac", "wake_address"}
    result = await flow.async_step_init({"wake_mac": MAC.lower(), "wake_address": "192.168.1.255"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {"wake_mac": MAC, "wake_address": "192.168.1.255"}


async def test_wake_button_available_while_media_unavailable_and_diagnostics_private(
    local_hass, tv_server
):
    from custom_components.philips_saphi.button import SaphiWakeButton
    from custom_components.philips_saphi.coordinator import SaphiCoordinator
    from custom_components.philips_saphi.media_player import SaphiMediaPlayer

    from .ha_helpers import make_entry

    tv = PowerTv()
    async with tv_server(tv.handler) as (api, _):
        entry = make_entry(local_hass)
        local_hass.config_entries.async_update_entry(entry, options={CONF_WAKE_MAC: MAC})
        coordinator = SaphiCoordinator(local_hass, entry, api, entry.data[CONF_DEVICE_ID])
        button, media = SaphiWakeButton(coordinator), SaphiMediaPlayer(coordinator)
        assert button.available and not media.available
        assert button.unique_id.startswith(entry.data[CONF_DEVICE_ID])
        with patch.object(coordinator, "async_power_command", new=AsyncMock()) as power:
            await button.async_press()
        power.assert_awaited_once_with(True)
        assert MAC not in json.dumps(coordinator.diagnostics())
        await coordinator.async_shutdown()
        assert not button.available


async def test_cold_start_asleep_preserves_wake_button(local_hass, tv_server):
    from custom_components.philips_saphi import async_setup_entry
    from custom_components.philips_saphi.button import SaphiWakeButton

    from .ha_helpers import make_entry

    async def handler(request):
        await asyncio.sleep(0.1)
        return web.Response()

    async with tv_server(handler, request_timeout=0.02) as (api, _):
        entry = make_entry(local_hass)
        local_hass.config_entries.async_update_entry(entry, options={CONF_WAKE_MAC: MAC})
        with (
            patch("custom_components.philips_saphi.runtime.async_get_api", return_value=api),
            patch.object(local_hass.config_entries, "async_forward_entry_setups", new=AsyncMock()),
        ):
            assert await async_setup_entry(local_hass, entry)
        assert entry.runtime_data.data_or_none is None
        assert SaphiWakeButton(entry.runtime_data).available
        await entry.runtime_data.async_shutdown()


async def test_media_power_commands_publish_only_read_back_state(local_hass, tv_server):
    from custom_components.philips_saphi.coordinator import SaphiCoordinator
    from custom_components.philips_saphi.media_player import SaphiMediaPlayer

    from .ha_helpers import make_entry

    tv = PowerTv()
    async with tv_server(tv.handler) as (api, _):
        entry = make_entry(local_hass)
        coordinator = SaphiCoordinator(local_hass, entry, api, entry.data[CONF_DEVICE_ID])
        await coordinator.async_config_entry_first_refresh()
        entity = SaphiMediaPlayer(coordinator)
        assert entity.assumed_state
        await entity.async_turn_off()
        assert entity.state == "off"
        assert entity.volume_level is None
        await entity.async_turn_on()
        assert entity.state == "on" and entity.volume_level is not None
        assert [r[2] for r in tv.power_posts] == [
            {"powerstate": "Standby"},
            {"powerstate": "On"},
        ]
        await coordinator.async_shutdown()


async def test_power_404_disables_only_power_features(local_hass, tv_server):
    from homeassistant.components.media_player import MediaPlayerEntityFeature as Feature
    from homeassistant.exceptions import HomeAssistantError

    from custom_components.philips_saphi.button import SaphiWakeButton
    from custom_components.philips_saphi.coordinator import SaphiCoordinator
    from custom_components.philips_saphi.media_player import SaphiMediaPlayer

    from .ha_helpers import make_entry

    tv = PowerTv()

    async def handler(request):
        if request.method == "POST" and request.path == "/6/powerstate":
            return web.Response(status=404)
        return await tv.handler(request)

    async with tv_server(handler) as (api, _):
        entry = make_entry(local_hass)
        local_hass.config_entries.async_update_entry(entry, options={CONF_WAKE_MAC: MAC})
        coordinator = SaphiCoordinator(local_hass, entry, api, entry.data[CONF_DEVICE_ID])
        await coordinator.async_config_entry_first_refresh()
        media, button = SaphiMediaPlayer(coordinator), SaphiWakeButton(coordinator)
        with pytest.raises(HomeAssistantError):
            await media.async_turn_off()
        assert (
            media.supported_features
            == Feature.VOLUME_SET | Feature.VOLUME_MUTE | Feature.VOLUME_STEP
        )
        assert not button.available
        assert api.supports_write("audio/volume") and api.supports_write("input/key")
        await coordinator.async_shutdown()
