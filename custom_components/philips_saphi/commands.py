"""Bounded explicit volume/power operations, independent of Home Assistant."""

import asyncio
from enum import StrEnum
from time import monotonic

from .const import (
    MAX_PENDING_COMMANDS,
    MAX_POWER_AGE,
    MAX_WAKE_WAIT,
    POWER_SETTLE_DELAY,
    WAKE_DELAY,
)
from .exceptions import (
    ClientClosed,
    CommandNotReady,
    CommandQueueFull,
    CooldownActive,
    TransportError,
)
from .models import Snapshot
from .poller import SaphiPoller
from .wake import async_send_wake


class VolumeAction(StrEnum):
    SET_LEVEL = "set_level"
    MUTE = "mute"
    UP = "up"
    DOWN = "down"
    KEY = "key"


class SaphiCommands:
    """Keep a bounded queue and serialize complete commands with polling."""

    def __init__(self, poller: SaphiPoller) -> None:
        self.poller = poller
        self._closed = False
        self._tasks: set[asyncio.Task] = set()
        self._power_pending_until = 0.0

    @property
    def pending(self) -> int:
        return len(self._tasks)

    async def async_execute(
        self, action: VolumeAction, value: float | bool | str | None = None
    ) -> None:
        if self._closed:
            raise ClientClosed("Commands unloaded")
        action = VolumeAction(action)
        if self.pending >= MAX_PENDING_COMMANDS:
            raise CommandQueueFull("Too many pending TV commands; wait before trying again")
        task = asyncio.current_task()
        assert task is not None
        self._tasks.add(task)
        try:
            async with self.poller.operation_lock:
                if self._closed:
                    raise ClientClosed("Commands unloaded")
                if self._power_pending_until > monotonic():
                    raise CommandNotReady("A power transition still needs verification")
                snapshot = self.poller.snapshot
                if (
                    snapshot is None
                    or snapshot.power != "On"
                    or snapshot.volume is None
                    or self.poller.api.available is not True
                    or self.poller.power_age > MAX_POWER_AGE
                ):
                    raise CommandNotReady("A recent successful TV on-state is required")
                api = self.poller.api
                if action is VolumeAction.SET_LEVEL:
                    await api.async_set_volume_level(value)
                elif action is VolumeAction.MUTE:
                    await api.async_mute_volume(value)
                elif action is VolumeAction.UP:
                    if value is not None:
                        raise ValueError("Volume step does not accept a value")
                    await api.async_volume_up()
                elif action is VolumeAction.KEY:
                    await api.async_send_key(value)
                else:
                    if value is not None:
                        raise ValueError("Volume step does not accept a value")
                    await api.async_volume_down()
        finally:
            self._tasks.discard(task)

    async def async_power(
        self, on: bool, *, wake_mac: str | None = None, wake_address: str
    ) -> Snapshot:
        """One bounded operation; never retry a POST or an unsuccessful GET."""
        if type(on) is not bool:
            raise ValueError("Power target must be a boolean")
        if self._closed:
            raise ClientClosed("Commands unloaded")
        if self.pending >= MAX_PENDING_COMMANDS:
            raise CommandQueueFull("Too many pending TV commands")
        task = asyncio.current_task()
        assert task is not None
        self._tasks.add(task)
        api = self.poller.api
        try:
            async with self.poller.operation_lock:
                if self._closed:
                    raise ClientClosed("Commands unloaded")
                if self._power_pending_until > monotonic():
                    raise CommandNotReady("A previous power command still needs verification")
                async with asyncio.timeout(MAX_WAKE_WAIT):
                    if on and wake_mac:
                        # Explicit UDP wake is allowed during HTTP cooldown, but
                        # subsequent reads must still honor that cooldown.
                        if api.retry_after > MAX_WAKE_WAIT - WAKE_DELAY - 20:
                            raise CooldownActive(api.retry_after)
                        await async_send_wake(wake_mac, wake_address)
                        await asyncio.sleep(max(WAKE_DELAY, api.retry_after + 0.05))
                    # Check identity after wake and before any power POST. A DHCP
                    # address being reused by another TV must not control it.
                    await self.poller.async_verify_identity()
                    try:
                        sent = await api.async_set_power(on)
                    except BaseException:
                        if api.needs_verification:
                            self._power_pending_until = monotonic() + 30
                        raise
                    if sent:
                        self._power_pending_until = monotonic() + 30
                        await asyncio.sleep(POWER_SETTLE_DELAY)
                    snapshot = await self.poller._async_poll_locked()
                    if (snapshot.power == "On") == on:
                        self._power_pending_until = 0.0
                    else:
                        # Keep a guard even though a valid read completed: the
                        # TV may still be applying the previous power request.
                        api.needs_verification = True
                    return snapshot
        except TimeoutError:
            raise TransportError("Power operation exceeded its time limit") from None
        finally:
            self._tasks.discard(task)

    async def async_close(self) -> None:
        self._closed = True
        pending = [task for task in self._tasks if task is not asyncio.current_task()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
