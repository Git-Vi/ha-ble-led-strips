"""Tests for config entry migration and address normalisation."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ble_led_strips import async_migrate_entry
from custom_components.ble_led_strips.const import (
    CONF_DEVICE_TYPE,
    CONF_MODEL,
    CONF_NAME,
    CONF_PROTOCOL,
    CONF_ADDRESS,
    DOMAIN,
    PROTOCOL_MERGBW,
)
from custom_components.ble_led_strips.util import format_address

from .conftest import TEST_ADDRESS, TEST_DEVICE_TYPE, TEST_MODEL, TEST_NAME


class TestFormatAddress:
    """The canonical BLE address form used for lookups."""

    def test_upper_case(self) -> None:
        assert format_address("aa:bb:cc:dd:ee:ff") == "AA:BB:CC:DD:EE:FF"
        assert format_address("AA:BB:CC:DD:EE:FF") == "AA:BB:CC:DD:EE:FF"


class TestMigrateEntry:
    """Version 1 entries stored lower-case addresses."""

    async def test_v1_address_upper_cased(self, hass: HomeAssistant) -> None:
        entry = MockConfigEntry(
            version=1,
            domain=DOMAIN,
            title=TEST_NAME,
            unique_id=TEST_ADDRESS.lower(),
            data={
                CONF_ADDRESS: TEST_ADDRESS.lower(),
                CONF_PROTOCOL: PROTOCOL_MERGBW,
                CONF_NAME: TEST_NAME,
                CONF_MODEL: TEST_MODEL,
                CONF_DEVICE_TYPE: TEST_DEVICE_TYPE,
            },
        )
        entry.add_to_hass(hass)

        assert await async_migrate_entry(hass, entry) is True

        assert entry.version == 2
        assert entry.data[CONF_ADDRESS] == TEST_ADDRESS.upper()
        assert entry.unique_id == TEST_ADDRESS.upper()
        # Other entry data is untouched.
        assert entry.data[CONF_MODEL] == TEST_MODEL
        assert entry.data[CONF_PROTOCOL] == PROTOCOL_MERGBW

    async def test_v2_entry_unchanged(self, hass: HomeAssistant) -> None:
        entry = MockConfigEntry(
            version=2,
            domain=DOMAIN,
            title=TEST_NAME,
            unique_id=TEST_ADDRESS,
            data={
                CONF_ADDRESS: TEST_ADDRESS,
                CONF_PROTOCOL: PROTOCOL_MERGBW,
                CONF_NAME: TEST_NAME,
                CONF_MODEL: TEST_MODEL,
                CONF_DEVICE_TYPE: TEST_DEVICE_TYPE,
            },
        )
        entry.add_to_hass(hass)

        assert await async_migrate_entry(hass, entry) is True
        assert entry.version == 2
        assert entry.data[CONF_ADDRESS] == TEST_ADDRESS

    async def test_future_version_rejected(self, hass: HomeAssistant) -> None:
        entry = MockConfigEntry(
            version=3,
            domain=DOMAIN,
            title=TEST_NAME,
            unique_id=TEST_ADDRESS,
            data={
                CONF_ADDRESS: TEST_ADDRESS,
                CONF_PROTOCOL: PROTOCOL_MERGBW,
                CONF_NAME: TEST_NAME,
                CONF_MODEL: TEST_MODEL,
                CONF_DEVICE_TYPE: TEST_DEVICE_TYPE,
            },
        )
        entry.add_to_hass(hass)

        assert await async_migrate_entry(hass, entry) is False
        assert entry.version == 3
