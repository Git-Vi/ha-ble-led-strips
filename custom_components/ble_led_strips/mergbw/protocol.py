"""MeRGBW Bluetooth protocol implementation."""
from __future__ import annotations

import asyncio
import colorsys
import logging
from dataclasses import dataclass, field
from typing import Callable

from bleak import BleakClient
from bleak.backends.device import BLEDevice
from bleak_retry_connector import establish_connection

from .const import (
    WRITE_CHAR_UUID,
    NOTIFY_CHAR_UUID,
    HEADER_CMD,
    HEADER_RSP,
    SEQ_SINGLE,
    CMD_SYNC_STATUS,
    CMD_POWER,
    CMD_SET_COLOR,
    CMD_SET_PART_COLOR,
    CMD_SET_BRIGHTNESS,
    CMD_CHECK_BIND_STATE,
    CMD_SET_MODE,
    CMD_SET_MODE_SPEED,
    CMD_SET_MUSIC_MODE,
    CMD_SET_MUSIC_SENS,
    MIC_SENSITIVITY_MIN,
    MIC_SENSITIVITY_MAX,
    MIC_SENSITIVITY_DEFAULT,
    TWO_BYTE_BRIGHTNESS_TYPES,
    BINDING_REQUIRED_TYPES,
    BIND_STATE_BOUND,
    SEGMENT_COUNT,
    DEFAULT_MTU,
    PART_COLOR_LEAD,
)

_LOGGER = logging.getLogger(__name__)

# Device types that use HSV color format (addressable LED devices)
HSV_COLOR_TYPES = {1, 2, 4}  # Letters, RGB Line, Handle

def calculate_checksum(data: bytes) -> int:
    """Calculate checksum for packet."""
    return (~sum(data)) & 0xFF

def scene_payload(scene_id: int) -> bytes:
    """Payload of CMD_SET_MODE (0x06): scene index as uint16 big-endian.

    Controllers of types 1, 2 and 4 expect the index as a 16-bit value, so
    scene 26 is sent as ``00 1A`` (matches captures of the vendor app).
    """
    scene_id = max(0, min(255, int(scene_id)))
    return bytes([(scene_id >> 8) & 0xFF, scene_id & 0xFF])


def scene_speed_payload(speed: int) -> bytes:
    """Payload of CMD_SET_MODE_SPEED (0x0F): 1 byte, inverted scale.

    The app slider is 0-100 % (0 = slowest); the firmware expects
    ``100 - speed`` (0 = maximum, 100 = stopped).
    """
    speed = max(0, min(100, int(speed)))
    return bytes([100 - speed])


def music_scene_payload(scene_id: int) -> bytes:
    """Payload of CMD_SET_MUSIC_MODE (0x07): 1-byte music scene index (1-6)."""
    scene_id = max(1, min(6, int(scene_id)))
    return bytes([scene_id])


def music_sensitivity_payload(sensitivity: int) -> bytes:
    """Payload of CMD_SET_MUSIC_SENS (0x08): 1-byte sensitivity, clamped 60-100."""
    sensitivity = max(MIC_SENSITIVITY_MIN, min(MIC_SENSITIVITY_MAX, int(sensitivity)))
    return bytes([sensitivity])


def calculate_checksum_folded(data: bytes) -> int:
    """Checksum of a fragmented (sequence-numbered) frame.

    Unlike single frames, multi-frame commands checksum with end-around carry
    (Java ``CommandUtils.getSeqCommand``): the byte sum is folded, not masked.
    """
    total = sum(data)
    while total > 255:
        total = (total >> 8) + (total & 0xFF)
    return (~total) & 0xFF


def build_seq_packet(command: int, chunk: bytes, seq: int) -> bytes:
    """Build one fragment of a multi-frame command.

    ``seq`` is the chunk number (1, 2, ...) with ``0xFF`` on the last chunk.
    """
    length = 5 + len(chunk)
    packet = bytearray(length)
    packet[0] = HEADER_CMD
    packet[1] = command & 0xFF
    packet[2] = seq & 0xFF
    packet[3] = length & 0xFF
    packet[4 : 4 + len(chunk)] = chunk
    packet[length - 1] = calculate_checksum_folded(bytes(packet[:-1]))
    return bytes(packet)


