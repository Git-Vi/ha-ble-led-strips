"""Discovery helpers for the MeRGBW protocol."""

from __future__ import annotations

import logging

from homeassistant.components.bluetooth import BluetoothServiceInfoBleak

from .const import DEVICE_TYPE_NAMES

_LOGGER = logging.getLogger(__name__)

# MeRGBW devices advertise the 16-bit service UUID 0x3519. The protocol
# documents call it the "[0x19, 0x35]" signature in the Type 2 advertising
# data; BLE presents it little-endian as 0x3519.
MERGBW_SERVICE_UUID = "00003519-0000-1000-8000-00805f9b34fb"


def is_mergbw(service_info: BluetoothServiceInfoBleak) -> bool:
    """Return True if the advertisement carries the MeRGBW service UUID."""
    return MERGBW_SERVICE_UUID in {
        str(uuid).lower() for uuid in service_info.service_uuids
    }


def parse_advertisement(service_info: BluetoothServiceInfoBleak) -> dict | None:
    """Parse a MeRGBW advertisement into a discovery dict, or None.

    The device type lives in the manufacturer data: byte 8 for devices seen in
    the field (bytes 9-18 are a null-padded ASCII model string), falling back
    to the byte 10 layout described in the protocol document.
    """
    service_uuids_str = {str(uuid).lower() for uuid in service_info.service_uuids}
    if MERGBW_SERVICE_UUID.lower() not in service_uuids_str:
        return None

    device_type = 2  # Default to RGB Line
    model = ""

    for mfr_id, mfr_data in service_info.manufacturer_data.items():
        _LOGGER.debug(
            "Parsing manufacturer data from mfr_id=%s: length=%d, data=%s",
            mfr_id,
            len(mfr_data),
            mfr_data.hex() if hasattr(mfr_data, "hex") else mfr_data,
        )

        # Observed layout: bytes 0-7 reserved, byte 8 device type, bytes 9-18 model
        if len(mfr_data) > 8:
            potential_device_type = mfr_data[8]
            if 1 <= potential_device_type <= 8:
                device_type = potential_device_type
                if len(mfr_data) >= 19:
                    try:
                        model = bytes(mfr_data[9:19]).decode("ascii").strip("\x00 ")
                    except (UnicodeDecodeError, IndexError):
                        model = ""

        # Fallback to the documented layout: byte 10 device type, bytes 11-20 model
        if device_type == 2 and len(mfr_data) > 10:
            potential_device_type = mfr_data[10]
            if 1 <= potential_device_type <= 8:
                device_type = potential_device_type
                if len(mfr_data) >= 21:
                    try:
                        model = bytes(mfr_data[11:21]).decode("ascii").strip("\x00 ")
                    except (UnicodeDecodeError, IndexError):
                        model = ""

    name = (service_info.name or "").strip("\x00 ") or "MeRGBW Light"

    _LOGGER.debug(
        "Device %s identified as type %d (%s), model: %s",
        name,
        device_type,
        DEVICE_TYPE_NAMES.get(device_type, "Unknown"),
        model or "Unknown",
    )

    return {
        "protocol": "mergbw",
        "device_type": device_type,
        "model": model,
        "name": name,
        "address": service_info.address,
    }
