"""Tests for MeRGBW static per-segment colours (CMD 0x04)."""
from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.ble_led_strips.const import CONF_RESTORE_SCENE
from custom_components.ble_led_strips.mergbw.const import RECONNECT_DELAYS, SEGMENT_COUNT
from custom_components.ble_led_strips.mergbw.light import MeRGBWLight
from custom_components.ble_led_strips.mergbw.protocol import (
    DeviceState,
    MeRGBWDevice,
    build_seq_packet,
    calculate_checksum_folded,
    part_color_frames,
    part_color_payload,
)
from custom_components.ble_led_strips.mergbw.scenes import SOLID_OPTION
from custom_components.ble_led_strips.mergbw.select import MeRGBWSegmentSelect
from custom_components.ble_led_strips.mergbw.segments import (
    SEGMENT_OPTIONS,
    SEGMENT_PRESETS,
    fill_segment_colors,
)

from .conftest import TEST_ADDRESS, TEST_DEVICE_TYPE, TEST_MODEL, TEST_NAME


class TestSegmentPayload:
    """CMD_SET_PART_COLOR (0x04) payload and its fragmentation."""

    def test_payload_is_lead_byte_plus_20_rgb(self):
        payload = part_color_payload([(1, 2, 3)])
        assert len(payload) == 1 + 3 * SEGMENT_COUNT == 61
        assert payload[0] == 0x01
        assert payload[1:] == bytes([1, 2, 3]) * SEGMENT_COUNT

    def test_colours_repeat_and_truncate(self):
        payload = part_color_payload([(10, 20, 30), (40, 50, 60)])
        assert payload[1:7] == bytes([10, 20, 30, 40, 50, 60])
        assert payload[1 + 3 * 19 :] == bytes([40, 50, 60])
        too_many = part_color_payload([(i, i, i) for i in range(30)])
        assert len(too_many) == 61

    def test_empty_colour_list_rejected(self):
        with pytest.raises(ValueError):
            part_color_payload([])

    def test_folded_checksum_end_around_carry(self):
        # sum = 510 folds to 255 (^ = 0x00); plain truncation would give 0x01.
        assert calculate_checksum_folded(b"\xff\xff") == 0x00
        assert ((~sum(b"\xff\xff")) & 0xFF) == 0x01

    def test_seq_packet_layout(self):
        frame = build_seq_packet(0x04, bytes([1, 2, 3]), 0xFF)
        assert frame[0] == 0x55
        assert frame[1] == 0x04
        assert frame[2] == 0xFF
        assert frame[3] == len(frame) == 8
        assert frame[-1] == calculate_checksum_folded(frame[:-1])

    def test_frames_with_default_mtu(self):
        frames = part_color_frames([(255, 0, 0)], mtu=23)
        # 61 payload bytes in chunks of 15 -> 15+15+15+15+1
        assert [len(frame) - 5 for frame in frames] == [15, 15, 15, 15, 1]
        assert [frame[2] for frame in frames] == [1, 2, 3, 4, 0xFF]
        assert all(frame[0] == 0x55 and frame[1] == 0x04 for frame in frames)
        assert all(frame[3] == len(frame) for frame in frames)
        assert all(
            frame[-1] == calculate_checksum_folded(frame[:-1]) for frame in frames
        )
        assert b"".join(frame[4:-1] for frame in frames) == part_color_payload(
            [(255, 0, 0)]
        )

    def test_single_frame_with_large_mtu(self):
        frames = part_color_frames([(255, 0, 0)], mtu=247)
        assert len(frames) == 1
        assert frames[0][2] == 0xFF
        assert len(frames[0]) == 5 + 61


