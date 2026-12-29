"""Exercise actual HTTP against a synthetic loopback server."""

import asyncio
import json
from time import monotonic

import pytest
from aiohttp import web

from custom_components.philips_saphi.exceptions import (
    ClientClosed,
    CooldownActive,
    EndpointBlocked,
    HttpError,
    ProtocolError,
    TransportError,
)

from .conftest import SYSTEM, VOLUME, Clock


async def test_only_allowlisted_gets_and_borrowed_session(tv_server):
    seen = []

    async def handler(request):
        seen.append((request.method, request.path))
        data = {
            "/6/system": SYSTEM,
            "/6/powerstate": {"powerstate": "On"},
            "/6/audio/volume": VOLUME,
        }
        return web.json_response(data[request.path])

    async with tv_server(handler) as (api, session):
        assert (await api.async_get_system()).api_version == (6, 1, 0)
        assert await api.async_get_power() == "On"
        assert (await api.async_get_volume()).current == 17
        await api.async_close()
        assert not session.closed
    assert seen == [("GET", "/6/system"), ("GET", "/6/powerstate"), ("GET", "/6/audio/volume")]


async def test_lock_prevents_parallel_http(tv_server):
    active = maximum = count = 0

    async def handler(request):
        nonlocal active, maximum, count
        active += 1
        maximum = max(maximum, active)
        count += 1
        await asyncio.sleep(0.01)
        active -= 1
        return web.json_response({"powerstate": "On"})

    async with tv_server(handler) as (api, _):
        await asyncio.gather(*(api.async_get_power() for _ in range(8)))
    assert count == 8
    assert maximum == 1


async def test_spacing_is_after_response_completion(tv_server):
    starts, ends = [], []

    async def handler(request):
        starts.append(monotonic())
        await asyncio.sleep(0.02)
        ends.append(monotonic())
        return web.json_response({"powerstate": "On"})

    async with tv_server(handler) as (api, _):
        api._gap = 0.04
        await asyncio.gather(api.async_get_power(), api.async_get_power())
    assert starts[1] - ends[0] >= 0.035


@pytest.mark.parametrize("status", [401, 403, 404, 429, 500, 503])
async def test_http_failure_stops_queued_requests(tv_server, status):
    seen = []

    async def handler(request):
        seen.append(request.path)
        return web.Response(status=status)

    clock = Clock()
    async with tv_server(handler, clock=clock) as (api, _):
        results = await asyncio.gather(
            api.async_get_power(), api.async_get_volume(), return_exceptions=True
        )
        assert isinstance(results[0], HttpError)
        assert isinstance(results[1], CooldownActive)
        assert api.retry_after == 60
        assert api.available is False
        if status in (403, 404):
            clock.advance(61)
            with pytest.raises(EndpointBlocked):
                await api.async_get_power()
    assert seen == ["/6/powerstate"]


async def test_disconnect_has_no_hidden_aiohttp_retry(tv_server):
    count = 0

    async def handler(request):
        nonlocal count
        count += 1
        request.transport.close()
        return web.Response()

    async with tv_server(handler) as (api, _):
        with pytest.raises(TransportError):
            await api.async_get_power()
        assert api.error_count == 1
    assert count == 1


async def test_total_timeout_includes_body(tv_server):
    async def handler(request):
        response = web.StreamResponse(headers={"Content-Type": "application/json"})
        await response.prepare(request)
        await asyncio.sleep(0.1)
        return response

    async with tv_server(handler, request_timeout=0.02) as (api, _):
        with pytest.raises(TransportError):
            await api.async_get_power()
        assert api.request_count == 1
        assert api.available is False


@pytest.mark.parametrize(
    "body", [b"not json", b"[]", b"null", b'{"powerstate":false}', b"x" * 65537]
)
async def test_bad_or_large_responses_fail_safely(tv_server, body):
    async def handler(request):
        return web.Response(body=body)

    async with tv_server(handler) as (api, _):
        with pytest.raises(ProtocolError):
            await api.async_get_power()
        assert api.available is False
        assert api.retry_after > 0


async def test_redirect_is_never_followed(tv_server):
    paths = []

    async def handler(request):
        paths.append(request.path)
        return web.Response(status=302, headers={"Location": "/unexpected"})

    async with tv_server(handler) as (api, _):
        with pytest.raises(HttpError, match="302"):
            await api.async_get_power()
    assert paths == ["/6/powerstate"]


async def test_retry_after_is_respected(tv_server):
    async def handler(request):
        return web.Response(status=429, headers={"Retry-After": "600"})

    async with tv_server(handler, clock=Clock()) as (api, _):
        with pytest.raises(HttpError):
            await api.async_get_power()
        assert api.retry_after == 600


async def test_close_cancels_active_and_blocks_waiters(tv_server):
    entered, finish = asyncio.Event(), asyncio.Event()
    count = 0

    async def handler(request):
        nonlocal count
        count += 1
        entered.set()
        await finish.wait()
        return web.json_response({"powerstate": "On"})

    async with tv_server(handler) as (api, session):
        first = asyncio.create_task(api.async_get_power())
        await entered.wait()
        second = asyncio.create_task(api.async_get_power())
        await api.async_close()
        finish.set()
        results = await asyncio.gather(first, second, return_exceptions=True)
        assert isinstance(results[0], asyncio.CancelledError)
        assert isinstance(results[1], ClientClosed)
        assert not session.closed
        with pytest.raises(ClientClosed):
            await api.async_get_power()
    assert count == 1


async def test_cancelled_caller_releases_client_lock(tv_server):
    entered, finish = asyncio.Event(), asyncio.Event()
    count = 0

    async def handler(request):
        nonlocal count
        count += 1
        if count == 1:
            entered.set()
            await finish.wait()
        return web.json_response({"powerstate": "On"})

    async with tv_server(handler) as (api, _):
        task = asyncio.create_task(api.async_get_power())
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        finish.set()
        assert await api.async_get_power() == "On"


async def test_diagnostics_contain_no_host_identity_or_body_and_make_no_request(tv_server):
    async def handler(request):
        return web.json_response(SYSTEM)

    async with tv_server(handler) as (api, _):
        system = await api.async_get_system()
        count = api.request_count
        diagnostics = json.dumps(api.diagnostics())
        assert api.request_count == count
        for secret in (
            api.host,
            system.device_id,
            SYSTEM["name"],
            SYSTEM["deviceid_encrypted"],
            SYSTEM["serialnumber_encrypted"],
        ):
            assert secret not in diagnostics


async def test_ring_buffer_is_bounded(tv_server):
    async def handler(request):
        return web.json_response({"powerstate": "On"})

    async with tv_server(handler) as (api, _):
        for _ in range(70):
            await api.async_get_power()
        assert api.request_count == 70
        assert len(api.diagnostics()["history"]) == 64


async def test_unknown_endpoint_is_not_sent(tv_server):
    async def handler(request):
        pytest.fail("No request should have been sent")

    async with tv_server(handler) as (api, _):
        with pytest.raises(ValueError):
            await api._read("ambilight/cached", lambda data: data)
        assert api.request_count == 0


async def test_explicit_revalidation_does_not_bypass_cooldown(tv_server):
    async def handler(request):
        return web.Response(status=404)

    async with tv_server(handler, clock=Clock()) as (api, _):
        with pytest.raises(HttpError):
            await api.async_get_power()
        api.reset_endpoint_blocks()
        with pytest.raises(CooldownActive):
            await api.async_get_power()
        assert api.request_count == 1
