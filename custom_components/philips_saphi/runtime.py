"""Reuse a host's communication gate across config flow and setup attempts."""

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import SaphiApi
from .const import DOMAIN
from .models import async_resolve_local_host


async def async_get_api(hass: HomeAssistant, host: str) -> SaphiApi:
    """Canonicalize local DNS aliases; the HA session remains owned by HA."""
    host = await async_resolve_local_host(host)
    clients: dict[str, SaphiApi] = hass.data.setdefault(DOMAIN, {})
    if (client := clients.get(host)) is None or client.closed:
        client = clients[host] = SaphiApi(host, async_get_clientsession(hass))
    return client


@callback
def release_api(hass: HomeAssistant, api: SaphiApi) -> None:
    clients: dict[str, SaphiApi] = hass.data.get(DOMAIN, {})
    if clients.get(api.host) is api:
        clients.pop(api.host)
