"""Shared device identity; entities only read cached coordinator data."""

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import SaphiCoordinator


class SaphiEntity(CoordinatorEntity[SaphiCoordinator]):
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: SaphiCoordinator, key: str) -> None:
        super().__init__(coordinator)
        system = coordinator.api.system
        device_id = coordinator.device_id
        name = system.name if system else coordinator.device_name
        self._attr_unique_id = f"{device_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device_id)},
            manufacturer="Philips",
            name=name,
            model=name,
        )
