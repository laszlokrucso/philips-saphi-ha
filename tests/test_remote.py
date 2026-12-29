"""Remote keys and HA buttons against a synthetic TV only."""

from unittest.mock import AsyncMock, patch

import pytest
from aiohttp import web

from custom_components.philips_saphi.commands import SaphiCommands, VolumeAction
from custom_components.philips_saphi.const import REMOTE_KEYS
from custom_components.philips_saphi.exceptions import CommandNotReady, HttpError
from custom_components.philips_saphi.models import SystemInfo
from custom_components.philips_saphi.poller import SaphiPoller

from .conftest import SYSTEM, VolumeTv


@pytest.mark.parametrize("key", sorted(REMOTE_KEYS))
async def test_every_allowlisted_key_uses_one_partial_post(tv_server, key):
    tv = VolumeTv()
    writes = []

    async def handler(request):
        if request.method == "POST":
            writes.append((request.path, await request.json()))
            return web.Response()
        return await tv.handler(request)

    async with tv_server(handler) as (api, _):
        poller = SaphiPoller(api, SystemInfo.parse(SYSTEM).device_id)
        await poller.async_poll()
        commands = SaphiCommands(poller)
        await commands.async_execute(VolumeAction.KEY, key)
        assert writes == [("/6/input/key", {"key": key})]
        assert api.needs_verification
        await commands.async_close()
        await poller.async_close()


async def test_keys_are_not_sent_offline_or_outside_allowlist(tv_server):
    tv = VolumeTv()
    async with tv_server(tv.handler) as (api, _):
        with pytest.raises(CommandNotReady):
            await api.async_send_key("Home")
        for key in ("Standby", "FactoryReset", "", None, ["Home"]):
            with pytest.raises(ValueError):
                await api.async_send_key(key)
        assert api.request_count == 0


async def test_key_http_error_stops_without_retry(tv_server):
    tv = VolumeTv()
    tv.post_status = 500
    async with tv_server(tv.handler) as (api, _):
        poller = SaphiPoller(api, SystemInfo.parse(SYSTEM).device_id)
        await poller.async_poll()
        commands = SaphiCommands(poller)
        with pytest.raises(HttpError):
            await commands.async_execute(VolumeAction.KEY, "Home")
        assert len([r for r in tv.requests if r[0] == "POST"]) == 1
        with pytest.raises(CommandNotReady):
            await commands.async_execute(VolumeAction.KEY, "Back")
        await commands.async_close()
        await poller.async_close()


async def test_buttons_and_remote_use_existing_coordinator(local_hass, tv_server):
    from custom_components.philips_saphi.button import SaphiKeyButton
    from custom_components.philips_saphi.button import async_setup_entry as setup_buttons
    from custom_components.philips_saphi.const import CONF_DEVICE_ID
    from custom_components.philips_saphi.coordinator import SaphiCoordinator
    from custom_components.philips_saphi.remote import SaphiRemote

    from .ha_helpers import make_entry

    tv = VolumeTv()
    async with tv_server(tv.handler) as (api, _):
        entry = make_entry(local_hass)
        coordinator = SaphiCoordinator(local_hass, entry, api, entry.data[CONF_DEVICE_ID])
        await coordinator.async_config_entry_first_refresh()
        entry.runtime_data = coordinator
        added = []
        count = api.request_count
        await setup_buttons(local_hass, entry, added.extend)
        assert len(added) == len(REMOTE_KEYS) + 2
        assert len({b.unique_id for b in added}) == len(added)
        assert api.request_count == count
        remote = SaphiRemote(coordinator)
        with patch.object(coordinator, "async_volume_command", new=AsyncMock()) as send:
            await SaphiKeyButton(coordinator, "Home").async_press()
            await remote.async_send_command(["CursorDown", "Confirm"], delay_secs=0)
        assert [c.args for c in send.await_args_list] == [
            (VolumeAction.KEY, "Home"),
            (VolumeAction.KEY, "CursorDown"),
            (VolumeAction.KEY, "Confirm"),
        ]
        await coordinator.async_shutdown()
        assert not remote.available


@pytest.mark.parametrize(
    "commands,kwargs",
    [
        (["Home", "Unknown"], {}),
        (["Standby"], {}),
        ([], {}),
        (["Home"] * 21, {}),
        (["Home"], {"num_repeats": 21}),
        (["Home"], {"delay_secs": float("nan")}),
        (["Home"], {"hold_secs": 1}),
    ],
)
async def test_remote_validates_whole_sequence_before_sending(commands, kwargs):
    from homeassistant.exceptions import ServiceValidationError

    from custom_components.philips_saphi.remote import SaphiRemote

    remote = object.__new__(SaphiRemote)
    with pytest.raises(ServiceValidationError):
        await remote.async_send_command(commands, **kwargs)
