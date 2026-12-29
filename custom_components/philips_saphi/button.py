"""Explicit wake action stays available when the TV's HTTP API sleeps."""

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import SaphiCoordinator
from .entity import SaphiEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[SaphiCoordinator],
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    if entry.runtime_data.wake_mac:
        async_add_entities([SaphiWakeButton(entry.runtime_data)])


class SaphiWakeButton(SaphiEntity, ButtonEntity):
    _attr_entity_category = None
    _attr_icon = "mdi:power"

    def __init__(self, coordinator: SaphiCoordinator) -> None:
        super().__init__(coordinator, "wake")

    @property
    def available(self) -> bool:
        return self.coordinator.can_wake

    async def async_press(self) -> None:
        await self.coordinator.async_power_command(True)
