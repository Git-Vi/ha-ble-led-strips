"""Select platform for BLE LED Strips (protocol-specific select entities)."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CONF_PROTOCOL, PROTOCOL_ELKBLEDOM, PROTOCOL_MERGBW
from .elkbledom import select as elkbledom_select
from .mergbw import select as mergbw_select

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add protocol-specific select entities."""
    protocol = entry.data.get(CONF_PROTOCOL)
    if protocol == PROTOCOL_ELKBLEDOM:
        await elkbledom_select.async_setup_entry(hass, entry, async_add_entities)
    elif protocol == PROTOCOL_MERGBW:
        await mergbw_select.async_setup_entry(hass, entry, async_add_entities)
