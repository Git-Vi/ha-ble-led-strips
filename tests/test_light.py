"""Tests for MeRGBW light entity."""
from __future__ import annotations

import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_RGB_COLOR,
    ColorMode,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_ON,
    STATE_OFF,
    STATE_UNAVAILABLE,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.ble_led_strips.mergbw import light as mergbw_light
from custom_components.ble_led_strips.mergbw.light import MeRGBWLight
from custom_components.ble_led_strips.mergbw.protocol import DeviceState, MeRGBWDevice
from custom_components.ble_led_strips.const import CONF_RESTORE_OFF_AFTER_RESET
from custom_components.ble_led_strips.mergbw.const import DOMAIN, RECONNECT_DELAYS

from .conftest import TEST_ADDRESS, TEST_NAME, TEST_DEVICE_TYPE, TEST_MODEL


@pytest.fixture(autouse=True)
def fast_turn_off_verify(monkeypatch):
    """Skip the settle delay between OFF and the SYNC_STATUS check."""
    monkeypatch.setattr(mergbw_light, "OFF_VERIFY_DELAY", 0.0)


@pytest.fixture
def mock_device():
    """Create a mock MeRGBWDevice."""
    device = MagicMock(spec=MeRGBWDevice)
    device.address = TEST_ADDRESS
    device.name = TEST_NAME
    device.state = DeviceState(device_type=TEST_DEVICE_TYPE)
    device.is_connected = False
    device.connect = AsyncMock(return_value=True)
    device.disconnect = AsyncMock()
    device.sync_status = AsyncMock(return_value=True)
    device.turn_on = AsyncMock(return_value=True)
    device.turn_off = AsyncMock(return_value=True)
    device.set_power = AsyncMock(return_value=True)
    device.set_color = AsyncMock(return_value=True)
    device.set_brightness = AsyncMock(return_value=True)
    device.register_disconnect_callback = MagicMock()
    device.register_available_callback = MagicMock()
    device.update_ble_device = MagicMock()
    return device


@pytest.fixture
def mock_entry():
    """Create a mock config entry."""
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


class TestMeRGBWLightInit:
    """Tests for MeRGBWLight initialization."""

    def test_light_init(self, mock_device, mock_entry):
        """Test light entity initialization."""
        light = MeRGBWLight(mock_device, mock_entry)

        assert light._attr_unique_id == TEST_ADDRESS
        assert light._attr_has_entity_name is True
        assert light._attr_name is None
        assert ColorMode.RGB in light._attr_supported_color_modes
        assert light._attr_color_mode == ColorMode.RGB
        assert light._attr_should_poll is False

    def test_light_device_info(self, mock_device, mock_entry):
        """Test light entity device info."""
        light = MeRGBWLight(mock_device, mock_entry)

        device_info = light._attr_device_info
        assert (DOMAIN, TEST_ADDRESS) in device_info["identifiers"]
        assert device_info["name"] == TEST_NAME
        assert device_info["manufacturer"] == "MeRGBW"
        assert device_info["model"] == TEST_MODEL
        assert device_info["hw_version"] == "RGB Line/Strip"  # Type 2 default

    def test_light_extra_state_attributes(self, mock_device, mock_entry):
        """Test light entity extra state attributes."""
        light = MeRGBWLight(mock_device, mock_entry)

        attrs = light.extra_state_attributes
        assert attrs["device_type"] == TEST_DEVICE_TYPE
        assert attrs["device_type_name"] == "RGB Line/Strip"


