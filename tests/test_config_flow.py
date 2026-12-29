"""Tests for the BLE LED Strips config flow and discovery."""
from __future__ import annotations

from unittest.mock import patch

import pytest

from homeassistant import config_entries
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ble_led_strips.config_flow import (
    BleLedStripsConfigFlow,
    _normalize_address,
    async_describe_device,
)
from custom_components.ble_led_strips.const import (
    CONF_ADDRESS,
    CONF_DELAY,
    CONF_DEVICE_TYPE,
    CONF_EFFECTS_CLASS,
    CONF_MODEL,
    CONF_NAME,
    CONF_PROTOCOL,
    CONF_RESET,
    CONF_RESTORE_OFF_AFTER_RESET,
    CONF_RESTORE_SCENE,
    DOMAIN,
    PROTOCOL_ELKBLEDOM,
    PROTOCOL_MERGBW,
)
from custom_components.ble_led_strips.elkbledom.model import ensure_models_loaded
from custom_components.ble_led_strips.mergbw.discovery import (
    MERGBW_SERVICE_UUID,
    parse_advertisement,
)

from .conftest import (
    TEST_ADDRESS,
    TEST_DEVICE_TYPE,
    TEST_MODEL,
    TEST_NAME,
    _make_service_info,
)

ELK_ADDRESS = "11:22:33:44:55:66"
ELK_NAME = "ELK-BLEDOM1234"
ELK_MODEL = "ELK-BLEDOM"


@pytest.fixture
def mer_service_info() -> BluetoothServiceInfoBleak:
    """A MeRGBW advertisement."""
    mfr_data = bytearray(19)
    mfr_data[8] = TEST_DEVICE_TYPE
    model_bytes = TEST_MODEL.encode("ascii")
    mfr_data[9 : 9 + len(model_bytes)] = model_bytes
    return _make_service_info(
        TEST_ADDRESS,
        TEST_NAME,
        {0xFFFF: bytes(mfr_data)},
        [MERGBW_SERVICE_UUID],
    )


@pytest.fixture
def elk_service_info() -> BluetoothServiceInfoBleak:
    """An ELK-BLEDOM advertisement."""
    return _make_service_info(ELK_ADDRESS, ELK_NAME, {}, [])


@pytest.fixture
def unknown_service_info() -> BluetoothServiceInfoBleak:
    """An advertisement of some unrelated BLE device."""
    return _make_service_info(
        "99:88:77:66:55:44",
        "Other Device",
        {},
        ["0000180a-0000-1000-8000-00805f9b34fb"],
    )


class TestParseAdvertisement:
    """Tests for the MeRGBW advertisement parser."""

    def test_parse_valid_advertisement(
        self, mer_service_info: BluetoothServiceInfoBleak
    ) -> None:
        result = parse_advertisement(mer_service_info)
        assert result is not None
        assert result["address"] == TEST_ADDRESS
        assert result["name"] == TEST_NAME
        assert result["device_type"] == TEST_DEVICE_TYPE
        assert result["model"] == TEST_MODEL

    def test_parse_non_mergbw_device(
        self, unknown_service_info: BluetoothServiceInfoBleak
    ) -> None:
        assert parse_advertisement(unknown_service_info) is None

    def test_parse_no_name(self) -> None:
        service_info = _make_service_info(
            TEST_ADDRESS, "", {}, [MERGBW_SERVICE_UUID]
        )
        result = parse_advertisement(service_info)
        assert result is not None
        assert result["name"] in (TEST_ADDRESS, "MeRGBW Light")

    def test_parse_all_device_types(self) -> None:
        for device_type in range(1, 9):
            mfr_data = bytearray(19)
            mfr_data[8] = device_type
            info = _make_service_info(
                TEST_ADDRESS,
                f"Device Type {device_type}",
                {0x1234: bytes(mfr_data)},
                [MERGBW_SERVICE_UUID],
            )
            result = parse_advertisement(info)
            assert result is not None
            assert result["device_type"] == device_type

    def test_documented_layout_fallback(self) -> None:
        """Device type at byte 10 and model at bytes 11-20."""
        mfr_data = bytearray(21)
        mfr_data[10] = 6
        mfr_data[11:16] = b"BULB1"
        info = _make_service_info(
            TEST_ADDRESS, "Bulb", {0x1234: bytes(mfr_data)}, [MERGBW_SERVICE_UUID]
        )
        result = parse_advertisement(info)
        assert result is not None
        assert result["device_type"] == 6
        assert result["model"] == "BULB1"


