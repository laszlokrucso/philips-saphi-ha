"""Shared helpers for tests using the real, isolated HA Python APIs."""

from types import MappingProxyType

from homeassistant.config_entries import ConfigEntry, ConfigEntryState

from custom_components.philips_saphi.const import CONF_DEVICE_ID, DOMAIN
from custom_components.philips_saphi.models import SystemInfo

from .conftest import SYSTEM


def make_entry(hass, *, host="tv.local", state=ConfigEntryState.SETUP_IN_PROGRESS):
    identity = SystemInfo.parse(SYSTEM).device_id
    entry = ConfigEntry(
        domain=DOMAIN,
        title="Synthetic TV",
        version=1,
        minor_version=1,
        source="user",
        data={"host": host, CONF_DEVICE_ID: identity},
        options={},
        unique_id=identity,
        discovery_keys=MappingProxyType({}),
        subentries_data=(),
        state=state,
    )
    hass.config_entries._entries[entry.entry_id] = entry
    return entry
