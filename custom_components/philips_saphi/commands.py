"""Bounded explicit volume operations, independent of Home Assistant."""

import asyncio
from enum import StrEnum

from .const import MAX_PENDING_COMMANDS, MAX_POWER_AGE
from .exceptions import ClientClosed, CommandNotReady, CommandQueueFull
from .poller import SaphiPoller


class VolumeAction(StrEnum):
    SET_LEVEL = "set_level"
    MUTE = "mute"
    UP = "up"
    DOWN = "down"


class SaphiCommands:
    """Keep a bounded queue and serialize complete commands with polling."""

    def __init__(self, poller: SaphiPoller) -> None:
        self.poller = poller
        self._closed = False
        self._tasks: set[asyncio.Task] = set()

    @property
    def pending(self) -> int:
        return len(self._tasks)

    async def async_execute(self, action: VolumeAction, value: float | bool | None = None) -> None:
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
                else:
                    if value is not None:
                        raise ValueError("Volume step does not accept a value")
                    await api.async_volume_down()
        finally:
            self._tasks.discard(task)

    async def async_close(self) -> None:
        self._closed = True
        pending = [task for task in self._tasks if task is not asyncio.current_task()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
