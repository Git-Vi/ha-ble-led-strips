"""Constants for the BLE LED Strips integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "ble_led_strips"

# Config entry data keys
CONF_PROTOCOL: Final = "protocol"
CONF_ADDRESS: Final = "address"
CONF_NAME: Final = "name"
CONF_MODEL: Final = "model"
CONF_DEVICE_TYPE: Final = "device_type"
CONF_EFFECTS_CLASS: Final = "effects_class"

# Config entry options keys
CONF_RESET: Final = "reset"
CONF_DELAY: Final = "delay"
CONF_RESTORE_OFF_AFTER_RESET: Final = "restore_off_after_reset"
CONF_RESTORE_SCENE: Final = "restore_scene"

DEFAULT_RESET: Final = False
DEFAULT_DELAY: Final = 120
DEFAULT_RESTORE_OFF_AFTER_RESET: Final = False
DEFAULT_RESTORE_SCENE: Final = False
DEFAULT_DEVICE_TYPE: Final = 2  # MeRGBW "RGB Line/Strip"

# Supported BLE protocols. One config entry is one strip, one protocol.
PROTOCOL_MERGBW: Final = "mergbw"
PROTOCOL_ELKBLEDOM: Final = "elkbledom"
PROTOCOLS: Final = (PROTOCOL_MERGBW, PROTOCOL_ELKBLEDOM)
PROTOCOL_NAMES: Final = {
    PROTOCOL_MERGBW: "MeRGBW (TG201A and similar)",
    PROTOCOL_ELKBLEDOM: "ELK-BLEDOM / MELK and similar",
}

# Services
SERVICE_SET_RANDOM_COLOR: Final = "set_random_color"
SERVICE_SET_RGB_COLOR: Final = "set_rgb_color"
SERVICE_SEND_RAW: Final = "send_raw"
SERVICE_SET_SEGMENT_COLORS: Final = "set_segment_colors"
