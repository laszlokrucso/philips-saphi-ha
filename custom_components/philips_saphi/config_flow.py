"""Manual configuration of the single M1 unpaired HTTP profile."""

from typing import Any

import probatio as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_HOST
from homeassistant.core import callback

from .const import (
    CONF_DEVICE_ID,
    CONF_WAKE_ADDRESS,
    CONF_WAKE_MAC,
    DEFAULT_WAKE_ADDRESS,
    DOMAIN,
)
from .exceptions import (
    CooldownActive,
    HttpError,
    ProtocolError,
    SaphiError,
    UnsupportedProfile,
)
from .models import SystemInfo, normalize_host
from .runtime import async_get_api
from .wake import normalize_mac, normalize_wake_address


class PhilipsSaphiConfigFlow(ConfigFlow, domain=DOMAIN):
    """A single system GET validates the profile and obtains the identity."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return SaphiOptionsFlow()

    async def _validate(self, host: str) -> SystemInfo:
        api = await async_get_api(self.hass, host)
        api.reset_endpoint_blocks()
        return await api.async_get_system()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                host = normalize_host(user_input[CONF_HOST])
                self._async_abort_entries_match({CONF_HOST: host})
                system = await self._validate(host)
            except ValueError:
                errors[CONF_HOST] = "invalid_host"
            except UnsupportedProfile:
                errors["base"] = "unsupported_profile"
            except CooldownActive:
                errors["base"] = "cooldown"
            except HttpError as error:
                errors["base"] = (
                    "unsupported_profile" if error.status in (401, 403, 404) else "cannot_connect"
                )
            except ProtocolError:
                errors["base"] = "invalid_response"
            except SaphiError:
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(system.device_id)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=system.name,
                    data={CONF_HOST: host, CONF_DEVICE_ID: system.device_id},
                )
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required(CONF_HOST): str}),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the address only after verifying the same opaque identity."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                host = normalize_host(user_input[CONF_HOST])
                self._async_abort_entries_match({CONF_HOST: host})
                system = await self._validate(host)
            except ValueError:
                errors[CONF_HOST] = "invalid_host"
            except CooldownActive:
                errors["base"] = "cooldown"
            except UnsupportedProfile:
                errors["base"] = "unsupported_profile"
            except ProtocolError:
                errors["base"] = "invalid_response"
            except SaphiError:
                errors["base"] = "cannot_connect"
            else:
                if system.device_id != entry.data[CONF_DEVICE_ID]:
                    errors["base"] = "different_device"
                else:
                    return self.async_update_reload_and_abort(entry, data_updates={CONF_HOST: host})
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema({vol.Required(CONF_HOST, default=entry.data[CONF_HOST]): str}),
            errors=errors,
        )


class SaphiOptionsFlow(OptionsFlow):
    """Store optional wake settings locally; never send a test packet here."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                raw_mac = user_input.get(CONF_WAKE_MAC, "").strip()
                mac = normalize_mac(raw_mac) if raw_mac else ""
            except ValueError, AttributeError:
                errors[CONF_WAKE_MAC] = "invalid_mac"
            try:
                address = normalize_wake_address(
                    user_input.get(CONF_WAKE_ADDRESS, DEFAULT_WAKE_ADDRESS)
                )
            except ValueError:
                errors[CONF_WAKE_ADDRESS] = "invalid_wake_address"
            if not errors:
                return self.async_create_entry(
                    title="", data={CONF_WAKE_MAC: mac, CONF_WAKE_ADDRESS: address}
                )
        options = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_WAKE_MAC, default=options.get(CONF_WAKE_MAC, "")): str,
                    vol.Required(
                        CONF_WAKE_ADDRESS,
                        default=options.get(CONF_WAKE_ADDRESS, DEFAULT_WAKE_ADDRESS),
                    ): str,
                }
            ),
            errors=errors,
        )
