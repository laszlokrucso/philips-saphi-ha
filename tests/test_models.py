"""Validate schemas and conservative interpretation of observed M0 data."""

from copy import deepcopy
from unittest.mock import AsyncMock, patch

import pytest

from custom_components.philips_saphi.exceptions import ProtocolError, UnsupportedProfile
from custom_components.philips_saphi.models import (
    SystemInfo,
    VolumeInfo,
    async_resolve_local_host,
    normalize_host,
    parse_power,
)

from .conftest import SYSTEM, VOLUME


@pytest.mark.parametrize("value", ["On", "Standby", "StandbyKeep", "Off"])
def test_power_states(value):
    assert parse_power({"powerstate": value}) == value


@pytest.mark.parametrize(
    "data", [{}, {"powerstate": "unknown"}, {"screenstate": "On"}, {"powerstate": []}]
)
def test_power_does_not_guess(data):
    with pytest.raises(ProtocolError):
        parse_power(data)


def test_volume_normalization_uses_minimum():
    volume = VolumeInfo.parse({"current": 20, "min": 10, "max": 30, "muted": True})
    assert volume.level == 0.5
    assert volume.muted is True


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("current", True),
        ("current", 61),
        ("current", -1),
        ("min", 60),
        ("max", 0),
        ("muted", "false"),
    ],
)
def test_bad_volume_rejected(key, value):
    with pytest.raises(ProtocolError):
        VolumeInfo.parse({**VOLUME, key: value})


def test_identity_is_stable_and_opaque(system_data):
    first = SystemInfo.parse(system_data)
    system_data["name"] = "Renamed TV"
    second = SystemInfo.parse(system_data)
    assert first.device_id == second.device_id
    assert "synthetic-device-alpha" not in repr(first)
    assert len(first.device_id) == 64


@pytest.mark.parametrize("change", ["major", "android", "pairing", "secured", "no_identity"])
def test_unsupported_profiles(change):
    data = deepcopy(SYSTEM)
    features = data["featuring"]["systemfeatures"]
    if change == "major":
        data["api_version"]["Major"] = 1
    elif change == "android":
        features["os_type"] = "Android"
    elif change == "pairing":
        features["pairing_type"] = "digest_auth_pairing"
    elif change == "secured":
        features["secured_transport"] = True
    else:
        del data["deviceid_encrypted"]
        del data["serialnumber_encrypted"]
    with pytest.raises(UnsupportedProfile):
        SystemInfo.parse(data)


@pytest.mark.parametrize(
    "host", ["http://tv.local", "tv.local:1925", "user@tv.local", "tv/a", "8.8.8.8", "", "bad host"]
)
def test_host_rejects_urls_and_public_addresses(host):
    with pytest.raises(ValueError):
        normalize_host(host)


def test_host_normalization():
    assert normalize_host(" TV.Local. ") == "tv.local"
    assert normalize_host("[fd00::1]") == "fd00::1"


async def test_dns_resolution_prefers_local_ipv4():
    records = [
        (None, None, None, None, ("fd00::1", 0)),
        (None, None, None, None, ("192.168.1.50", 0)),
    ]
    with patch("asyncio.get_running_loop") as loop:
        loop.return_value.getaddrinfo = AsyncMock(return_value=records)
        assert await async_resolve_local_host("tv.local") == "192.168.1.50"


async def test_public_dns_answer_is_rejected():
    with patch("asyncio.get_running_loop") as loop:
        loop.return_value.getaddrinfo = AsyncMock(
            return_value=[(None, None, None, None, ("8.8.8.8", 0))]
        )
        with pytest.raises(ValueError):
            await async_resolve_local_host("tv.example")
