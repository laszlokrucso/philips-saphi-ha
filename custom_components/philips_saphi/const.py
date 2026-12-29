"""Protocol and integration constants; no Home Assistant dependencies."""

DOMAIN = "philips_saphi"
NAME = "Philips SAPHI"
VERSION = "0.4.0"
API_VERSION = 6
PORT = 1925
REQUEST_TIMEOUT = 5.0
REQUEST_GAP = 0.5
# The 60 second interval is the cadence verified during M0. Faster polling is
# deliberately deferred until it has been tested with the actual client.
POLL_INTERVAL = 60
STANDBY_INTERVAL = 120
BACKOFF = (60, 120, 300)
MAX_RESPONSE_BYTES = 65536
HISTORY_SIZE = 64
PLATFORMS = ("media_player", "binary_sensor", "sensor", "button", "remote")
CONF_DEVICE_ID = "device_id"
CONF_WAKE_MAC = "wake_mac"
CONF_WAKE_ADDRESS = "wake_address"
DEFAULT_WAKE_ADDRESS = "255.255.255.255"
WAKE_DELAY = 8.0
MAX_WAKE_WAIT = 90.0
POWER_SETTLE_DELAY = 2.0
ALLOWED_ENDPOINTS = frozenset({"system", "powerstate", "audio/volume"})
ALLOWED_WRITES = frozenset({"audio/volume", "input/key", "powerstate"})
MAX_PENDING_COMMANDS = 8
MAX_POWER_AGE = 120

REMOTE_KEYS = frozenset(
    (
        "Back",
        "Find",
        "RedColour",
        "GreenColour",
        "YellowColour",
        "BlueColour",
        "Home",
        "VolumeUp",
        "VolumeDown",
        "Mute",
        "Options",
        "Dot",
        "Digit0",
        "Digit1",
        "Digit2",
        "Digit3",
        "Digit4",
        "Digit5",
        "Digit6",
        "Digit7",
        "Digit8",
        "Digit9",
        "Info",
        "CursorUp",
        "CursorDown",
        "CursorLeft",
        "CursorRight",
        "Confirm",
        "Next",
        "Previous",
        "Adjust",
        "WatchTV",
        "Viewmode",
        "Teletext",
        "Subtitle",
        "ChannelStepUp",
        "ChannelStepDown",
        "Source",
        "AmbilightOnOff",
        "PlayPause",
        "Pause",
        "FastForward",
        "Stop",
        "Rewind",
        "Record",
        "Online",
    )
)
