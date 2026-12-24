"""Light platform for BLE LED Strips.

Dispatches to the protocol driver of the config entry so every supported
family exposes a single ``light`` entity with its native feature set.
"""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CONF_PROTOCOL, PROTOCOL_MERGBW
from .elkbledom import light as elkbledom_light
from .mergbw import light as mergbw_light

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the light entity using the entry's protocol driver."""
    if entry.data.get(CONF_PROTOCOL) == PROTOCOL_MERGBW:
        await mergbw_light.async_setup_entry(hass, entry, async_add_entities)
        return
    await elkbledom_light.async_setup_entry(hass, entry, async_add_entities)
