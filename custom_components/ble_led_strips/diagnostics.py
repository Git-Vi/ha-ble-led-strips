"""Diagnostics support for BLE LED Strips."""

from __future__ import annotations

from typing import Any

from dataclasses import asdict

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONF_ADDRESS, CONF_PROTOCOL, DOMAIN
from .elkbledom.elkbledom import BLEDOMInstance
from .mergbw.protocol import MeRGBWDevice


def _mask_address(address: str) -> str:
    """Keep the OUI, hide the device part of the MAC address."""
    parts = address.split(":")
    if len(parts) != 6:
        return "**:**:**:**:**:**"
    return ":".join([*parts[:3], "**", "**", "**"])


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    instance = hass.data.get(DOMAIN, {}).get(entry.entry_id)

    diagnostics: dict[str, Any] = {
        "entry": {
            "protocol": entry.data.get(CONF_PROTOCOL),
            "address": _mask_address(str(entry.data.get(CONF_ADDRESS, ""))),
            "title": entry.title,
            "data": {
                key: value
                for key, value in entry.data.items()
                if key not in (CONF_ADDRESS, CONF_PROTOCOL)
            },
            "options": dict(entry.options),
        },
        "runtime": {},
    }

    if isinstance(instance, MeRGBWDevice):
        state = instance.state
        diagnostics["runtime"] = {
            "connected": instance.is_connected,
            "power": state.power,
            "brightness": state.brightness,
            "rgb": [state.red, state.green, state.blue],
            "device_type": state.device_type,
            "led_count": state.led_count,
            "scene": state.scene,
            "scene_speed": state.speed,
            "mic_scene": state.mic_scene,
            "mic_sensitivity": state.mic_sensitivity,
            "schedule": asdict(state.schedule),
        }
    elif isinstance(instance, BLEDOMInstance):
        diagnostics["runtime"] = {
            "connected": instance.is_connected,
            "model": instance.model_name,
            "power": instance.is_on,
            "brightness": instance.brightness,
            "rgb": list(instance.rgb_color) if instance.rgb_color else None,
            "effect": instance.effect,
            "effect_speed": instance.effect_speed,
            "mic_enabled": instance.mic_enabled,
        }

    return diagnostics
