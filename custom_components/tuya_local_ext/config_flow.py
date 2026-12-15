"""Config flow for Tuya Local Extended.

Flow:
  1. user      -> cloud credentials (region + client_id/secret + user_id)
  2. devices   -> multi-select which of the account's devices to add locally
  3. local     -> per-device LAN IP + protocol
  4. finish    -> entry created; local keys were fetched from the cloud

The local_key is fetched from the cloud at step 3 and stored in the entry. The
client_secret is stored too (the cloud is re-queried on reconfigure); Home
Assistant does not encrypt config entries, as documented in the README.

DP mapping (which DP is a socket, which is voltage, ...) uses verified defaults
and can be overridden per device through the options flow.
"""
from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, OptionsFlow
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .cloud_api import TuyaAuthError, TuyaCloudApi, TuyaCloudError
from .const import (
    CLOUD_REGIONS,
    CONF_CLIENT_ID,
    CONF_CLIENT_SECRET,
    CONF_CATEGORY,
    CONF_DEVICE_NAME,
    CONF_DEVICES,
    CONF_HOST,
    CONF_LOCAL_KEY,
    CONF_MODEL,
    CONF_POLL_INTERVAL,
    CONF_PRODUCT_NAME,
    CONF_PROTOCOL,
    CONF_REGION,
    CONF_SELECTED,
    CONF_SOCKET_DPS,
    CONF_USER_ID,
    CONF_METERS,
    DEFAULT_DP_MAP,
    DEFAULT_POLL_INTERVAL,
    DEFAULT_PROTOCOL,
    DEFAULT_SOCKET_DPS,
    DOMAIN,
    KIND_POWER,
    POLL_MAX,
    POLL_MIN,
    SCALES,
    SUPPORTED_PROTOCOLS,
    default_meters,
    meters_to_text,
    text_to_meters,
)

_LOGGER = logging.getLogger(__name__)

CREDENTIALS_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_REGION, default="us"): vol.In(list(CLOUD_REGIONS)),
        vol.Required(CONF_CLIENT_ID): str,
        vol.Required(CONF_CLIENT_SECRET): str,
        vol.Required(CONF_USER_ID): str,
    }
)


class TuyaLocalConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle setup via the UI."""

    VERSION = 1

    def __init__(self) -> None:
        self._region = "us"
        self._client_id = ""
        self._client_secret = ""
        self._user_id = ""
        self._cloud_devices: dict[str, dict[str, Any]] = {}
        self._selected: list[str] = []

    # -- step 1: credentials -------------------------------------------------
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            session = async_get_clientsession(self.hass)
            api = TuyaCloudApi(
                session,
                user_input[CONF_REGION],
                user_input[CONF_CLIENT_ID],
                user_input[CONF_CLIENT_SECRET],
                user_input[CONF_USER_ID],
            )
            try:
                await api.async_get_token()
                devices = await api.async_get_user_devices()
            except TuyaAuthError as err:
                _LOGGER.debug("Cloud auth rejected: %s", err)
                errors["base"] = "invalid_auth"
            except TuyaCloudError as err:
                _LOGGER.debug("Cloud error: %s", err)
                errors["base"] = "cross_region" if err.code == 2007 else "cannot_connect"
            else:
                # NOTE: set_unique_id is deliberately deferred to the LAST step
                # (async_step_local) — calling it here means a later failure
                # leaves the unique_id reserved, and every retry then aborts
                # with `already_in_progress` (shown in the UI as a generic
                # "Unknown error occurred").
                self._region = user_input[CONF_REGION]
                self._client_id = user_input[CONF_CLIENT_ID]
                self._client_secret = user_input[CONF_CLIENT_SECRET]
                self._user_id = user_input[CONF_USER_ID]
                self._cloud_devices = {d["id"]: d for d in devices if d.get("id")}
                if not self._cloud_devices:
                    errors["base"] = "no_devices_found"
                else:
                    return await self.async_step_devices()

        return self.async_show_form(
            step_id="user", data_schema=CREDENTIALS_SCHEMA, errors=errors
        )

    # -- step 2: which devices ----------------------------------------------
    async def async_step_devices(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Let the user pick which cloud devices to bring in locally."""
        errors: dict[str, str] = {}
        choices = {
            dev_id: f"{dev.get('name', dev_id)} ({dev.get('category', '?')})"
            for dev_id, dev in self._cloud_devices.items()
        }

        if user_input is not None:
            selected = list(user_input.get(CONF_SELECTED) or [])
            if not selected:
                errors["base"] = "no_devices_selected"
            else:
                self._selected = selected
                return await self.async_step_local()

        # cv.multi_select wants {value: label}; the default must be a dict of
        # {value: True} for the pre-selected entries (a plain list raises
        # "not a valid option").
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_SELECTED, default={key: True for key in choices}
                ): cv.multi_select(choices)
            }
        )
        return self.async_show_form(
            step_id="devices", data_schema=schema, errors=errors
        )

    # -- step 3: local host per device --------------------------------------
    async def async_step_local(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Collect IP + protocol per selected device and fetch local keys."""
        errors: dict[str, str] = {}
        session = async_get_clientsession(self.hass)
        api = TuyaCloudApi(
            session,
            self._region,
            self._client_id,
            self._client_secret,
            self._user_id,
        )
        try:
            await api.async_get_token()
        except TuyaCloudError as err:
            _LOGGER.debug("token refresh failed: %s", err)
            errors["base"] = "cannot_connect"

        schema_fields: dict[Any, Any] = {}
        for dev_id in self._selected:
            schema_fields[vol.Required(f"host_{dev_id}")] = str
            schema_fields[
                vol.Optional(f"protocol_{dev_id}", default=DEFAULT_PROTOCOL)
            ] = vol.In(SUPPORTED_PROTOCOLS)

        if user_input is not None and not errors:
            devices: dict[str, Any] = {}
            try:
                for dev_id in self._selected:
                    dev = self._cloud_devices[dev_id]
                    local_key = await api.async_get_local_key(dev_id)
                    if not local_key:
                        errors["base"] = "no_local_key"
                        break
                    devices[dev_id] = {
                        CONF_DEVICE_NAME: dev.get("name", dev_id),
                        CONF_HOST: user_input[f"host_{dev_id}"],
                        CONF_LOCAL_KEY: local_key,
                        CONF_PROTOCOL: user_input.get(
                            f"protocol_{dev_id}", DEFAULT_PROTOCOL
                        ),
                        CONF_CATEGORY: dev.get("category"),
                        CONF_PRODUCT_NAME: dev.get("product_name"),
                        CONF_MODEL: dev.get("model"),
                        CONF_SOCKET_DPS: _default_sockets(dev.get("category")),
                        # Energy meters are derived locally; seed one aggregate
                        # meter from the default power DP (editable in options).
                        CONF_METERS: default_meters(DEFAULT_DP_MAP),
                    }
            except TuyaCloudError as err:
                _LOGGER.debug("local key fetch failed: %s", err)
                errors["base"] = "cannot_connect"
            else:
                if not errors:
                    # Reserve the unique_id only now, when we are about to
                    # create the entry — never before, or a later failure would
                    # leave it locked and every retry would abort with
                    # `already_in_progress`.
                    await self.async_set_unique_id(self._user_id)
                    self._abort_if_unique_id_configured()
                    return self.async_create_entry(
                        title=f"Tuya Local ({self._user_id})",
                        data={
                            CONF_REGION: self._region,
                            CONF_CLIENT_ID: self._client_id,
                            CONF_CLIENT_SECRET: self._client_secret,
                            CONF_USER_ID: self._user_id,
                            CONF_DEVICES: devices,
                            CONF_POLL_INTERVAL: DEFAULT_POLL_INTERVAL,
                        },
                    )

        return self.async_show_form(
            step_id="local",
            data_schema=vol.Schema(schema_fields),
            errors=errors,
            description_placeholders={"count": str(len(self._selected))},
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return TuyaLocalOptionsFlow()


def _default_sockets(category: str | None) -> list[str]:
    """Return the DPs to expose as sockets based on the device category."""
    if category == "pc":
        return list(DEFAULT_SOCKET_DPS)
    return ["1"]


class TuyaLocalOptionsFlow(OptionsFlow):
    """Adjust the poll interval and the per-device energy meters."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        if user_input is not None:
            # The meters arrive as editable text; convert back to the list
            # structure the coordinator consumes.
            if CONF_METERS in user_input:
                user_input = dict(user_input)
                user_input[CONF_METERS] = text_to_meters(user_input[CONF_METERS])
            return self.async_create_entry(title="", data=user_input)

        current_interval = self.config_entry.options.get(
            CONF_POLL_INTERVAL,
            self.config_entry.data.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL),
        )
        current_meters = self.config_entry.options.get(
            CONF_METERS,
            self.config_entry.data.get(CONF_METERS)
            or default_meters(DEFAULT_DP_MAP),
        )
        schema = vol.Schema(
            {
                vol.Optional(CONF_POLL_INTERVAL, default=current_interval): vol.All(
                    int, vol.Range(min=POLL_MIN, max=POLL_MAX)
                ),
                vol.Optional(
                    CONF_METERS, default=meters_to_text(current_meters)
                ): str,
            }
        )
        return self.async_show_form(
            step_id="init",
            data_schema=schema,
        )
