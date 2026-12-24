"""Tests for the diagnostics module."""
from __future__ import annotations

from bleak.backends.device import BLEDevice
from homeassistant.core import HomeAssistant

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ble_led_strips.const import (
    CONF_ADDRESS,
    CONF_PROTOCOL,
    DOMAIN,
    PROTOCOL_MERGBW,
)
from custom_components.ble_led_strips.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.ble_led_strips.mergbw.protocol import MeRGBWDevice


async def test_mergbw_diagnostics_masks_address(hass: HomeAssistant) -> None:
    """Diagnostics report runtime state and do not expose the full MAC."""
    address = "AA:BB:CC:DD:EE:FF"
    device = MeRGBWDevice(BLEDevice(address, "Strip", {}), device_type=2)
    device.state.power = True
    device.state.brightness = 42
    hass.data.setdefault(DOMAIN, {})["entry-1"] = device

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Strip",
        data={
            CONF_ADDRESS: address,
            CONF_PROTOCOL: PROTOCOL_MERGBW,
            "model": "TG201A",
            "device_type": 2,
        },
        options={"restore_off_after_reset": True},
        entry_id="entry-1",
    )
    entry.add_to_hass(hass)

    diagnostics = await async_get_config_entry_diagnostics(hass, entry)

    assert diagnostics["entry"]["protocol"] == PROTOCOL_MERGBW
    assert diagnostics["entry"]["address"] == "AA:BB:CC:**:**:**"
    assert diagnostics["runtime"]["power"] is True
    assert diagnostics["runtime"]["brightness"] == 42
    assert "AA:BB:CC:DD:EE:FF" not in str(diagnostics)
