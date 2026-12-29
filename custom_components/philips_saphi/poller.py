"""A coalescing update cycle, testable without importing Home Assistant."""

import asyncio
from datetime import UTC, datetime
from time import monotonic

from .api import SaphiApi
from .exceptions import ClientClosed, UnsupportedProfile
from .models import Snapshot


class SaphiPoller:
    """Share one update among simultaneous refresh callers."""

    def __init__(self, api: SaphiApi, expected_device_id: str) -> None:
        self.api = api
        self._expected_device_id = expected_device_id
        self._task: asyncio.Task[Snapshot] | None = None
        self._closed = False
        self.operation_lock = asyncio.Lock()
        self._last_full_update: float | None = None
        self.snapshot: Snapshot | None = None

    @property
    def power_age(self) -> float:
        return (
            max(0.0, monotonic() - self._last_full_update)
            if self._last_full_update is not None
            else float("inf")
        )

    async def async_poll(self) -> Snapshot:
        if self._closed:
            raise ClientClosed("Poller unloaded")
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._async_poll_once())
            # Retrieve errors even if every waiting caller was cancelled.
            self._task.add_done_callback(self._consume_exception)
        return await asyncio.shield(self._task)

    @staticmethod
    def _consume_exception(task: asyncio.Task[Snapshot]) -> None:
        if not task.cancelled():
            task.exception()

    async def _async_poll_once(self) -> Snapshot:
        # A polling cycle and a user command must not interleave. The API's
        # transport lock additionally protects direct client calls.
        async with self.operation_lock:
            return await self._async_poll_locked()

    async def _async_poll_locked(self) -> Snapshot:
        if self.api.system is None or self.api.available is not True:
            await self.async_verify_identity()
        assert self.api.system is not None
        if self.api.system.device_id != self._expected_device_id:
            raise UnsupportedProfile("Device identity changed; reconfiguration is required")
        power = await self.api.async_get_power()
        volume = await self.api.async_get_volume() if power == "On" else None
        snapshot = Snapshot(power, volume, datetime.now(UTC))
        self.snapshot = snapshot
        self._last_full_update = monotonic()
        self.api.mark_cycle_success()
        return snapshot

    async def async_verify_identity(self) -> None:
        """Caller holds operation_lock for explicit power operations."""
        system = await self.api.async_get_system()
        if system.device_id != self._expected_device_id:
            raise UnsupportedProfile("Device identity changed; reconfiguration is required")

    async def async_close(self, *, close_api: bool = True) -> None:
        self._closed = True
        if self._task is not None and not self._task.done():
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        if close_api:
            await self.api.async_close()
