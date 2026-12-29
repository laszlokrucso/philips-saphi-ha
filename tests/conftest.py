"""Synthetic loopback TV fixtures. No test connects to a real TV or HA server."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from copy import deepcopy
from typing import Any

import aiohttp
import pytest
from aiohttp import web

from custom_components.philips_saphi.api import SaphiApi

SYSTEM = {
    "name": "Synthetic SAPHI TV",
    "api_version": {"Major": 6, "Minor": 1, "Patch": 0},
    "deviceid_encrypted": "synthetic-device-alpha",
    "serialnumber_encrypted": "synthetic-serial-alpha",
    "featuring": {"systemfeatures": {"os_type": "Linux", "pairing_type": "none"}},
}
VOLUME = {"current": 17, "min": 0, "max": 60, "muted": False}


class Clock:
    """Advance circuit-breaker time without waiting minutes."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
async def local_hass(tmp_path):
    """Construct an isolated HA object; never start a user's HA service."""
    pytest.importorskip("homeassistant")
    from homeassistant.config_entries import ConfigEntries
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers import frame

    hass = HomeAssistant(str(tmp_path))
    frame.async_setup(hass)
    hass.config_entries = ConfigEntries(hass, {})
    try:
        yield hass
    finally:
        await hass.async_stop(force=True)


class VolumeTv:
    """Mutable synthetic TV that applies writes only on the loopback server."""

    def __init__(self) -> None:
        self.volume = dict(VOLUME)
        self.power = "On"
        self.requests: list[tuple[str, str, dict | None]] = []
        self.post_status = 200
        self.post_body = b""
        self.post_content_type = "text/plain"

    async def handler(self, request):
        payload = await request.json() if request.method == "POST" else None
        self.requests.append((request.method, request.path, payload))
        if request.method == "GET":
            data = {
                "/6/system": SYSTEM,
                "/6/powerstate": {"powerstate": self.power},
                "/6/audio/volume": self.volume,
            }
            return web.json_response(data[request.path])
        if self.post_status < 300:
            if request.path == "/6/audio/volume":
                self.volume.update(payload)
            elif request.path == "/6/input/key":
                delta = 1 if payload["key"] == "VolumeUp" else -1
                self.volume["current"] = max(
                    self.volume["min"], min(self.volume["max"], self.volume["current"] + delta)
                )
            else:
                raise AssertionError("Unexpected POST endpoint")
        return web.Response(
            status=self.post_status,
            body=self.post_body,
            content_type=self.post_content_type,
        )


@pytest.fixture
def system_data() -> dict[str, Any]:
    return deepcopy(SYSTEM)


@pytest.fixture
def tv_server():
    """Return a context manager for a real local aiohttp server and client."""

    @asynccontextmanager
    async def factory(handler: Callable, **client_options) -> AsyncIterator:
        app = web.Application()
        app.router.add_route("*", "/{path:.*}", handler)
        runner = web.AppRunner(app, shutdown_timeout=0.1)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = runner.addresses[0][1]
        async with aiohttp.ClientSession(trust_env=False) as session:
            api = SaphiApi("127.0.0.1", session, port=port, request_gap=0, **client_options)
            try:
                yield api, session
            finally:
                await api.async_close()
        await runner.cleanup()

    return factory
