"""M2 writes are tested only against a synthetic loopback TV."""

import asyncio
from time import monotonic

import pytest
from aiohttp import web

from custom_components.philips_saphi.commands import SaphiCommands, VolumeAction
from custom_components.philips_saphi.const import MAX_PENDING_COMMANDS, MAX_POWER_AGE
from custom_components.philips_saphi.exceptions import (
    ClientClosed,
    CommandNotReady,
    CommandQueueFull,
    CommandRejected,
    CooldownActive,
    EndpointBlocked,
    HttpError,
    WriteOutcomeUnknown,
)
from custom_components.philips_saphi.models import SystemInfo, VolumeInfo
from custom_components.philips_saphi.poller import SaphiPoller

from .conftest import SYSTEM, Clock, VolumeTv


async def prepare(api):
    poller = SaphiPoller(api, SystemInfo.parse(SYSTEM).device_id)
    await poller.async_poll()
    return poller, SaphiCommands(poller)


async def test_partial_payloads_preserve_mute_and_volume_and_do_not_assume_state(tv_server):
    tv = VolumeTv()
    tv.volume["muted"] = True
    async with tv_server(tv.handler) as (api, _):
        poller, commands = await prepare(api)
        observed = poller.snapshot
        await commands.async_execute(VolumeAction.SET_LEVEL, 0.5)
        assert tv.volume["current"] == 30
        assert tv.volume["muted"] is True
        assert api.volume.current == 17
        assert poller.snapshot is observed
        assert api.needs_verification
        await commands.async_execute(VolumeAction.MUTE, False)
        assert tv.volume["current"] == 30
        assert tv.volume["muted"] is False
        assert poller.snapshot.volume.muted is True
        assert tv.requests[-2:] == [
            ("POST", "/6/audio/volume", {"current": 30}),
            ("POST", "/6/audio/volume", {"muted": False}),
        ]
        confirmed = await poller.async_poll()
        assert confirmed.volume.current == 30
        assert confirmed.volume.muted is False
        assert not api.needs_verification
        await commands.async_close()
        await poller.async_close()


async def test_opposite_mute_commands_are_not_dropped_using_stale_cache(tv_server):
    tv = VolumeTv()
    async with tv_server(tv.handler) as (api, _):
        poller, commands = await prepare(api)
        await commands.async_execute(VolumeAction.MUTE, True)
        await commands.async_execute(VolumeAction.MUTE, False)
        assert [item[2] for item in tv.requests if item[0] == "POST"] == [
            {"muted": True},
            {"muted": False},
        ]
        assert tv.volume["muted"] is False
        await commands.async_close()
        await poller.async_close()


async def test_native_step_commands_accumulate_without_changing_cached_volume(tv_server):
    tv = VolumeTv()
    async with tv_server(tv.handler) as (api, _):
        poller, commands = await prepare(api)
        await asyncio.gather(*(commands.async_execute(VolumeAction.UP) for _ in range(5)))
        await commands.async_execute(VolumeAction.DOWN)
        assert tv.volume["current"] == 21
        assert poller.snapshot.volume.current == 17
        posts = [item for item in tv.requests if item[0] == "POST"]
        assert len(posts) == 6
        assert posts[-1] == ("POST", "/6/input/key", {"key": "VolumeDown"})
        await commands.async_close()
        await poller.async_close()


async def test_set_level_posts_using_actual_nonzero_minimum(tv_server):
    tv = VolumeTv()
    tv.volume.update({"min": 10, "max": 30})
    async with tv_server(tv.handler) as (api, _):
        poller, commands = await prepare(api)
        await commands.async_execute(VolumeAction.SET_LEVEL, 0.5)
        assert tv.requests[-1] == ("POST", "/6/audio/volume", {"current": 20})
        await commands.async_close()
        await poller.async_close()


@pytest.mark.parametrize("level", [-0.01, 1.01, float("nan"), float("inf"), True, "0.5", None])
async def test_invalid_levels_never_send_http(tv_server, level):
    tv = VolumeTv()
    async with tv_server(tv.handler) as (api, _):
        poller, commands = await prepare(api)
        before = api.request_count
        with pytest.raises(ValueError):
            await commands.async_execute(VolumeAction.SET_LEVEL, level)
        assert api.request_count == before
        assert api.available is True
        await commands.async_close()
        await poller.async_close()


@pytest.mark.parametrize("value", [0, 1, None, "false"])
async def test_non_boolean_mute_never_sends_http(tv_server, value):
    tv = VolumeTv()
    async with tv_server(tv.handler) as (api, _):
        poller, commands = await prepare(api)
        before = api.request_count
        with pytest.raises(ValueError):
            await commands.async_execute(VolumeAction.MUTE, value)
        assert api.request_count == before
        await commands.async_close()
        await poller.async_close()


@pytest.mark.parametrize(("level", "expected"), [(0, 10), (0.5, 20), (1, 30), (0.025, 11)])
def test_native_volume_uses_range_and_defined_rounding(level, expected):
    assert VolumeInfo(17, 10, 30, False).native_level(level) == expected


