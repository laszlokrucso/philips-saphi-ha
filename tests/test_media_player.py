"""Media-player behavior against actual HA APIs and a synthetic TV only."""

import asyncio
from unittest.mock import patch

import pytest

pytest.importorskip("homeassistant")

from homeassistant.components.media_player import MediaPlayerEntityFeature, MediaPlayerState
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.philips_saphi.const import CONF_DEVICE_ID
from custom_components.philips_saphi.coordinator import SaphiCoordinator
from custom_components.philips_saphi.media_player import SaphiMediaPlayer
from custom_components.philips_saphi.media_player import async_setup_entry as setup_media_player

from .conftest import Clock, VolumeTv
from .ha_helpers import make_entry


async def prepare(hass, api):
    entry = make_entry(hass)
    coordinator = SaphiCoordinator(hass, entry, api, entry.data[CONF_DEVICE_ID])
    await coordinator.async_config_entry_first_refresh()
    coordinator.owns_api = True
    entry.runtime_data = coordinator
    return entry, coordinator, SaphiMediaPlayer(coordinator)


async def test_primary_entity_and_cached_properties(local_hass, tv_server):
    tv = VolumeTv()
    async with tv_server(tv.handler) as (api, _):
        entry, coordinator, entity = await prepare(local_hass, api)
        added = []
        await setup_media_player(local_hass, entry, added.extend)
        assert len(added) == 1
        assert isinstance(added[0], SaphiMediaPlayer)
        assert entity.name is None
        assert entity.entity_category is None
        assert entity.device_class == "tv"
        assert not entity.should_poll
        assert entity.unique_id.endswith("_media_player")
        count = api.request_count
        for _ in range(20):
            assert entity.available
            assert entity.state is MediaPlayerState.ON
            assert entity.volume_level == pytest.approx(17 / 60)
            assert entity.is_volume_muted is False
            assert entity.source is None
            assert entity.source_list is None
        assert api.request_count == count
        assert entity.supported_features == (
            MediaPlayerEntityFeature.VOLUME_SET
            | MediaPlayerEntityFeature.VOLUME_MUTE
            | MediaPlayerEntityFeature.VOLUME_STEP
            | MediaPlayerEntityFeature.TURN_ON
            | MediaPlayerEntityFeature.TURN_OFF
        )
        await coordinator.async_shutdown()


@pytest.mark.parametrize(
    ("power", "expected"),
    [
        ("Standby", MediaPlayerState.OFF),
        ("StandbyKeep", MediaPlayerState.OFF),
        ("Off", MediaPlayerState.OFF),
    ],
)
async def test_reachable_non_on_states_are_not_guessed(local_hass, tv_server, power, expected):
    tv = VolumeTv()
    tv.power = power
    async with tv_server(tv.handler) as (api, _):
        _, coordinator, entity = await prepare(local_hass, api)
        assert entity.available
        assert entity.state is expected
        assert entity.volume_level is None
        assert not any(path == "/6/audio/volume" for _, path, _ in tv.requests)
        with pytest.raises(ServiceValidationError):
            await entity.async_volume_up()
        assert not any(method == "POST" for method, _, _ in tv.requests)
        await coordinator.async_shutdown()


async def test_command_burst_has_one_delayed_refresh_and_no_optimistic_state(local_hass, tv_server):
    tv = VolumeTv()
    async with tv_server(tv.handler) as (api, _):
        _, coordinator, entity = await prepare(local_hass, api)
        await entity.async_set_volume_level(0.5)
        await entity.async_mute_volume(True)
        await entity.async_volume_up()
        assert entity.volume_level == pytest.approx(17 / 60)
        assert entity.is_volume_muted is False
        assert len(tv.requests) == 6  # Three startup GETs, three explicit POSTs.
        assert api.needs_verification
        await asyncio.sleep(2.1)
        await local_hass.async_block_till_done()
        assert len(tv.requests) == 8  # One coalesced power/volume verification.
        assert entity.volume_level == pytest.approx(31 / 60)
        assert entity.is_volume_muted is True
        assert not api.needs_verification
        await coordinator.async_shutdown()


