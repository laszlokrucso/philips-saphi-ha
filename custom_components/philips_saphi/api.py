"""JointSpace reads and explicit volume/power targets through one guarded path."""

import asyncio
import json
import math
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from time import monotonic
from typing import Any

import aiohttp
from yarl import URL

from .const import (
    ALLOWED_ENDPOINTS,
    ALLOWED_WRITES,
    API_VERSION,
    BACKOFF,
    HISTORY_SIZE,
    MAX_RESPONSE_BYTES,
    PORT,
    REMOTE_KEYS,
    REQUEST_GAP,
    REQUEST_TIMEOUT,
)
from .exceptions import (
    ClientClosed,
    CommandNotReady,
    CommandRejected,
    CooldownActive,
    EndpointBlocked,
    HttpError,
    ProtocolError,
    SaphiError,
    TransportError,
    WriteOutcomeUnknown,
)
from .models import SystemInfo, VolumeInfo, async_resolve_local_host, normalize_host, parse_power


class SaphiApi:
    """The injected session is borrowed; this client never closes it.

    The instance must be shared between config flow and runtime for a host.
    No background task, discovery, automatic write, redirect or notification
    is created. Writes only exist as explicit, narrowly validated commands.
    """

    def __init__(
        self,
        host: str,
        session: aiohttp.ClientSession,
        *,
        port: int = PORT,
        request_timeout: float = REQUEST_TIMEOUT,
        request_gap: float = REQUEST_GAP,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self.host = normalize_host(host)
        self._base_url = URL.build(scheme="http", host=self.host, port=port)
        self._resolved_host: str | None = None
        self._session = session
        self._timeout = request_timeout
        self._gap = request_gap
        self._clock = clock
        self._lock = asyncio.Lock()
        self._active: asyncio.Task[Any] | None = None
        self._closed = False
        self._last_finished: float | None = None
        self._not_before = 0.0
        self._failures = 0
        self._blocked: dict[tuple[str, str], int] = {}
        self._history: deque[dict[str, Any]] = deque(maxlen=HISTORY_SIZE)
        self.system: SystemInfo | None = None
        self.power: str | None = None
        self.volume: VolumeInfo | None = None
        self.needs_verification = False
        self.available: bool | None = None
        self.last_success: datetime | None = None
        self.last_duration_ms: float | None = None
        self.request_count = 0
        self.error_count = 0
        self.last_error: str | None = None

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def retry_after(self) -> float:
        return max(0.0, self._not_before - self._clock())

    async def async_get_system(self) -> SystemInfo:
        result = await self._read("system", SystemInfo.parse)
        self.system = result
        return result

    async def async_get_power(self) -> str:
        self.power = await self._read("powerstate", parse_power)
        return self.power

    async def async_set_power(self, on: bool) -> bool:
        """Explicit targets only: reported standby can persist after remote wake.

        Never replace this with an input/key Standby toggle or skip the write
        based on the reported state. That state can disagree with the screen.
        """
        if type(on) is not bool:
            raise ValueError("Power target must be a boolean")
        await self._post("powerstate", {"powerstate": "On" if on else "Standby"})
        return True

    async def async_get_volume(self) -> VolumeInfo:
        self.volume = await self._read("audio/volume", VolumeInfo.parse)
        return self.volume

    def supports_write(self, endpoint: str) -> bool:
        """POST support is separate from the GET capability for the same path."""
        return (
            endpoint in ALLOWED_WRITES
            and ("POST", endpoint) not in self._blocked
            and not self._closed
        )

    async def async_set_volume_level(self, level: float) -> None:
        if self.volume is None:
            raise CommandNotReady("Read the TV volume before setting a level")
        await self._post("audio/volume", {"current": self.volume.native_level(level)})

    async def async_mute_volume(self, muted: bool) -> None:
        if type(muted) is not bool:
            raise ValueError("Mute must be a boolean")
        # Send only the requested field: a volume change must not unmute the TV,
        # and a mute request must not alter the current volume.
        await self._post("audio/volume", {"muted": muted})

    async def async_volume_up(self) -> None:
        await self._post("input/key", {"key": "VolumeUp"})

    async def async_volume_down(self) -> None:
        await self._post("input/key", {"key": "VolumeDown"})

    async def async_send_key(self, key: str) -> None:
        if not isinstance(key, str) or key not in REMOTE_KEYS:
            raise ValueError("Unsupported remote key")
        await self._post("input/key", {"key": key})

    def mark_cycle_success(self) -> None:
        """Only a complete cycle resets backoff, not its first successful GET."""
        self._failures = 0
        self._not_before = 0.0
        self.available = True
        self.last_error = None
        self.needs_verification = False

    def reset_endpoint_blocks(self) -> None:
        """Explicit setup/revalidation may reprobe endpoints; keep cooldown."""
        if self._blocked:
            self._blocked.clear()
            self.available = False

    async def _read[T](self, endpoint: str, parse: Callable[[dict[str, Any]], T]) -> T:
        if endpoint not in ALLOWED_ENDPOINTS:
            raise ValueError("GET endpoint is outside the allowlist")
        return await self._request("GET", endpoint, parse)

    async def _post(self, endpoint: str, payload: dict[str, Any]) -> None:
        if endpoint not in ALLOWED_WRITES:
            raise ValueError("POST endpoint is outside the allowlist")
        await self._request("POST", endpoint, lambda _data: None, payload=payload)

    def _validate_write(self, endpoint: str, payload: dict[str, Any] | None) -> None:
        if endpoint == "powerstate":
            if self.available is not True or self.system is None:
                raise CommandNotReady("Read and validate the TV identity before power control")
            if payload not in ({"powerstate": "On"}, {"powerstate": "Standby"}):
                raise ValueError("Only explicit On and Standby power targets are supported")
            return
        if self.available is not True or self.power != "On" or self.volume is None:
            raise CommandNotReady("A successful on-state and volume reading are required")
        if (
            endpoint == "input/key"
            and isinstance(payload, dict)
            and set(payload) == {"key"}
            and isinstance(payload["key"], str)
            and payload["key"] in REMOTE_KEYS
        ):
            return
        if endpoint == "audio/volume" and isinstance(payload, dict):
            if set(payload) == {"muted"} and type(payload["muted"]) is bool:
                return
            if (
                set(payload) == {"current"}
                and type(payload["current"]) is int
                and self.volume.minimum <= payload["current"] <= self.volume.maximum
            ):
                return
        raise ValueError("Unsupported volume command payload")

    async def _request[T](
        self,
        method: str,
        endpoint: str,
        parse: Callable[[dict[str, Any]], T],
        *,
        payload: dict[str, Any] | None = None,
    ) -> T:
        if not (
            method == "GET"
            and endpoint in ALLOWED_ENDPOINTS
            or method == "POST"
            and endpoint in ALLOWED_WRITES
        ):
            raise ValueError("Method and endpoint are outside the allowlist")
        async with self._lock:
            self._check_gate(endpoint, method)
            if method == "POST":
                self._validate_write(endpoint, payload)
            if self._last_finished is not None:
                delay = self._gap - (self._clock() - self._last_finished)
                if delay > 0:
                    await asyncio.sleep(delay)
            # A request queued before unload/failure must check the gate again.
            self._check_gate(endpoint, method)
            if method == "POST":
                self._validate_write(endpoint, payload)
            self._active = asyncio.current_task()
            started = self._clock()
            status: int | None = None
            outcome = "cancelled"
            self.request_count += 1
            attempted = False
            server_retry_after = 0.0

            async def single_attempt(
                request: aiohttp.ClientRequest, handler: aiohttp.ClientHandlerType
            ) -> aiohttp.ClientResponse:
                nonlocal attempted
                # aiohttp may internally retry disconnected GETs, even when the
                # caller implements no retry loop. This public per-request
                # middleware blocks the second physical send. Redirects are off,
                # so no session redirect middleware is required on this request.
                if attempted:
                    error_type = WriteOutcomeUnknown if method == "POST" else TransportError
                    raise error_type("Automatic transport retry suppressed")
                attempted = True
                return await handler(request)

            try:
                async with asyncio.timeout(self._timeout):
                    if self._resolved_host is None:
                        try:
                            self._resolved_host = await async_resolve_local_host(self.host)
                        except ValueError:
                            raise ProtocolError(
                                "Hostname does not resolve to a local address"
                            ) from None
                    async with self._session.request(
                        method,
                        self._base_url.with_host(self._resolved_host) / str(API_VERSION) / endpoint,
                        json=payload,
                        allow_redirects=False,
                        timeout=aiohttp.ClientTimeout(total=self._timeout),
                        raise_for_status=False,
                        middlewares=(single_attempt,),
                        headers={"Accept": "application/json"},
                    ) as response:
                        status = response.status
                        successful = status == 200 if method == "GET" else 200 <= status < 300
                        if not successful:
                            if status in (403, 404):
                                self._blocked[(method, endpoint)] = status
                            if status in (429, 503):
                                server_retry_after = self._parse_retry_after(
                                    response.headers.get("Retry-After")
                                )
                            raise HttpError(status, endpoint, method)
                        raw = bytearray()
                        async for chunk in response.content.iter_chunked(8192):
                            raw.extend(chunk)
                            if len(raw) > MAX_RESPONSE_BYTES:
                                raise ProtocolError("Response exceeds size limit")
                        if method == "GET":
                            try:
                                data = json.loads(raw)
                            except ValueError, UnicodeError, RecursionError:
                                raise ProtocolError("Invalid JSON response") from None
                            if not isinstance(data, dict):
                                raise ProtocolError("Expected a JSON object")
                        else:
                            # A 2xx acknowledgement is not proof of the new
                            # state. Accept empty/text acknowledgements too;
                            # retain the observed state until a GET confirms it.
                            self.needs_verification = True
                            data = self._parse_acknowledgement(
                                raw, response.headers.get("Content-Type", "")
                            )
                        result = parse(data)
                self.last_success = datetime.now(UTC)
                self.available = True
                outcome = "success"
                return result
            except asyncio.CancelledError:
                if method == "POST" and attempted:
                    self.needs_verification = True
                    error = WriteOutcomeUnknown("Command interrupted; execution is unknown")
                    self._record_failure(error, 0.0)
                    outcome = type(error).__name__
                raise
            except TimeoutError, aiohttp.ClientError:
                error_type = WriteOutcomeUnknown if method == "POST" else TransportError
                error = error_type("TV request timed out or connection failed")
                if method == "POST":
                    self.needs_verification = True
                self._record_failure(error, server_retry_after)
                outcome = type(error).__name__
                raise error from None
            except SaphiError as error:
                if method == "POST":
                    self.needs_verification = True
                    if isinstance(error, ProtocolError):
                        error = WriteOutcomeUnknown(
                            "Command response invalid; execution is unknown"
                        )
                self._record_failure(error, server_retry_after)
                outcome = type(error).__name__
                raise error from None
            finally:
                self._last_finished = self._clock()
                self.last_duration_ms = round((self._last_finished - started) * 1000, 3)
                self._history.append(
                    {
                        "at": datetime.now(UTC).isoformat(),
                        "method": method,
                        "endpoint": endpoint,
                        "status": status,
                        "duration_ms": self.last_duration_ms,
                        "outcome": outcome,
                    }
                )
                self._active = None

    @staticmethod
    def _parse_acknowledgement(raw: bytes | bytearray, content_type: str) -> dict[str, Any]:
        if not raw.strip():
            return {}
        if "json" not in content_type.lower() and not raw.lstrip().startswith((b"{", b"[")):
            if bytes(raw).strip().lower() in {
                b"ok",
                b"<html>ok</html>",
                b"<html><head><title>ok</title></head><body>ok</body></html>",
            }:
                return {}
            raise ProtocolError("Unrecognized command acknowledgement")
        try:
            data = json.loads(raw)
        except ValueError, UnicodeError, RecursionError:
            raise ProtocolError("Invalid JSON acknowledgement") from None
        if not isinstance(data, dict):
            raise ProtocolError("Expected an acknowledgement object")
        if data.get("error"):
            raise CommandRejected("TV reported a command error")
        return data

    def _check_gate(self, endpoint: str, method: str = "GET") -> None:
        if self._closed:
            raise ClientClosed("Client unloaded")
        if self.retry_after > 0:
            raise CooldownActive(self.retry_after)
        if (method, endpoint) in self._blocked:
            raise EndpointBlocked(self._blocked[(method, endpoint)], endpoint, method)

    def _record_failure(self, error: SaphiError, server_retry_after: float) -> None:
        self._failures += 1
        self.error_count += 1
        self.available = False
        self.last_error = type(error).__name__
        delay = BACKOFF[min(self._failures - 1, len(BACKOFF) - 1)]
        self._not_before = self._clock() + max(delay, server_retry_after)

    @staticmethod
    def _parse_retry_after(value: str | None) -> float:
        if value is None:
            return 0.0
        try:
            seconds = float(value)
        except ValueError:
            try:
                date = parsedate_to_datetime(value)
                if date.tzinfo is None:
                    date = date.replace(tzinfo=UTC)
                seconds = (date - datetime.now(UTC)).total_seconds()
            except ValueError, TypeError, OverflowError:
                return 0.0
        return max(0.0, seconds) if math.isfinite(seconds) else 0.0

    async def async_close(self) -> None:
        """Stop an in-flight request and prevent all future or queued requests."""
        self._closed = True
        active = self._active
        if active is not None and active is not asyncio.current_task():
            active.cancel()
            await asyncio.gather(active, return_exceptions=True)
        # Also drain a caller that was waiting in the inter-request gap.
        async with self._lock:
            pass

    def diagnostics(self) -> dict[str, Any]:
        """An allowlisted snapshot only; never perform network I/O here."""
        return {
            "profile": {"api_major": API_VERSION, "transport": "http", "pairing": "none"},
            "available": self.available,
            "closed": self.closed,
            "requests": self.request_count,
            "errors": self.error_count,
            "consecutive_failures": self._failures,
            "retry_after_seconds": round(self.retry_after, 3),
            "last_error": self.last_error,
            "write_verification_pending": self.needs_verification,
            "last_success": self.last_success.isoformat() if self.last_success else None,
            "last_request_duration_ms": self.last_duration_ms,
            "blocked_endpoints": {
                f"{method} {endpoint}": status
                for (method, endpoint), status in self._blocked.items()
            },
            "history": [dict(item) for item in self._history],
        }