class TestNormalizeAddress:
    """Address validation used by the manual step."""

    def test_valid_formats(self) -> None:
        assert _normalize_address("AA:BB:CC:DD:EE:FF") == "AA:BB:CC:DD:EE:FF"
        assert _normalize_address("aa:bb:cc:dd:ee:ff") == "AA:BB:CC:DD:EE:FF"

    def test_invalid(self) -> None:
        assert _normalize_address("not-a-mac") is None
        assert _normalize_address("AA:BB:CC:DD:EE") is None


class TestDescribeDevice:
    """Protocol detection for discovered advertisements."""

    async def test_mergbw(
        self, hass: HomeAssistant, mer_service_info: BluetoothServiceInfoBleak
    ) -> None:
        info = await async_describe_device(hass, mer_service_info)
        assert info is not None
        assert info[CONF_PROTOCOL] == PROTOCOL_MERGBW
        assert info[CONF_ADDRESS] == TEST_ADDRESS.upper()
        assert info[CONF_MODEL] == TEST_MODEL
        assert info[CONF_DEVICE_TYPE] == TEST_DEVICE_TYPE

    async def test_elkbledom(
        self, hass: HomeAssistant, elk_service_info: BluetoothServiceInfoBleak
    ) -> None:
        await ensure_models_loaded(hass)
        info = await async_describe_device(hass, elk_service_info)
        assert info is not None
        assert info[CONF_PROTOCOL] == PROTOCOL_ELKBLEDOM
        assert info[CONF_ADDRESS] == ELK_ADDRESS.upper()
        assert info[CONF_MODEL] == ELK_MODEL
        assert info[CONF_EFFECTS_CLASS] == "EFFECTS"

    async def test_unknown(
        self, hass: HomeAssistant, unknown_service_info: BluetoothServiceInfoBleak
    ) -> None:
        assert await async_describe_device(hass, unknown_service_info) is None


