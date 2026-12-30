"""Light platform for MeRGBW integration."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any, Callable

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_RGB_COLOR,
    ColorMode,
    LightEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.restore_state import RestoreEntity

from ..const import CONF_RESTORE_OFF_AFTER_RESET, CONF_RESTORE_SCENE
from .const import DATA_LIGHTS, DOMAIN, DEVICE_TYPE_NAMES, RECONNECT_DELAYS
from .protocol import MeRGBWDevice
from .music import MUSIC_SCENE_NAMES
from .scenes import SCENE_NAMES

_LOGGER = logging.getLogger(__name__)

# turn_off is checked with SYNC_STATUS (writes are not acknowledged): how many
# times to retry when the controller still reports ON, and how long to let the
# controller settle before asking.
OFF_VERIFY_ATTEMPTS = 3
OFF_VERIFY_DELAY = 1.0


def state_updated_signal(entry_id: str) -> str:
    """Dispatcher signal sent when a MeRGBW strip state changed."""
    return f"{DOMAIN}_{entry_id}_state_updated"


def get_light(hass: HomeAssistant, entry_id: str) -> "MeRGBWLight | None":
    """Return the light entity of a MeRGBW entry, if it has been created."""
    return hass.data.get(DOMAIN, {}).get(DATA_LIGHTS, {}).get(entry_id)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up MeRGBW light based on a config entry."""
    device: MeRGBWDevice = hass.data[DOMAIN][entry.entry_id]
    light = MeRGBWLight(device, entry)
    hass.data.setdefault(DOMAIN, {}).setdefault(DATA_LIGHTS, {})[entry.entry_id] = light
    async_add_entities([light])


