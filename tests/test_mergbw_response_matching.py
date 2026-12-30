"""Tests for command/response matching in the MeRGBW protocol.

The controller often acknowledges the previous command late. While waiting for
the response to the current command such a notification must be ignored, not
mistaken for the answer.
"""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.ble_led_strips.mergbw.const import CMD_POWER, CMD_SYNC_STATUS
from custom_components.ble_led_strips.mergbw.protocol import (
    MeRGBWDevice,
    calculate_checksum,
)

TEST_ADDRESS = "AA:BB:CC:DD:EE:FF"


def _response(command: int, payload: bytes) -> bytes:
    """Build a response packet with a valid checksum."""
    length = 5 + len(payload)
    packet = bytes([0x56, command, 0xFF, length]) + payload
    return packet + bytes([calculate_checksum(packet)])


POWER_ACK = _response(CMD_POWER, b"\x00")
SYNC_RESPONSE = _response(CMD_SYNC_STATUS, b"\x01\xe8\x00\x00\x00\x00\x00\x00\x00\x00")


@pytest.fixture
def device() -> MeRGBWDevice:
    """MeRGBWDevice with a fake connected GATT client."""
    dev = MeRGBWDevice(MagicMock(address=TEST_ADDRESS, name="TG201A"), device_type=2)
    client = MagicMock()
    client.is_connected = True
    client.write_gatt_char = AsyncMock()
    dev._client = client
    return dev


async def test_late_ack_of_previous_command_is_ignored(device: MeRGBWDevice) -> None:
    """Ack of 0x01 arriving while SYNC_STATUS (0x00) is pending is ignored."""

    async def write(uuid, packet, response=False):
        # Late acknowledgment of the previous POWER command arrives first...
        device._handle_notification(0, POWER_ACK)
        # ...and the real SYNC_STATUS response only later.
        asyncio.get_running_loop().call_later(0.05, device._handle_notification, 0, SYNC_RESPONSE)

    device._client.write_gatt_char = AsyncMock(side_effect=write)

    result = await device._send_command(CMD_SYNC_STATUS)

    assert result == SYNC_RESPONSE


async def test_foreign_notifications_only_time_out(device: MeRGBWDevice) -> None:
    """If the controller never answers the command itself, the wait times out."""

    async def write(uuid, packet, response=False):
        device._handle_notification(0, POWER_ACK)

    device._client.write_gatt_char = AsyncMock(side_effect=write)

    assert await device._send_command(CMD_SYNC_STATUS) is None
    assert device._expected_command is None


async def test_expected_command_is_cleared_after_success(device: MeRGBWDevice) -> None:
    """After a successful exchange no command filter stays armed."""

    async def write(uuid, packet, response=False):
        asyncio.get_running_loop().call_later(0.01, device._handle_notification, 0, SYNC_RESPONSE)

    device._client.write_gatt_char = AsyncMock(side_effect=write)

    assert await device._send_command(CMD_SYNC_STATUS) == SYNC_RESPONSE
    assert device._expected_command is None


async def test_fire_and_forget_command_does_not_arm_filter(device: MeRGBWDevice) -> None:
    """wait_response=False must not leave a command filter armed."""
    assert await device._send_command(CMD_POWER, b"\x01", wait_response=False) == b""
    assert device._expected_command is None
