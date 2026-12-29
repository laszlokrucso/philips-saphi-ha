"""Thin Home Assistant adapter around the independent update cycle."""

import asyncio
import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError, HomeAssistantError, ServiceValidationError
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
    UpdateFailedUnreachable,
)

from .api import SaphiApi
from .commands import SaphiCommands, VolumeAction
from .const import (
    CONF_WAKE_ADDRESS,
    CONF_WAKE_MAC,
    DEFAULT_WAKE_ADDRESS,
    DOMAIN,
    POLL_INTERVAL,
    STANDBY_INTERVAL,
)
from .exceptions import (
    CommandNotReady,
    CommandQueueFull,
    CooldownActive,
    EndpointBlocked,
    HttpError,
    SaphiError,
    TransportError,
    UnsupportedProfile,
)
from .models import Snapshot
from .poller import SaphiPoller
from .wake import normalize_mac, normalize_wake_address

_LOGGER = logging.getLogger(__name__)


class SaphiCoordinator(DataUpdateCoordinator[Snapshot]):
    """One scheduler; all other access still passes through the client gate."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        api: SaphiApi,
        expected_device_id: str,
    ) -> None:
        self.api = api
        self.device_id = expected_device_id
        self.device_name = entry.title
        raw_mac = entry.options.get(CONF_WAKE_MAC, "")
        self.wake_mac = normalize_mac(raw_mac) if raw_mac else None
        self.wake_address = normalize_wake_address(
            entry.options.get(CONF_WAKE_ADDRESS, DEFAULT_WAKE_ADDRESS)
        )
        self.poller = SaphiPoller(api, expected_device_id)
        self.commands = SaphiCommands(self.poller)
        self.owns_api = False
        self._communication_stopped = False
        self._fatal_error: str | None = None
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=POLL_INTERVAL),
            request_refresh_debouncer=Debouncer(hass, _LOGGER, cooldown=2.0, immediate=False),
        )

        async def stop_communication(_event) -> None:
            # A one-shot event listener is already removed before invocation.
            self._unsub_stop = None
            await self.async_shutdown()

        self._unsub_stop = hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, stop_communication)

    async def _async_update_data(self) -> Snapshot:
        if self._fatal_error is not None:
            raise ConfigEntryError(self._fatal_error)
        try:
            snapshot = await self.poller.async_poll()
        except UnsupportedProfile as error:
            self._fatal_error = str(error)
            raise ConfigEntryError(self._fatal_error) from None
        except (EndpointBlocked, HttpError) as error:
            if error.status in (401, 403, 404):
                self._fatal_error = (
                    "Required endpoint unavailable; reload after checking the TV profile"
                )
                raise ConfigEntryError(self._fatal_error) from None
            raise UpdateFailed(str(error), retry_after=self.api.retry_after) from None
        except (TransportError, CooldownActive) as error:
            raise UpdateFailedUnreachable(
                str(error), retry_after=max(1.0, self.api.retry_after)
            ) from None
        except SaphiError as error:
            raise UpdateFailed(str(error), retry_after=max(1.0, self.api.retry_after)) from None
        self.update_interval = timedelta(
            seconds=POLL_INTERVAL if snapshot.power == "On" else STANDBY_INTERVAL
        )
        return snapshot

    def _command_failed(self, error: SaphiError) -> None:
        """Invalidate freshness; keep the last observed values for diagnostics."""
        self.last_update_success = False
        self.last_exception = UpdateFailed(
            type(error).__name__, retry_after=max(1.0, self.api.retry_after)
        )
        if not self._communication_stopped:
            self.async_update_listeners()

    @property
    def communication_active(self) -> bool:
        return not self._communication_stopped and not self.api.closed and self._fatal_error is None

    @property
    def can_wake(self) -> bool:
        return bool(
            self.wake_mac
            and not self._communication_stopped
            and not self.api.closed
            and self._fatal_error is None
            and self.api.supports_write("powerstate")
        )

    async def async_power_command(self, on: bool) -> None:
        try:
            if self._communication_stopped or self._fatal_error is not None:
                raise CommandNotReady("TV communication is stopped")
            snapshot = await self.commands.async_power(
                on, wake_mac=self.wake_mac, wake_address=self.wake_address
            )
        except (CommandNotReady, CommandQueueFull) as error:
            raise ServiceValidationError(
                str(error), translation_domain=DOMAIN, translation_key="power_not_ready"
            ) from None
        except asyncio.CancelledError:
            if (
                self.api.available is False or self.api.needs_verification
            ) and not self._communication_stopped:
                self._command_failed(SaphiError("Power command interrupted"))
            raise
        except SaphiError as error:
            if isinstance(error, UnsupportedProfile):
                self._fatal_error = str(error)
            self._command_failed(error)
            raise HomeAssistantError(
                "Power command failed; it will not be automatically repeated.",
                translation_domain=DOMAIN,
                translation_key="command_failed",
            ) from None
        self.update_interval = timedelta(
            seconds=POLL_INTERVAL if snapshot.power == "On" else STANDBY_INTERVAL
        )
        self.async_set_updated_data(snapshot)
        if (snapshot.power == "On") != on:
            raise HomeAssistantError(
                "The TV has not confirmed the requested power state; no command is retried.",
                translation_domain=DOMAIN,
                translation_key="power_not_confirmed",
            )

    async def async_volume_command(
        self, action: VolumeAction, value: float | bool | str | None = None
    ) -> None:
        try:
            if self._communication_stopped or self._fatal_error is not None:
                raise CommandNotReady("TV communication is stopped")
            await self.commands.async_execute(action, value)
        except ValueError as error:
            raise ServiceValidationError(
                str(error),
                translation_domain=DOMAIN,
                translation_key=(
                    "invalid_remote_command"
                    if action is VolumeAction.KEY
                    else "invalid_volume_command"
                ),
            ) from None
        except CommandNotReady as error:
            raise ServiceValidationError(
                str(error), translation_domain=DOMAIN, translation_key="tv_not_ready"
            ) from None
        except CommandQueueFull as error:
            raise ServiceValidationError(
                str(error), translation_domain=DOMAIN, translation_key="tv_busy"
            ) from None
        except asyncio.CancelledError:
            if self.api.available is False and not self._communication_stopped:
                self._command_failed(SaphiError("Command interrupted"))
            raise
        except SaphiError as error:
            self._command_failed(error)
            raise HomeAssistantError(
                "TV command failed; execution may be unknown. "
                "It will not be automatically repeated.",
                translation_domain=DOMAIN,
                translation_key="command_failed",
            ) from None
        # This is a delayed, coalesced request, not one full refresh per button
        # press. Read back power and volume; never publish an assumed new level.
        if not self._communication_stopped:
            await self.async_request_refresh()

    async def async_shutdown(self) -> None:
        """Cancel timers and the actual in-flight HTTP cycle before returning."""
        self._communication_stopped = True
        await super().async_shutdown()
        await self.commands.async_close()
        if self._unsub_stop is not None:
            self._unsub_stop()
            self._unsub_stop = None
        await self.poller.async_close(close_api=self.owns_api)

    def diagnostics(self) -> dict:
        snapshot = self.poller.snapshot
        return {
            "communication": self.api.diagnostics(),
            "coordinator": {
                "last_update_success": self.last_update_success,
                "poll_interval_seconds": self.update_interval.total_seconds()
                if self.update_interval
                else None,
                "fatal_profile_error": self._fatal_error is not None,
                "pending_commands": self.commands.pending,
                "network_wake_configured": self.wake_mac is not None,
                "power_state_is_reported": True,
            },
            "last_valid_snapshot": {
                "power": snapshot.power,
                "updated_at": snapshot.updated_at.isoformat(),
                "volume": {
                    "current": snapshot.volume.current,
                    "minimum": snapshot.volume.minimum,
                    "maximum": snapshot.volume.maximum,
                    "muted": snapshot.volume.muted,
                }
                if snapshot.volume
                else None,
            }
            if snapshot
            else None,
        }
