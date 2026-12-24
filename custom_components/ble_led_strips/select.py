"""Select platform for BLE LED Strips (ELK-BLEDOM protocol entities only)."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CONF_PROTOCOL, PROTOCOL_ELKBLEDOM
from .elkbledom import select as elkbledom_select

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add ELK-BLEDOM specific select entities when applicable."""
    if entry.data.get(CONF_PROTOCOL) != PROTOCOL_ELKBLEDOM:
        return
    await elkbledom_select.async_setup_entry(hass, entry, async_add_entities)
