"""Shared helpers for the BLE LED Strips integration."""

from __future__ import annotations

from homeassistant.helpers.device_registry import format_mac


def format_address(value: str) -> str:
    """Return a MAC address in the canonical Home Assistant Bluetooth form.

    The Bluetooth manager keys devices by the address exactly as the scanner
    reports it: upper case, colon separated.  ``format_mac`` lower-cases, so a
    lower-case address stored in the config entry never matches a scanned
    device (``async_ble_device_from_address`` returns ``None`` and callback
    matchers are indexed under the upper-case key).
    """
    return format_mac(value).upper()
