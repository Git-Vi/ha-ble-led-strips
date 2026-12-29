"""The BLE LED Strips integration.

One integration for several families of Bluetooth LE LED strip controllers.
Every strip is one config entry with a ``protocol`` key; each protocol has its
own driver in a subpackage and shares the config flow, services and registry
layout of this integration.
"""

from __future__ import annotations

import logging
import random

import voluptuous as vol

from homeassistant.components.bluetooth import (
    BluetoothCallbackMatcher,
    BluetoothChange,
    BluetoothScanningMode,
    BluetoothServiceInfoBleak,
    async_ble_device_from_address,
    async_register_callback,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    CONF_ADDRESS,
    EVENT_HOMEASSISTANT_STOP,
    Platform,
)
from homeassistant.core import Event, HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import (
    ConfigEntryError,
    ConfigEntryNotReady,
    ServiceValidationError,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er

from .const import (
    CONF_DELAY,
    CONF_MODEL,
    CONF_PROTOCOL,
    CONF_RESET,
    DEFAULT_DELAY,
    DEFAULT_DEVICE_TYPE,
    DEFAULT_RESET,
    DOMAIN,
    PROTOCOL_ELKBLEDOM,
    PROTOCOL_MERGBW,
    SERVICE_SEND_RAW,
    SERVICE_SET_RANDOM_COLOR,
    SERVICE_SET_RGB_COLOR,
    SERVICE_SET_SEGMENT_COLORS,
)
from .elkbledom.elkbledom import BLEDOMInstance
from .elkbledom.model import ensure_models_loaded
from .mergbw.light import get_light
from .mergbw.protocol import MeRGBWDevice
from .mergbw.segments import fill_segment_colors
from .util import format_address

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.LIGHT,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SWITCH,
]

# Largest single write accepted by send_raw. BLE writes are limited by the
# negotiated MTU; most controllers in this family use 9-byte commands.
MAX_RAW_COMMAND_BYTES = 244

SERVICE_SET_RANDOM_COLOR_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTITY_ID): cv.entity_ids,
        vol.Optional("brightness", default=255): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=255)
        ),
    }
)

SERVICE_SET_RGB_COLOR_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTITY_ID): cv.entity_ids,
        vol.Required("r"): vol.All(vol.Coerce(int), vol.Range(min=0, max=255)),
        vol.Required("g"): vol.All(vol.Coerce(int), vol.Range(min=0, max=255)),
        vol.Required("b"): vol.All(vol.Coerce(int), vol.Range(min=0, max=255)),
        vol.Optional("brightness", default=255): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=255)
        ),
    }
)


def _raw_command(value: object) -> list[int]:
    """Validate one raw command given as a hex string, e.g. "7e 07 31 04 07 ff ff 00 ef"."""
    text = str(value).replace(" ", "").replace(":", "").replace("-", "")
    try:
        data = bytes.fromhex(text)
    except ValueError as err:
        raise vol.Invalid(f"'{value}' is not a valid hex string") from err
    if not 1 <= len(data) <= MAX_RAW_COMMAND_BYTES:
        raise vol.Invalid(
            f"each command must be 1-{MAX_RAW_COMMAND_BYTES} bytes, got {len(data)}"
        )
    return list(data)


SERVICE_SEND_RAW_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTITY_ID): cv.entity_ids,
        vol.Required("commands"): vol.All(
            cv.ensure_list, vol.Length(min=1), [_raw_command]
        ),
        vol.Optional("delay_ms", default=80): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=5000)
        ),
    }
)


def _segment_colour(value: object) -> tuple[int, int, int]:
    """Validate one colour given as "#RRGGBB", "RRGGBB" or [r, g, b]."""
    if isinstance(value, str):
        text = value.strip().lstrip("#")
        if len(text) == 3:
            text = "".join(char * 2 for char in text)
        if len(text) != 6:
            raise vol.Invalid(f"'{value}' is not a hex colour like #RRGGBB")
        try:
            return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))
        except ValueError as err:
            raise vol.Invalid(
                f"'{value}' is not a hex colour like #RRGGBB"
            ) from err
    if isinstance(value, (list, tuple)) and len(value) == 3:
        try:
            channels = [int(channel) for channel in value]
        except (TypeError, ValueError) as err:
            raise vol.Invalid(f"'{value}' is not an RGB triple") from err
        if all(0 <= channel <= 255 for channel in channels):
            return (channels[0], channels[1], channels[2])
    raise vol.Invalid(f"'{value}' is not a colour (use '#RRGGBB' or [r, g, b])")


