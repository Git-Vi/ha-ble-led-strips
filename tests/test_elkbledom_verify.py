"""Tests for power-command verification of the ELK-BLEDOM family.

Power commands are written without a GATT response, so a dropped frame used to
leave Home Assistant showing "off" while the strip was still lit.  The driver
now repeats the command while the controller keeps reporting the old state
(answering the 7e 00 01 fa query with a 0x01 status frame) and raises when the
controller ignores every attempt.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.ble_led_strips.elkbledom import elkbledom as elkbledom_module
from custom_components.ble_led_strips.elkbledom.elkbledom import BLEDOMInstance
from custom_components.ble_led_strips.elkbledom.model import (
    Model,
    ensure_models_loaded,
)

ADDRESS = "BE:28:C9:00:2E:02"
MODEL = "MELK-OF10"
QUERY_CMD = [0x7E, 0x00, 0x01, 0xFA, 0x00, 0x00, 0x00, 0x00, 0xEF]


def status_frame(is_on: bool) -> bytearray:
    """Build the 0x01 status answer to a query command."""
    return bytearray([0x7E, 0x00, 0x01, 0x23 if is_on else 0x24, 0xFF, 0xFF, 0xFF, 0xFF, 0xEF])


class FakeClient:
    """Minimal GATT client: records writes and answers status queries."""

    def __init__(self, instance: BLEDOMInstance, answers: list[bool] | None) -> None:
        self.is_connected = True
        self.writes: list[bytes] = []
        self._instance = instance
        self._answers = list(answers) if answers is not None else None

    async def write_gatt_char(self, _uuid, data, response: bool = False) -> None:
        payload = bytes(data)
        self.writes.append(payload)
        if self._answers is None:
            return
        if list(payload) == QUERY_CMD:
            answer = self._answers.pop(0) if self._answers else False
            asyncio.get_running_loop().call_soon(
                self._instance._notification_handler, 0, status_frame(answer)
            )

    @property
    def command_writes(self) -> list[bytes]:
        return [w for w in self.writes if list(w) != QUERY_CMD]

    @property
    def query_writes(self) -> list[bytes]:
        return [w for w in self.writes if list(w) == QUERY_CMD]


async def _make_instance(
    hass: HomeAssistant,
    answers: list[bool] | None = None,
    *,
    model_name: str = MODEL,
    notifications: bool = True,
    is_on: bool = True,
) -> BLEDOMInstance:
    await ensure_models_loaded(hass)
    inst = object.__new__(BLEDOMInstance)
    inst.loop = asyncio.get_running_loop()
    inst._address = ADDRESS
    inst._model = Model(hass)
    inst._model_name = model_name
    inst._device = SimpleNamespace(name=model_name, address=ADDRESS)
    inst._device_data = None
    inst._delay = 120
    inst._is_on = is_on
    inst._notifications_enabled = notifications
    inst._status_event = asyncio.Event()
    inst._pending_power_writes = 0
    inst._command_lock = asyncio.Lock()
    inst._connect_lock = asyncio.Lock()
    inst._write_uuid = "0000fff3-0000-1000-8000-00805f9b34fb"
    inst._read_uuid = "0000fff4-0000-1000-8000-00805f9b34fb"
    inst._client = FakeClient(inst, answers)

    async def fake_write(data):
        await inst._write_while_connected(data)

    inst._write = fake_write  # skip connect/handshake in these unit tests
    return inst


@pytest.fixture(autouse=True)
def fast_verify(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep verification delays out of the test runtime."""
    monkeypatch.setattr(elkbledom_module, "POWER_VERIFY_DELAY", 0)
    monkeypatch.setattr(elkbledom_module, "POWER_QUERY_TIMEOUT", 0.2)


async def test_turn_off_is_repeated_until_controller_reports_off(hass: HomeAssistant) -> None:
    """First status answer still says "on": the OFF frame is sent again."""
    inst = await _make_instance(hass, answers=[True, False])

    await inst.turn_off()

    assert inst.is_on is False
    assert len(inst._client.command_writes) == 2
    assert len(inst._client.query_writes) == 2