class TestSegmentPresets:
    """Preset patterns exposed by the select entity."""

    def test_presets_have_20_segments(self):
        assert SEGMENT_OPTIONS[0] == SOLID_OPTION
        assert list(SEGMENT_PRESETS) == SEGMENT_OPTIONS[1:]
        for colors in SEGMENT_PRESETS.values():
            assert len(colors) == SEGMENT_COUNT
            assert all(len(rgb) == 3 for rgb in colors)

    def test_rainbow_is_a_hue_sweep(self):
        rainbow = SEGMENT_PRESETS["Rainbow"]
        assert rainbow[0] == (255, 0, 0)
        assert len(set(rainbow)) > 10
        assert rainbow[10] == (0, 255, 255)  # hue 180 deg

    def test_fill_repeats_short_list(self):
        assert fill_segment_colors([(1, 2, 3), (4, 5, 6)])[19] == (4, 5, 6)
        with pytest.raises(ValueError):
            fill_segment_colors([])


@pytest.fixture
def device_with_client():
    """MeRGBWDevice whose GATT client records every write."""
    dev = MeRGBWDevice(MagicMock(address=TEST_ADDRESS, name=TEST_NAME), device_type=2)
    client = MagicMock()
    client.is_connected = True
    client.mtu_size = 23
    client.write_gatt_char = AsyncMock()
    dev._client = client
    return dev, client


class TestDeviceSegmentCommand:
    """MeRGBWDevice.set_part_colors."""

    async def test_writes_all_frames_and_remembers_state(self, device_with_client):
        dev, client = device_with_client
        dev.state.scene = 26
        assert await dev.set_part_colors([(1, 2, 3)], "Rainbow") is True

        assert client.write_gatt_char.await_count == 5
        written = [call.args[1] for call in client.write_gatt_char.await_args_list]
        assert [frame[2] for frame in written] == [1, 2, 3, 4, 0xFF]
        assert dev.state.scene is None
        assert dev.state.segment_preset == "Rainbow"
        assert dev.state.segment_colors == [(1, 2, 3)]

    async def test_uses_negotiated_mtu(self, device_with_client):
        dev, client = device_with_client
        client.mtu_size = 247
        assert await dev.set_part_colors([(1, 2, 3)]) is True
        assert client.write_gatt_char.await_count == 1
        frame = client.write_gatt_char.await_args.args[1]
        assert frame[2] == 0xFF

    async def test_write_failure_keeps_state(self, device_with_client):
        dev, client = device_with_client
        client.write_gatt_char = AsyncMock(side_effect=OSError("boom"))
        assert await dev.set_part_colors([(1, 2, 3)], "RGB") is False
        assert dev.state.segment_colors is None
        assert dev.state.segment_preset is None

    async def test_not_connected(self):
        dev = MeRGBWDevice(MagicMock(address=TEST_ADDRESS, name=TEST_NAME))
        assert await dev.set_part_colors([(1, 2, 3)]) is False

    async def test_color_and_scene_leave_segment_mode(self, device_with_client):
        dev, _ = device_with_client
        dev._send_command = AsyncMock(return_value=b"")
        await dev.set_part_colors([(1, 2, 3)], "RGB")
        assert dev.state.segment_colors is not None
        await dev.set_color(10, 20, 30)
        assert dev.state.segment_colors is None
        assert dev.state.segment_preset is None
        await dev.set_part_colors([(1, 2, 3)], "RGB")
        await dev.set_scene(26, 50)
        assert dev.state.segment_colors is None


@pytest.fixture
def mock_device():
    dev = MagicMock(spec=MeRGBWDevice)
    dev.address = TEST_ADDRESS
    dev.name = TEST_NAME
    dev.state = DeviceState(device_type=TEST_DEVICE_TYPE)
    dev.is_connected = True
    dev.connect = AsyncMock(return_value=True)
    dev.sync_status = AsyncMock(return_value=True)
    dev.set_power = AsyncMock(return_value=True)
    dev.set_color = AsyncMock(return_value=True)
    dev.set_scene = AsyncMock(return_value=True)
    dev.set_scene_speed = AsyncMock(return_value=True)
    dev.set_part_colors = AsyncMock(return_value=True)
    dev.register_disconnect_callback = MagicMock()
    dev.register_available_callback = MagicMock()
    return dev