SERVICE_SET_SEGMENT_COLORS_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTITY_ID): cv.entity_ids,
        vol.Required("colors"): vol.All(
            cv.ensure_list, vol.Length(min=1, max=20), [_segment_colour]
        ),
    }
)


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate an old config entry to the current version.

    Version 1 stored the address in lower case.  Home Assistant's Bluetooth
    manager keys devices by the address as the scanner reports it (upper
    case), so a lower-case address can never be looked up.
    """
    _LOGGER.debug(
        "Migrating %s entry %s from version %s",
        DOMAIN,
        entry.entry_id,
        entry.version,
    )
    if entry.version > 2:
        return False
    if entry.version == 1:
        raw_address = str(entry.data.get(CONF_ADDRESS, "")).strip()
        new_data = dict(entry.data)
        if raw_address:
            new_data[CONF_ADDRESS] = format_address(raw_address)
        unique_id = entry.unique_id or raw_address
        hass.config_entries.async_update_entry(
            entry,
            data=new_data,
            unique_id=format_address(unique_id) if unique_id else None,
            version=2,
        )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up one BLE LED strip from a config entry."""
    hass.data.setdefault(DOMAIN, {})
    protocol = entry.data.get(CONF_PROTOCOL, PROTOCOL_MERGBW)
    address = format_address(str(entry.data[CONF_ADDRESS]))

    if protocol == PROTOCOL_MERGBW:
        instance: MeRGBWDevice | BLEDOMInstance = await _async_setup_mergbw(
            hass, entry
        )
    elif protocol == PROTOCOL_ELKBLEDOM:
        instance = await _async_setup_elkbledom(hass, entry)
    else:
        raise ConfigEntryError(f"Unsupported BLE LED protocol: {protocol}")

    hass.data[DOMAIN][entry.entry_id] = instance
    _LOGGER.debug("Set up %s strip %s", protocol, entry.data[CONF_ADDRESS])

    @callback
    def _async_device_updated(
        service_info: BluetoothServiceInfoBleak,
        change: BluetoothChange,
    ) -> None:
        """Keep the BLEDevice reference fresh for reconnects."""
        if service_info.connectable:
            instance.update_ble_device(service_info.device)

    entry.async_on_unload(
        async_register_callback(
            hass,
            _async_device_updated,
            BluetoothCallbackMatcher(address=address),
            BluetoothScanningMode.ACTIVE,
        )
    )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    async def _async_stop(_event: Event) -> None:
        """Close the connection when Home Assistant stops."""
        await _async_close(instance)

    entry.async_on_unload(
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _async_stop)
    )
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    _async_register_services(hass)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        instance = hass.data[DOMAIN].pop(entry.entry_id, None)
        if instance is not None:
            await _async_close(instance)
    return unload_ok


async def _async_setup_mergbw(
    hass: HomeAssistant, entry: ConfigEntry
) -> MeRGBWDevice:
    """Create the MeRGBW runtime for an entry."""
    address = format_address(str(entry.data[CONF_ADDRESS]))
    ble_device = async_ble_device_from_address(hass, address, connectable=True)
    if ble_device is None:
        raise ConfigEntryNotReady(
            f"Bluetooth device {address} was not found; will retry when it is discovered"
        )
    return MeRGBWDevice(
        ble_device, entry.data.get("device_type", DEFAULT_DEVICE_TYPE)
    )


async def _async_setup_elkbledom(
    hass: HomeAssistant, entry: ConfigEntry
) -> BLEDOMInstance:
    """Create the ELK-BLEDOM runtime for an entry."""
    await ensure_models_loaded(hass)
    reset = entry.options.get(
        CONF_RESET, entry.data.get(CONF_RESET, DEFAULT_RESET)
    )
    delay = entry.options.get(
        CONF_DELAY, entry.data.get(CONF_DELAY, DEFAULT_DELAY)
    )
    model = entry.options.get(CONF_MODEL) or entry.data.get(CONF_MODEL) or ""
    return BLEDOMInstance(
        format_address(str(entry.data[CONF_ADDRESS])), reset, delay, hass, model
    )


