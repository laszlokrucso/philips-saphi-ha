"""Adapter tests against the actual installed HA 2026.12.3 Python APIs.

No HA service is started and no user's HA directory/server is accessed.
Only TV transport and platform forwarding are replaced where appropriate.
"""

import asyncio
import json
from unittest.mock import AsyncMock, patch

import pytest
from aiohttp import web

pytest.importorskip("homeassistant")

from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.data_entry_flow import AbortFlow, FlowResultType
from homeassistant.exceptions import ConfigEntryNotReady

from custom_components.philips_saphi import async_setup_entry, async_unload_entry
from custom_components.philips_saphi.binary_sensor import SaphiApiConnectivity
from custom_components.philips_saphi.config_flow import PhilipsSaphiConfigFlow
from custom_components.philips_saphi.const import CONF_DEVICE_ID, DOMAIN, POLL_INTERVAL
from custom_components.philips_saphi.coordinator import SaphiCoordinator
from custom_components.philips_saphi.diagnostics import async_get_config_entry_diagnostics
from custom_components.philips_saphi.models import SystemInfo
from custom_components.philips_saphi.sensor import SaphiLastSuccess, SaphiResponseTime

from .conftest import SYSTEM, VOLUME, Clock
from .ha_helpers import make_entry


def make_flow(hass):
    flow = PhilipsSaphiConfigFlow()
    flow.hass = hass
    flow.handler = DOMAIN
    flow.context = {"source": "user"}
    flow.flow_id = "synthetic-flow"
    return flow


async def healthy_handler(request):
    return web.json_response(
        {"/6/system": SYSTEM, "/6/powerstate": {"powerstate": "On"}, "/6/audio/volume": VOLUME}[
            request.path
        ]
    )


async def test_real_config_flow_validates_once_and_stores_no_system_payload(local_hass, tv_server):
    async with tv_server(healthy_handler) as (api, _):
        flow = make_flow(local_hass)
        with patch("custom_components.philips_saphi.config_flow.async_get_api", return_value=api):
            form = await flow.async_step_user()
            assert form["type"] is FlowResultType.FORM
            assert form["data_schema"]({"host": "tv.local"}) == {"host": "tv.local"}
            result = await flow.async_step_user({"host": " TV.Local. "})
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["data"] == {"host": "tv.local", CONF_DEVICE_ID: api.system.device_id}
        assert api.request_count == 1
        assert "synthetic-device-alpha" not in json.dumps(result)


async def test_same_host_duplicate_aborts_without_http(local_hass):
    make_entry(local_hass)
    flow = make_flow(local_hass)
    with patch("custom_components.philips_saphi.config_flow.async_get_api") as factory:
        with pytest.raises(AbortFlow, match="already_configured"):
            await flow.async_step_user({"host": "tv.local"})
        factory.assert_not_awaited()


async def test_alias_duplicate_is_detected_by_identity(local_hass, tv_server):
    make_entry(local_hass)
    async with tv_server(healthy_handler) as (api, _):
        flow = make_flow(local_hass)
        with patch("custom_components.philips_saphi.config_flow.async_get_api", return_value=api):
            with pytest.raises(AbortFlow, match="already_configured"):
                await flow.async_step_user({"host": "alias.local"})
        assert api.request_count == 1


async def test_config_error_then_cooldown_does_not_repeat_http(local_hass, tv_server):
    async def handler(request):
        return web.Response(status=500)

    async with tv_server(handler) as (api, _):
        flow = make_flow(local_hass)
        with patch("custom_components.philips_saphi.config_flow.async_get_api", return_value=api):
            first = await flow.async_step_user({"host": "tv.local"})
            second = await flow.async_step_user({"host": "tv.local"})
        assert first["errors"] == {"base": "cannot_connect"}
        assert second["errors"] == {"base": "cooldown"}
        assert api.request_count == 1


async def test_coordinator_failure_recovery_and_diagnostic_availability(local_hass, tv_server):
    fail = False
    clock = Clock()

    async def handler(request):
        return web.Response(status=500) if fail else await healthy_handler(request)

    async with tv_server(handler, clock=clock) as (api, _):
        entry = make_entry(local_hass)
        coordinator = SaphiCoordinator(local_hass, entry, api, entry.data[CONF_DEVICE_ID])
        await coordinator.async_config_entry_first_refresh()
        coordinator.owns_api = True
        assert coordinator.last_update_success
        assert coordinator.update_interval.total_seconds() == POLL_INTERVAL
        connectivity = SaphiApiConnectivity(coordinator)
        timestamp = SaphiLastSuccess(coordinator)
        duration = SaphiResponseTime(coordinator)
        previous_timestamp = timestamp.native_value
        assert connectivity.is_on
        fail = True
        await coordinator.async_refresh()
        assert not coordinator.last_update_success
        assert connectivity.available and not connectivity.is_on
        assert timestamp.available and timestamp.native_value == previous_timestamp
        assert duration.available
        count = api.request_count
        await coordinator.async_refresh()
        assert api.request_count == count
        clock.advance(61)
        fail = False
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert connectivity.is_on
        assert timestamp.native_value >= previous_timestamp
        entry.runtime_data = coordinator
        count = api.request_count
        diagnostics = await async_get_config_entry_diagnostics(local_hass, entry)
        assert api.request_count == count
        text = json.dumps(diagnostics)
        for secret in ("tv.local", "synthetic-device-alpha", entry.unique_id):
            assert secret not in text
        await coordinator.async_shutdown()
        assert api.closed