class TestConfigFlow:
    """End-to-end flow steps."""

    def test_flow_init(self) -> None:
        flow = BleLedStripsConfigFlow()
        assert flow.VERSION == 2

    async def test_bluetooth_discovery_mergbw(
        self, hass: HomeAssistant, mer_service_info: BluetoothServiceInfoBleak
    ) -> None:
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": config_entries.SOURCE_BLUETOOTH},
            data=mer_service_info,
        )
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "bluetooth_confirm"

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["title"] == TEST_NAME
        data = result["data"]
        assert data[CONF_ADDRESS] == TEST_ADDRESS.upper()
        assert data[CONF_PROTOCOL] == PROTOCOL_MERGBW
        assert data[CONF_MODEL] == TEST_MODEL
        assert data[CONF_DEVICE_TYPE] == TEST_DEVICE_TYPE

    async def test_bluetooth_discovery_unsupported(
        self, hass: HomeAssistant, unknown_service_info: BluetoothServiceInfoBleak
    ) -> None:
        await ensure_models_loaded(hass)
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": config_entries.SOURCE_BLUETOOTH},
            data=unknown_service_info,
        )
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "not_supported"

    async def test_user_step_lists_and_selects_device(
        self,
        hass: HomeAssistant,
        mer_service_info: BluetoothServiceInfoBleak,
        elk_service_info: BluetoothServiceInfoBleak,
    ) -> None:
        with patch(
            "custom_components.ble_led_strips.config_flow.async_discovered_service_info",
            return_value=[mer_service_info, elk_service_info],
        ):
            result = await hass.config_entries.flow.async_init(
                DOMAIN, context={"source": config_entries.SOURCE_USER}
            )
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "user"

        elk_address = ELK_ADDRESS.upper()
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={CONF_ADDRESS: elk_address}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["title"] == ELK_NAME
        assert result["data"][CONF_PROTOCOL] == PROTOCOL_ELKBLEDOM
        assert result["data"][CONF_MODEL] == ELK_MODEL

    async def test_manual_mergbw(self, hass: HomeAssistant) -> None:
        with patch(
            "custom_components.ble_led_strips.config_flow.async_discovered_service_info",
            return_value=[],
        ):
            result = await hass.config_entries.flow.async_init(
                DOMAIN, context={"source": config_entries.SOURCE_USER}
            )
        assert result["step_id"] == "manual"

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:01",
                CONF_PROTOCOL: PROTOCOL_MERGBW,
                CONF_NAME: "Hall strip",
            },
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["title"] == "Hall strip"
        assert result["data"][CONF_ADDRESS] == "AA:BB:CC:DD:EE:01"
        assert result["data"][CONF_PROTOCOL] == PROTOCOL_MERGBW
        assert result["data"][CONF_DEVICE_TYPE] == 2

    async def test_manual_elkbledom_picks_model(self, hass: HomeAssistant) -> None:
        with patch(
            "custom_components.ble_led_strips.config_flow.async_discovered_service_info",
            return_value=[],
        ):
            result = await hass.config_entries.flow.async_init(
                DOMAIN, context={"source": config_entries.SOURCE_USER}
            )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:02",
                CONF_PROTOCOL: PROTOCOL_ELKBLEDOM,
            },
        )
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "manual_model"

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={CONF_MODEL: ELK_MODEL}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["data"][CONF_PROTOCOL] == PROTOCOL_ELKBLEDOM
        assert result["data"][CONF_MODEL] == ELK_MODEL
        assert result["data"][CONF_EFFECTS_CLASS] == "EFFECTS"

    async def test_manual_invalid_address(self, hass: HomeAssistant) -> None:
        with patch(
            "custom_components.ble_led_strips.config_flow.async_discovered_service_info",
            return_value=[],
        ):
            result = await hass.config_entries.flow.async_init(
                DOMAIN, context={"source": config_entries.SOURCE_USER}
            )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={
                CONF_ADDRESS: "nope",
                CONF_PROTOCOL: PROTOCOL_MERGBW,
            },
        )
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {CONF_ADDRESS: "invalid_address"}


class TestOptionsFlow:
    """Options flow per protocol."""

    async def test_mergbw_restore_off_option(self, hass: HomeAssistant) -> None:
        entry = MockConfigEntry(
            domain=DOMAIN,
            title=TEST_NAME,
            data={
                CONF_ADDRESS: TEST_ADDRESS,
                CONF_PROTOCOL: PROTOCOL_MERGBW,
                CONF_NAME: TEST_NAME,
                CONF_MODEL: TEST_MODEL,
                CONF_DEVICE_TYPE: TEST_DEVICE_TYPE,
            },
            options={},
        )
        entry.add_to_hass(hass)

        result = await hass.config_entries.options.async_init(entry.entry_id)
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "init"

        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            user_input={CONF_RESTORE_OFF_AFTER_RESET: True, CONF_RESTORE_SCENE: True},
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert entry.options[CONF_RESTORE_OFF_AFTER_RESET] is True
        assert entry.options[CONF_RESTORE_SCENE] is True

    async def test_elkbledom_options(self, hass: HomeAssistant) -> None:
        entry = MockConfigEntry(
            domain=DOMAIN,
            title=ELK_NAME,
            data={
                CONF_ADDRESS: ELK_ADDRESS,
                CONF_PROTOCOL: PROTOCOL_ELKBLEDOM,
                CONF_NAME: ELK_NAME,
                CONF_MODEL: ELK_MODEL,
                CONF_EFFECTS_CLASS: "EFFECTS",
            },
            options={},
        )
        entry.add_to_hass(hass)

        result = await hass.config_entries.options.async_init(entry.entry_id)
        assert result["type"] is FlowResultType.FORM

        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            user_input={
                CONF_RESET: True,
                CONF_DELAY: 60,
                CONF_MODEL: ELK_MODEL,
                CONF_EFFECTS_CLASS: "EFFECTS",
            },
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert entry.options[CONF_RESET] is True
        assert entry.options[CONF_DELAY] == 60
        assert entry.options[CONF_MODEL] == ELK_MODEL
