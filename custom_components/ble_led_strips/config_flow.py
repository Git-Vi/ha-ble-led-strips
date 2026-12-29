"""Config flow for BLE LED Strips.

Single flow for every supported protocol: a strip is identified by its BLE
address, the protocol is derived from the advertisement (MeRGBW service UUID
or ELK-BLEDOM model name) and stored in the config entry.
"""

from __future__ import annotations

import logging
import re
from typing import Any

import voluptuous as vol

from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
)
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import callback

from .util import format_address

from .const import (
    CONF_DELAY,
    CONF_DEVICE_TYPE,
    CONF_EFFECTS_CLASS,
    CONF_MODEL,
    CONF_NAME,
    CONF_PROTOCOL,
    CONF_RESET,
    CONF_RESTORE_OFF_AFTER_RESET,
    CONF_RESTORE_SCENE,
    DEFAULT_DELAY,
    DEFAULT_DEVICE_TYPE,
    DEFAULT_RESET,
    DEFAULT_RESTORE_OFF_AFTER_RESET,
    DEFAULT_RESTORE_SCENE,
    DOMAIN,
    PROTOCOL_ELKBLEDOM,
    PROTOCOL_MERGBW,
    PROTOCOLS,
    PROTOCOL_NAMES,
)
from .elkbledom.const import EFFECTS_MAP
from .elkbledom.model import Model, ensure_models_loaded
from .mergbw.discovery import parse_advertisement as parse_mergbw_advertisement

_LOGGER = logging.getLogger(__name__)

MANUAL_ADDRESS = "manual"
_MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$")


def _normalize_address(value: str) -> str | None:
    """Return a canonical MAC address or None if the input is not one."""
    try:
        normalized = format_address(value)
    except (ValueError, TypeError):
        return None
    if not _MAC_RE.match(normalized):
        return None
    return normalized


async def async_describe_device(
    hass: Any, service_info: BluetoothServiceInfoBleak
) -> dict[str, Any] | None:
    """Identify a discovered strip and return its config entry description."""
    address = format_address(service_info.address)

    mergbw_info = parse_mergbw_advertisement(service_info)
    if mergbw_info is not None:
        return {
            CONF_PROTOCOL: PROTOCOL_MERGBW,
            CONF_ADDRESS: address,
            CONF_NAME: mergbw_info["name"],
            CONF_MODEL: mergbw_info["model"],
            CONF_DEVICE_TYPE: mergbw_info["device_type"],
        }

    name = (service_info.name or "").strip("\x00 ")
    if not name:
        return None

    await ensure_models_loaded(hass)
    model_manager = Model(hass)
    model = model_manager.detect_model(name)
    if model is None:
        return None

    description: dict[str, Any] = {
        CONF_PROTOCOL: PROTOCOL_ELKBLEDOM,
        CONF_ADDRESS: address,
        CONF_NAME: name,
        CONF_MODEL: model,
        CONF_EFFECTS_CLASS: model_manager.get_effects_class(model),
    }
    _LOGGER.debug("Discovered ELK-BLEDOM strip %s (%s), model %s", name, address, model)
    return description


class BleLedStripsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for BLE LED Strips."""

    VERSION = 2

    def __init__(self) -> None:
        """Initialize the flow."""
        self._discovery: dict[str, Any] | None = None
        self._discovered: dict[str, dict[str, Any]] = {}
        self._manual_address: str | None = None
        self._manual_name: str | None = None

    def _async_create_entry_from_info(
        self, info: dict[str, Any]
    ) -> ConfigFlowResult:
        """Create a config entry from a discovery description."""
        data: dict[str, Any] = {
            CONF_ADDRESS: info[CONF_ADDRESS],
            CONF_PROTOCOL: info[CONF_PROTOCOL],
            CONF_NAME: info.get(CONF_NAME) or info[CONF_ADDRESS],
            CONF_MODEL: info.get(CONF_MODEL) or "",
        }
        if info[CONF_PROTOCOL] == PROTOCOL_MERGBW:
            data[CONF_DEVICE_TYPE] = info.get(CONF_DEVICE_TYPE, DEFAULT_DEVICE_TYPE)
        elif info.get(CONF_EFFECTS_CLASS):
            data[CONF_EFFECTS_CLASS] = info[CONF_EFFECTS_CLASS]
        return self.async_create_entry(title=data[CONF_NAME], data=data)

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Handle a flow initialized by Bluetooth discovery."""
        await self.async_set_unique_id(format_address(discovery_info.address))
        self._abort_if_unique_id_configured()

        info = await async_describe_device(self.hass, discovery_info)
        if info is None:
            return self.async_abort(reason="not_supported")

        self._discovery = info
        self.context["title_placeholders"] = {"name": info[CONF_NAME]}
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm a discovered strip."""
        if self._discovery is None:
            return self.async_abort(reason="not_supported")

        if user_input is not None:
            return self._async_create_entry_from_info(self._discovery)

        self._set_confirm_only()
        return self.async_show_form(
            step_id="bluetooth_confirm",
            description_placeholders={
                "name": self._discovery[CONF_NAME],
                "protocol": PROTOCOL_NAMES.get(
                    self._discovery[CONF_PROTOCOL], self._discovery[CONF_PROTOCOL]
                ),
                "model": self._discovery.get(CONF_MODEL) or "Unknown",
            },
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick a discovered strip or enter an address manually."""
        if user_input is not None:
            address = user_input[CONF_ADDRESS]
            if address == MANUAL_ADDRESS:
                return await self.async_step_manual()
            info = self._discovered.get(address)
            if info is None:
                return self.async_abort(reason="unknown_device")
            await self.async_set_unique_id(address)
            self._abort_if_unique_id_configured()
            return self._async_create_entry_from_info(info)

        current_addresses = self._async_current_ids()
        self._discovered = {}
        for service_info in async_discovered_service_info(self.hass, connectable=True):
            address = format_address(service_info.address)
            if address in current_addresses or address in self._discovered:
                continue
            info = await async_describe_device(self.hass, service_info)
            if info is not None:
                self._discovered[address] = info

        if not self._discovered:
            return await self.async_step_manual()

        choices = {
            address: f"{info[CONF_NAME]} ({info[CONF_PROTOCOL]})"
            for address, info in self._discovered.items()
        }
        choices[MANUAL_ADDRESS] = "Manually enter a Bluetooth address"
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {vol.Required(CONF_ADDRESS): vol.In(choices)}
            ),
        )

    async def async_step_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Enter the address and protocol of a strip that is not advertising."""
        errors: dict[str, str] = {}
        if user_input is not None:
            address = _normalize_address(user_input[CONF_ADDRESS])
            if address is None:
                errors[CONF_ADDRESS] = "invalid_address"
            else:
                await self.async_set_unique_id(address)
                self._abort_if_unique_id_configured()
                self._manual_address = address
                self._manual_name = (user_input.get(CONF_NAME) or "").strip() or address
                if user_input[CONF_PROTOCOL] == PROTOCOL_ELKBLEDOM:
                    return await self.async_step_manual_model()
                return self.async_create_entry(
                    title=self._manual_name,
                    data={
                        CONF_ADDRESS: address,
                        CONF_PROTOCOL: PROTOCOL_MERGBW,
                        CONF_NAME: self._manual_name,
                        CONF_MODEL: "",
                        CONF_DEVICE_TYPE: DEFAULT_DEVICE_TYPE,
                    },
                )

        return self.async_show_form(
            step_id="manual",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ADDRESS): str,
                    vol.Required(
                        CONF_PROTOCOL, default=PROTOCOL_ELKBLEDOM
                    ): vol.In(PROTOCOL_NAMES),
                    vol.Optional(CONF_NAME): str,
                }
            ),
            errors=errors,
        )

    async def async_step_manual_model(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick the controller model for a manually added ELK-BLEDOM strip."""
        if self._manual_address is None:
            return self.async_abort(reason="not_supported")

        await ensure_models_loaded(self.hass)
        model_manager = Model(self.hass)
        models = model_manager.get_models_display_dict()

        if user_input is not None:
            model = user_input[CONF_MODEL]
            data: dict[str, Any] = {
                CONF_ADDRESS: self._manual_address,
                CONF_PROTOCOL: PROTOCOL_ELKBLEDOM,
                CONF_NAME: self._manual_name,
                CONF_MODEL: model,
                CONF_EFFECTS_CLASS: model_manager.get_effects_class(model),
            }
            return self.async_create_entry(title=self._manual_name or self._manual_address, data=data)

        return self.async_show_form(
            step_id="manual_model",
            data_schema=vol.Schema({vol.Required(CONF_MODEL): vol.In(models)}),
            description_placeholders={"name": self._manual_name or ""},
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return BleLedStripsOptionsFlow()


class BleLedStripsOptionsFlow(OptionsFlow):
    """Options for one strip: protocol-specific tuning."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage options."""
        entry = self.config_entry
        protocol = entry.data.get(CONF_PROTOCOL, PROTOCOL_MERGBW)

        if protocol == PROTOCOL_MERGBW:
            if user_input is not None:
                return self.async_create_entry(
                    title="",
                    data={
                        CONF_RESTORE_OFF_AFTER_RESET: user_input[
                            CONF_RESTORE_OFF_AFTER_RESET
                        ],
                        CONF_RESTORE_SCENE: user_input.get(
                            CONF_RESTORE_SCENE, DEFAULT_RESTORE_SCENE
                        ),
                    },
                )
            return self.async_show_form(
                step_id="init",
                data_schema=vol.Schema(
                    {
                        vol.Optional(
                            CONF_RESTORE_OFF_AFTER_RESET,
                            default=entry.options.get(
                                CONF_RESTORE_OFF_AFTER_RESET,
                                DEFAULT_RESTORE_OFF_AFTER_RESET,
                            ),
                        ): bool,
                        vol.Optional(
                            CONF_RESTORE_SCENE,
                            default=entry.options.get(
                                CONF_RESTORE_SCENE,
                                DEFAULT_RESTORE_SCENE,
                            ),
                        ): bool,
                    }
                ),
            )

        await ensure_models_loaded(self.hass)
        model_manager = Model(self.hass)
        models = model_manager.get_models_display_dict()
        current_model = entry.options.get(CONF_MODEL) or entry.data.get(CONF_MODEL)
        current_effects_class = entry.options.get(
            CONF_EFFECTS_CLASS
        ) or entry.data.get(CONF_EFFECTS_CLASS)

        if user_input is not None:
            new_options: dict[str, Any] = {
                CONF_RESET: user_input[CONF_RESET],
                CONF_DELAY: user_input[CONF_DELAY],
            }
            if CONF_MODEL in user_input:
                new_options[CONF_MODEL] = user_input[CONF_MODEL]
            if CONF_EFFECTS_CLASS in user_input:
                new_options[CONF_EFFECTS_CLASS] = user_input[CONF_EFFECTS_CLASS]
            return self.async_create_entry(title="", data=new_options)

        schema: dict[Any, Any] = {
            vol.Optional(
                CONF_RESET,
                default=entry.options.get(CONF_RESET, DEFAULT_RESET),
            ): bool,
            vol.Optional(
                CONF_DELAY,
                default=entry.options.get(CONF_DELAY, DEFAULT_DELAY),
            ): vol.All(vol.Coerce(int), vol.Range(min=0, max=3600)),
        }
        if models:
            if current_model in models:
                schema[vol.Optional(CONF_MODEL, default=current_model)] = vol.In(models)
            else:
                schema[vol.Optional(CONF_MODEL)] = vol.In(models)
        effects_classes = {name: name for name in EFFECTS_MAP}
        if effects_classes:
            if current_effects_class in effects_classes:
                schema[
                    vol.Optional(CONF_EFFECTS_CLASS, default=current_effects_class)
                ] = vol.In(effects_classes)
            else:
                schema[vol.Optional(CONF_EFFECTS_CLASS)] = vol.In(effects_classes)

        return self.async_show_form(
            step_id="init", data_schema=vol.Schema(schema)
        )
