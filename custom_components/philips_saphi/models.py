"""Validated immutable protocol data, independent of Home Assistant."""

import asyncio
import math
import re
import socket
from dataclasses import dataclass, field
from datetime import datetime
from hashlib import sha256
from ipaddress import ip_address
from typing import Any

from .const import REQUEST_TIMEOUT
from .exceptions import ProtocolError, TransportError, UnsupportedProfile


def normalize_host(value: str) -> str:
    """Accept a local IP or DNS hostname, never a URL, credentials or port."""
    host = value.strip().rstrip(".").lower()
    if not host or any(char in host for char in "/\\@?#% \t\r\n"):
        raise ValueError("Enter an IP address or hostname only")
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    try:
        address = ip_address(host)
    except ValueError:
        if (
            re.fullmatch(r"[0-9.]+", host)
            or len(host) > 253
            or not all(
                re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                for label in host.split(".")
            )
        ):
            raise ValueError("Invalid hostname") from None
        return host
    if address.is_global or address.is_multicast or address.is_unspecified:
        raise ValueError("Use a local network address")
    return address.compressed


async def async_resolve_local_host(host: str) -> str:
    """Resolve once to a local address; never let a DNS name target the WAN."""
    host = normalize_host(host)
    try:
        return ip_address(host).compressed
    except ValueError:
        pass
    try:
        async with asyncio.timeout(REQUEST_TIMEOUT):
            records = await asyncio.get_running_loop().getaddrinfo(
                host, None, type=socket.SOCK_STREAM
            )
    except OSError, TimeoutError:
        raise TransportError("Local hostname resolution failed") from None
    addresses = {normalize_host(record[4][0]) for record in records}
    if not addresses:
        raise TransportError("Local hostname has no address")
    # Prefer IPv4 consistently so a DNS alias and an IPv4 config share a gate.
    return min(addresses, key=lambda value: (ip_address(value).version, value))


@dataclass(frozen=True, slots=True)
class SystemInfo:
    """Only required system fields; raw encrypted fields are discarded."""

    name: str
    api_version: tuple[int, int, int]
    os_type: str
    pairing_type: str
    device_id: str = field(repr=False)

    @classmethod
    def parse(cls, data: dict[str, Any]) -> SystemInfo:
        """Validate the single currently supported transport profile."""
        version = data.get("api_version")
        featuring = data.get("featuring")
        if not isinstance(version, dict) or not isinstance(featuring, dict):
            raise ProtocolError("Missing system version or features")
        features = featuring.get("systemfeatures")
        if not isinstance(features, dict):
            raise ProtocolError("Missing system features")
        parts = tuple(version.get(key) for key in ("Major", "Minor", "Patch"))
        if any(type(part) is not int or part < 0 for part in parts):
            raise ProtocolError("Invalid API version")
        os_type = features.get("os_type", data.get("os_type"))
        if (
            parts[0] != 6
            or os_type != "Linux"
            or features.get("pairing_type") != "none"
            or features.get("secured_transport") not in (None, False, "false", "none", "")
        ):
            raise UnsupportedProfile("Only unpaired HTTP API 6 Linux TVs are supported")
        name = data.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ProtocolError("Missing device name")
        # An opaque encrypted identifier is only fingerprinted, never decrypted.
        # M0 observed it unchanged across a standby/wake cycle. Firmware resets
        # may change it; such a change must not silently bind a different device.
        for key in ("deviceid", "serialnumber", "deviceid_encrypted", "serialnumber_encrypted"):
            identity = data.get(key)
            if isinstance(identity, str) and identity.strip():
                fingerprint = sha256(f"{key}:{identity}".encode()).hexdigest()
                break
        else:
            raise UnsupportedProfile("Device has no usable stable identifier")
        return cls(name.strip(), (parts[0], parts[1], parts[2]), os_type, "none", fingerprint)


@dataclass(frozen=True, slots=True)
class VolumeInfo:
    """TV volume, with no assumption that its range ends at 100."""

    current: int
    minimum: int
    maximum: int
    muted: bool

    @property
    def level(self) -> float:
        """Return the normalized Home Assistant volume."""
        return (self.current - self.minimum) / (self.maximum - self.minimum)

    def native_level(self, level: float) -> int:
        """Validate a HA level and round to the actual TV range, half upwards."""
        if type(level) not in (int, float) or not 0 <= level <= 1 or not math.isfinite(level):
            raise ValueError("Volume level must be a finite number between 0 and 1")
        return self.minimum + math.floor(level * (self.maximum - self.minimum) + 0.5)

    @classmethod
    def parse(cls, data: dict[str, Any]) -> VolumeInfo:
        values = [data.get(key) for key in ("current", "min", "max")]
        if any(type(value) is not int for value in values) or type(data.get("muted")) is not bool:
            raise ProtocolError("Invalid volume field types")
        current, minimum, maximum = values
        if maximum <= minimum or not minimum <= current <= maximum:
            raise ProtocolError("Invalid volume range")
        return cls(current, minimum, maximum, data["muted"])


def parse_power(data: dict[str, Any]) -> str:
    """Do not infer power from screenstate, reachability or activity."""
    state = data.get("powerstate")
    if not isinstance(state, str) or state not in {"On", "Standby", "StandbyKeep", "Off"}:
        raise ProtocolError("Unknown power state")
    return state


@dataclass(frozen=True, slots=True)
class Snapshot:
    """A complete successful update; timestamps refer to this update only."""

    power: str
    volume: VolumeInfo | None
    updated_at: datetime
