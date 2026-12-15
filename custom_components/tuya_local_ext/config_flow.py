"""Config flow for Tuya Local Extended.

Flow:
  1. user      -> cloud credentials (region + client_id/secret + user_id)
  2. devices   -> multi-select which of the account's devices to add locally
  3. local     -> per-device LAN IP + protocol
  4. finish    -> entry created; local keys were fetched from the cloud

After setup, devices are added/edited through the OPTIONS flow, which offers a
menu (add device / edit device / settings). "Add device" re-queries the cloud
with the credentials already stored in the entry and lets you pick ONE device
at a time, so the account can grow without recreating the integration.

The local_key is fetched from the cloud and stored in the entry, as is the
client_secret (the cloud is re-queried on add/reconfigure); Home Assistant does
not encrypt config entries, as documented in the README.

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
from .local_device import detect_protocol
from .const import (
    AUTO_PROTOCOL,
    CLOUD_REGIONS,
    CONF_CLIENT_ID,
    CONF_CLIENT_SECRET,
    CONF_CATEGORY,
    CONF_CONNECTION,
    CONF_DEVICE_NAME,
    CONF_DEVICE_ID,
    CONF_DEVICES,
    CONF_DP_SPEC,
    CONF_HOST,
    CONF_LOCAL_KEY,
    CONF_MODEL,
    CONF_POLL_INTERVAL,
    CONF_PRODUCT_NAME,
    CONF_PROTOCOL,
    CONF_REFRESH_SPEC,
    CONF_REGION,
    CONF_SELECTED,
    CONF_SOCKET_DPS,
    CONF_USER_ID,
    CONF_METERS,
    CONNECTION_CLOUD,
    CONNECTION_LOCAL,
    DEFAULT_DP_MAP,
    DEFAULT_POLL_INTERVAL,
    DEFAULT_PROTOCOL,
    DEFAULT_SOCKET_DPS,
    DOMAIN,
    POLL_MAX,
    POLL_MIN,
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
                vol.Optional(f"protocol_{dev_id}", default=AUTO_PROTOCOL)
            ] = vol.In([AUTO_PROTOCOL, *SUPPORTED_PROTOCOLS])

        if user_input is not None and not errors:
            devices: dict[str, Any] = {}
            try:
                for dev_id in self._selected:
                    dev = self._cloud_devices[dev_id]
                    local_key = await api.async_get_local_key(dev_id)
                    if not local_key:
                        errors["base"] = "no_local_key"
                        break
                    host = user_input[f"host_{dev_id}"]
                    choice = user_input.get(f"protocol_{dev_id}", AUTO_PROTOCOL)
                    if choice == AUTO_PROTOCOL:
                        choice, _dps = await self.hass.async_add_executor_job(
                            detect_protocol, dev_id, host, local_key
                        )
                        if choice is None:
                            errors["base"] = "cannot_detect_protocol"
                            break
                    spec = await self._fetch_spec(api, dev_id)
                    devices[dev_id] = {
                        CONF_DEVICE_NAME: dev.get("name", dev_id),
                        CONF_CONNECTION: CONNECTION_LOCAL,
                        CONF_HOST: host,
                        CONF_LOCAL_KEY: local_key,
                        CONF_PROTOCOL: choice,
                        CONF_CATEGORY: dev.get("category"),
                        CONF_PRODUCT_NAME: dev.get("product_name"),
                        CONF_MODEL: dev.get("model"),
                        CONF_DP_SPEC: spec or [],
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


def _parse_dps(value: Any, fallback: list[str] | None = None) -> list[str]:
    """Parse a comma/space separated list of DP ids into a list of strings.

    The edit form renders the socket DPs as a plain string ("1, 2, 3"); here it
    is turned back into the list the coordinator consumes.  An empty/blank input
    falls back to the provided default so a device never ends up with no socket.
    """
    if isinstance(value, (list, tuple)):
        dps = [str(v).strip() for v in value if str(v).strip()]
    else:
        raw = str(value or "").replace(",", " ")
        dps = [tok for tok in raw.split() if tok]
    return dps or list(fallback if fallback is not None else ["1"])


class TuyaLocalOptionsFlow(OptionsFlow):
    """Menu: add a device, edit a device, or change settings.

    The entry is a single "hub" holding a `devices` dict.  Everything a user
    needs after the initial setup lives here.  Steps:

      init            -> menu
      add_device      -> pick one cloud device not yet added
      add_device_local-> LAN IP + protocol for that device (key from cloud)
      edit_device     -> pick a configured device
      edit_device_conf-> LAN IP + protocol + socket DPs for that device
      settings        -> poll interval + energy meters (applies once, on submit)
    """

    def __init__(self) -> None:
        self._cloud_devices: dict[str, dict[str, Any]] = {}
        self._pending_id: str | None = None
        self._edit_id: str | None = None

    # -- helpers -------------------------------------------------------------
    @property
    def _data(self) -> dict[str, Any]:
        return dict(self.config_entry.data)

    @property
    def _devices(self) -> dict[str, Any]:
        return dict(self.config_entry.data.get(CONF_DEVICES) or {})

    @property
    def _options(self) -> dict[str, Any]:
        return dict(self.config_entry.options)

    @property
    def _interval(self) -> int:
        return self.config_entry.options.get(
            CONF_POLL_INTERVAL,
            self.config_entry.data.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL),
        )

    @property
    def _meters(self) -> Any:
        return self._options.get(CONF_METERS) or self.config_entry.data.get(
            CONF_METERS
        ) or default_meters(DEFAULT_DP_MAP)

    def _cloud_api(self) -> TuyaCloudApi:
        """Build a cloud client from the credentials already stored."""
        return TuyaCloudApi(
            async_get_clientsession(self.hass),
            self._data.get(CONF_REGION, "us"),
            self._data.get(CONF_CLIENT_ID, ""),
            self._data.get(CONF_CLIENT_SECRET, ""),
            self._data.get(CONF_USER_ID, ""),
        )

    def _save(self, *, options: dict[str, Any] | None = None,
              data: dict[str, Any] | None = None) -> FlowResult:
        """Persist changes.

        The legacy options flow only replaces the OPTIONS dict; devices live in
        the entry DATA, so when devices change we must update the entry too.
        HA 2024.4+ exposes `self.async_update_and_abort` for that; the data +
        options are merged in a single, atomic write and the entry is then
        reloaded by the existing update listener.
        """
        new_options = self._options if options is None else options
        if data is not None:
            new_data = data
            updater = getattr(self, "async_update_and_abort", None)
            if updater is not None:
                return updater(
                    self.config_entry,
                    title=self.config_entry.title,
                    data=new_data,
                    options=new_options,
                )
            # Fallback for older HA: options cannot carry `devices`, so write
            # the entry data directly and reload it.  `hass.config_entries`
            # persists the change and the update listener triggers the reload.
            self.hass.config_entries.async_update_entry(
                self.config_entry, data=new_data, options=new_options
            )
            self.hass.async_create_task(
                self.hass.config_entries.async_reload(self.config_entry.entry_id)
            )
            return self.async_create_entry(title="", data=new_options)
        return self.async_create_entry(title="", data=new_options)

    # -- init / menu ---------------------------------------------------------
    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        return self.async_show_menu(
            step_id="init",
            menu_options=["add_device", "edit_device", "settings"],
        )

    # -- settings (poll interval + meters) -----------------------------------
    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        if user_input is not None:
            options = self._options
            options[CONF_POLL_INTERVAL] = user_input[CONF_POLL_INTERVAL]
            if CONF_METERS in user_input:
                options[CONF_METERS] = text_to_meters(user_input[CONF_METERS])
            return self._save(options=options)

        schema = vol.Schema(
            {
                vol.Optional(CONF_POLL_INTERVAL, default=self._interval): vol.All(
                    int, vol.Range(min=POLL_MIN, max=POLL_MAX)
                ),
                vol.Optional(
                    CONF_METERS, default=meters_to_text(self._meters)
                ): str,
            }
        )
        return self.async_show_form(step_id="settings", data_schema=schema)

    # -- add device ----------------------------------------------------------
    async def async_step_add_device(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """List the account's cloud devices that are not added yet."""
        errors: dict[str, str] = {}

        if not self._cloud_devices:
            try:
                api = self._cloud_api()
                await api.async_get_token()
                devices = await api.async_get_user_devices()
            except TuyaAuthError as err:
                _LOGGER.debug("Cloud auth rejected: %s", err)
                errors["base"] = "invalid_auth"
            except TuyaCloudError as err:
                _LOGGER.debug("Cloud error: %s", err)
                errors["base"] = "cross_region" if err.code == 2007 else "cannot_connect"
            else:
                self._cloud_devices = {d["id"]: d for d in devices if d.get("id")}

        if not errors:
            added = set(self._devices)
            available = {
                dev_id: dev
                for dev_id, dev in self._cloud_devices.items()
                if dev_id not in added
            }
            if not available:
                # Nothing new to add — show it as a form error, not a crash.
                errors["base"] = "no_new_devices"

        if user_input is not None and not errors:
            self._pending_id = user_input[CONF_DEVICE_ID]
            return await self.async_step_add_device_local()

        if errors:
            return self.async_show_form(
                step_id="add_device",
                data_schema=vol.Schema({}),
                errors=errors,
            )

        choices = {
            dev_id: f"{dev.get('name', dev_id)} ({dev.get('category', '?')})"
            for dev_id, dev in available.items()
        }
        return self.async_show_form(
            step_id="add_device",
            data_schema=vol.Schema(
                {vol.Required(CONF_DEVICE_ID): vol.In(choices)}
            ),
            errors=errors,
            description_placeholders={"count": str(len(choices))},
        )

    async def async_step_add_device_local(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Connection mode + (for local) LAN IP and protocol for the device.

        Connection mode:
          * auto (default): probe the LAN; if the device does not answer
            (battery/sleep devices like smart locks report 905 Device Unreachable)
            fall back to CLOUD, which queues reads and commands.
          * local: LAN only (IP + auto-detected protocol).
          * cloud: never open a socket — read/command through the Tuya cloud.
        """
        errors: dict[str, str] = {}
        dev_id = self._pending_id
        dev = self._cloud_devices.get(dev_id or "", {})

        if user_input is not None:
            api = self._cloud_api()
            mode = user_input.get(CONF_CONNECTION, "auto")
            host = (user_input.get(CONF_HOST) or "").strip()
            interval = user_input.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL)
            spec: list[dict] = []
            try:
                await api.async_get_token()
                local_key = await api.async_get_local_key(dev_id)
                spec = await self._fetch_spec(api, dev_id)
            except TuyaCloudError as err:
                _LOGGER.debug("cloud fetch failed: %s", err)
                errors["base"] = "cannot_connect"
            else:
                if mode == "cloud":
                    return self._store_new_device(
                        dev_id, dev, "", local_key, DEFAULT_PROTOCOL, spec,
                        connection=CONNECTION_CLOUD, poll_interval=interval,
                    )
                if not local_key:
                    errors["base"] = "no_local_key"
                elif not host:
                    errors["base"] = "host_required"
                else:
                    choice = user_input.get(CONF_PROTOCOL, AUTO_PROTOCOL)
                    if choice == AUTO_PROTOCOL:
                        detected, _dps = await self.hass.async_add_executor_job(
                            detect_protocol, dev_id, host, local_key
                        )
                        if detected is None:
                            if mode == "auto":
                                # Not reachable on the LAN -> cloud (sleep device).
                                _LOGGER.info(
                                    "%s not reachable locally; adding in CLOUD mode",
                                    dev_id,
                                )
                                return self._store_new_device(
                                    dev_id, dev, "", local_key, DEFAULT_PROTOCOL,
                                    spec, connection=CONNECTION_CLOUD,
                                    poll_interval=interval,
                                )
                            errors["base"] = "cannot_detect_protocol"
                        else:
                            return self._store_new_device(
                                dev_id, dev, host, local_key, detected, spec,
                                connection=CONNECTION_LOCAL, poll_interval=interval,
                            )
                    else:
                        return self._store_new_device(
                            dev_id, dev, host, local_key, choice, spec,
                            connection=CONNECTION_LOCAL, poll_interval=interval,
                        )

        return self.async_show_form(
            step_id="add_device_local",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_CONNECTION, default="auto"
                    ): vol.In(["auto", CONNECTION_LOCAL, CONNECTION_CLOUD]),
                    vol.Optional(CONF_HOST, default=""): str,
                    vol.Optional(CONF_PROTOCOL, default=AUTO_PROTOCOL): vol.In(
                        [AUTO_PROTOCOL, *SUPPORTED_PROTOCOLS]
                    ),
                    vol.Optional(
                        CONF_POLL_INTERVAL, default=DEFAULT_POLL_INTERVAL
                    ): vol.All(int, vol.Range(min=POLL_MIN, max=POLL_MAX)),
                }
            ),
            errors=errors,
            description_placeholders={
                "name": dev.get("name", dev_id or ""),
                "category": dev.get("category", "?"),
            },
        )

    async def _fetch_spec(self, api: TuyaCloudApi, dev_id: str) -> list[dict]:
        """Fetch the device's cloud thing-model spec (best effort; [] on error)."""
        try:
            return await api.async_get_model(dev_id)
        except TuyaCloudError as err:
            _LOGGER.debug("model fetch failed for %s: %s", dev_id, err)
            return []

    def _store_new_device(
        self, dev_id: str, dev: dict[str, Any], host: str, local_key: str,
        protocol: str, spec: list[dict] | None = None,
        connection: str = CONNECTION_LOCAL,
        poll_interval: int = DEFAULT_POLL_INTERVAL,
    ) -> FlowResult:
        """Append a newly configured device to the entry and persist it."""
        devices = self._devices
        devices[dev_id] = {
            CONF_DEVICE_NAME: dev.get("name", dev_id),
            CONF_CONNECTION: connection,
            CONF_HOST: host,
            CONF_LOCAL_KEY: local_key,
            CONF_PROTOCOL: protocol,
            CONF_POLL_INTERVAL: poll_interval,
            CONF_CATEGORY: dev.get("category"),
            CONF_PRODUCT_NAME: dev.get("product_name"),
            CONF_MODEL: dev.get("model"),
            # The cloud spec drives which entities are built (temperature,
            # humidity, power, relays, enums...). Empty -> legacy defaults.
            CONF_DP_SPEC: spec or [],
            CONF_SOCKET_DPS: _default_sockets(dev.get("category")),
            CONF_METERS: default_meters(DEFAULT_DP_MAP),
        }
        return self._save(data={**self._data, CONF_DEVICES: devices})

    # -- edit device ---------------------------------------------------------
    async def async_step_edit_device(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Pick a configured device to edit."""
        devices = self._devices
        if not devices:
            return self.async_show_form(
                step_id="edit_device",
                data_schema=vol.Schema({}),
                errors={"base": "no_devices_configured"},
            )
        choices = {
            dev_id: conf.get(CONF_DEVICE_NAME, dev_id)
            for dev_id, conf in devices.items()
        }
        if user_input is not None:
            self._edit_id = user_input[CONF_DEVICE_ID]
            return await self.async_step_edit_device_conf()
        return self.async_show_form(
            step_id="edit_device",
            data_schema=vol.Schema(
                {vol.Required(CONF_DEVICE_ID): vol.In(choices)}
            ),
        )

    async def async_step_edit_device_conf(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Change LAN IP, protocol and the socket DPs of a device.

        The protocol can be set to 'auto' to RE-PROBE the device (useful when a
        device was configured with the wrong version and its entities are all
        unavailable). 'refresh_spec' re-fetches the cloud thing-model so the
        entity set is rebuilt from the device's real DPs (fixes a device added
        before spec detection, e.g. a temperature sensor built as a power strip).
        """
        dev_id = self._edit_id
        conf = self._devices.get(dev_id or "", {})

        if user_input is not None:
            mode = user_input.get(CONF_CONNECTION, conf.get(CONF_CONNECTION, CONNECTION_LOCAL))
            host = user_input.get(CONF_HOST, "")
            protocol = conf.get(CONF_PROTOCOL, DEFAULT_PROTOCOL)
            # The protocol probe only makes sense for a local device.
            if mode == CONNECTION_LOCAL:
                if user_input.get(CONF_PROTOCOL, AUTO_PROTOCOL) == AUTO_PROTOCOL:
                    detected, _dps = await self.hass.async_add_executor_job(
                        detect_protocol, dev_id, host, conf.get(CONF_LOCAL_KEY, "")
                    )
                    if detected is None:
                        return self.async_show_form(
                            step_id="edit_device_conf",
                            data_schema=self._edit_schema(conf, host),
                            errors={"base": "cannot_detect_protocol"},
                            description_placeholders={
                                "name": conf.get(CONF_DEVICE_NAME, dev_id or "")
                            },
                        )
                    protocol = detected
                else:
                    protocol = user_input.get(CONF_PROTOCOL, protocol)
            new_conf = {
                **conf,
                CONF_CONNECTION: mode,
                CONF_HOST: host,
                CONF_PROTOCOL: protocol,
                CONF_POLL_INTERVAL: user_input.get(
                    CONF_POLL_INTERVAL, conf.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL)
                ),
                CONF_SOCKET_DPS: _parse_dps(user_input.get(CONF_SOCKET_DPS)),
            }
            if user_input.get(CONF_REFRESH_SPEC):
                api = self._cloud_api()
                try:
                    await api.async_get_token()
                    spec = await self._fetch_spec(api, dev_id)
                except TuyaCloudError as err:
                    _LOGGER.debug("spec refresh failed: %s", err)
                    spec = []
                if spec:
                    new_conf[CONF_DP_SPEC] = spec
            devices = self._devices
            devices[dev_id] = new_conf
            return self._save(data={**self._data, CONF_DEVICES: devices})

        return self.async_show_form(
            step_id="edit_device_conf",
            data_schema=self._edit_schema(conf),
            description_placeholders={
                "name": conf.get(CONF_DEVICE_NAME, dev_id or "")
            },
        )

    @staticmethod
    def _edit_schema(conf: dict[str, Any], host: str | None = None) -> vol.Schema:
        """Build the edit form; `host` overrides the stored IP after a failed probe."""
        return vol.Schema(
            {
                vol.Optional(
                    CONF_CONNECTION,
                    default=conf.get(CONF_CONNECTION, CONNECTION_LOCAL),
                ): vol.In([CONNECTION_LOCAL, CONNECTION_CLOUD]),
                vol.Optional(CONF_HOST, default=host or conf.get(CONF_HOST, "")): str,
                vol.Optional(
                    CONF_PROTOCOL,
                    default=conf.get(CONF_PROTOCOL, DEFAULT_PROTOCOL),
                ): vol.In([AUTO_PROTOCOL, *SUPPORTED_PROTOCOLS]),
                # The socket DPs are rendered as a comma/space-separated string
                # (a list field is not usable in a text schema); parsed back.
                vol.Optional(
                    CONF_SOCKET_DPS,
                    default=", ".join(
                        str(d) for d in conf.get(CONF_SOCKET_DPS, DEFAULT_SOCKET_DPS)
                    ),
                ): str,
                vol.Optional(
                    CONF_POLL_INTERVAL,
                    default=conf.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL),
                ): vol.All(int, vol.Range(min=POLL_MIN, max=POLL_MAX)),
                vol.Optional(CONF_REFRESH_SPEC, default=True): bool,
            }
        )
