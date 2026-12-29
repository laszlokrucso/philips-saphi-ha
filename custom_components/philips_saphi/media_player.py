"""SAPHI reported state and explicit power/volume controls."""

from homeassistant.components.media_player import (
    MediaPlayerDeviceClass,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .commands import VolumeAction
from .coordinator import SaphiCoordinator
from .entity import SaphiEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[SaphiCoordinator],
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([SaphiMediaPlayer(entry.runtime_data)])


class SaphiMediaPlayer(SaphiEntity, MediaPlayerEntity):
    """Properties only read the latest complete successful snapshot."""

    _attr_device_class = MediaPlayerDeviceClass.TV
    _attr_name = None
    _attr_entity_category = None
    _attr_translation_key = None
    # This firmware can retain Standby after a remote wake. HA should expose
    # both explicit power actions, rather than a toggle based on that report.
    _attr_assumed_state = True

    def __init__(self, coordinator: SaphiCoordinator) -> None:
        super().__init__(coordinator, "media_player")
        # Use the device's name for the primary control, not a diagnostic label.
        self._attr_translation_key = None

    @property
    def available(self) -> bool:
        return (
            self.coordinator.last_update_success
            and self.coordinator.data_or_none is not None
            and not self.coordinator.api.closed
        )

    @property
    def state(self) -> MediaPlayerState | None:
        snapshot = self.coordinator.data_or_none
        if snapshot is None or not self.available:
            return None
        if snapshot.power == "On":
            return MediaPlayerState.ON
        # HA 2026.12.3 has no STANDBY media-player enum. Only a received
        # Standby/StandbyKeep/Off response maps to OFF, never a network error.
        return MediaPlayerState.OFF

    @property
    def supported_features(self) -> MediaPlayerEntityFeature:
        features = MediaPlayerEntityFeature(0)
        if self.coordinator.api.supports_write("audio/volume"):
            features |= MediaPlayerEntityFeature.VOLUME_SET | MediaPlayerEntityFeature.VOLUME_MUTE
        if self.coordinator.api.supports_write("input/key"):
            features |= MediaPlayerEntityFeature.VOLUME_STEP
        if self.coordinator.api.supports_write("powerstate"):
            features |= MediaPlayerEntityFeature.TURN_ON | MediaPlayerEntityFeature.TURN_OFF
        return features

    async def async_turn_on(self) -> None:
        await self.coordinator.async_power_command(True)

    async def async_turn_off(self) -> None:
        await self.coordinator.async_power_command(False)

    @property
    def volume_level(self) -> float | None:
        snapshot = self.coordinator.data_or_none
        if not self.available:
            return None
        return (
            snapshot.volume.level if snapshot is not None and snapshot.volume is not None else None
        )

    @property
    def is_volume_muted(self) -> bool | None:
        snapshot = self.coordinator.data_or_none
        if not self.available:
            return None
        return (
            snapshot.volume.muted if snapshot is not None and snapshot.volume is not None else None
        )

    async def async_set_volume_level(self, volume: float) -> None:
        await self.coordinator.async_volume_command(VolumeAction.SET_LEVEL, volume)

    async def async_mute_volume(self, mute: bool) -> None:
        await self.coordinator.async_volume_command(VolumeAction.MUTE, mute)

    async def async_volume_up(self) -> None:
        await self.coordinator.async_volume_command(VolumeAction.UP)

    async def async_volume_down(self) -> None:
        await self.coordinator.async_volume_command(VolumeAction.DOWN)