async def test_unimplemented_or_combined_writes_are_rejected(tv_server):
    tv = VolumeTv()
    async with tv_server(tv.handler) as (api, _):
        poller, commands = await prepare(api)
        before = api.request_count
        for endpoint, body in [
            ("powerstate", {"powerstate": "Off"}),
            ("input/key", {"key": "Standby"}),
            ("input/key", {"key": "FactoryReset"}),
            ("audio/volume", {"current": 20, "muted": False}),
            ("audio/volume", {"current": 999}),
        ]:
            with pytest.raises(ValueError):
                await api._post(endpoint, body)
        assert api.request_count == before
        await commands.async_close()
        await poller.async_close()


@pytest.mark.parametrize(
    ("status", "body", "content_type"),
    [
        (200, b"", "text/plain"),
        (204, b"", "text/plain"),
        (202, b"{}", "application/json"),
        (200, b"<html>Ok</html>", "text/html"),
    ],
)
async def test_acknowledgement_shapes_do_not_confirm_state(tv_server, status, body, content_type):
    tv = VolumeTv()
    tv.post_status, tv.post_body, tv.post_content_type = status, body, content_type
    async with tv_server(tv.handler) as (api, _):
        poller, commands = await prepare(api)
        await commands.async_execute(VolumeAction.SET_LEVEL, 0.5)
        assert poller.snapshot.volume.current == 17
        assert api.needs_verification
        assert api.error_count == 0
        await commands.async_close()
        await poller.async_close()


@pytest.mark.parametrize(
    ("body", "expected"),
    [(b'{"error":"rejected"}', CommandRejected), (b"{broken", WriteOutcomeUnknown)],
)
async def test_invalid_or_rejected_json_acknowledgement(tv_server, body, expected):
    tv = VolumeTv()
    tv.post_body, tv.post_content_type = body, "application/json"
    async with tv_server(tv.handler, clock=Clock()) as (api, _):
        poller, commands = await prepare(api)
        with pytest.raises(expected):
            await commands.async_execute(VolumeAction.SET_LEVEL, 0.5)
        assert api.available is False
        assert api.retry_after == 60
        assert poller.snapshot.volume.current == 17
        assert len([item for item in tv.requests if item[0] == "POST"]) == 1
        await commands.async_close()
        await poller.async_close()


async def test_post_quarantine_does_not_disable_get_of_same_path(tv_server):
    tv, clock = VolumeTv(), Clock()
    async with tv_server(tv.handler, clock=clock) as (api, _):
        poller, commands = await prepare(api)
        tv.post_status = 404
        with pytest.raises(HttpError):
            await commands.async_execute(VolumeAction.MUTE, True)
        assert not api.supports_write("audio/volume")
        assert api.supports_write("input/key")
        with pytest.raises(CooldownActive):
            await api.async_get_volume()
        clock.advance(61)
        assert (await api.async_get_volume()).current == 17
        with pytest.raises(EndpointBlocked):
            await api.async_mute_volume(True)
        assert api.diagnostics()["blocked_endpoints"] == {"POST audio/volume": 404}
        await commands.async_close()
        await poller.async_close()


async def test_disconnected_post_is_sent_once_and_result_is_unknown(tv_server):
    tv = VolumeTv()

    async def handler(request):
        if request.method == "POST":
            response = await tv.handler(request)
            request.transport.close()
            return response
        return await tv.handler(request)

    async with tv_server(handler) as (api, _):
        poller, commands = await prepare(api)
        with pytest.raises(WriteOutcomeUnknown):
            await commands.async_execute(VolumeAction.UP)
        assert tv.volume["current"] == 18
        assert poller.snapshot.volume.current == 17
        assert api.available is False
        assert api.needs_verification
        assert len([item for item in tv.requests if item[0] == "POST"]) == 1
        await commands.async_close()
        await poller.async_close()


async def test_post_body_timeout_never_repeats_a_possibly_applied_command(tv_server):
    tv = VolumeTv()
    release = asyncio.Event()

    async def handler(request):
        if request.method == "POST":
            await tv.handler(request)
            response = web.StreamResponse(headers={"Content-Type": "application/json"})
            await response.prepare(request)
            await release.wait()
            return response
        return await tv.handler(request)

    async with tv_server(handler) as (api, _):
        poller, commands = await prepare(api)
        api._timeout = 0.03
        with pytest.raises(WriteOutcomeUnknown):
            await commands.async_execute(VolumeAction.UP)
        release.set()
        assert tv.volume["current"] == 18
        assert poller.snapshot.volume.current == 17
        assert api.needs_verification
        assert api.available is False
        assert api.error_count == 1
        assert len([item for item in tv.requests if item[0] == "POST"]) == 1
        await commands.async_close()
        await poller.async_close()


