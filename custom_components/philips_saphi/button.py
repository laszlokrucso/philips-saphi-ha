"""Explicit wake action stays available when the TV's HTTP API sleeps."""

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .commands import VolumeAction
from .const import REMOTE_KEYS
from .coordinator import SaphiCoordinator
from .entity import SaphiEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[SaphiCoordinator],
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([SaphiKeyButton(entry.runtime_data, key) for key in sorted(REMOTE_KEYS)])
    async_add_entities([SaphiPowerOffButton(entry.runtime_data)])
    async_add_entities([SaphiWakeButton(entry.runtime_data)])


class SaphiWakeButton(SaphiEntity, ButtonEntity):
    _attr_entity_category = None
    _attr_icon = "mdi:power"

    def __init__(self, coordinator: SaphiCoordinator) -> None:
        super().__init__(coordinator, "wake")

    @property
    def available(self) -> bool:
        return self.coordinator.can_wake or (
            self.coordinator.communication_active
            and self.coordinator.last_update_success
            and self.coordinator.data_or_none is not None
            and self.coordinator.api.supports_write("powerstate")
        )

    async def async_press(self) -> None:
        await self.coordinator.async_power_command(True)


class SaphiKeyButton(SaphiEntity, ButtonEntity):
    _attr_entity_category = None
    _attr_icon = "mdi:remote"

    def __init__(self, coordinator: SaphiCoordinator, key: str) -> None:
        super().__init__(coordinator, "key_" + key.lower())
        self.key = key

    @property
    def available(self) -> bool:
        return (
            self.coordinator.communication_active
            and self.coordinator.last_update_success
            and self.coordinator.data_or_none is not None
            and self.coordinator.data_or_none.power == "On"
            and self.coordinator.api.supports_write("input/key")
        )

    async def async_press(self) -> None:
        await self.coordinator.async_volume_command(VolumeAction.KEY, self.key)


class SaphiPowerOffButton(SaphiEntity, ButtonEntity):
    _attr_entity_category = None
    _attr_icon = "mdi:power-off"

    def __init__(self, coordinator: SaphiCoordinator) -> None:
        super().__init__(coordinator, "power_off")

    @property
    def available(self) -> bool:
        return (
            self.coordinator.communication_active
            and self.coordinator.last_update_success
            and self.coordinator.data_or_none is not None
            and self.coordinator.api.supports_write("powerstate")
        )

    async def async_press(self) -> None:
        await self.coordinator.async_power_command(False)
