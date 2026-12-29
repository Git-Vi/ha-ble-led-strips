"""Tests for MeRGBW scenes: catalogue, protocol frames, select/number entities."""
from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from homeassistant.exceptions import HomeAssistantError
from homeassistant.core import HomeAssistant, State
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.ble_led_strips.const import (
    CONF_RESTORE_OFF_AFTER_RESET,
    CONF_RESTORE_SCENE,
)
from custom_components.ble_led_strips.mergbw.const import (
    DOMAIN,
    RECONNECT_DELAYS,
)
from custom_components.ble_led_strips.mergbw.light import (
    MeRGBWLight,
    state_updated_signal,
)
from custom_components.ble_led_strips.mergbw.number import MeRGBWSceneSpeed
from custom_components.ble_led_strips.mergbw.protocol import (
    DeviceState,
    MeRGBWDevice,
    scene_payload,
    scene_speed_payload,
)
from custom_components.ble_led_strips.mergbw.scenes import (
    OPTIONS,
    SCENE_NAMES,
    SCENES,
    SOLID_OPTION,
)
from custom_components.ble_led_strips.mergbw.select import MeRGBWSceneSelect

from .conftest import TEST_ADDRESS, TEST_DEVICE_TYPE, TEST_MODEL, TEST_NAME


class TestSceneCatalogue:
    """Sanity checks for the TG201A scene catalogue."""

    def test_counts_and_ids(self):
        """109 scenes, ids 1-75 and 84-117 (76-83 missing in the firmware)."""
        assert len(SCENES) == 109
        assert sorted(SCENES.values()) == [*range(1, 76), *range(84, 118)]

    def test_unique_labels_within_select_limit(self):
        """Every option is unique and fits a select option."""
        assert len(OPTIONS) == len(set(OPTIONS)) == 110
        assert all(0 < len(option) <= 255 for option in OPTIONS)

    def test_solid_option_is_first(self):
        assert OPTIONS[0] == SOLID_OPTION
        assert SOLID_OPTION not in SCENES

    def test_well_known_scenes(self):
        assert SCENES["Cycle"] == 1
        assert SCENES["Seven-color chase"] == 23
        assert SCENES["Seven-color drift"] == 26  # classic "Rainbow"
        assert SCENES["Seven-color run"] == 91
        assert SCENE_NAMES[26] == "Seven-color drift"


class TestScenePayloads:
    """Scene command payloads."""

    def test_scene_payload_uint16_be(self):
        assert scene_payload(26) == b"\x00\x1a"
        assert scene_payload(117) == b"\x00\x75"

    def test_scene_payload_clamped(self):
        assert scene_payload(300) == b"\x00\xff"

    def test_speed_payload_is_inverted(self):
        assert scene_speed_payload(50) == b"\x32"
        assert scene_speed_payload(100) == b"\x00"
        assert scene_speed_payload(0) == b"\x64"

    def test_speed_payload_clamped(self):
        assert scene_speed_payload(-10) == b"\x64"
        assert scene_speed_payload(300) == b"\x00"


@pytest.fixture
def device():
    """Real MeRGBWDevice with the GATT layer stubbed out."""
    dev = MeRGBWDevice(MagicMock(address=TEST_ADDRESS, name=TEST_NAME), device_type=2)
    dev._send_command = AsyncMock(return_value=b"")
    return dev


class TestDeviceSceneCommands:
    """MeRGBWDevice.set_scene / set_scene_speed."""

    async def test_set_scene_sends_mode_then_speed(self, device):
        assert await device.set_scene(26, 80) is True

        assert device._send_command.await_count == 2
        first, second = device._send_command.await_args_list
        assert first.args[0] == 0x06
        assert first.args[1] == b"\x00\x1a"
        assert first.kwargs == {"wait_response": False}
        assert second.args[0] == 0x0F
        assert second.args[1] == bytes([100 - 80])
        assert device.state.scene == 26
        assert device.state.speed == 80

    async def test_set_scene_uses_remembered_speed(self, device):
        device.state.speed = 65
        assert await device.set_scene(23) is True
        second = device._send_command.await_args_list[1]
        assert second.args[1] == bytes([35])
        assert device.state.speed == 65

    async def test_set_scene_failure(self, device):
        device._send_command = AsyncMock(return_value=None)
        assert await device.set_scene(26) is False
        assert device.state.scene is None

    async def test_set_scene_speed_failure(self, device):
        device._send_command = AsyncMock(return_value=None)
        assert await device.set_scene_speed(70) is False
        assert device.state.speed == 50

    async def test_color_clears_scene(self, device):
        device.state.scene = 26
        assert await device.set_color(10, 20, 30) is True
        assert device.state.scene is None


@pytest.fixture
def mock_device():
    """Mock device with the scene API used by the entities."""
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


