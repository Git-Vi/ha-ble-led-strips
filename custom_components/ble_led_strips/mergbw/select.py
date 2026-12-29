"""Scene select entity for MeRGBW strips.

The MeRGBW protocol has no command that reads back the active scene, so the
selected option is tracked in Home Assistant (restored across restarts) and
pushed to the strip with command ``0x06``.  Picking "Solid color" sends the
current RGB colour again, which makes the controller leave scene mode.
"""

from __future__ import annotations

import asyncio
import logging

from homeassistant.components.select import SelectEntity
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

from ..const import CONF_RESTORE_SCENE
from .const import DOMAIN
from .light import get_light, state_updated_signal
from .protocol import MeRGBWDevice
from .scenes import OPTIONS, SCENE_NAMES, SCENES, SOLID_OPTION

_LOGGER = logging.getLogger(__name__)

# How long to wait for the light entity to register itself during start-up.
_LIGHT_LOOKUP_ATTEMPTS = 50
_LIGHT_LOOKUP_DELAY = 0.2


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add the scene select of a MeRGBW strip."""
    device: MeRGBWDevice = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([MeRGBWSceneSelect(device, entry)])


class MeRGBWSceneSelect(RestoreEntity, SelectEntity):
    """Select the active dynamic scene of a MeRGBW strip."""

    _attr_has_entity_name = True
    _attr_translation_key = "scene"
    _attr_options = OPTIONS

    def __init__(self, device: MeRGBWDevice, entry: ConfigEntry) -> None:
        """Initialize the scene select."""
        self._device = device
        self._entry = entry
        self._attr_unique_id = f"{device.address}_scene"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.address)},
        )

    @property
    def current_option(self) -> str | None:
        """Return the selected scene, or "Solid color" when none is active."""
        scene = self._device.state.scene
        if scene is None:
            return SOLID_OPTION
        return SCENE_NAMES.get(scene)

    async def async_added_to_hass(self) -> None:
        """Restore the last selected scene and subscribe to state updates."""
        await super().async_added_to_hass()
        if (last_state := await self.async_get_last_state()) is not None:
            if last_state.state in SCENES:
                self._device.state.scene = SCENES[last_state.state]
            elif last_state.state == SOLID_OPTION:
                self._device.state.scene = None
            _LOGGER.debug(
                "Restored scene for %s: %s",
                self._device.address,
                last_state.state,
            )

        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                state_updated_signal(self._entry.entry_id),
                self._handle_state_updated,
            )
        )

        # With restore_scene enabled the remembered scene is sent to the
        # controller after a restart too, in case it was power cycled.
        if (
            self._device.state.scene is not None
            and self._entry.options.get(CONF_RESTORE_SCENE, False)
        ):
            self.hass.async_create_task(self._async_reapply_restored_scene())

    @callback
    def _handle_state_updated(self) -> None:
        """Refresh the option shown in the UI."""
        self.async_write_ha_state()

    async def _async_reapply_restored_scene(self) -> None:
        """Apply the restored scene once the light entity exists."""
        for _ in range(_LIGHT_LOOKUP_ATTEMPTS):
            if (light := get_light(self.hass, self._entry.entry_id)) is not None:
                await light.async_reapply_scene()
                return
            await asyncio.sleep(_LIGHT_LOOKUP_DELAY)

    async def _async_ensure_connected(self) -> bool:
        """Use the light entity's connection logic when it is available."""
        if (light := get_light(self.hass, self._entry.entry_id)) is not None:
            return await light.async_ensure_connected()
        if self._device.is_connected:
            return True
        return await self._device.connect()

    async def async_select_option(self, option: str) -> None:
        """Apply the selected scene (or leave scene mode for a solid colour)."""
        if option not in OPTIONS:
            raise HomeAssistantError(f"Unknown scene: {option}")
        if not await self._async_ensure_connected():
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"name": self._device.name},
            )

        if option == SOLID_OPTION:
            state = self._device.state
            ok = await self._device.set_color(state.red, state.green, state.blue)
        else:
            ok = await self._device.set_scene(
                SCENES[option], self._device.state.speed
            )

        if not ok:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_failed",
                translation_placeholders={"name": self._device.name},
            )

        _LOGGER.debug("Scene for %s set to %s", self._device.address, option)
        async_dispatcher_send(
            self.hass, state_updated_signal(self._entry.entry_id)
        )
