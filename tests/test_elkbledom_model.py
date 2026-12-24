"""Tests for the ELK-BLEDOM model database and detection."""
from __future__ import annotations

from homeassistant.core import HomeAssistant

from custom_components.ble_led_strips.elkbledom.model import (
    Model,
    ensure_models_loaded,
)


class TestModelsDatabase:
    """The vendored models.json / definitions.json must stay loadable."""

    async def test_models_load(self, hass: HomeAssistant) -> None:
        data = await ensure_models_loaded(hass)
        assert data
        manager = Model(hass)
        names = manager.get_models()
        assert "ELK-BLEDOM" in names
        assert "MELK-OF10" in names
        assert len(names) >= 20

    async def test_detect_model_by_name(self, hass: HomeAssistant) -> None:
        await ensure_models_loaded(hass)
        manager = Model(hass)
        assert manager.detect_model("ELK-BLEDOM1234") == "ELK-BLEDOM"
        assert manager.detect_model("MELK-OF10") == "MELK-OF10"
        assert manager.detect_model("Some other device") is None

    async def test_detect_model_by_handle(self, hass: HomeAssistant) -> None:
        await ensure_models_loaded(hass)
        manager = Model(hass)
        assert manager.detect_model_by_handle("ELK-BLEDOM", 13) == "ELK-BLEDOM#13"

    async def test_commands_present(self, hass: HomeAssistant) -> None:
        await ensure_models_loaded(hass)
        manager = Model(hass)
        on_cmd = manager.get_turn_on_cmd("ELK-BLEDOM")
        off_cmd = manager.get_turn_off_cmd("ELK-BLEDOM")
        assert on_cmd and on_cmd[0] == 0x7E and on_cmd[-1] == 0xEF
        assert off_cmd and off_cmd[-1] == 0xEF
        assert manager.get_write_uuid("ELK-BLEDOM")
        assert manager.get_effects_class("ELK-BLEDOM") == "EFFECTS"