async def _async_close(instance: MeRGBWDevice | BLEDOMInstance) -> None:
    """Disconnect a runtime instance."""
    if isinstance(instance, MeRGBWDevice):
        await instance.disconnect()
    else:
        await instance.stop()


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload the entry when its options change."""
    await hass.config_entries.async_reload(entry.entry_id)


def _async_register_services(hass: HomeAssistant) -> None:
    """Register integration-wide services once."""
    if not hass.services.has_service(DOMAIN, SERVICE_SET_RANDOM_COLOR):

        async def handle_set_random_color(call: ServiceCall) -> None:
            """Set a random RGB color."""
            entity_ids = call.data[ATTR_ENTITY_ID]
            brightness = call.data.get("brightness", 255)
            r = random.randint(0, 255)
            g = random.randint(0, 255)
            b = random.randint(0, 255)
            await hass.services.async_call(
                "light",
                "turn_on",
                {
                    ATTR_ENTITY_ID: entity_ids,
                    "rgb_color": [r, g, b],
                    "brightness": brightness,
                },
                blocking=True,
            )
            _LOGGER.debug(
                "Random color RGB(%d, %d, %d) with brightness %d for %s",
                r,
                g,
                b,
                brightness,
                entity_ids,
            )

        hass.services.async_register(
            DOMAIN,
            SERVICE_SET_RANDOM_COLOR,
            handle_set_random_color,
            schema=SERVICE_SET_RANDOM_COLOR_SCHEMA,
        )

    if not hass.services.has_service(DOMAIN, SERVICE_SET_RGB_COLOR):

        async def handle_set_rgb_color(call: ServiceCall) -> None:
            """Set an explicit RGB color."""
            entity_ids = call.data[ATTR_ENTITY_ID]
            brightness = call.data.get("brightness", 255)
            await hass.services.async_call(
                "light",
                "turn_on",
                {
                    ATTR_ENTITY_ID: entity_ids,
                    "rgb_color": [
                        call.data["r"],
                        call.data["g"],
                        call.data["b"],
                    ],
                    "brightness": brightness,
                },
                blocking=True,
            )

        hass.services.async_register(
            DOMAIN,
            SERVICE_SET_RGB_COLOR,
            handle_set_rgb_color,
            schema=SERVICE_SET_RGB_COLOR_SCHEMA,
        )

    if not hass.services.has_service(DOMAIN, SERVICE_SEND_RAW):

        async def handle_send_raw(call: ServiceCall) -> None:
            """Write raw command bytes to an ELK-BLEDOM class controller."""
            ent_reg = er.async_get(hass)
            targets: list[tuple[str, BLEDOMInstance]] = []
            for entity_id in call.data[ATTR_ENTITY_ID]:
                entity_entry = ent_reg.async_get(entity_id)
                instance = (
                    hass.data.get(DOMAIN, {}).get(entity_entry.config_entry_id)
                    if entity_entry
                    else None
                )
                if not isinstance(instance, BLEDOMInstance):
                    raise ServiceValidationError(
                        f"{entity_id} is not an ELK-BLEDOM strip"
                    )
                targets.append((entity_id, instance))

            for entity_id, instance in targets:
                await instance.send_raw(
                    call.data["commands"], call.data["delay_ms"] / 1000
                )
                _LOGGER.debug(
                    "Sent %d raw command(s) to %s",
                    len(call.data["commands"]),
                    entity_id,
                )

        hass.services.async_register(
            DOMAIN,
            SERVICE_SEND_RAW,
            handle_send_raw,
            schema=SERVICE_SEND_RAW_SCHEMA,
        )

    if not hass.services.has_service(DOMAIN, SERVICE_SET_SEGMENT_COLORS):

        async def handle_set_segment_colors(call: ServiceCall) -> None:
            """Paint the segments of MeRGBW strips with static colours."""
            ent_reg = er.async_get(hass)
            colors = fill_segment_colors(list(call.data["colors"]))
            for entity_id in call.data[ATTR_ENTITY_ID]:
                entity_entry = ent_reg.async_get(entity_id)
                entry_id = entity_entry.config_entry_id if entity_entry else None
                device = hass.data.get(DOMAIN, {}).get(entry_id)
                if not isinstance(device, MeRGBWDevice):
                    raise ServiceValidationError(
                        f"{entity_id} is not a MeRGBW strip"
                    )
                light = get_light(hass, entry_id)
                if light is not None:
                    connected = await light.async_ensure_connected()
                else:
                    connected = device.is_connected or await device.connect()
                if not connected:
                    raise ServiceValidationError(
                        f"Could not connect to {entity_id}"
                    )
                if not await device.set_part_colors(colors):
                    raise ServiceValidationError(
                        f"{entity_id} did not accept the segment colours"
                    )
                if light is not None:
                    light.async_notify_changed()
                _LOGGER.debug("Set segment colours on %s", entity_id)

        hass.services.async_register(
            DOMAIN,
            SERVICE_SET_SEGMENT_COLORS,
            handle_set_segment_colors,
            schema=SERVICE_SET_SEGMENT_COLORS_SCHEMA,
        )
