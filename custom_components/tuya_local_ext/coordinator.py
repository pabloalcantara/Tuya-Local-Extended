"""DataUpdateCoordinator: polls devices over the LAN or through the cloud.

Most devices answer on the LAN (local_polling). Some — battery/electronics like
smart locks — are asleep almost all the time and only reachable through the
Tuya cloud, which queues the reads and the commands. Each device carries a
`connection` mode (`local` or `cloud`), and the coordinator routes accordingly:

  * local: tinytuya socket, DPs read/written directly (see local_device.py).
  * cloud: the OpenAPI — status read with GET /v1.0/devices/{id}, commands sent
    with POST /v1.0/devices/{id}/commands. The cloud status is keyed by CODE, so
    it is translated to DP ids using the device's `dp_spec`.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .cloud_api import TuyaCloudApi, TuyaCloudError
from .const import (
    CONF_CLIENT_ID,
    CONF_CLIENT_SECRET,
    CONF_CONNECTION,
    CONF_DEVICE_NAME,
    CONF_DEVICES,
    CONF_HOST,
    CONF_LOCAL_KEY,
    CONF_MODEL,
    CONF_POLL_INTERVAL,
    CONF_PRODUCT_NAME,
    CONF_PROTOCOL,
    CONF_REGION,
    CONF_USER_ID,
    CONNECTION_CLOUD,
    CONNECTION_LOCAL,
    DEFAULT_POLL_INTERVAL,
    DEFAULT_PROTOCOL,
    DOMAIN,
    POLL_MIN,
)
from .local_device import TuyaLocalDevice, TuyaLocalError

_LOGGER = logging.getLogger(__name__)


class TuyaDeviceState:
    """Runtime state for one device: its client and last-known DP map."""

    def __init__(
        self,
        device_id: str,
        name: str,
        connection: str = CONNECTION_LOCAL,
        host: str = "",
        local_key: str = "",
        protocol: str = DEFAULT_PROTOCOL,
        model: str | None = None,
        poll_interval: int = DEFAULT_POLL_INTERVAL,
    ) -> None:
        self.device_id = device_id
        self.name = name
        self.connection = connection
        self.host = host
        self.local_key = local_key
        self.model = model
        # Per-device poll interval (seconds). The coordinator ticks at the
        # smallest of these and only actually reads a device when its own
        # interval has elapsed.
        self.poll_interval = max(POLL_MIN, int(poll_interval or DEFAULT_POLL_INTERVAL))
        self.last_poll: float = 0.0
        # Local client only when needed; a cloud device never opens a socket.
        self.client = (
            TuyaLocalDevice(device_id, host, local_key, protocol)
            if connection == CONNECTION_LOCAL
            else None
        )
        self.dps: dict[str, Any] = {}
        self.online: bool = False

    def close(self) -> None:
        if self.client is not None:
            self.client.close()


class TuyaLocalCoordinator(DataUpdateCoordinator[dict[str, dict[str, Any]]]):
    """Poll every device in the entry, each at its OWN interval.

    Home Assistant's DataUpdateCoordinator has a single `update_interval`, so
    the coordinator ticks at the SHORTEST per-device interval and each device is
    only read once its own interval has elapsed. That keeps one coordinator (and
    the entity/device model unchanged) while giving every device its own cadence
    — e.g. a power strip at 10 s and a cloud smart lock at 120 s.
    """

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.entry = entry
        self.devices: dict[str, TuyaDeviceState] = {}
        self._cloud: TuyaCloudApi | None = None

        default_interval = entry.options.get(
            CONF_POLL_INTERVAL, entry.data.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL)
        )

        for device_id, conf in (entry.data.get(CONF_DEVICES) or {}).items():
            self.devices[device_id] = TuyaDeviceState(
                device_id=device_id,
                name=conf.get(CONF_DEVICE_NAME, device_id),
                connection=conf.get(CONF_CONNECTION, CONNECTION_LOCAL),
                host=conf.get(CONF_HOST, ""),
                local_key=conf.get(CONF_LOCAL_KEY, ""),
                protocol=conf.get(CONF_PROTOCOL, DEFAULT_PROTOCOL),
                model=conf.get(CONF_MODEL) or conf.get(CONF_PRODUCT_NAME),
                # Per-device interval, falling back to the entry-level one.
                poll_interval=conf.get(CONF_POLL_INTERVAL, default_interval),
            )

        # Tick at the smallest device interval so no device is polled late.
        tick = min(
            (s.poll_interval for s in self.devices.values()),
            default=int(default_interval),
        )
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN} ({entry.title})",
            update_interval=timedelta(seconds=max(POLL_MIN, tick)),
        )

    # -- cloud client --------------------------------------------------------
    def _cloud_api(self) -> TuyaCloudApi:
        """Return (and cache) a cloud client built from the entry credentials."""
        if self._cloud is None:
            data = self.entry.data
            self._cloud = TuyaCloudApi(
                async_get_clientsession(self.hass),
                data.get(CONF_REGION, "us"),
                data.get(CONF_CLIENT_ID, ""),
                data.get(CONF_CLIENT_SECRET, ""),
                data.get(CONF_USER_ID, ""),
            )
        return self._cloud

    def _spec_for(self, device_id: str) -> list[dict[str, Any]]:
        conf = (self.entry.data.get(CONF_DEVICES) or {}).get(device_id, {})
        spec = conf.get("dp_spec")
        return list(spec) if isinstance(spec, list) else []

    async def _cloud_status_dps(self, device_id: str) -> dict[str, Any]:
        """Read a cloud device's status and translate codes -> DP ids."""
        api = self._cloud_api()
        if not api._access_token:  # noqa: SLF001
            await api.async_get_token()
        status = await api.async_get_status(device_id)
        code_to_dp = {
            p.get("code"): str(p.get("dp"))
            for p in self._spec_for(device_id)
            if p.get("code")
        }
        out: dict[str, Any] = {}
        for code, value in status.items():
            dp = code_to_dp.get(code)
            if dp is not None:
                out[dp] = value
        return out

    async def _async_update_data(self) -> dict[str, dict[str, Any]]:
        """Fetch the DP map of every device whose interval has elapsed."""
        result: dict[str, dict[str, Any]] = {}
        now = time.monotonic()

        for device_id, state in self.devices.items():
            # Per-device cadence: skip devices not yet due. Their last known
            # state is kept so their entities do not blink to `unknown`.
            if state.last_poll and (now - state.last_poll) < state.poll_interval:
                result[device_id] = state.dps
                continue

            if state.connection == CONNECTION_CLOUD:
                try:
                    dps = await self._cloud_status_dps(device_id)
                except TuyaCloudError as err:
                    state.online = False
                    _LOGGER.warning("Cloud device %s unreachable: %s", device_id, err)
                    result[device_id] = state.dps
                    continue
                state.dps = dps
                state.online = True
                state.last_poll = now
                result[device_id] = dps
                continue

            try:
                dps = await self.hass.async_add_executor_job(state.client.status)
            except TuyaLocalError as err:
                state.online = False
                state.last_poll = now
                _LOGGER.error("Device %s (%s) unreachable: %s", device_id, state.host, err)
                # One offline device must not fail the whole coordinator; its
                # entities go `unavailable` via the `online` flag.
                result[device_id] = state.dps
                continue
            state.dps = dps
            state.online = True
            state.last_poll = now
            result[device_id] = dps

        if (
            self.devices
            and all(not self.devices[d].online for d in self.devices)
            and all(self.devices[d].last_poll for d in self.devices)
        ):
            raise UpdateFailed("all devices unreachable")
        return result

    async def async_set_dp(self, device_id: str, dp: str, value: Any) -> None:
        """Write a DP (local) or send a cloud command, then publish state."""
        state = self.devices[device_id]

        if state.connection == CONNECTION_CLOUD:
            code = next(
                (
                    p.get("code")
                    for p in self._spec_for(device_id)
                    if str(p.get("dp")) == str(dp)
                ),
                None,
            )
            if code is None:
                raise TuyaCloudError(None, f"no cloud code for dp {dp}")
            api = self._cloud_api()
            if not api._access_token:  # noqa: SLF001
                await api.async_get_token()
            await api.async_send_command(device_id, code, value)
            # The device may be asleep; re-read what the cloud reports and let
            # entities update on the next poll.
            await self.async_request_refresh()
            return

        # --- local path: write on a fresh socket, then confirm ---
        await self.hass.async_add_executor_job(state.client.set_value, dp, value)
        for _ in range(3):
            try:
                dps = await self.hass.async_add_executor_job(state.client.status)
            except TuyaLocalError:
                await asyncio.sleep(1.0)
                continue
            state.dps = dps
            state.online = True
            self.async_set_updated_data(
                {dev_id: st.dps for dev_id, st in self.devices.items()}
            )
            return
        await self.async_request_refresh()

    async def async_shutdown(self) -> None:
        """Close every device socket."""
        for state in self.devices.values():
            await self.hass.async_add_executor_job(state.close)