async def test_turn_off_without_repeat_when_confirmed(hass: HomeAssistant) -> None:
    """A single OFF frame that the controller confirms is not repeated."""
    inst = await _make_instance(hass, answers=[False])

    await inst.turn_off()

    assert inst.is_on is False
    assert len(inst._client.command_writes) == 1
    assert len(inst._client.query_writes) == 1


async def test_turn_off_raises_when_controller_stays_on(hass: HomeAssistant) -> None:
    """The controller ignores all attempts: error for the UI, state stays on."""
    inst = await _make_instance(hass, answers=[True, True, True])

    with pytest.raises(HomeAssistantError) as err:
        await inst.turn_off()

    assert err.value.translation_key == "power_not_applied"
    assert inst.is_on is True
    assert len(inst._client.command_writes) == 3
    assert len(inst._client.query_writes) == 3


async def test_turn_off_keeps_optimistic_state_without_status_answer(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No answer to the query (write-only controller): no repeat, no error."""
    monkeypatch.setattr(elkbledom_module, "POWER_QUERY_TIMEOUT", 0.05)
    inst = await _make_instance(hass, answers=None)

    await inst.turn_off()

    assert inst.is_on is False
    assert len(inst._client.command_writes) == 1
    assert len(inst._client.query_writes) == 1


async def test_no_query_when_notifications_are_unavailable(hass: HomeAssistant) -> None:
    """Without notifications the answer cannot be read, so nothing is queried."""
    inst = await _make_instance(hass, answers=[True], notifications=False)

    assert inst.can_verify_power is False
    await inst.turn_off()

    assert inst.is_on is False
    assert inst._client.query_writes == []


async def test_bledob_models_are_not_verified(hass: HomeAssistant) -> None:
    """ELK-BLEDOB was excluded: brightness traffic uses command 0x01 too."""
    inst = await _make_instance(hass, answers=[True], model_name="ELK-BLEDOB")

    assert inst.can_verify_power is False
    await inst.turn_off()

    assert inst._client.query_writes == []


async def test_status_handler_signals_only_on_power_bytes(hass: HomeAssistant) -> None:
    """Brightness traffic must not be taken for a status answer."""
    inst = await _make_instance(hass, answers=None)

    inst._notification_handler(0, bytearray([0x7E, 0x00, 0x01, 0x0A, 0xFF, 0xFF, 0xFF, 0xFF, 0xEF]))
    assert not inst._status_event.is_set()

    inst._notification_handler(0, status_frame(False))
    assert inst._status_event.is_set()
    assert inst.is_on is False


async def test_restore_power_frame_is_skipped_while_power_command_is_queued(
    hass: HomeAssistant,
) -> None:
    """The post-handshake ON frame must not duplicate (and pre-light) OFF."""
    inst = await _make_instance(hass, answers=None)

    inst._is_on = True
    assert inst._restore_power_allowed(True) is True
    inst._pending_power_writes = 1
    assert inst._restore_power_allowed(True) is False
    inst._pending_power_writes = 0
    inst._is_on = False
    assert inst._restore_power_allowed(True) is False
    assert inst._restore_power_allowed(False) is False


async def test_pending_power_write_counter_wraps_the_write(hass: HomeAssistant) -> None:
    """The counter is set while the power frame is being written."""
    inst = await _make_instance(hass, answers=None)
    seen: list[int] = []

    async def recording_write(data):
        seen.append(inst._pending_power_writes)
        await inst._write_while_connected(data)

    inst._write = recording_write
    await inst._write_power(inst._model.get_turn_off_cmd(MODEL), False)

    assert seen == [1]
    assert inst._pending_power_writes == 0


async def test_pending_power_write_counter_is_restored_on_error(hass: HomeAssistant) -> None:
    """A failed write leaves neither the counter nor the state changed."""
    inst = await _make_instance(hass, answers=None)
    inst._write = AsyncMock(side_effect=OSError("boom"))
    inst._is_on = True

    with pytest.raises(OSError):
        await inst._write_power(inst._model.get_turn_on_cmd(MODEL), True)

    assert inst._pending_power_writes == 0
    assert inst.is_on is True
