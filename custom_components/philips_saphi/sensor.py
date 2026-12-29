"""Only M1 communication diagnostics; no extra HTTP calls per entity."""

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import SaphiCoordinator
from .entity import SaphiEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[SaphiCoordinator],
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(
        [
            SaphiResponseTime(entry.runtime_data),
            SaphiLastSuccess(entry.runtime_data),
        ]
    )


class SaphiResponseTime(SaphiEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.MILLISECONDS
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: SaphiCoordinator) -> None:
        super().__init__(coordinator, "response_time")

    @property
    def available(self) -> bool:
        return self.coordinator.api.last_duration_ms is not None

    @property
    def native_value(self) -> float | None:
        return self.coordinator.api.last_duration_ms


class SaphiLastSuccess(SaphiEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: SaphiCoordinator) -> None:
        super().__init__(coordinator, "last_success")

    @property
    def available(self) -> bool:
        return self.coordinator.api.last_success is not None

    @property
    def native_value(self):
        return self.coordinator.api.last_success