async def test_unrecognized_text_acknowledgement_is_not_silently_accepted(tv_server):
    tv = VolumeTv()
    tv.post_body = b"Context Service not started"
    async with tv_server(tv.handler) as (api, _):
        poller, commands = await prepare(api)
        with pytest.raises(WriteOutcomeUnknown):
            await commands.async_execute(VolumeAction.UP)
        assert api.available is False
        assert len([item for item in tv.requests if item[0] == "POST"]) == 1
        await commands.async_close()
        await poller.async_close()


async def test_queue_is_bounded_and_ordered(tv_server):
    tv = VolumeTv()
    entered, release = asyncio.Event(), asyncio.Event()

    async def handler(request):
        if request.method == "POST":
            entered.set()
            await release.wait()
        return await tv.handler(request)

    async with tv_server(handler) as (api, _):
        poller, commands = await prepare(api)
        tasks = [asyncio.create_task(commands.async_execute(VolumeAction.UP))]
        await entered.wait()
        tasks.extend(
            asyncio.create_task(commands.async_execute(VolumeAction.UP))
            for _ in range(MAX_PENDING_COMMANDS - 1)
        )
        await asyncio.sleep(0)
        assert commands.pending == MAX_PENDING_COMMANDS
        with pytest.raises(CommandQueueFull):
            await commands.async_execute(VolumeAction.DOWN)
        release.set()
        await asyncio.gather(*tasks)
        assert commands.pending == 0
        assert len([item for item in tv.requests if item[0] == "POST"]) == MAX_PENDING_COMMANDS
        assert tv.volume["current"] == 17 + MAX_PENDING_COMMANDS
        await commands.async_close()
        await poller.async_close()


async def test_command_error_prevents_queued_writes(tv_server):
    tv = VolumeTv()
    tv.post_status = 500
    async with tv_server(tv.handler) as (api, _):
        poller, commands = await prepare(api)
        results = await asyncio.gather(
            commands.async_execute(VolumeAction.UP),
            commands.async_execute(VolumeAction.DOWN),
            return_exceptions=True,
        )
        assert isinstance(results[0], HttpError)
        assert isinstance(results[1], CommandNotReady)
        assert len([item for item in tv.requests if item[0] == "POST"]) == 1
        await commands.async_close()
        await poller.async_close()


async def test_no_write_when_offline_standby_or_state_too_old(tv_server):
    tv = VolumeTv()
    async with tv_server(tv.handler) as (api, _):
        poller = SaphiPoller(api, SystemInfo.parse(SYSTEM).device_id)
        commands = SaphiCommands(poller)
        with pytest.raises(CommandNotReady):
            await commands.async_execute(VolumeAction.UP)
        assert api.request_count == 0
        tv.power = "Standby"
        await poller.async_poll()
        with pytest.raises(CommandNotReady):
            await commands.async_execute(VolumeAction.UP)
        tv.power = "On"
        await poller.async_poll()
        poller._last_full_update = monotonic() - MAX_POWER_AGE - 1
        with pytest.raises(CommandNotReady):
            await commands.async_execute(VolumeAction.UP)
        assert not any(item[0] == "POST" for item in tv.requests)
        await commands.async_close()
        await poller.async_close()


async def test_shutdown_cancels_active_and_queued_commands(tv_server):
    tv = VolumeTv()
    entered, release = asyncio.Event(), asyncio.Event()

    async def handler(request):
        if request.method == "POST":
            entered.set()
            await release.wait()
        return await tv.handler(request)

    async with tv_server(handler) as (api, session):
        poller, commands = await prepare(api)
        first = asyncio.create_task(commands.async_execute(VolumeAction.UP))
        await entered.wait()
        second = asyncio.create_task(commands.async_execute(VolumeAction.DOWN))
        await asyncio.sleep(0)
        await commands.async_close()
        release.set()
        results = await asyncio.gather(first, second, return_exceptions=True)
        assert all(isinstance(item, asyncio.CancelledError) for item in results)
        assert api.needs_verification
        assert api.available is False
        assert commands.pending == 0
        with pytest.raises(ClientClosed):
            await commands.async_execute(VolumeAction.UP)
        await poller.async_close()
        assert not session.closed


async def test_poll_and_command_do_not_interleave(tv_server):
    tv = VolumeTv()
    entered, release = asyncio.Event(), asyncio.Event()
    hold_power = False

    async def handler(request):
        if hold_power and request.path == "/6/powerstate":
            entered.set()
            await release.wait()
        return await tv.handler(request)

    async with tv_server(handler) as (api, _):
        poller, commands = await prepare(api)
        hold_power = True
        refresh = asyncio.create_task(poller.async_poll())
        await entered.wait()
        command = asyncio.create_task(commands.async_execute(VolumeAction.UP))
        await asyncio.sleep(0)
        release.set()
        await asyncio.gather(refresh, command)
        assert [(method, path) for method, path, _ in tv.requests[-3:]] == [
            ("GET", "/6/powerstate"),
            ("GET", "/6/audio/volume"),
            ("POST", "/6/input/key"),
        ]
        assert poller.snapshot.volume.current == 17
        assert tv.volume["current"] == 18
        assert api.needs_verification
        await commands.async_close()
        await poller.async_close()
