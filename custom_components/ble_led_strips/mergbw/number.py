"""Scene speed number entity for MeRGBW strips."""

from __future__ import annotations

import logging

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .const import DOMAIN, MIC_SENSITIVITY_MAX, MIC_SENSITIVITY_MIN
from .light import get_light, state_updated_signal
from .protocol import MeRGBWDevice

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add the scene speed and microphone sensitivity numbers of a MeRGBW strip."""
    device: MeRGBWDevice = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([MeRGBWSceneSpeed(device, entry), MeRGBWMicSensitivity(device, entry)])


class MeRGBWSceneSpeed(RestoreEntity, NumberEntity):
    """Speed of the active MeRGBW scene, 0-100 %."""

    _attr_has_entity_name = True
    _attr_translation_key = "scene_speed"
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_mode = NumberMode.SLIDER

    def __init__(self, device: MeRGBWDevice, entry: ConfigEntry) -> None:
        """Initialize the scene speed number."""
        self._device = device
        self._entry = entry
        self._attr_unique_id = f"{device.address}_scene_speed"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.address)},
        )

    @property
    def native_value(self) -> int:
        """Return the scene speed remembered for the strip."""
        return self._device.state.speed

    async def async_added_to_hass(self) -> None:
        """Restore the last speed and subscribe to state updates."""
        await super().async_added_to_hass()
        if (last_state := await self.async_get_last_state()) is not None:
            try:
                speed = int(float(last_state.state))
            except (TypeError, ValueError):
                return
            self._device.state.speed = max(
                int(self._attr_native_min_value),
                min(speed, int(self._attr_native_max_value)),
            )
            _LOGGER.debug(
                "Restored scene speed for %s: %d",
                self._device.address,
                self._device.state.speed,
            )

        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                state_updated_signal(self._entry.entry_id),
                self._handle_state_updated,
            )
        )

    @callback
    def _handle_state_updated(self) -> None:
        """Refresh the value shown in the UI."""
        self.async_write_ha_state()

    async def _async_ensure_connected(self) -> bool:
        """Use the light entity's connection logic when it is available."""
        if (light := get_light(self.hass, self._entry.entry_id)) is not None:
            return await light.async_ensure_connected()
        if self._device.is_connected:
            return True
        return await self._device.connect()

    async def async_set_native_value(self, value: float) -> None:
        """Send the new scene speed to the controller."""
        if not await self._async_ensure_connected():
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"name": self._device.name},
            )
        speed = int(round(value))
        if not await self._device.set_scene_speed(speed):
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_failed",
                translation_placeholders={"name": self._device.name},
            )
        _LOGGER.debug("Scene speed for %s set to %d", self._device.address, speed)
        async_dispatcher_send(
            self.hass, state_updated_signal(self._entry.entry_id)
        )


class MeRGBWMicSensitivity(RestoreEntity, NumberEntity):
    """Microphone sensitivity of a MeRGBW strip, 60-100."""

    _attr_has_entity_name = True
    _attr_translation_key = "mic_sensitivity"
    _attr_native_min_value = MIC_SENSITIVITY_MIN
    _attr_native_max_value = MIC_SENSITIVITY_MAX
    _attr_native_step = 1
    _attr_mode = NumberMode.SLIDER

    def __init__(self, device: MeRGBWDevice, entry: ConfigEntry) -> None:
        """Initialize the microphone sensitivity number."""
        self._device = device
        self._entry = entry
        self._attr_unique_id = f"{device.address}_mic_sensitivity"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.address)},
        )

    @property
    def native_value(self) -> int:
        """Return the microphone sensitivity remembered for the strip."""
        return self._device.state.mic_sensitivity

    async def async_added_to_hass(self) -> None:
        """Restore the last sensitivity and subscribe to state updates."""
        await super().async_added_to_hass()
        if (last_state := await self.async_get_last_state()) is not None:
            try:
                sensitivity = int(float(last_state.state))
            except (TypeError, ValueError):
                return
            self._device.state.mic_sensitivity = max(
                int(self._attr_native_min_value),
                min(sensitivity, int(self._attr_native_max_value)),
            )
            _LOGGER.debug(
                "Restored microphone sensitivity for %s: %d",
                self._device.address,
                self._device.state.mic_sensitivity,
            )

        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                state_updated_signal(self._entry.entry_id),
                self._handle_state_updated,
            )
        )

    @callback
    def _handle_state_updated(self) -> None:
        """Refresh the value shown in the UI."""
        self.async_write_ha_state()

    async def _async_ensure_connected(self) -> bool:
        """Use the light entity's connection logic when it is available."""
        if (light := get_light(self.hass, self._entry.entry_id)) is not None:
            return await light.async_ensure_connected()
        if self._device.is_connected:
            return True
        return await self._device.connect()

    async def async_set_native_value(self, value: float) -> None:
        """Send the new microphone sensitivity to the controller."""
        if not await self._async_ensure_connected():
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"name": self._device.name},
            )
        sensitivity = max(
            MIC_SENSITIVITY_MIN,
            min(MIC_SENSITIVITY_MAX, int(round(value))),
        )
        if not await self._device.set_music_sensitivity(sensitivity):
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_failed",
                translation_placeholders={"name": self._device.name},
            )
        _LOGGER.debug(
            "Microphone sensitivity for %s set to %d",
            self._device.address,
            sensitivity,
        )
        async_dispatcher_send(
            self.hass, state_updated_signal(self._entry.entry_id)
        )