class TestSceneSelect:
    """MeRGBWSceneSelect entity."""

    async def test_default_option_is_solid(self, mock_device, mock_entry):
        select = MeRGBWSceneSelect(mock_device, mock_entry)
        assert select.current_option == SOLID_OPTION
        assert select.options == OPTIONS

    async def test_select_scene_sends_command_and_updates(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        select = MeRGBWSceneSelect(mock_device, mock_entry)
        select.hass = hass
        select.async_write_ha_state = MagicMock()
        mock_device.state.speed = 70

        async def _set_scene(scene_id, speed=None):
            mock_device.state.scene = scene_id
            return True

        mock_device.set_scene = AsyncMock(side_effect=_set_scene)

        await select.async_select_option("Seven-color drift")

        mock_device.set_scene.assert_awaited_once_with(26, 70)
        assert select.current_option == "Seven-color drift"

    async def test_select_solid_color_sends_current_color(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        mock_device.state.scene = 26
        mock_device.state.red = 10
        mock_device.state.green = 20
        mock_device.state.blue = 30
        select = MeRGBWSceneSelect(mock_device, mock_entry)
        select.hass = hass
        select.async_write_ha_state = MagicMock()

        async def _set_color(r, g, b):
            mock_device.state.scene = None
            return True

        mock_device.set_color = AsyncMock(side_effect=_set_color)

        await select.async_select_option(SOLID_OPTION)

        mock_device.set_color.assert_awaited_once_with(10, 20, 30)
        mock_device.set_scene.assert_not_awaited()
        assert select.current_option == SOLID_OPTION

    async def test_unknown_option_raises(self, hass: HomeAssistant, mock_device, mock_entry):
        select = MeRGBWSceneSelect(mock_device, mock_entry)
        select.hass = hass
        with pytest.raises(HomeAssistantError):
            await select.async_select_option("No such scene")

    async def test_connect_failure_raises(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        mock_device.is_connected = False
        mock_device.connect = AsyncMock(return_value=False)
        select = MeRGBWSceneSelect(mock_device, mock_entry)
        select.hass = hass
        with pytest.raises(HomeAssistantError):
            await select.async_select_option("Cycle")
        mock_device.set_scene.assert_not_awaited()

    async def test_restores_selected_scene(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        select = MeRGBWSceneSelect(mock_device, mock_entry)
        select.hass = hass
        last = State(entity_id="select.test", state="Seven-color chase")
        with patch.object(select, "async_get_last_state", return_value=last):
            await select.async_added_to_hass()
        assert mock_device.state.scene == 23

    async def test_restore_does_not_reapply_on_startup(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        """restore_scene is driven by the light on a dropped link, not on startup."""
        mock_entry.options = {CONF_RESTORE_SCENE: True}
        light = MagicMock()
        light.async_ensure_connected = AsyncMock()
        hass.data.setdefault("ble_led_strips", {})["_mergbw_lights"] = {
            mock_entry.entry_id: light
        }
        try:
            select = MeRGBWSceneSelect(mock_device, mock_entry)
            select.hass = hass
            last = State(entity_id="select.test", state="Seven-color drift")
            with patch.object(select, "async_get_last_state", return_value=last):
                await select.async_added_to_hass()
            await hass.async_block_till_done()
            light.async_ensure_connected.assert_not_awaited()
        finally:
            hass.data["ble_led_strips"].pop("_mergbw_lights", None)


class TestSceneSpeed:
    """MeRGBWSceneSpeed number entity."""

    async def test_native_value_reads_device_state(self, mock_device, mock_entry):
        mock_device.state.speed = 35
        number = MeRGBWSceneSpeed(mock_device, mock_entry)
        assert number.native_value == 35
        assert number.native_min_value == 0
        assert number.native_max_value == 100

    async def test_set_value_sends_speed(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        number = MeRGBWSceneSpeed(mock_device, mock_entry)
        number.hass = hass
        number.async_write_ha_state = MagicMock()

        async def _set_speed(speed):
            mock_device.state.speed = speed
            return True

        mock_device.set_scene_speed = AsyncMock(side_effect=_set_speed)

        await number.async_set_native_value(72.0)

        mock_device.set_scene_speed.assert_awaited_once_with(72)
        assert number.native_value == 72

    async def test_set_value_failure_raises(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        mock_device.set_scene_speed = AsyncMock(return_value=False)
        number = MeRGBWSceneSpeed(mock_device, mock_entry)
        number.hass = hass
        with pytest.raises(HomeAssistantError):
            await number.async_set_native_value(40)

    async def test_restores_speed(self, hass: HomeAssistant, mock_device, mock_entry):
        number = MeRGBWSceneSpeed(mock_device, mock_entry)
        number.hass = hass
        last = State(entity_id="number.test", state="70")
        with patch.object(number, "async_get_last_state", return_value=last):
            await number.async_added_to_hass()
        assert mock_device.state.speed == 70

    async def test_restore_clamps_speed(self, hass: HomeAssistant, mock_device, mock_entry):
        number = MeRGBWSceneSpeed(mock_device, mock_entry)
        number.hass = hass
        last = State(entity_id="number.test", state="250")
        with patch.object(number, "async_get_last_state", return_value=last):
            await number.async_added_to_hass()
        assert mock_device.state.speed == 100


class TestRestoreSceneOnReconnect:
    """Light re-applies the remembered scene after a controller reset."""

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

    async def test_scene_reapplied_after_reconnect(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        mock_entry.options = {CONF_RESTORE_SCENE: True}
        light = MeRGBWLight(mock_device, mock_entry)
        light.hass = hass
        light.async_write_ha_state = MagicMock()
        light._connected = True
        mock_device.is_connected = False
        mock_device.state.power = True  # Home Assistant last saw the strip ON
        mock_device.state.scene = 26
        mock_device.state.speed = 66
        self._wire(mock_device)

        light._handle_disconnect()
        async_fire_time_changed(
            hass, dt_util.utcnow() + timedelta(seconds=RECONNECT_DELAYS[0] + 0.5)
        )
        await hass.async_block_till_done()

        mock_device.set_scene.assert_awaited_once_with(26, 66)
        assert light.is_on is True

    async def test_scene_not_reapplied_without_option(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        mock_entry.options = {}
        light = MeRGBWLight(mock_device, mock_entry)
        light.hass = hass
        light.async_write_ha_state = MagicMock()
        light._connected = True
        mock_device.is_connected = False
        mock_device.state.power = False
        mock_device.state.scene = 26
        self._wire(mock_device)

        light._handle_disconnect()
        async_fire_time_changed(
            hass, dt_util.utcnow() + timedelta(seconds=RECONNECT_DELAYS[0] + 0.5)
        )
        await hass.async_block_till_done()

        mock_device.set_scene.assert_not_awaited()

    async def test_scene_not_reapplied_when_strip_kept_off(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        mock_entry.options = {
            CONF_RESTORE_SCENE: True,
            CONF_RESTORE_OFF_AFTER_RESET: True,
        }
        light = MeRGBWLight(mock_device, mock_entry)
        light.hass = hass
        light.async_write_ha_state = MagicMock()
        light._connected = True
        mock_device.is_connected = False
        mock_device.state.power = False
        mock_device.state.scene = 26
        self._wire(mock_device)

        async def _set_power(on: bool) -> bool:
            mock_device.state.power = on
            return True

        mock_device.set_power = AsyncMock(side_effect=_set_power)

        light._handle_disconnect()
        async_fire_time_changed(
            hass, dt_util.utcnow() + timedelta(seconds=RECONNECT_DELAYS[0] + 0.5)
        )
        await hass.async_block_till_done()

        mock_device.set_power.assert_awaited_once_with(False)
        mock_device.set_scene.assert_not_awaited()

    async def test_scene_not_reapplied_on_plain_connect(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        """An ordinary (re)connect without a dropped link leaves the controller."""
        mock_entry.options = {CONF_RESTORE_SCENE: True}
        light = MeRGBWLight(mock_device, mock_entry)
        light.hass = hass
        light.async_write_ha_state = MagicMock()
        mock_device.is_connected = False
        mock_device.state.power = True
        mock_device.state.scene = 23
        self._wire(mock_device)
        mock_device.sync_status = AsyncMock(return_value=True)

        assert await light._ensure_connected() is True

        mock_device.set_scene.assert_not_awaited()

    async def test_scene_not_reapplied_when_ha_knew_strip_off(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        """HA remembered OFF: a reset into ON is reported, not re-scened."""
        mock_entry.options = {CONF_RESTORE_SCENE: True}
        light = MeRGBWLight(mock_device, mock_entry)
        light.hass = hass
        light.async_write_ha_state = MagicMock()
        light._connected = True
        mock_device.is_connected = False
        mock_device.state.power = False  # HA last knew the strip as OFF
        mock_device.state.scene = 26
        self._wire(mock_device)

        light._handle_disconnect()
        async_fire_time_changed(
            hass, dt_util.utcnow() + timedelta(seconds=RECONNECT_DELAYS[0] + 0.5)
        )
        await hass.async_block_till_done()

        mock_device.set_scene.assert_not_awaited()
        assert light.is_on is True


class TestStateSignal:
    """Dispatcher signal emitted after state changes."""

    async def test_turn_on_broadcasts_signal(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        light = MeRGBWLight(mock_device, mock_entry)
        light.hass = hass
        light.async_write_ha_state = MagicMock()
        mock_device.is_connected = True
        mock_device.turn_on = AsyncMock(return_value=True)
        received = []

        from homeassistant.helpers.dispatcher import async_dispatcher_connect

        async_dispatcher_connect(
            hass,
            state_updated_signal(mock_entry.entry_id),
            lambda: received.append(True),
        )

        await light.async_turn_on()

        await hass.async_block_till_done()
        assert received == [True]
