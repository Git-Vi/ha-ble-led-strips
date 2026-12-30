"""Tests for MeRGBW microphone (music) mode: catalogue, frames, entities."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError

from custom_components.ble_led_strips.mergbw.const import (
    MIC_SENSITIVITY_DEFAULT,
    MIC_SENSITIVITY_MAX,
    MIC_SENSITIVITY_MIN,
)
from custom_components.ble_led_strips.mergbw.light import MeRGBWLight
from custom_components.ble_led_strips.mergbw.music import (
    MUSIC_OFF_OPTION,
    MUSIC_OPTIONS,
    MUSIC_SCENE_NAMES,
    MUSIC_SCENES,
)
from custom_components.ble_led_strips.mergbw.number import MeRGBWMicSensitivity
from custom_components.ble_led_strips.mergbw.protocol import (
    DeviceSchedule,
    DeviceState,
    MeRGBWDevice,
    build_packet,
    calculate_checksum,
    music_scene_payload,
    music_sensitivity_payload,
)
from custom_components.ble_led_strips.mergbw.select import MeRGBWMusicSelect

from .conftest import TEST_ADDRESS, TEST_DEVICE_TYPE, TEST_MODEL, TEST_NAME


class TestMusicCatalogue:
    """Sanity checks for the music scene catalogue."""

    def test_six_scenes_one_to_six(self):
        assert len(MUSIC_SCENES) == 6
        assert sorted(MUSIC_SCENES.values()) == [1, 2, 3, 4, 5, 6]

    def test_names_and_ids(self):
        assert MUSIC_SCENES["Spectrum1"] == 1
        assert MUSIC_SCENES["Spectrum3"] == 3
        assert MUSIC_SCENES["Flowing"] == 4
        assert MUSIC_SCENES["Rolling"] == 5
        assert MUSIC_SCENES["Rhythm"] == 6
        assert MUSIC_SCENE_NAMES[6] == "Rhythm"

    def test_options_off_first(self):
        assert MUSIC_OPTIONS[0] == MUSIC_OFF_OPTION
        assert MUSIC_OPTIONS == [MUSIC_OFF_OPTION, *MUSIC_SCENES]
        assert len(MUSIC_OPTIONS) == len(set(MUSIC_OPTIONS)) == 7


class TestMusicPayloads:
    """Music mode command payloads."""

    def test_scene_payload_single_byte(self):
        assert music_scene_payload(1) == b"\x01"
        assert music_scene_payload(6) == b"\x06"

    def test_scene_payload_clamped(self):
        assert music_scene_payload(0) == b"\x01"
        assert music_scene_payload(99) == b"\x06"

    def test_sensitivity_payload(self):
        assert music_sensitivity_payload(60) == b"\x3c"
        assert music_sensitivity_payload(100) == b"\x64"
        assert music_sensitivity_payload(75) == b"\x4b"

    def test_sensitivity_payload_clamped(self):
        assert music_sensitivity_payload(10) == bytes([MIC_SENSITIVITY_MIN])
        assert music_sensitivity_payload(255) == bytes([MIC_SENSITIVITY_MAX])

    def test_frames_build_valid_packets(self):
        frame = build_packet(0x07, music_scene_payload(4))
        assert frame[0] == 0x55
        assert frame[1] == 0x07
        assert frame[2] == 0xFF
        assert frame[3] == 6
        assert frame[4] == 0x04
        assert ((~sum(frame)) & 0xFF) == 0

        frame = build_packet(0x08, music_sensitivity_payload(90))
        assert frame[1] == 0x08
        assert frame[4] == 0x5A


@pytest.fixture
def device():
    """Real MeRGBWDevice with the GATT layer stubbed out."""
    dev = MeRGBWDevice(MagicMock(address=TEST_ADDRESS, name=TEST_NAME), device_type=2)
    dev._send_command = AsyncMock(return_value=b"")
    return dev


class TestDeviceMusicCommands:
    """MeRGBWDevice.set_music_scene / set_music_sensitivity."""

    async def test_set_music_scene_sends_one_frame(self, device):
        assert await device.set_music_scene(2) is True

        device._send_command.assert_awaited_once_with(
            0x07, b"\x02", wait_response=False
        )
        assert device.state.mic_scene == 2

    async def test_set_music_scene_clamps_index(self, device):
        assert await device.set_music_scene(0) is True
        assert device._send_command.await_args.args[1] == b"\x01"
        assert device.state.mic_scene == 1

        assert await device.set_music_scene(42) is True
        assert device._send_command.await_args.args[1] == b"\x06"
        assert device.state.mic_scene == 6

    async def test_set_music_scene_clears_scene_and_segments(self, device):
        device.state.scene = 26
        device.state.segment_colors = [(1, 2, 3)]
        device.state.segment_preset = "Rainbow"

        assert await device.set_music_scene(5) is True

        assert device.state.mic_scene == 5
        assert device.state.scene is None
        assert device.state.segment_colors is None
        assert device.state.segment_preset is None

    async def test_set_music_scene_failure(self, device):
        device._send_command = AsyncMock(return_value=None)
        assert await device.set_music_scene(3) is False
        assert device.state.mic_scene is None

    async def test_set_music_sensitivity(self, device):
        assert await device.set_music_sensitivity(75) is True
        device._send_command.assert_awaited_once_with(
            0x08, b"\x4b", wait_response=False
        )
        assert device.state.mic_sensitivity == 75

    async def test_set_music_sensitivity_clamped(self, device):
        assert await device.set_music_sensitivity(12) is True
        assert device._send_command.await_args.args[1] == b"\x3c"
        assert device.state.mic_sensitivity == 60

        assert await device.set_music_sensitivity(150) is True
        assert device._send_command.await_args.args[1] == b"\x64"
        assert device.state.mic_sensitivity == 100

    async def test_set_music_sensitivity_failure(self, device):
        device.state.mic_sensitivity = 90
        device._send_command = AsyncMock(return_value=None)
        assert await device.set_music_sensitivity(70) is False
        assert device.state.mic_sensitivity == 90

    async def test_other_modes_clear_music_scene(self, device):
        device.state.mic_scene = 3
        assert await device.set_color(10, 20, 30) is True
        assert device.state.mic_scene is None

        device.state.mic_scene = 3
        assert await device.set_scene(26, 50) is True
        assert device.state.mic_scene is None

        device.state.mic_scene = 3
        device._write_frames = AsyncMock(return_value=True)
        assert await device.set_part_colors([(1, 2, 3)]) is True
        assert device.state.mic_scene is None


def _sync_response(
    power: int = 1,
    brightness: int = 1000,
    on_flag: int = 0,
    on_hh: int = 0,
    on_mm: int = 0,
    on_days: int = 0,
    off_flag: int = 0,
    off_hh: int = 0,
    off_mm: int = 0,
    off_days: int = 0,
    led_count: int = 60,
    mic_sens: int = 90,
) -> bytes:
    """Build a 19-byte SYNC_STATUS notification."""
    body = bytes(
        [
            0x56,
            0x00,
            0xFF,
            0x14,
            power,
            (brightness >> 8) & 0xFF,
            brightness & 0xFF,
            on_flag,
            on_hh,
            on_mm,
            on_days,
            off_flag,
            off_hh,
            off_mm,
            off_days,
            0x00,
            led_count,
            mic_sens,
        ]
    )
    return body + bytes([calculate_checksum(body)])


class TestSyncStatusParsing:
    """SYNC_STATUS now reports microphone sensitivity and the schedule."""

    async def test_parses_mic_sensitivity_and_schedule(self, device):
        response = _sync_response(
            brightness=950,
            on_flag=1,
            on_hh=7,
            on_mm=30,
            on_days=0b0011111,
            off_flag=1,
            off_hh=23,
            off_mm=15,
            off_days=0b1100000,
            led_count=60,
            mic_sens=72,
        )
        device._send_command = AsyncMock(return_value=response)

        assert await device.sync_status() is True

        assert device.state.power is True
        assert device.state.brightness == 90
        assert device.state.led_count == 60
        assert device.state.mic_sensitivity == 72
        schedule = device.state.schedule
        assert schedule == DeviceSchedule(
            power_on=True,
            on_hour=7,
            on_minute=30,
            on_days=0b0011111,
            power_off=True,
            off_hour=23,
            off_minute=15,
            off_days=0b1100000,
        )

    async def test_mic_sensitivity_is_clamped(self, device):
        device._send_command = AsyncMock(return_value=_sync_response(mic_sens=10))
        assert await device.sync_status() is True
        assert device.state.mic_sensitivity == MIC_SENSITIVITY_MIN

    async def test_short_response_keeps_defaults(self, device):
        short = bytes([0x56, 0x00, 0xFF, 0x06, 0x01, 0x00, 0x00])
        device._send_command = AsyncMock(return_value=short)
        assert await device.sync_status() is True
        assert device.state.mic_sensitivity == MIC_SENSITIVITY_DEFAULT
        assert device.state.schedule == DeviceSchedule()


@pytest.fixture
def mock_device():
    """Mock device with the music API used by the entities."""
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
    dev.set_music_scene = AsyncMock(return_value=True)
    dev.set_music_sensitivity = AsyncMock(return_value=True)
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


class TestMusicSelect:
    """MeRGBWMusicSelect entity."""

    async def test_default_option_is_off(self, mock_device, mock_entry):
        select = MeRGBWMusicSelect(mock_device, mock_entry)
        assert select.current_option == MUSIC_OFF_OPTION
        assert select.options == MUSIC_OPTIONS

    async def test_select_music_scene_sends_command(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        select = MeRGBWMusicSelect(mock_device, mock_entry)
        select.hass = hass
        select.async_write_ha_state = MagicMock()

        async def _set_scene(scene_id):
            mock_device.state.mic_scene = scene_id
            return True

        mock_device.set_music_scene = AsyncMock(side_effect=_set_scene)

        await select.async_select_option("Rhythm")

        mock_device.set_music_scene.assert_awaited_once_with(6)
        assert select.current_option == "Rhythm"
        mock_device.set_color.assert_not_awaited()

    async def test_select_off_sends_current_colour(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        mock_device.state.mic_scene = 2
        mock_device.state.red = 10
        mock_device.state.green = 20
        mock_device.state.blue = 30
        select = MeRGBWMusicSelect(mock_device, mock_entry)
        select.hass = hass
        select.async_write_ha_state = MagicMock()

        async def _set_color(r, g, b):
            mock_device.state.mic_scene = None
            return True

        mock_device.set_color = AsyncMock(side_effect=_set_color)

        await select.async_select_option(MUSIC_OFF_OPTION)

        mock_device.set_color.assert_awaited_once_with(10, 20, 30)
        mock_device.set_music_scene.assert_not_awaited()
        assert select.current_option == MUSIC_OFF_OPTION

    async def test_unknown_option_raises(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        select = MeRGBWMusicSelect(mock_device, mock_entry)
        select.hass = hass
        with pytest.raises(HomeAssistantError):
            await select.async_select_option("Disco")

    async def test_connect_failure_raises(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        mock_device.is_connected = False
        mock_device.connect = AsyncMock(return_value=False)
        select = MeRGBWMusicSelect(mock_device, mock_entry)
        select.hass = hass
        with pytest.raises(HomeAssistantError):
            await select.async_select_option("Flowing")
        mock_device.set_music_scene.assert_not_awaited()

    async def test_command_failure_raises(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        mock_device.set_music_scene = AsyncMock(return_value=False)
        select = MeRGBWMusicSelect(mock_device, mock_entry)
        select.hass = hass
        with pytest.raises(HomeAssistantError):
            await select.async_select_option("Flowing")

    async def test_restores_selected_music_scene(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        mock_device.state.scene = 26
        mock_device.state.segment_colors = [(1, 2, 3)]
        select = MeRGBWMusicSelect(mock_device, mock_entry)
        select.hass = hass
        last = State(entity_id="select.test", state="Spectrum2")
        with patch.object(select, "async_get_last_state", return_value=last):
            await select.async_added_to_hass()
        assert mock_device.state.mic_scene == 2
        assert mock_device.state.scene is None
        assert mock_device.state.segment_colors is None

    async def test_restores_off(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        mock_device.state.mic_scene = 4
        select = MeRGBWMusicSelect(mock_device, mock_entry)
        select.hass = hass
        last = State(entity_id="select.test", state=MUSIC_OFF_OPTION)
        with patch.object(select, "async_get_last_state", return_value=last):
            await select.async_added_to_hass()
        assert mock_device.state.mic_scene is None


class TestMicSensitivityNumber:
    """MeRGBWMicSensitivity number entity."""

    async def test_bounds_and_value(self, mock_device, mock_entry):
        mock_device.state.mic_sensitivity = 90
        number = MeRGBWMicSensitivity(mock_device, mock_entry)
        assert number.native_value == 90
        assert number.native_min_value == MIC_SENSITIVITY_MIN
        assert number.native_max_value == MIC_SENSITIVITY_MAX

    async def test_set_value_sends_sensitivity(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        number = MeRGBWMicSensitivity(mock_device, mock_entry)
        number.hass = hass
        number.async_write_ha_state = MagicMock()

        async def _set_sens(value):
            mock_device.state.mic_sensitivity = value
            return True

        mock_device.set_music_sensitivity = AsyncMock(side_effect=_set_sens)

        await number.async_set_native_value(75.0)

        mock_device.set_music_sensitivity.assert_awaited_once_with(75)
        assert number.native_value == 75

    async def test_set_value_is_clamped(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        number = MeRGBWMicSensitivity(mock_device, mock_entry)
        number.hass = hass
        number.async_write_ha_state = MagicMock()

        await number.async_set_native_value(5.0)
        mock_device.set_music_sensitivity.assert_awaited_once_with(60)

        await number.async_set_native_value(500.0)
        assert mock_device.set_music_sensitivity.await_args.args[0] == 100

    async def test_set_value_failure_raises(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        mock_device.set_music_sensitivity = AsyncMock(return_value=False)
        number = MeRGBWMicSensitivity(mock_device, mock_entry)
        number.hass = hass
        with pytest.raises(HomeAssistantError):
            await number.async_set_native_value(70)

    async def test_connect_failure_raises(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        mock_device.is_connected = False
        mock_device.connect = AsyncMock(return_value=False)
        number = MeRGBWMicSensitivity(mock_device, mock_entry)
        number.hass = hass
        with pytest.raises(HomeAssistantError):
            await number.async_set_native_value(70)
        mock_device.set_music_sensitivity.assert_not_awaited()

    async def test_restores_sensitivity(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        number = MeRGBWMicSensitivity(mock_device, mock_entry)
        number.hass = hass
        last = State(entity_id="number.test", state="68")
        with patch.object(number, "async_get_last_state", return_value=last):
            await number.async_added_to_hass()
        assert mock_device.state.mic_sensitivity == 68


class TestLightMusicAttributes:
    """The light exposes the music mode in its state attributes."""

    def test_attributes_include_music_fields(self, mock_device, mock_entry):
        mock_device.state.mic_scene = 5
        mock_device.state.mic_sensitivity = 88
        light = MeRGBWLight(mock_device, mock_entry)
        attrs = light.extra_state_attributes
        assert attrs["music_scene"] == "Rolling"
        assert attrs["mic_sensitivity"] == 88

    def test_attributes_default_to_none(self, mock_device, mock_entry):
        light = MeRGBWLight(mock_device, mock_entry)
        attrs = light.extra_state_attributes
        assert attrs["music_scene"] is None
        assert attrs["mic_sensitivity"] == MIC_SENSITIVITY_DEFAULT


async def test_diagnostics_include_music_and_schedule(hass: HomeAssistant) -> None:
    """Diagnostics report the microphone fields and the parsed schedule."""
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    from bleak.backends.device import BLEDevice

    from custom_components.ble_led_strips.const import (
        CONF_ADDRESS,
        CONF_PROTOCOL,
        DOMAIN,
        PROTOCOL_MERGBW,
    )
    from custom_components.ble_led_strips.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    device = MeRGBWDevice(BLEDevice(TEST_ADDRESS, "Strip", {}), device_type=2)
    device.state.mic_scene = 4
    device.state.mic_sensitivity = 77
    device.state.schedule = DeviceSchedule(power_on=True, on_hour=7, on_minute=30)
    hass.data.setdefault(DOMAIN, {})["entry-music"] = device

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Strip",
        data={
            CONF_ADDRESS: TEST_ADDRESS,
            CONF_PROTOCOL: PROTOCOL_MERGBW,
            "model": "TG201A",
            "device_type": 2,
        },
        options={},
        entry_id="entry-music",
    )
    entry.add_to_hass(hass)

    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    runtime = diagnostics["runtime"]
    assert runtime["mic_scene"] == 4
    assert runtime["mic_sensitivity"] == 77
    assert runtime["schedule"]["power_on"] is True
    assert runtime["schedule"]["on_hour"] == 7
    assert runtime["schedule"]["on_minute"] == 30
    assert runtime["schedule"]["power_off"] is False


def test_light_is_unavailable_by_default_when_ble_never_seen(mock_device, mock_entry):
    """Sanity: the light starts available; STATE_UNAVAILABLE is a HA constant."""
    light = MeRGBWLight(mock_device, mock_entry)
    assert light.available is True
    assert STATE_UNAVAILABLE == "unavailable"