def part_color_payload(colors: list[tuple[int, int, int]]) -> bytes:
    """Payload of CMD_SET_PART_COLOR (0x04): 0x01 followed by 20 RGB triples.

    The list is repeated cyclically until all ``SEGMENT_COUNT`` segments have a
    colour; extra entries are dropped.
    """
    if not colors:
        raise ValueError("at least one colour is required")
    payload = bytearray([PART_COLOR_LEAD])
    for index in range(SEGMENT_COUNT):
        red, green, blue = colors[index % len(colors)]
        payload += bytes(
            (
                max(0, min(255, int(red))),
                max(0, min(255, int(green))),
                max(0, min(255, int(blue))),
            )
        )
    return bytes(payload)


def part_color_frames(
    colors: list[tuple[int, int, int]], mtu: int = DEFAULT_MTU
) -> list[bytes]:
    """Split the CMD_SET_PART_COLOR payload into writes of at most ``MTU - 8``."""
    payload = part_color_payload(colors)
    chunk_size = max(1, int(mtu) - 8)
    chunks = [
        payload[start : start + chunk_size]
        for start in range(0, len(payload), chunk_size)
    ]
    frames = []
    for index, chunk in enumerate(chunks):
        is_last = index == len(chunks) - 1
        frames.append(
            build_seq_packet(CMD_SET_PART_COLOR, chunk, 0xFF if is_last else index + 1)
        )
    return frames


def build_packet(command: int, payload: bytes = b"") -> bytes:
    """Build a command packet.

    Length field = header + cmd + seq + length + payload + checksum (INCLUDES checksum)
    """
    length = 5 + len(payload)  # header(1) + cmd(1) + seq(1) + length(1) + payload(N) + checksum(1)
    packet = bytes([HEADER_CMD, command, SEQ_SINGLE, length]) + payload
    return packet + bytes([calculate_checksum(packet)])

def validate_response(data: bytes) -> bool:
    """Validate response checksum."""
    if len(data) < 4:
        return False
    # Accept both 0x55 and 0x56 headers - protocol docs are inconsistent
    if data[0] not in (HEADER_CMD, HEADER_RSP):
        return False
    checksum_valid = ((~sum(data)) & 0xFF) == 0
    if not checksum_valid:
        _LOGGER.debug("Checksum validation failed for: %s", data.hex())
    return checksum_valid


def rgb_to_hsv_payload(r: int, g: int, b: int) -> bytes:
    """Convert RGB to HSV payload for device types 1, 2, 4.

    Returns 4 bytes: [H_high, H_low, S_high, S_low]
    Hue: 0-360 degrees as 2 bytes big-endian
    Saturation: 0-1000 (0.0-1.0 scaled by 1000) as 2 bytes big-endian
    """
    # Convert RGB (0-255) to HSV
    h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)

    # Convert to protocol format
    hue = int(h * 360)  # 0-360
    sat = int(s * 1000)  # 0-1000

    return bytes([
        (hue >> 8) & 0xFF, hue & 0xFF,
        (sat >> 8) & 0xFF, sat & 0xFF,
    ])


@dataclass
class DeviceSchedule:
    """Power schedule stored in the controller (reported by SYNC_STATUS)."""

    power_on: bool = False
    on_hour: int = 0
    on_minute: int = 0
    on_days: int = 0
    power_off: bool = False
    off_hour: int = 0
    off_minute: int = 0
    off_days: int = 0


@dataclass
class DeviceState:
    """Current state of a MeRGBW device."""
    power: bool = False
    brightness: int = 100
    red: int = 255
    green: int = 255
    blue: int = 255
    device_type: int = 2
    led_count: int = 0
    firmware: str = ""
    # Active dynamic scene (index sent in CMD_SET_MODE); None = solid colour.
    scene: int | None = None
    # Speed of the active scene, 0-100 as shown to the user (not inverted).
    speed: int = 50
    # Static per-segment colours (CMD_SET_PART_COLOR); None = not in segment mode.
    segment_colors: list[tuple[int, int, int]] | None = None
    # Name of the selected segment preset; None with segment_colors set = custom.
    segment_preset: str | None = None
    # Active microphone (music) scene index (CMD_SET_MUSIC_MODE); None = off.
    mic_scene: int | None = None
    # Microphone sensitivity, 60-100 (reported by SYNC_STATUS).
    mic_sensitivity: int = MIC_SENSITIVITY_DEFAULT
    # Power schedule stored in the controller (bytes 7-14 of SYNC_STATUS).
    schedule: DeviceSchedule = field(default_factory=DeviceSchedule)


