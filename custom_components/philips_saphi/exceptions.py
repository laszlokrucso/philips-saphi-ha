"""Safe errors: never include a host, response body or device identifier."""


class SaphiError(Exception):
    """Base protocol error."""


class TransportError(SaphiError):
    """A timeout, disconnected server or failed connection."""


class ProtocolError(SaphiError):
    """Malformed or unexpected response."""


class UnsupportedProfile(SaphiError):
    """This device is outside the unpaired HTTP API 6 Linux profile."""


class HttpError(SaphiError):
    """An unsuccessful HTTP status."""

    def __init__(self, status: int, endpoint: str, method: str = "GET") -> None:
        self.status = status
        self.endpoint = endpoint
        self.method = method
        super().__init__(f"HTTP {status} on {method} {endpoint}")


class EndpointBlocked(HttpError):
    """A previously forbidden/missing method-path is blocked until reload."""


class CooldownActive(SaphiError):
    """Do not send another request before the circuit breaker expires."""

    def __init__(self, remaining: float) -> None:
        self.remaining = max(0.0, remaining)
        super().__init__("Communication cooldown active")


class ClientClosed(SaphiError):
    """The integration has been unloaded."""


class CommandNotReady(SaphiError):
    """A command requires a recent successful on-state and volume reading."""


class CommandQueueFull(SaphiError):
    """Reject new commands instead of building an unbounded queue."""


class WriteOutcomeUnknown(TransportError):
    """A write may have reached the TV; never automatically send it again."""


class CommandRejected(SaphiError):
    """A JSON acknowledgement explicitly contains an error."""