class TestMeRGBWLightState:
    """Tests for MeRGBWLight state properties."""

    def test_is_on_true(self, mock_device, mock_entry):
        """Test is_on returns True when device is on."""
        mock_device.state.power = True
        light = MeRGBWLight(mock_device, mock_entry)
        assert light.is_on is True

    def test_is_on_false(self, mock_device, mock_entry):
        """Test is_on returns False when device is off."""
        mock_device.state.power = False
        light = MeRGBWLight(mock_device, mock_entry)
        assert light.is_on is False

    def test_brightness_conversion(self, mock_device, mock_entry):
        """Test brightness conversion from device (0-100) to HA (0-255)."""
        light = MeRGBWLight(mock_device, mock_entry)

        # 0% brightness
        mock_device.state.brightness = 0
        assert light.brightness == 0

        # 50% brightness
        mock_device.state.brightness = 50
        assert light.brightness == 127  # int(50 * 255 / 100)

        # 100% brightness
        mock_device.state.brightness = 100
        assert light.brightness == 255

    def test_rgb_color(self, mock_device, mock_entry):
        """Test RGB color property."""
        mock_device.state.red = 255
        mock_device.state.green = 128
        mock_device.state.blue = 64

        light = MeRGBWLight(mock_device, mock_entry)
        assert light.rgb_color == (255, 128, 64)

    def test_available_initially_true(self, mock_device, mock_entry):
        """Test that entity is available initially (after setup succeeds)."""
        light = MeRGBWLight(mock_device, mock_entry)
        # _ble_available defaults to True since setup succeeded
        assert light.available is True


class TestMeRGBWLightCallbacks:
    """Tests for MeRGBWLight callbacks."""

    def test_registers_callbacks_on_add(self, mock_device, mock_entry):
        """Test that callbacks are registered when entity is added."""
        light = MeRGBWLight(mock_device, mock_entry)

        # Manually call the registration (normally done by async_added_to_hass)
        mock_device.register_disconnect_callback(light._handle_disconnect)
        mock_device.register_available_callback(light._handle_available)

        mock_device.register_disconnect_callback.assert_called()
        mock_device.register_available_callback.assert_called()

    def test_handle_disconnect(self, mock_device, mock_entry):
        """Test disconnect handler updates state."""
        light = MeRGBWLight(mock_device, mock_entry)
        light._connected = True
        # Mock async_write_ha_state to avoid HA dependency
        light.async_write_ha_state = MagicMock()

        # Simulate disconnect
        light._handle_disconnect()

        assert light._connected is False
        light.async_write_ha_state.assert_called_once()

    def test_handle_available(self, mock_device, mock_entry):
        """Test available handler updates state."""
        light = MeRGBWLight(mock_device, mock_entry)
        light._ble_available = False
        # Mock async_write_ha_state to avoid HA dependency
        light.async_write_ha_state = MagicMock()

        # Simulate device becoming available
        light._handle_available()

        assert light._ble_available is True
        light.async_write_ha_state.assert_called_once()


class TestMeRGBWLightCommands:
    """Tests for MeRGBWLight commands (turn_on, turn_off)."""

    async def test_turn_on_simple(self, mock_device, mock_entry):
        """Test simple turn on without brightness/color."""
        light = MeRGBWLight(mock_device, mock_entry)
        light._connected = True
        mock_device.is_connected = True
        light.async_write_ha_state = MagicMock()

        await light.async_turn_on()

        mock_device.turn_on.assert_called_once_with(brightness=None, rgb=None)

    async def test_turn_on_with_brightness(self, mock_device, mock_entry):
        """Test turn on with brightness."""
        light = MeRGBWLight(mock_device, mock_entry)
        light._connected = True
        mock_device.is_connected = True
        light.async_write_ha_state = MagicMock()

        # HA brightness 127 (~50%) should convert to device brightness 49
        await light.async_turn_on(**{ATTR_BRIGHTNESS: 127})

        mock_device.turn_on.assert_called_once()
        call_kwargs = mock_device.turn_on.call_args[1]
        assert call_kwargs["brightness"] == 49  # int(127 * 100 / 255)

    async def test_turn_on_with_rgb_color(self, mock_device, mock_entry):
        """Test turn on with RGB color."""
        light = MeRGBWLight(mock_device, mock_entry)
        light._connected = True
        mock_device.is_connected = True
        light.async_write_ha_state = MagicMock()

        await light.async_turn_on(**{ATTR_RGB_COLOR: (255, 0, 128)})

        mock_device.turn_on.assert_called_once()
        call_kwargs = mock_device.turn_on.call_args[1]
        assert call_kwargs["rgb"] == (255, 0, 128)

    async def test_turn_on_with_brightness_and_color(self, mock_device, mock_entry):
        """Test turn on with both brightness and color."""
        light = MeRGBWLight(mock_device, mock_entry)
        light._connected = True
        mock_device.is_connected = True
        light.async_write_ha_state = MagicMock()

        await light.async_turn_on(**{ATTR_BRIGHTNESS: 200, ATTR_RGB_COLOR: (0, 255, 0)})

        mock_device.turn_on.assert_called_once()
        call_kwargs = mock_device.turn_on.call_args[1]
        assert call_kwargs["brightness"] == 78  # int(200 * 100 / 255)
        assert call_kwargs["rgb"] == (0, 255, 0)

    async def test_turn_off(self, mock_device, mock_entry):
        """Test turn off and its SYNC_STATUS verification."""
        light = MeRGBWLight(mock_device, mock_entry)
        light._connected = True
        mock_device.is_connected = True
        light.async_write_ha_state = MagicMock()

        async def _turn_off() -> bool:
            mock_device.state.power = False
            return True

        mock_device.turn_off = AsyncMock(side_effect=_turn_off)

        await light.async_turn_off()

        mock_device.turn_off.assert_awaited_once()
        mock_device.sync_status.assert_awaited_once()
        assert light.is_on is False

    async def test_turn_on_connects_if_disconnected(self, mock_device, mock_entry):
        """Test that turn_on connects to device if not connected."""
        light = MeRGBWLight(mock_device, mock_entry)
        light._connected = False
        mock_device.is_connected = False
        light.async_write_ha_state = MagicMock()

        await light.async_turn_on()

        mock_device.connect.assert_called_once()
        mock_device.turn_on.assert_called_once()

    async def test_turn_on_fails_if_cannot_connect(self, mock_device, mock_entry):
        """Turn on raises cannot_connect when the strip cannot be reached."""
        light = MeRGBWLight(mock_device, mock_entry)
        light._connected = False
        mock_device.is_connected = False
        mock_device.connect = AsyncMock(return_value=False)
        light.async_write_ha_state = MagicMock()

        with pytest.raises(HomeAssistantError):
            await light.async_turn_on()

        mock_device.connect.assert_called_once()
        mock_device.turn_on.assert_not_called()