class MeRGBWLight(RestoreEntity, LightEntity):
    """Representation of a MeRGBW light.

    Note: The MeRGBW protocol does not support reading the current color from
    the device - only power state and brightness are returned by SYNC_STATUS.
    We use RestoreEntity to remember the last-known color across restarts.
    """

    _attr_has_entity_name = True
    _attr_name = None
    _attr_supported_color_modes = {ColorMode.RGB}
    _attr_color_mode = ColorMode.RGB
    _attr_should_poll = False

    def __init__(self, device: MeRGBWDevice, entry: ConfigEntry) -> None:
        """Initialize the light."""
        self._device = device
        self._entry = entry
        self._attr_unique_id = device.address
        # Device is considered available if we've seen it via BLE advertisements
        # (which we have if setup succeeded). It may not be connected though.
        self._ble_available = True
        self._connected = False
        self._connect_lock = asyncio.Lock()
        self._reconnect_unsub: Callable[[], None] | None = None
        self._reconnect_attempt = 0
        self._removed = False
        # Set when the BLE link drops (controller reset/power cycle): only then
        # is the remembered scene re-applied after the next successful sync.
        self._resync_after_disconnect = False

        self._device_type = entry.data.get("device_type", 2)
        model = entry.data.get("model", "")
        self._device_type_name = DEVICE_TYPE_NAMES.get(self._device_type, f"Type {self._device_type}")

        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.address)},
            name=device.name,
            manufacturer="MeRGBW",
            model=model or "Unknown",
            hw_version=self._device_type_name,
        )

    async def async_added_to_hass(self) -> None:
        """Run when entity about to be added to hass."""
        await super().async_added_to_hass()

        # Restore previous state (color and brightness) since the device
        # protocol doesn't report current color
        if (last_state := await self.async_get_last_state()) is not None:
            _LOGGER.debug(
                "Restoring previous state for %s: %s",
                self._device.address,
                last_state.attributes,
            )

            # Restore brightness
            if (brightness := last_state.attributes.get(ATTR_BRIGHTNESS)) is not None:
                # Convert HA brightness (0-255) to device brightness (0-100)
                self._device.state.brightness = int(brightness * 100 / 255)

            # Restore RGB color
            if (rgb := last_state.attributes.get(ATTR_RGB_COLOR)) is not None:
                self._device.state.red = rgb[0]
                self._device.state.green = rgb[1]
                self._device.state.blue = rgb[2]

            # Restore the power state Home Assistant last reported. A reconnect
            # after that can then tell whether the controller changed power on
            # its own (e.g. it rebooted into its power-on default ON).
            if last_state.state == STATE_ON:
                self._device.state.power = True
            elif last_state.state in (STATE_OFF, STATE_UNAVAILABLE, STATE_UNKNOWN):
                self._device.state.power = False

        self._device.register_disconnect_callback(self._handle_disconnect)
        self._device.register_available_callback(self._handle_available)

        # Connect and sync power state (the only state the device reports reliably)
        if not await self._ensure_connected():
            self._schedule_reconnect()

    async def async_will_remove_from_hass(self) -> None:
        """Cancel pending reconnect when the entity is removed."""
        self._removed = True
        self._cancel_reconnect()
        lights = self.hass.data.get(DOMAIN, {}).get(DATA_LIGHTS, {})
        if lights.get(self._entry.entry_id) is self:
            lights.pop(self._entry.entry_id, None)
        await super().async_will_remove_from_hass()

    @property
    def device(self) -> MeRGBWDevice:
        """Return the protocol device shared with the other entities."""
        return self._device

    async def async_ensure_connected(self) -> bool:
        """Connect (or reconnect) the strip and resync its hardware state."""
        return await self._ensure_connected()

    def _error(self, translation_key: str) -> HomeAssistantError:
        """Build a translated HomeAssistantError for this strip."""
        return HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key=translation_key,
            translation_placeholders={"name": self._device.name},
        )

    @callback
    def async_notify_changed(self) -> None:
        """Tell the sibling entities (scene select, speed number) to refresh."""
        self.async_write_ha_state()
        if (hass := getattr(self, "hass", None)) is not None:
            async_dispatcher_send(hass, state_updated_signal(self._entry.entry_id))

    @callback
    def _handle_disconnect(self) -> None:
        """Handle device disconnect and schedule a status resync."""
        _LOGGER.debug("Device %s disconnected", self._device.address)
        self._connected = False
        # A dropped link is the only signal that the controller may have been
        # reset (e.g. power glitch) and lost its scene; allow restore_scene.
        self._resync_after_disconnect = True
        self.async_write_ha_state()
        self._schedule_reconnect()

    @callback
    def _handle_available(self) -> None:
        """Handle device becoming available (BLE advertisement received)."""
        _LOGGER.debug("Device %s is available via BLE", self._device.address)
        was_available = self._ble_available
        self._ble_available = True
        if not was_available:
            self.async_write_ha_state()
        if not self._connected and not self._device.is_connected:
            # The controller may have rebooted into its power-on state while
            # HA was not connected; schedule a debounced reconnect + resync.
            self._resync_after_disconnect = True
            self._schedule_reconnect()

    @callback
    def _cancel_reconnect(self) -> None:
        """Cancel a pending reconnect timer."""
        if self._reconnect_unsub is not None:
            self._reconnect_unsub()
            self._reconnect_unsub = None

    @callback
    def _schedule_reconnect(self) -> None:
        """Schedule a debounced reconnect with backoff.

        Called from disconnect/advertisement callbacks, which may fire several
        times in a row; only one timer is kept at a time.
        """
        if self._removed or self._reconnect_unsub is not None:
            return
        hass = getattr(self, "hass", None)
        if hass is None:
            # Entity is not attached to hass yet (unit tests / early setup).
            return
        delay = RECONNECT_DELAYS[min(self._reconnect_attempt, len(RECONNECT_DELAYS) - 1)]
        self._reconnect_attempt += 1
        _LOGGER.debug(
            "Scheduling reconnect to %s in %.1f s (attempt %d)",
            self._device.address,
            delay,
            self._reconnect_attempt,
        )
        self._reconnect_unsub = async_call_later(hass, delay, self._async_reconnect)

    async def _async_reconnect(self, _now: datetime) -> None:
        """Reconnect after a disconnect and sync the real hardware state."""
        self._reconnect_unsub = None
        if self._removed:
            return
        if await self._ensure_connected(resync=True):
            return
        self._schedule_reconnect()

    async def _ensure_connected(self, resync: bool = False) -> bool:
        """Ensure device is connected and (re)sync its state.

        A lock prevents overlapping connects from command calls and the
        reconnect timer.
        """
        async with self._connect_lock:
            was_connected = self._device.is_connected
            if not was_connected:
                if not await self._device.connect():
                    _LOGGER.debug("Failed to connect to %s", self._device.address)
                    return False
                self._connected = True
                self._ble_available = True

            # After a reconnect always read the hardware state: the controller
            # may have rebooted into ON while HA still remembers OFF.
            if not was_connected or resync:
                previous_power = self._device.state.power
                synced = await self._device.sync_status()
                if not synced:
                    _LOGGER.warning(
                        "Connected to %s but SYNC_STATUS failed; state may be stale, reconnecting",
                        self._device.address,
                    )
                    # Drop the possibly half-dead link and retry from scratch.
                    await self._device.disconnect()
                    self._connected = False
                    return False
                if (
                    not previous_power
                    and self._device.state.power
                    and self._entry.options.get(CONF_RESTORE_OFF_AFTER_RESET, False)
                ):
                    _LOGGER.info(
                        "Strip %s came back ON while Home Assistant state was OFF; "
                        "turning it OFF (restore_off_after_reset)",
                        self._device.address,
                    )
                    await self._device.set_power(False)
                elif (
                    self._resync_after_disconnect
                    and previous_power
                    and self._device.state.power
                    and self._entry.options.get(CONF_RESTORE_SCENE, False)
                    and self._device.state.segment_colors is not None
                ):
                    _LOGGER.info(
                        "Re-applying segment pattern (%s) to strip %s after reconnect",
                        self._device.state.segment_preset or "custom",
                        self._device.address,
                    )
                    await self._device.set_part_colors(
                        self._device.state.segment_colors,
                        self._device.state.segment_preset,
                    )
                elif (
                    self._resync_after_disconnect
                    and previous_power
                    and self._device.state.power
                    and self._entry.options.get(CONF_RESTORE_SCENE, False)
                    and self._device.state.scene is not None
                ):
                    scene = self._device.state.scene
                    _LOGGER.info(
                        "Re-applying scene %s (speed %d) to strip %s after reconnect",
                        SCENE_NAMES.get(scene, scene),
                        self._device.state.speed,
                        self._device.address,
                    )
                    await self._device.set_scene(scene, self._device.state.speed)
                elif (
                    self._resync_after_disconnect
                    and previous_power
                    and self._device.state.power
                    and self._entry.options.get(CONF_RESTORE_SCENE, False)
                    and self._device.state.mic_scene is not None
                ):
                    music_scene = self._device.state.mic_scene
                    _LOGGER.info(
                        "Re-applying music scene %s to strip %s after reconnect",
                        MUSIC_SCENE_NAMES.get(music_scene, music_scene),
                        self._device.address,
                    )
                    await self._device.set_music_scene(music_scene)
                # The link-drop marker is consumed by the first successful sync:
                # an ordinary connect or a failed sync keeps it only if it was
                # set by a disconnect.
                self._resync_after_disconnect = False
                self.async_notify_changed()

            self._reconnect_attempt = 0
            self._cancel_reconnect()
            return True

    @property
    def available(self) -> bool:
        """Return if entity is available.

        The entity is available if we've recently seen the device via BLE
        advertisements. Being disconnected doesn't mean unavailable - BLE
        devices disconnect when not in use to save power.
        """
        return self._ble_available

    @property
    def is_on(self) -> bool:
        """Return true if light is on."""
        return self._device.state.power

    @property
    def brightness(self) -> int | None:
        """Return the brightness of this light between 0..255."""
        return int(self._device.state.brightness * 255 / 100)

    @property
    def rgb_color(self) -> tuple[int, int, int] | None:
        """Return the rgb color value."""
        state = self._device.state
        return (state.red, state.green, state.blue)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return extra state attributes."""
        state = self._device.state
        scene = state.scene
        segment_pattern = None
        if state.segment_colors is not None:
            segment_pattern = state.segment_preset or "custom"
        return {
            "device_type": self._device_type,
            "device_type_name": self._device_type_name,
            "scene": SCENE_NAMES.get(scene, str(scene)) if scene is not None else None,
            "scene_speed": state.speed,
            "segment_pattern": segment_pattern,
            "music_scene": (
                MUSIC_SCENE_NAMES.get(state.mic_scene, str(state.mic_scene))
                if state.mic_scene is not None
                else None
            ),
            "mic_sensitivity": state.mic_sensitivity,
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the light on."""
        if not await self._ensure_connected():
            raise self._error("cannot_connect")

        brightness = kwargs.get(ATTR_BRIGHTNESS)
        rgb = kwargs.get(ATTR_RGB_COLOR)

        # Convert HA brightness (0-255) to device brightness (0-100)
        device_brightness = int(brightness * 100 / 255) if brightness else None

        ok = await self._device.turn_on(brightness=device_brightness, rgb=rgb)
        if ok is False:
            raise self._error("command_failed")
        self.async_notify_changed()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the light off and verify the result with SYNC_STATUS.

        Writes on this protocol are not acknowledged, and a controller running
        a scene may ignore the power frame. So after each OFF we read the real
        power state back; if the strip still reports ON we retry (leaving a
        running scene first) and finally raise instead of pretending it is off.
        """
        if not await self._ensure_connected():
            raise self._error("cannot_connect")

        verified = False
        for attempt in range(1, OFF_VERIFY_ATTEMPTS + 1):
            state = self._device.state
            if attempt > 1 and (state.scene is not None or state.segment_colors is not None):
                # A controller in scene/segment mode may ignore the power
                # frame; leave that mode by sending the current colour (0x03).
                _LOGGER.debug(
                    "Leaving scene/segment mode on %s before retrying OFF",
                    self._device.address,
                )
                await self._device.set_color(state.red, state.green, state.blue)

            await self._device.turn_off()
            await asyncio.sleep(OFF_VERIFY_DELAY)

            if not await self._device.sync_status():
                _LOGGER.warning(
                    "SYNC_STATUS failed after OFF for %s (attempt %d/%d)",
                    self._device.address,
                    attempt,
                    OFF_VERIFY_ATTEMPTS,
                )
                await self._device.disconnect()
                self._connected = False
                if attempt < OFF_VERIFY_ATTEMPTS and not await self._ensure_connected():
                    break
                continue

            if not self._device.state.power:
                verified = True
                break

            _LOGGER.warning(
                "Strip %s still reports ON after OFF (attempt %d/%d)",
                self._device.address,
                attempt,
                OFF_VERIFY_ATTEMPTS,
            )

        if not verified:
            # Report the state the controller actually has (ON) instead of
            # pretending the strip is off.
            self._device.state.power = True
            self.async_notify_changed()
            raise self._error("command_failed")

        self.async_notify_changed()
