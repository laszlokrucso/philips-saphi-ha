"""Update ordering, partial failures, recovery, coalescing and shutdown."""

import asyncio

import pytest
from aiohttp import web

from custom_components.philips_saphi.exceptions import (
    CooldownActive,
    SaphiError,
    UnsupportedProfile,
)
from custom_components.philips_saphi.models import SystemInfo
from custom_components.philips_saphi.poller import SaphiPoller

from .conftest import SYSTEM, VOLUME, Clock


async def test_startup_and_steady_state_request_budget(tv_server):
    paths = []

    async def handler(request):
        paths.append(request.path)
        return web.json_response(
            {"/6/system": SYSTEM, "/6/powerstate": {"powerstate": "On"}, "/6/audio/volume": VOLUME}[
                request.path
            ]
        )

    async with tv_server(handler) as (api, _):
        poller = SaphiPoller(api, SystemInfo.parse(SYSTEM).device_id)
        first = await poller.async_poll()
        second = await poller.async_poll()
        assert first.volume.current == 17
        assert second.power == "On"
        assert paths == [
            "/6/system",
            "/6/powerstate",
            "/6/audio/volume",
            "/6/powerstate",
            "/6/audio/volume",
        ]
        await poller.async_close()


async def test_simultaneous_updates_share_one_cycle(tv_server):
    paths = []

    async def handler(request):
        paths.append(request.path)
        await asyncio.sleep(0.01)
        return web.json_response(
            {"/6/system": SYSTEM, "/6/powerstate": {"powerstate": "On"}, "/6/audio/volume": VOLUME}[
                request.path
            ]
        )

    async with tv_server(handler) as (api, _):
        poller = SaphiPoller(api, SystemInfo.parse(SYSTEM).device_id)
        results = await asyncio.gather(*(poller.async_poll() for _ in range(10)))
        assert len(paths) == 3
        assert all(result is results[0] for result in results)
        await poller.async_close()


async def test_cached_config_flow_system_is_not_fetched_again(tv_server):
    paths = []

    async def handler(request):
        paths.append(request.path)
        return web.json_response(
            {"/6/system": SYSTEM, "/6/powerstate": {"powerstate": "On"}, "/6/audio/volume": VOLUME}[
                request.path
            ]
        )

    async with tv_server(handler) as (api, _):
        system = await api.async_get_system()
        poller = SaphiPoller(api, system.device_id)
        await poller.async_poll()
        assert paths.count("/6/system") == 1
        await poller.async_close()


async def test_power_failure_stops_cycle_and_backoff_survives_system_success(tv_server):
    paths = []
    failing = True
    clock = Clock()

    async def handler(request):
        paths.append(request.path)
        if request.path == "/6/system":
            return web.json_response(SYSTEM)
        if request.path == "/6/powerstate":
            return web.Response(status=500) if failing else web.json_response({"powerstate": "On"})
        return web.json_response(VOLUME)

    async with tv_server(handler, clock=clock) as (api, _):
        poller = SaphiPoller(api, SystemInfo.parse(SYSTEM).device_id)
        for expected_delay in (60, 120, 300, 300):
            before = len(paths)
            with pytest.raises(SaphiError):
                await poller.async_poll()
            assert paths[before:] == ["/6/system", "/6/powerstate"]
            assert api.retry_after == expected_delay
            with pytest.raises(CooldownActive):
                await poller.async_poll()
            assert len(paths) == before + 2
            clock.advance(expected_delay)
        failing = False
        assert (await poller.async_poll()).volume.current == 17
        assert api.retry_after == 0
        assert api.diagnostics()["consecutive_failures"] == 0
        await poller.async_close()


async def test_partial_update_does_not_replace_valid_snapshot(tv_server):
    fail_volume = False

    async def handler(request):
        if request.path == "/6/system":
            return web.json_response(SYSTEM)
        if request.path == "/6/powerstate":
            return web.json_response({"powerstate": "On"})
        return web.Response(status=500) if fail_volume else web.json_response(VOLUME)

    async with tv_server(handler) as (api, _):
        poller = SaphiPoller(api, SystemInfo.parse(SYSTEM).device_id)
        valid = await poller.async_poll()
        fail_volume = True
        with pytest.raises(SaphiError):
            await poller.async_poll()
        assert poller.snapshot is valid
        assert api.available is False
        await poller.async_close()


async def test_reachable_standby_does_not_read_volume(tv_server):
    paths = []

    async def handler(request):
        paths.append(request.path)
        return web.json_response(
            SYSTEM if request.path == "/6/system" else {"powerstate": "Standby"}
        )

    async with tv_server(handler) as (api, _):
        poller = SaphiPoller(api, SystemInfo.parse(SYSTEM).device_id)
        snapshot = await poller.async_poll()
        assert snapshot.power == "Standby"
        assert snapshot.volume is None
        assert paths == ["/6/system", "/6/powerstate"]
        await poller.async_close()


async def test_identity_change_prevents_further_endpoint_reads(tv_server):
    paths = []

    async def handler(request):
        paths.append(request.path)
        return web.json_response({**SYSTEM, "deviceid_encrypted": "another-device"})

    async with tv_server(handler) as (api, _):
        poller = SaphiPoller(api, SystemInfo.parse(SYSTEM).device_id)
        with pytest.raises(UnsupportedProfile):
            await poller.async_poll()
        assert paths == ["/6/system"]
        await poller.async_close()


async def test_shutdown_cancels_shared_cycle_and_rejects_new_refresh(tv_server):
    entered, release = asyncio.Event(), asyncio.Event()
    paths = []

    async def handler(request):
        paths.append(request.path)
        entered.set()
        await release.wait()
        return web.json_response(SYSTEM)

    async with tv_server(handler) as (api, session):
        poller = SaphiPoller(api, SystemInfo.parse(SYSTEM).device_id)
        caller = asyncio.create_task(poller.async_poll())
        await entered.wait()
        await poller.async_close()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await caller
        with pytest.raises(SaphiError):
            await poller.async_poll()
        assert not session.closed
        assert paths == ["/6/system"]
