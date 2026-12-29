"""Bounded remote commands sharing the existing coordinator and transport."""

import asyncio
import math
from collections.abc import Iterable

from homeassistant.components.remote import RemoteEntity
from homeassistant.exceptions import ServiceValidationError

from .commands import VolumeAction
from .const import REMOTE_KEYS
from .entity import SaphiEntity


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([SaphiRemote(entry.runtime_data)])


class SaphiRemote(SaphiEntity, RemoteEntity):
    _attr_entity_category = None
    _attr_assumed_state = True

    def __init__(self, coordinator):
        super().__init__(coordinator, "remote")

    @property
    def available(self):
        return (
            self.coordinator.communication_active
            and self.coordinator.last_update_success
            and self.coordinator.data_or_none is not None
            and not self.coordinator.api.closed
        )

    @property
    def is_on(self):
        snapshot = self.coordinator.data_or_none
        return snapshot.power == "On" if snapshot else None

    async def async_turn_on(self, **kwargs):
        await self.coordinator.async_power_command(True)

    async def async_turn_off(self, **kwargs):
        await self.coordinator.async_power_command(False)

    async def async_toggle(self, **kwargs):
        raise ServiceValidationError(
            "Use explicit turn_on or turn_off; reported power can be stale"
        )

    async def async_send_command(self, command: Iterable[str], **kwargs):
        if isinstance(command, str):
            commands = [command]
        else:
            commands = []
            for key in command:
                commands.append(key)
                if len(commands) > 20:
                    raise ServiceValidationError("At most 20 commands are allowed")
        repeats = kwargs.get("num_repeats", 1)
        delay = kwargs.get("delay_secs", 0.5)
        if (
            not commands
            or type(repeats) is not int
            or not 1 <= repeats <= 5
            or len(commands) * repeats > 20
            or type(delay) not in (int, float)
            or not math.isfinite(delay)
            or not 0 <= delay <= 5
            or kwargs.get("hold_secs", 0) != 0
            or kwargs.get("device")
            or any(not isinstance(key, str) or key not in REMOTE_KEYS for key in commands)
        ):
            raise ServiceValidationError("Invalid remote command, repeat count, delay or hold")
        expanded = commands * repeats
        for index, key in enumerate(expanded):
            if index:
                await asyncio.sleep(delay)
            await self.coordinator.async_volume_command(VolumeAction.KEY, key)
