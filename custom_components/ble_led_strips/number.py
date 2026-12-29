"""Number platform for BLE LED Strips (protocol-specific number entities)."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CONF_PROTOCOL, PROTOCOL_ELKBLEDOM, PROTOCOL_MERGBW
from .elkbledom import number as elkbledom_number
from .mergbw import number as mergbw_number

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add protocol-specific number entities."""
    protocol = entry.data.get(CONF_PROTOCOL)
    if protocol == PROTOCOL_ELKBLEDOM:
        await elkbledom_number.async_setup_entry(hass, entry, async_add_entities)
    elif protocol == PROTOCOL_MERGBW:
        await mergbw_number.async_setup_entry(hass, entry, async_add_entities)