async def test_invalid_input_does_not_invalidate_observed_state(local_hass, tv_server):
    tv = VolumeTv()
    async with tv_server(tv.handler) as (api, _):
        _, coordinator, entity = await prepare(local_hass, api)
        count = api.request_count
        with pytest.raises(ServiceValidationError):
            await entity.async_set_volume_level(float("nan"))
        assert api.request_count == count
        assert entity.available
        assert entity.state is MediaPlayerState.ON
        await coordinator.async_shutdown()


async def test_post_failure_invalidates_entity_and_respects_cooldown(local_hass, tv_server):
    tv, clock = VolumeTv(), Clock()
    async with tv_server(tv.handler, clock=clock) as (api, _):
        _, coordinator, entity = await prepare(local_hass, api)
        original = coordinator.data
        tv.post_status = 500
        with pytest.raises(HomeAssistantError, match="not be automatically repeated"):
            await entity.async_volume_down()
        assert not entity.available
        assert entity.state is None
        assert entity.volume_level is None
        assert coordinator.data is original
        count = api.request_count
        await coordinator.async_refresh()
        assert api.request_count == count
        clock.advance(61)
        tv.post_status = 200
        await coordinator.async_refresh()
        assert entity.available
        assert entity.state is MediaPlayerState.ON
        await coordinator.async_shutdown()


async def test_post_404_disables_only_affected_media_features(local_hass, tv_server):
    tv, clock = VolumeTv(), Clock()
    async with tv_server(tv.handler, clock=clock) as (api, _):
        _, coordinator, entity = await prepare(local_hass, api)
        tv.post_status = 404
        with pytest.raises(HomeAssistantError):
            await entity.async_mute_volume(True)
        assert entity.supported_features == (
            MediaPlayerEntityFeature.VOLUME_STEP
            | MediaPlayerEntityFeature.TURN_ON
            | MediaPlayerEntityFeature.TURN_OFF
        )
        assert coordinator._fatal_error is None
        clock.advance(61)
        await coordinator.async_refresh()
        assert entity.available
        assert entity.volume_level == pytest.approx(17 / 60)
        assert entity.supported_features == (
            MediaPlayerEntityFeature.VOLUME_STEP
            | MediaPlayerEntityFeature.TURN_ON
            | MediaPlayerEntityFeature.TURN_OFF
        )
        await coordinator.async_shutdown()


async def test_unload_before_delayed_verification_stops_all_io(local_hass, tv_server):
    tv = VolumeTv()
    async with tv_server(tv.handler) as (api, _):
        _, coordinator, entity = await prepare(local_hass, api)
        await entity.async_volume_up()
        count = api.request_count
        await coordinator.async_shutdown()
        await asyncio.sleep(2.1)
        assert api.request_count == count
        assert api.closed
        assert not entity.available


async def test_ha_stop_cancels_active_command_and_waiters(local_hass, tv_server, caplog):
    tv = VolumeTv()
    entered, release = asyncio.Event(), asyncio.Event()

    async def handler(request):
        if request.method == "POST":
            entered.set()
            await release.wait()
        return await tv.handler(request)

    async with tv_server(handler) as (api, session):
        _, coordinator, entity = await prepare(local_hass, api)
        first = asyncio.create_task(entity.async_volume_up())
        await entered.wait()
        second = asyncio.create_task(entity.async_volume_down())
        await asyncio.sleep(0)
        local_hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
        await local_hass.async_block_till_done()
        release.set()
        results = await asyncio.gather(first, second, return_exceptions=True)
        assert all(isinstance(result, asyncio.CancelledError) for result in results)
        assert api.closed
        assert not session.closed
        assert coordinator.commands.pending == 0
        assert "Unable to remove unknown job listener" not in caplog.text


async def test_entity_down_dispatches_native_volume_key(local_hass, tv_server):
    tv = VolumeTv()
    async with tv_server(tv.handler) as (api, _):
        _, coordinator, entity = await prepare(local_hass, api)
        with patch.object(coordinator, "async_request_refresh") as refresh:
            await entity.async_volume_down()
        assert tv.requests[-1] == ("POST", "/6/input/key", {"key": "VolumeDown"})
        refresh.assert_awaited_once()
        await coordinator.async_shutdown()