class MeRGBWDevice:
    """Represents a MeRGBW Bluetooth device."""

    def __init__(self, ble_device: BLEDevice, device_type: int = 2) -> None:
        self._ble_device = ble_device
        self._client: BleakClient | None = None
        self._state = DeviceState(device_type=device_type)
        self._response_event = asyncio.Event()
        self._last_response: bytes = b""
        self._expected_command: int | None = None
        self._lock = asyncio.Lock()
        self._disconnect_callbacks: list[Callable[[], None]] = []
        self._available_callbacks: list[Callable[[], None]] = []

    @property
    def address(self) -> str:
        return self._ble_device.address

    @property
    def name(self) -> str:
        name = self._ble_device.name or "MeRGBW Light"
        # Strip null bytes and whitespace that may be in advertised name
        return name.strip('\x00 ')

    @property
    def state(self) -> DeviceState:
        return self._state

    @property
    def is_connected(self) -> bool:
        return self._client is not None and self._client.is_connected

    def register_disconnect_callback(self, callback: Callable[[], None]) -> None:
        self._disconnect_callbacks.append(callback)

    def register_available_callback(self, callback: Callable[[], None]) -> None:
        """Register callback for when device becomes available again."""
        self._available_callbacks.append(callback)

    def update_ble_device(self, ble_device: BLEDevice) -> None:
        """Update the BLE device reference when HA discovers an update.

        This is called when the device is rediscovered after going out of range,
        providing a fresh BLEDevice object for reconnection.
        """
        self._ble_device = ble_device
        _LOGGER.debug("Updated BLE device reference for %s", self.address)
        # Notify listeners that device is available for connection
        for callback in self._available_callbacks:
            callback()

    def _handle_disconnect(self, client: BleakClient) -> None:
        _LOGGER.debug("Device %s disconnected", self.address)
        for callback in self._disconnect_callbacks:
            callback()

    def _handle_notification(self, sender: int, data: bytes) -> None:
        _LOGGER.debug("Received notification from %s: %s (len=%d)", sender, data.hex(), len(data))
        if len(data) >= 2:
            _LOGGER.debug("  Header: 0x%02x, Command: 0x%02x", data[0], data[1])
        if validate_response(data):
            # Only accept a notification that answers the command we are
            # currently waiting for. A late acknowledgment of the previous
            # command (e.g. the 0x01 ack arriving after SYNC_STATUS was sent)
            # must not be mistaken for the response to the current command.
            expected = self._expected_command
            if expected is not None and len(data) >= 2 and data[1] != expected:
                _LOGGER.debug(
                    "Ignoring notification for command 0x%02x while waiting for 0x%02x",
                    data[1],
                    expected,
                )
                return
            self._last_response = data
            self._response_event.set()
        else:
            _LOGGER.warning("Invalid response: %s", data.hex())

    async def connect(self) -> bool:
        """Connect to the device."""
        try:
            self._client = await establish_connection(
                BleakClient,
                self._ble_device,
                self.name,
                disconnected_callback=self._handle_disconnect,
            )

            # Log available services and characteristics for debugging
            for service in self._client.services:
                _LOGGER.debug("Service: %s", service.uuid)
                for char in service.characteristics:
                    _LOGGER.debug("  Char: %s, props: %s", char.uuid, char.properties)

            # Enable notifications
            _LOGGER.debug("Enabling notifications on %s", NOTIFY_CHAR_UUID)
            await self._client.start_notify(NOTIFY_CHAR_UUID, self._handle_notification)
            # Wait for notifications to be ready before sending commands (JS ref uses 500ms)
            await asyncio.sleep(0.5)
            _LOGGER.info("Connected to %s (device_type=%d)", self.name, self._state.device_type)
            return True
        except Exception as e:
            _LOGGER.error("Failed to connect to %s: %s", self.name, e)
            return False

    async def disconnect(self) -> None:
        """Disconnect from the device."""
        if self._client:
            try:
                await self._client.disconnect()
            except Exception as e:
                _LOGGER.debug("Error during disconnect: %s", e)
            self._client = None

    async def _send_command(self, command: int, payload: bytes = b"", wait_response: bool = True) -> bytes | None:
        """Send a command and optionally wait for response."""
        if not self._client or not self._client.is_connected:
            _LOGGER.error("Not connected to device")
            return None

        async with self._lock:
            packet = build_packet(command, payload)
            _LOGGER.debug("Sending command 0x%02x to %s: %s", command, WRITE_CHAR_UUID, packet.hex())

            self._response_event.clear()
            self._last_response = b""
            self._expected_command = command if wait_response else None
            try:
                # Use write without response - some devices don't support write-with-response
                await self._client.write_gatt_char(WRITE_CHAR_UUID, packet, response=False)
                _LOGGER.debug("Write completed for command 0x%02x", command)
            except Exception as e:
                self._expected_command = None
                _LOGGER.error("Failed to write command 0x%02x: %s", command, e)
                return None

            if wait_response:
                try:
                    await asyncio.wait_for(self._response_event.wait(), timeout=2.0)
                    return self._last_response
                except asyncio.TimeoutError:
                    _LOGGER.warning("Timeout waiting for response to command 0x%02x", command)
                    return None
                finally:
                    self._expected_command = None

            # Small delay between commands per protocol spec
            await asyncio.sleep(0.1)
            return b""

    async def check_bind_state(self, unique_id: bytes) -> int | None:
        """Check device binding state (for types 1 and 4)."""
        if self._state.device_type not in BINDING_REQUIRED_TYPES:
            return BIND_STATE_BOUND

        response = await self._send_command(CMD_CHECK_BIND_STATE, unique_id)
        if response and len(response) >= 5:
            return response[4]
        return None

    async def sync_status(self) -> bool:
        """Sync device status.

        Response format for types 1/2/4 (addressable devices):
        - Byte 4: Power state (0x01=ON, 0x00=OFF)
        - Bytes 5-6: Brightness (big-endian)
        - Bytes 7-10: Open alarm data
        - Bytes 11-14: Close alarm data
        - Bytes 15-16: LED count (big-endian)
        - Byte 17: Music sensitivity
        """
        response = await self._send_command(CMD_SYNC_STATUS)
        if not response or len(response) < 5:
            _LOGGER.warning("No response or too short response from SYNC_STATUS")
            return False

        # Log full response for debugging
        _LOGGER.debug("SYNC_STATUS response (%d bytes): %s", len(response), response.hex())

        # Parse response - byte 4 is power state (payload byte 0)
        self._state.power = response[4] == 0x01

        # Parse brightness - format varies by device type
        if self._state.device_type in TWO_BYTE_BRIGHTNESS_TYPES:
            # Types 1, 2, 4: 2-byte brightness at bytes 5-6 (big-endian)
            # Formula: (value / 10) - 5
            if len(response) >= 7:
                brightness_raw = (response[5] << 8) | response[6]
                self._state.brightness = (brightness_raw // 10) - 5
        else:
            # Types 3, 5, 6, 7, 8: Likely 1-byte brightness at byte 5
            # Formula: value - 5 (mirrors the command format)
            if len(response) >= 6:
                brightness_raw = response[5]
                self._state.brightness = brightness_raw - 5
        self._state.brightness = max(0, min(100, self._state.brightness))

        # Parse LED count for addressable devices (bytes 15-16)
        if len(response) >= 17:
            led_count = (response[15] << 8) | response[16]
            self._state.led_count = led_count
            _LOGGER.info("Device reports LED/segment count: %d", led_count)

        # Parse the power schedule (bytes 7-14)
        if len(response) >= 15:
            self._state.schedule = DeviceSchedule(
                power_on=bool(response[7]),
                on_hour=response[8],
                on_minute=response[9],
                on_days=response[10],
                power_off=bool(response[11]),
                off_hour=response[12],
                off_minute=response[13],
                off_days=response[14],
            )

        # Parse microphone sensitivity (byte 17, range 60-100)
        if len(response) >= 18:
            self._state.mic_sensitivity = max(
                MIC_SENSITIVITY_MIN, min(MIC_SENSITIVITY_MAX, response[17])
            )

        _LOGGER.debug(
            "Synced state: power=%s, brightness=%d, led_count=%d, mic_sensitivity=%d",
            self._state.power,
            self._state.brightness,
            self._state.led_count,
            self._state.mic_sensitivity,
        )
        return True

    async def set_power(self, on: bool) -> bool:
        """Turn device on or off."""
        payload = bytes([0x01 if on else 0x00])
        result = await self._send_command(CMD_POWER, payload, wait_response=False)
        if result is not None:
            self._state.power = on
            return True
        return False

    async def set_color(self, red: int, green: int, blue: int) -> bool:
        """Set RGB color.

        Device types 1, 2, 4 (addressable LEDs) use HSV format.
        Device types 6, 7, 8 (bulbs/ceiling) use RGB format.

        We try RGB format first since it works for most devices,
        then fall back to HSV if device type suggests it.
        """
        r = max(0, min(255, red))
        g = max(0, min(255, green))
        b = max(0, min(255, blue))

        # Try RGB format first - works for types 6, 7, 8 and seems more common
        payload_rgb = bytes([r, g, b])
        _LOGGER.debug("Setting RGB color: RGB(%d,%d,%d) -> payload %s",
                     r, g, b, payload_rgb.hex())
        result = await self._send_command(CMD_SET_COLOR, payload_rgb, wait_response=False)

        # If device type suggests HSV, also send HSV format
        if self._state.device_type in HSV_COLOR_TYPES:
            payload_hsv = rgb_to_hsv_payload(r, g, b)
            _LOGGER.debug("Also sending HSV color for type %d: RGB(%d,%d,%d) -> payload %s",
                         self._state.device_type, r, g, b, payload_hsv.hex())
            await self._send_command(CMD_SET_COLOR, payload_hsv, wait_response=False)

        if result is not None:
            self._state.red = r
            self._state.green = g
            self._state.blue = b
            # A colour frame leaves scene, segment and music mode: the
            # controller switches back to one static colour for the whole strip.
            self._state.scene = None
            self._state.segment_colors = None
            self._state.segment_preset = None
            self._state.mic_scene = None
            return True
        return False

    async def set_brightness(self, brightness: int) -> bool:
        """Set brightness (0-100)."""
        brightness = max(0, min(100, brightness))

        # Try 1-byte format first (types 6, 7, 8)
        payload_1byte = bytes([brightness + 5])
        _LOGGER.debug("Setting brightness %d%% (1-byte): payload %s",
                     brightness, payload_1byte.hex())
        result = await self._send_command(CMD_SET_BRIGHTNESS, payload_1byte, wait_response=False)

        # Also try 2-byte format (types 1, 2, 4)
        value = (brightness + 5) * 10
        payload_2byte = bytes([(value >> 8) & 0xFF, value & 0xFF])
        _LOGGER.debug("Setting brightness %d%% (2-byte): payload %s",
                     brightness, payload_2byte.hex())
        await self._send_command(CMD_SET_BRIGHTNESS, payload_2byte, wait_response=False)

        if result is not None:
            self._state.brightness = brightness
            return True
        return False

    async def set_scene(self, scene_id: int, speed: int | None = None) -> bool:
        """Select a dynamic scene (CMD_SET_MODE) followed by its speed.

        The vendor app always sends CMD_SET_MODE_SPEED right after the scene
        index, so the speed frame is part of the same operation.
        """
        scene_id = max(0, min(255, int(scene_id)))
        target_speed = self._state.speed if speed is None else max(0, min(100, int(speed)))
        result = await self._send_command(
            CMD_SET_MODE, scene_payload(scene_id), wait_response=False
        )
        if result is None:
            return False
        self._state.scene = scene_id
        self._state.segment_colors = None
        self._state.segment_preset = None
        self._state.mic_scene = None
        await asyncio.sleep(0.1)
        return await self.set_scene_speed(target_speed)

    async def set_scene_speed(self, speed: int) -> bool:
        """Set the speed of the active scene (0-100 %)."""
        speed = max(0, min(100, int(speed)))
        result = await self._send_command(
            CMD_SET_MODE_SPEED, scene_speed_payload(speed), wait_response=False
        )
        if result is None:
            return False
        self._state.speed = speed
        return True

    @property
    def _mtu(self) -> int:
        """Negotiated ATT MTU, clamped to the range the vendor app uses."""
        mtu = getattr(self._client, "mtu_size", None)
        if not isinstance(mtu, int) or mtu <= DEFAULT_MTU:
            return DEFAULT_MTU
        return min(mtu, 247)

    async def _write_frames(self, frames: list[bytes]) -> bool:
        """Write pre-built frames in order (used by multi-frame commands)."""
        if not self._client or not self._client.is_connected:
            _LOGGER.error("Not connected to device")
            return False

        async with self._lock:
            for index, frame in enumerate(frames):
                _LOGGER.debug(
                    "Sending frame %d/%d to %s: %s",
                    index + 1,
                    len(frames),
                    WRITE_CHAR_UUID,
                    frame.hex(),
                )
                try:
                    await self._client.write_gatt_char(
                        WRITE_CHAR_UUID, frame, response=False
                    )
                except Exception as e:
                    _LOGGER.error(
                        "Failed to write frame %d of command 0x%02x: %s",
                        index + 1,
                        frame[1],
                        e,
                    )
                    return False
                # Small gap between fragments, as the vendor app does.
                await asyncio.sleep(0.05)
        return True

    async def set_part_colors(
        self,
        colors: list[tuple[int, int, int]],
        preset: str | None = None,
    ) -> bool:
        """Paint the strip's segments with static colours (CMD_SET_PART_COLOR).

        ``colors`` holds one RGB triple per segment; shorter lists repeat,
        longer ones are cut after 20 segments.  The colour list is remembered
        in the device state so ``restore_scene`` can re-apply it after the
        controller lost it (power cycle, Home Assistant restart).
        """
        if not colors:
            return False
        frames = part_color_frames(list(colors), self._mtu)
        if not await self._write_frames(frames):
            return False
        self._state.segment_colors = [
            (int(red), int(green), int(blue)) for red, green, blue in colors
        ]
        self._state.segment_preset = preset
        self._state.scene = None
        self._state.mic_scene = None
        return True

    async def set_music_scene(self, scene_id: int) -> bool:
        """Select a microphone (music) scene (CMD_SET_MUSIC_MODE, index 1-6).

        The controller ignores the scene speed in this mode, so no ``0x0F``
        frame is sent.  A music scene replaces any dynamic scene or static
        segment pattern.
        """
        result = await self._send_command(
            CMD_SET_MUSIC_MODE, music_scene_payload(scene_id), wait_response=False
        )
        if result is None:
            return False
        self._state.mic_scene = max(1, min(6, int(scene_id)))
        self._state.scene = None
        self._state.segment_colors = None
        self._state.segment_preset = None
        return True

    async def set_music_sensitivity(self, sensitivity: int) -> bool:
        """Set the microphone sensitivity (CMD_SET_MUSIC_SENS, 60-100)."""
        result = await self._send_command(
            CMD_SET_MUSIC_SENS,
            music_sensitivity_payload(sensitivity),
            wait_response=False,
        )
        if result is None:
            return False
        self._state.mic_sensitivity = max(
            MIC_SENSITIVITY_MIN, min(MIC_SENSITIVITY_MAX, int(sensitivity))
        )
        return True

    async def turn_on(self, brightness: int | None = None, rgb: tuple[int, int, int] | None = None) -> bool:
        """Turn on with optional brightness and color."""
        success = True

        # Always send power on command first for immediate visual feedback
        success = await self.set_power(True) and success

        if rgb:
            success = await self.set_color(*rgb) and success

        if brightness is not None:
            success = await self.set_brightness(brightness) and success

        return success

    async def turn_off(self) -> bool:
        """Turn off the device."""
        return await self.set_power(False)
