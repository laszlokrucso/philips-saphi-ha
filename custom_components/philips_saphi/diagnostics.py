"""Allowlisted cached diagnostics; do not dump config entries or responses."""

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import VERSION
from .coordinator import SaphiCoordinator


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry[SaphiCoordinator]
) -> dict[str, Any]:
    return {"integration_version": VERSION, **entry.runtime_data.diagnostics()}