@pytest.fixture
def mock_entry():
    entry = MagicMock()
    entry.data = {
        "address": TEST_ADDRESS,
        "protocol": "mergbw",
        "name": TEST_NAME,
        "device_type": TEST_DEVICE_TYPE,
        "model": TEST_MODEL,
    }
    entry.options = {}
    entry.entry_id = "test_entry"
    return entry


class TestSegmentSelect:
    """MeRGBWSegmentSelect entity."""

    async def test_default_option_is_solid(self, mock_device, mock_entry):
        select = MeRGBWSegmentSelect(mock_device, mock_entry)
        assert select.current_option == SOLID_OPTION
        assert select.options == SEGMENT_OPTIONS

    async def test_select_preset_sends_colours(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        select = MeRGBWSegmentSelect(mock_device, mock_entry)
        select.hass = hass
        select.async_write_ha_state = MagicMock()

        async def _set(colors, preset=None):
            mock_device.state.segment_colors = list(colors)
            mock_device.state.segment_preset = preset
            return True

        mock_device.set_part_colors = AsyncMock(side_effect=_set)

        await select.async_select_option("Rainbow")

        mock_device.set_part_colors.assert_awaited_once_with(
            SEGMENT_PRESETS["Rainbow"], "Rainbow"
        )
        assert select.current_option == "Rainbow"

    async def test_select_solid_sends_current_colour(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        mock_device.state.segment_colors = SEGMENT_PRESETS["RGB"]
        mock_device.state.segment_preset = "RGB"
        mock_device.state.red = 10
        mock_device.state.green = 20
        mock_device.state.blue = 30
        select = MeRGBWSegmentSelect(mock_device, mock_entry)
        select.hass = hass
        select.async_write_ha_state = MagicMock()

        async def _set_color(r, g, b):
            mock_device.state.segment_colors = None
            mock_device.state.segment_preset = None
            return True

        mock_device.set_color = AsyncMock(side_effect=_set_color)

        await select.async_select_option(SOLID_OPTION)

        mock_device.set_color.assert_awaited_once_with(10, 20, 30)
        mock_device.set_part_colors.assert_not_awaited()
        assert select.current_option == SOLID_OPTION

    async def test_unknown_option_raises(self, hass: HomeAssistant, mock_device, mock_entry):
        select = MeRGBWSegmentSelect(mock_device, mock_entry)
        select.hass = hass
        with pytest.raises(HomeAssistantError):
            await select.async_select_option("Disco")

    async def test_command_failure_raises(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        mock_device.set_part_colors = AsyncMock(return_value=False)
        select = MeRGBWSegmentSelect(mock_device, mock_entry)
        select.hass = hass
        with pytest.raises(HomeAssistantError):
            await select.async_select_option("RGB")

    async def test_custom_colours_show_no_preset(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        mock_device.state.segment_colors = [(1, 2, 3)] * SEGMENT_COUNT
        select = MeRGBWSegmentSelect(mock_device, mock_entry)
        select.hass = hass
        assert select.current_option is None

    async def test_restores_selected_pattern(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        select = MeRGBWSegmentSelect(mock_device, mock_entry)
        select.hass = hass
        last = State(entity_id="select.test", state="Seven colors")
        with patch.object(select, "async_get_last_state", return_value=last):
            await select.async_added_to_hass()
        assert mock_device.state.segment_preset == "Seven colors"
        assert mock_device.state.segment_colors == SEGMENT_PRESETS["Seven colors"]
        assert mock_device.state.scene is None


class TestSegmentRestoreOnReconnect:
    """Light re-applies the remembered pattern after a controller reset."""

    @staticmethod
    def _wire(mock_device):
        async def _connect() -> bool:
            mock_device.is_connected = True
            return True

        async def _sync() -> bool:
            mock_device.state.power = True
            return True

        mock_device.connect = AsyncMock(side_effect=_connect)
        mock_device.sync_status = AsyncMock(side_effect=_sync)

    async def test_pattern_reapplied_after_reconnect(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        mock_entry.options = {CONF_RESTORE_SCENE: True}
        light = MeRGBWLight(mock_device, mock_entry)
        light.hass = hass
        light.async_write_ha_state = MagicMock()
        light._connected = True
        mock_device.is_connected = False
        mock_device.state.power = True  # Home Assistant last saw the strip ON
        mock_device.state.segment_colors = list(SEGMENT_PRESETS["Rainbow"])
        mock_device.state.segment_preset = "Rainbow"
        self._wire(mock_device)

        light._handle_disconnect()
        async_fire_time_changed(
            hass, dt_util.utcnow() + timedelta(seconds=RECONNECT_DELAYS[0] + 0.5)
        )
        await hass.async_block_till_done()

        mock_device.set_part_colors.assert_awaited_once_with(
            SEGMENT_PRESETS["Rainbow"], "Rainbow"
        )
        assert light.is_on is True

    async def test_pattern_not_reapplied_without_option(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        mock_entry.options = {}
        light = MeRGBWLight(mock_device, mock_entry)
        light.hass = hass
        light.async_write_ha_state = MagicMock()
        light._connected = True
        mock_device.is_connected = False
        mock_device.state.power = False
        mock_device.state.segment_colors = list(SEGMENT_PRESETS["Rainbow"])
        mock_device.state.segment_preset = "Rainbow"
        self._wire(mock_device)

        light._handle_disconnect()
        async_fire_time_changed(
            hass, dt_util.utcnow() + timedelta(seconds=RECONNECT_DELAYS[0] + 0.5)
        )
        await hass.async_block_till_done()

        mock_device.set_part_colors.assert_not_awaited()

    async def test_light_reports_segment_pattern_attribute(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        mock_device.state.segment_colors = [(1, 2, 3)] * SEGMENT_COUNT
        mock_device.state.segment_preset = None
        light = MeRGBWLight(mock_device, mock_entry)
        assert light.extra_state_attributes["segment_pattern"] == "custom"
        mock_device.state.segment_preset = "RGB"
        assert light.extra_state_attributes["segment_pattern"] == "RGB"
        mock_device.state.segment_colors = None
        mock_device.state.segment_preset = None
        assert light.extra_state_attributes["segment_pattern"] is None


class TestSegmentServiceSchema:
    """Parser for the set_segment_colors service payload."""

    def test_accepts_hex_and_triples(self):
        from custom_components.ble_led_strips import SERVICE_SET_SEGMENT_COLORS_SCHEMA

        data = SERVICE_SET_SEGMENT_COLORS_SCHEMA(
            {
                "entity_id": ["light.led_strip"],
                "colors": ["#ff0000", "0f0", [1, 2, 3]],
            }
        )
        assert data["colors"] == [(255, 0, 0), (0, 255, 0), (1, 2, 3)]

    def test_rejects_bad_input(self):
        import voluptuous as vol

        from custom_components.ble_led_strips import SERVICE_SET_SEGMENT_COLORS_SCHEMA

        with pytest.raises(vol.Invalid):
            SERVICE_SET_SEGMENT_COLORS_SCHEMA(
                {"entity_id": ["light.led_strip"], "colors": ["#12345"]}
            )
        with pytest.raises(vol.Invalid):
            SERVICE_SET_SEGMENT_COLORS_SCHEMA(
                {"entity_id": ["light.led_strip"], "colors": [[300, 0, 0]]}
            )
        with pytest.raises(vol.Invalid):
            SERVICE_SET_SEGMENT_COLORS_SCHEMA(
                {"entity_id": ["light.led_strip"], "colors": ["#ffffff"] * 21}
            )
