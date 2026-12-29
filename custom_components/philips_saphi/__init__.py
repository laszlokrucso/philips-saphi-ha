"""Philips SAPHI: controlled communication and explicit media-player commands.

Home Assistant imports are deferred so api/models/poller can be imported and
tested as an ordinary Python package without a Home Assistant installation.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .const import CONF_DEVICE_ID, PLATFORMS

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

    from .coordinator import SaphiCoordinator


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry[SaphiCoordinator]) -> bool:
    """Set up only after a bounded successful initial update."""
    from homeassistant.const import CONF_HOST
    from homeassistant.exceptions import ConfigEntryError, ConfigEntryNotReady

    from .coordinator import SaphiCoordinator
    from .exceptions import TransportError
    from .runtime import async_get_api

    try:
        api = await async_get_api(hass, entry.data[CONF_HOST])
    except ValueError:
        raise ConfigEntryError("TV address must resolve to a local IP") from None
    except TransportError:
        raise ConfigEntryNotReady("Local hostname resolution failed", retry_after=60) from None
    api.reset_endpoint_blocks()
    coordinator = SaphiCoordinator(hass, entry, api, entry.data[CONF_DEVICE_ID])
    try:
        try:
            await coordinator.async_config_entry_first_refresh()
        except ConfigEntryNotReady:
            from homeassistant.helpers.update_coordinator import UpdateFailedUnreachable

            # A configured wake button must survive a HA restart while the TV
            # sleeps. Protocol/identity errors never take this fallback.
            if not coordinator.wake_mac or not isinstance(
                coordinator.last_exception, UpdateFailedUnreachable
            ):
                raise
        entry.runtime_data = coordinator
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except BaseException:
        # A failed setup must not leave a timer or update task behind. Keep the
        # host's circuit breaker for HA's next setup attempt or another flow.
        await coordinator.async_shutdown()
        raise
    coordinator.owns_api = True
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    return True


async def _async_options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry[SaphiCoordinator]) -> bool:
    """Unload platforms first; stop communication only if unloading succeeded."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_shutdown()
        from .runtime import release_api

        release_api(hass, entry.runtime_data.api)
    return unloaded