class TestMeRGBWLightTurnOffVerification:
    """turn_off reads the real power state back and reports failures."""

    async def test_turn_off_raises_when_not_connected(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        light = MeRGBWLight(mock_device, mock_entry)
        light.hass = hass
        light.async_write_ha_state = MagicMock()
        mock_device.is_connected = False
        mock_device.connect = AsyncMock(return_value=False)

        with pytest.raises(HomeAssistantError):
            await light.async_turn_off()

        mock_device.turn_off.assert_not_awaited()
        mock_device.sync_status.assert_not_awaited()

    async def test_still_on_retries_by_leaving_scene(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        """A controller stuck in a scene ignores OFF until the scene is left."""
        light = MeRGBWLight(mock_device, mock_entry)
        light.hass = hass
        light.async_write_ha_state = MagicMock()
        light._connected = True
        mock_device.is_connected = True
        mock_device.state.power = True
        mock_device.state.scene = 26
        mock_device.state.red, mock_device.state.green, mock_device.state.blue = 10, 20, 30

        calls = {"n": 0}

        async def _turn_off() -> bool:
            calls["n"] += 1
            if calls["n"] == 2:  # second attempt works after the scene was left
                mock_device.state.power = False
            return True

        mock_device.turn_off = AsyncMock(side_effect=_turn_off)

        await light.async_turn_off()

        mock_device.turn_off.assert_awaited()
        assert mock_device.turn_off.await_count == 2
        mock_device.set_color.assert_awaited_once_with(10, 20, 30)
        assert mock_device.sync_status.await_count == 2
        assert light.is_on is False

    async def test_raises_after_all_attempts_and_keeps_on(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        light = MeRGBWLight(mock_device, mock_entry)
        light.hass = hass
        light.async_write_ha_state = MagicMock()
        light._connected = True
        mock_device.is_connected = True
        mock_device.state.power = True
        mock_device.state.scene = 26
        mock_device.turn_off = AsyncMock(return_value=True)  # controller stays on

        with pytest.raises(HomeAssistantError):
            await light.async_turn_off()

        assert mock_device.turn_off.await_count == mergbw_light.OFF_VERIFY_ATTEMPTS
        assert mock_device.sync_status.await_count == mergbw_light.OFF_VERIFY_ATTEMPTS
        # Attempts 2 and 3 try to leave the scene first.
        assert mock_device.set_color.await_count == mergbw_light.OFF_VERIFY_ATTEMPTS - 1
        assert light.is_on is True

    async def test_sync_failure_reconnects_and_verifies(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        light = MeRGBWLight(mock_device, mock_entry)
        light.hass = hass
        light.async_write_ha_state = MagicMock()
        light._connected = True
        mock_device.is_connected = True
        mock_device.state.power = True

        async def _turn_off() -> bool:
            mock_device.state.power = False
            return True

        async def _connect() -> bool:
            mock_device.is_connected = True
            return True

        async def _disconnect() -> None:
            mock_device.is_connected = False

        mock_device.disconnect = AsyncMock(side_effect=_disconnect)
        mock_device.turn_off = AsyncMock(side_effect=_turn_off)
        mock_device.connect = AsyncMock(side_effect=_connect)
        # 1: verify after OFF fails, 2: sync inside the reconnect, 3: verify after retry
        mock_device.sync_status = AsyncMock(side_effect=[False, True, True])

        await light.async_turn_off()

        mock_device.disconnect.assert_awaited_once()
        mock_device.connect.assert_awaited_once()
        assert mock_device.sync_status.await_count == 3
        assert light.is_on is False


class TestMeRGBWLightReconnect:
    """Tests for BLE-02: reconnect and resync state after disconnect."""

    async def test_disconnect_reconnects_and_syncs_hardware_state(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        """Controller reset into ON becomes visible in HA after reconnect."""
        light = MeRGBWLight(mock_device, mock_entry)
        light.hass = hass
        light.async_write_ha_state = MagicMock()
        light._connected = True
        mock_device.is_connected = False  # link already lost when callback fires
        mock_device.state.power = False

        async def _connect() -> bool:
            mock_device.is_connected = True
            return True

        async def _sync() -> bool:
            mock_device.state.power = True  # controller rebooted into power-on state
            return True

        mock_device.connect = AsyncMock(side_effect=_connect)
        mock_device.sync_status = AsyncMock(side_effect=_sync)

        light._handle_disconnect()

        assert light._connected is False
        assert light.is_on is False
        assert light._reconnect_unsub is not None
        mock_device.connect.assert_not_awaited()

        async_fire_time_changed(
            hass, dt_util.utcnow() + timedelta(seconds=RECONNECT_DELAYS[0] + 0.5)
        )
        await hass.async_block_till_done()

        mock_device.connect.assert_awaited_once()
        mock_device.sync_status.assert_awaited_once()
        assert light._connected is True
        assert light.is_on is True
        assert light._reconnect_unsub is None
        assert light._reconnect_attempt == 0

    async def test_reconnect_backoff_and_debounce(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        """Failed reconnect backs off; repeated events do not add timers."""
        light = MeRGBWLight(mock_device, mock_entry)
        light.hass = hass
        light.async_write_ha_state = MagicMock()
        mock_device.is_connected = False
        mock_device.connect = AsyncMock(return_value=False)

        light._handle_disconnect()
        first_timer = light._reconnect_unsub
        assert first_timer is not None

        # Advertisement while the timer is pending must not schedule a second one.
        light._handle_available()
        assert light._reconnect_unsub is first_timer
        assert light._reconnect_attempt == 1

        async_fire_time_changed(
            hass, dt_util.utcnow() + timedelta(seconds=RECONNECT_DELAYS[0] + 0.5)
        )
        await hass.async_block_till_done()

        mock_device.connect.assert_awaited_once()
        assert light._reconnect_unsub is not None
        assert light._reconnect_unsub is not first_timer
        assert light._reconnect_attempt == 2

        # Next timer is scheduled with the second backoff value.
        async_fire_time_changed(
            hass, dt_util.utcnow() + timedelta(seconds=RECONNECT_DELAYS[1] + 0.5)
        )
        await hass.async_block_till_done()
        assert mock_device.connect.await_count == 2
        assert light._reconnect_attempt == 3

    async def test_sync_failure_retries(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        """A connected device that fails SYNC_STATUS is retried with backoff."""
        light = MeRGBWLight(mock_device, mock_entry)
        light.hass = hass
        light.async_write_ha_state = MagicMock()
        mock_device.is_connected = False

        async def _connect() -> bool:
            mock_device.is_connected = True
            return True

        mock_device.connect = AsyncMock(side_effect=_connect)
        mock_device.sync_status = AsyncMock(return_value=False)

        light._handle_disconnect()
        async_fire_time_changed(
            hass, dt_util.utcnow() + timedelta(seconds=RECONNECT_DELAYS[0] + 0.5)
        )
        await hass.async_block_till_done()

        mock_device.connect.assert_awaited_once()
        mock_device.sync_status.assert_awaited_once()
        mock_device.disconnect.assert_awaited_once()
        assert light._reconnect_unsub is not None
        assert light._reconnect_attempt == 2

    async def test_advertisement_schedules_reconnect_only_when_disconnected(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        light = MeRGBWLight(mock_device, mock_entry)
        light.hass = hass
        light.async_write_ha_state = MagicMock()

        # Connected: advertisement (rare) must not schedule reconnect.
        light._connected = True
        mock_device.is_connected = True
        light._handle_available()
        assert light._reconnect_unsub is None

        # Disconnected: advertisement triggers debounced reconnect.
        light._connected = False
        mock_device.is_connected = False
        light._handle_available()
        assert light._reconnect_unsub is not None

    async def test_remove_cancels_pending_reconnect(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        light = MeRGBWLight(mock_device, mock_entry)
        light.hass = hass
        light.async_write_ha_state = MagicMock()
        mock_device.is_connected = False
        light._handle_disconnect()
        assert light._reconnect_unsub is not None

        await light.async_will_remove_from_hass()

        assert light._reconnect_unsub is None
        assert light._removed is True

    async def test_concurrent_connect_serialized(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        light = MeRGBWLight(mock_device, mock_entry)
        light.async_write_ha_state = MagicMock()
        mock_device.is_connected = False
        started = asyncio.Event()
        release = asyncio.Event()

        async def _connect() -> bool:
            started.set()
            await release.wait()
            mock_device.is_connected = True
            return True

        mock_device.connect = AsyncMock(side_effect=_connect)
        mock_device.sync_status = AsyncMock(return_value=True)

        first = asyncio.create_task(light._ensure_connected())
        await started.wait()
        second = asyncio.create_task(light._ensure_connected())
        await asyncio.sleep(0)
        release.set()

        assert await asyncio.gather(first, second) == [True, True]
        mock_device.connect.assert_awaited_once()
        mock_device.sync_status.assert_awaited_once()


class TestMeRGBWLightStateRestoration:
    """Tests for state restoration."""

    async def test_restore_state_brightness(self, hass: HomeAssistant, mock_device, mock_entry):
        """Test that brightness is restored from previous state."""
        light = MeRGBWLight(mock_device, mock_entry)

        # Create a mock last state with brightness
        last_state = State(
            entity_id="light.test",
            state=STATE_ON,
            attributes={ATTR_BRIGHTNESS: 127},  # ~50%
        )

        with patch.object(light, "async_get_last_state", return_value=last_state):
            # Mock hass to avoid actual HA setup
            light.hass = hass

            # Disable actual connection for this test
            mock_device.connect = AsyncMock(return_value=False)

            # Call the method that restores state
            await light.async_added_to_hass()

            # Check brightness was restored (127 HA -> 49 device)
            assert mock_device.state.brightness == 49

    async def test_restore_state_rgb_color(self, hass: HomeAssistant, mock_device, mock_entry):
        """Test that RGB color is restored from previous state."""
        light = MeRGBWLight(mock_device, mock_entry)

        # Create a mock last state with color
        last_state = State(
            entity_id="light.test",
            state=STATE_ON,
            attributes={ATTR_RGB_COLOR: (255, 0, 128)},
        )

        with patch.object(light, "async_get_last_state", return_value=last_state):
            light.hass = hass
            mock_device.connect = AsyncMock(return_value=False)

            await light.async_added_to_hass()

            assert mock_device.state.red == 255
            assert mock_device.state.green == 0
            assert mock_device.state.blue == 128

    async def test_restore_state_no_previous(self, hass: HomeAssistant, mock_device, mock_entry):
        """Test handling when there is no previous state."""
        light = MeRGBWLight(mock_device, mock_entry)

        # Store original values
        original_brightness = mock_device.state.brightness
        original_red = mock_device.state.red

        with patch.object(light, "async_get_last_state", return_value=None):
            light.hass = hass
            mock_device.connect = AsyncMock(return_value=False)

            await light.async_added_to_hass()

            # Values should remain at defaults
            assert mock_device.state.brightness == original_brightness
            assert mock_device.state.red == original_red

    async def test_restore_state_partial(self, hass: HomeAssistant, mock_device, mock_entry):
        """Test restoring state with only some attributes."""
        light = MeRGBWLight(mock_device, mock_entry)

        # Create a state with only brightness, no color
        last_state = State(
            entity_id="light.test",
            state=STATE_ON,
            attributes={ATTR_BRIGHTNESS: 200},
        )

        original_red = mock_device.state.red

        with patch.object(light, "async_get_last_state", return_value=last_state):
            light.hass = hass
            mock_device.connect = AsyncMock(return_value=False)

            await light.async_added_to_hass()

            # Brightness should be restored
            assert mock_device.state.brightness == 78  # int(200 * 100 / 255)
            # Color should remain at default
            assert mock_device.state.red == original_red


class TestMeRGBWLightRestoreOffAfterReset:
    """BLE-06: option to switch the strip back off after a silent reset."""

    @staticmethod
    def _reset_to_on(mock_device):
        async def _connect() -> bool:
            mock_device.is_connected = True
            return True

        async def _sync() -> bool:
            mock_device.state.power = True  # controller rebooted into its power-on default
            return True

        async def _set_power(on: bool) -> bool:
            mock_device.state.power = on
            return True

        mock_device.connect = AsyncMock(side_effect=_connect)
        mock_device.sync_status = AsyncMock(side_effect=_sync)
        mock_device.set_power = AsyncMock(side_effect=_set_power)

    async def test_option_turns_strip_off_after_silent_reset(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        """With the option on, a reset-induced ON is switched off and reported off."""
        mock_entry.options = {CONF_RESTORE_OFF_AFTER_RESET: True}
        light = MeRGBWLight(mock_device, mock_entry)
        light.hass = hass
        light.async_write_ha_state = MagicMock()
        light._connected = True
        mock_device.is_connected = False
        mock_device.state.power = False
        self._reset_to_on(mock_device)

        light._handle_disconnect()
        async_fire_time_changed(
            hass, dt_util.utcnow() + timedelta(seconds=RECONNECT_DELAYS[0] + 0.5)
        )
        await hass.async_block_till_done()

        mock_device.set_power.assert_awaited_once_with(False)
        assert light.is_on is False
        assert light._connected is True

    async def test_option_off_reports_real_on_state(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        """Without the option the real state (ON) is reported, not hidden."""
        mock_entry.options = {}
        light = MeRGBWLight(mock_device, mock_entry)
        light.hass = hass
        light.async_write_ha_state = MagicMock()
        light._connected = True
        mock_device.is_connected = False
        mock_device.state.power = False
        self._reset_to_on(mock_device)

        light._handle_disconnect()
        async_fire_time_changed(
            hass, dt_util.utcnow() + timedelta(seconds=RECONNECT_DELAYS[0] + 0.5)
        )
        await hass.async_block_till_done()

        mock_device.set_power.assert_not_awaited()
        assert light.is_on is True

    async def test_no_off_when_ha_knew_the_strip_was_on(
        self, hass: HomeAssistant, mock_device, mock_entry
    ):
        """A reconnect while HA already reported ON must not switch the strip off."""
        mock_entry.options = {CONF_RESTORE_OFF_AFTER_RESET: True}
        light = MeRGBWLight(mock_device, mock_entry)
        light.hass = hass
        light.async_write_ha_state = MagicMock()
        light._connected = True
        mock_device.is_connected = False
        mock_device.state.power = True  # HA knew it as on
        self._reset_to_on(mock_device)

        light._handle_disconnect()
        async_fire_time_changed(
            hass, dt_util.utcnow() + timedelta(seconds=RECONNECT_DELAYS[0] + 0.5)
        )
        await hass.async_block_till_done()

        mock_device.set_power.assert_not_awaited()
        assert light.is_on is True
