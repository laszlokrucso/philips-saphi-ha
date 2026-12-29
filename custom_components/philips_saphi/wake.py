"""One local UDP magic packet per explicit request, without dependencies."""

import asyncio
import ipaddress
import re
import socket

from .exceptions import TransportError


def normalize_mac(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("Invalid MAC address")
    value = value.strip()
    if not re.fullmatch(
        r"(?:[0-9a-fA-F]{12}|(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}|(?:[0-9a-fA-F]{2}-){5}[0-9a-fA-F]{2})",
        value,
    ):
        raise ValueError("Invalid MAC address")
    raw = bytes.fromhex(value.replace(":", "").replace("-", ""))
    if raw == bytes(6) or raw[0] & 1:
        raise ValueError("A unicast device MAC address is required")
    return ":".join(f"{byte:02X}" for byte in raw)


def normalize_wake_address(value: str) -> str:
    try:
        address = ipaddress.IPv4Address(value.strip())
    except ValueError, AttributeError:
        raise ValueError("A local IPv4 wake address is required") from None
    # Limit broadcasts are valid here, but public/loopback/multicast hosts are not.
    if str(address) != "255.255.255.255" and (
        not address.is_private
        or address.is_loopback
        or address.is_unspecified
        or address.is_multicast
        or address.is_link_local
        or address.is_reserved
    ):
        raise ValueError("A local IPv4 wake address is required")
    return str(address)


def magic_packet(mac: str) -> bytes:
    return b"\xff" * 6 + bytes.fromhex(normalize_mac(mac).replace(":", "")) * 16


async def async_send_wake(mac: str, address: str) -> None:
    """Send exactly once; close the socket on success, error or cancellation."""
    packet = magic_packet(mac)
    destination = normalize_wake_address(address)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.setblocking(False)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            async with asyncio.timeout(5):
                await asyncio.get_running_loop().sock_sendto(sock, packet, (destination, 9))
    except OSError, TimeoutError:
        raise TransportError("Wake packet could not be sent") from None