async def test_successful_setup_and_unload_use_actual_ha_coordinator(local_hass, tv_server):
    async with tv_server(healthy_handler) as (api, session):
        entry = make_entry(local_hass)
        with (
            patch("custom_components.philips_saphi.runtime.async_get_api", return_value=api),
            patch.object(
                local_hass.config_entries, "async_forward_entry_setups", new=AsyncMock()
            ) as forward,
            patch.object(
                local_hass.config_entries,
                "async_unload_platforms",
                new=AsyncMock(return_value=True),
            ),
        ):
            assert await async_setup_entry(local_hass, entry)
            forward.assert_awaited_once_with(entry, ("media_player", "binary_sensor", "sensor"))
            assert api.request_count == 3
            assert await async_unload_entry(local_hass, entry)
        assert api.closed
        assert not session.closed
        count = api.request_count
        await entry.runtime_data.async_refresh()
        assert api.request_count == count


async def test_failed_setup_preserves_host_cooldown_and_has_no_background_task(
    local_hass, tv_server
):
    async def handler(request):
        return web.Response(status=500)

    async with tv_server(handler, clock=Clock()) as (api, _):
        entry = make_entry(local_hass)
        with (
            patch("custom_components.philips_saphi.runtime.async_get_api", return_value=api),
            patch.object(
                local_hass.config_entries, "async_forward_entry_setups", new=AsyncMock()
            ) as forward,
        ):
            with pytest.raises(ConfigEntryNotReady) as first:
                await async_setup_entry(local_hass, entry)
            assert first.value.retry_after == 60
            await entry._async_process_on_unload(local_hass)
            with pytest.raises(ConfigEntryNotReady):
                await async_setup_entry(local_hass, entry)
            forward.assert_not_awaited()
        assert not api.closed
        assert api.request_count == 1


async def test_unload_failure_keeps_client_open(local_hass, tv_server):
    async with tv_server(healthy_handler) as (api, _):
        entry = make_entry(local_hass)
        coordinator = SaphiCoordinator(local_hass, entry, api, entry.data[CONF_DEVICE_ID])
        entry.runtime_data = coordinator
        with patch.object(
            local_hass.config_entries, "async_unload_platforms", new=AsyncMock(return_value=False)
        ):
            assert await async_unload_entry(local_hass, entry) is False
        assert not api.closed
        await coordinator.async_shutdown()


async def test_reconfigure_changes_only_host_after_identity_check(local_hass, tv_server):
    entry = make_entry(local_hass)
    async with tv_server(healthy_handler) as (api, _):
        flow = make_flow(local_hass)
        flow.context = {"source": "reconfigure", "entry_id": entry.entry_id}
        with (
            patch("custom_components.philips_saphi.config_flow.async_get_api", return_value=api),
            patch.object(local_hass.config_entries, "async_schedule_reload") as reload_entry,
        ):
            result = await flow.async_step_reconfigure({"host": "new-tv.local"})
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "reconfigure_successful"
        assert entry.data["host"] == "new-tv.local"
        assert entry.data[CONF_DEVICE_ID] == SystemInfo.parse(SYSTEM).device_id
        reload_entry.assert_called_once()


async def test_reconfigure_rejects_different_device(local_hass, tv_server):
    entry = make_entry(local_hass)

    async def handler(request):
        return web.json_response({**SYSTEM, "deviceid_encrypted": "different-device"})

    async with tv_server(handler) as (api, _):
        flow = make_flow(local_hass)
        flow.context = {"source": "reconfigure", "entry_id": entry.entry_id}
        with patch("custom_components.philips_saphi.config_flow.async_get_api", return_value=api):
            result = await flow.async_step_reconfigure({"host": "new-tv.local"})
        assert result["errors"] == {"base": "different_device"}
        assert entry.data["host"] == "tv.local"


async def test_ha_stop_cancels_inflight_http_and_no_followup_is_sent(local_hass, tv_server):
    entered, release = asyncio.Event(), asyncio.Event()
    paths = []

    async def handler(request):
        paths.append(request.path)
        entered.set()
        await release.wait()
        return web.json_response(SYSTEM)

    async with tv_server(handler) as (api, _):
        entry = make_entry(local_hass)
        coordinator = SaphiCoordinator(local_hass, entry, api, entry.data[CONF_DEVICE_ID])
        coordinator.owns_api = True
        refreshing = asyncio.create_task(coordinator.async_refresh())
        await entered.wait()
        local_hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
        await local_hass.async_block_till_done()
        release.set()
        await refreshing
        assert api.closed
        assert paths == ["/6/system"]
