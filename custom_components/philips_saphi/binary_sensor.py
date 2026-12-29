"""API connectivity diagnostic, including when coordinator updates fail."""

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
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
    async_add_entities([SaphiApiConnectivity(entry.runtime_data)])


class SaphiApiConnectivity(SaphiEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(self, coordinator: SaphiCoordinator) -> None:
        super().__init__(coordinator, "api_connectivity")

    @property
    def available(self) -> bool:
        # This one entity must remain readable while the TV is unreachable.
        return True

    @property
    def is_on(self) -> bool:
        return self.coordinator.last_update_success
