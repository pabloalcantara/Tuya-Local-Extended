"""DataUpdateCoordinator: polls every configured device over the LAN."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_DEVICES,
    CONF_DEVICE_NAME,
    CONF_HOST,
    CONF_LOCAL_KEY,
    CONF_MODEL,
    CONF_POLL_INTERVAL,
    CONF_PRODUCT_NAME,
    CONF_PROTOCOL,
    DEFAULT_POLL_INTERVAL,
    DEFAULT_PROTOCOL,
    DOMAIN,
)
from .local_device import TuyaLocalDevice, TuyaLocalError

_LOGGER = logging.getLogger(__name__)


class TuyaDeviceState:
    """Runtime state for one device: its client and last-known DP map."""

    def __init__(
        self,
        device_id: str,
        name: str,
        host: str,
        local_key: str,
        protocol: str,
        model: str | None = None,
    ) -> None:
        self.device_id = device_id
        self.name = name
        self.host = host
        self.model = model
        self.client = TuyaLocalDevice(device_id, host, local_key, protocol)
        self.dps: dict[str, Any] = {}
        self.online: bool = False

    def close(self) -> None:
        self.client.close()


class TuyaLocalCoordinator(DataUpdateCoordinator[dict[str, dict[str, Any]]]):
    """Poll every device in the entry on one interval."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.entry = entry
        self.devices: dict[str, TuyaDeviceState] = {}

        interval = entry.options.get(
            CONF_POLL_INTERVAL, entry.data.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL)
        )
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN} ({entry.title})",
            update_interval=timedelta(seconds=interval),
        )

        for device_id, conf in (entry.data.get(CONF_DEVICES) or {}).items():
            self.devices[device_id] = TuyaDeviceState(
                device_id=device_id,
                name=conf.get(CONF_DEVICE_NAME, device_id),
                host=conf[CONF_HOST],
                local_key=conf[CONF_LOCAL_KEY],
                protocol=conf.get(CONF_PROTOCOL, DEFAULT_PROTOCOL),
                model=conf.get(CONF_MODEL) or conf.get(CONF_PRODUCT_NAME),
            )

    async def _async_update_data(self) -> dict[str, dict[str, Any]]:
        """Fetch the DP map of every device (blocking I/O in an executor)."""
        result: dict[str, dict[str, Any]] = {}
        for device_id, state in self.devices.items():
            try:
                dps = await self.hass.async_add_executor_job(state.client.status)
            except TuyaLocalError as err:
                state.online = False
                _LOGGER.error("Device %s (%s) unreachable: %s", device_id, state.host, err)
                # One offline device must not fail the whole coordinator; its
                # entities go `unavailable` via the `online` flag.
                result[device_id] = state.dps
                continue
            state.dps = dps
            state.online = True
            result[device_id] = dps

        if self.devices and not any(self.devices[d].online for d in self.devices):
            raise UpdateFailed("all devices unreachable")
        return result

    # -- command helpers -----------------------------------------------------
    async def async_set_dp(self, device_id: str, dp: str, value: Any) -> None:
        """Write a DP, then poll until the device reports the new value.

        The device publishes on change, so a single immediate refresh can read
        the pre-change value (or a transient `unknown`) and leave the UI stale.
        Poll a few times with a short delay until the DP matches, then update.
        """
        state = self.devices[device_id]
        await self.hass.async_add_executor_job(state.client.set_value, dp, value)

        expected = value
        for _ in range(6):
            await asyncio.sleep(1.0)
            try:
                dps = await self.hass.async_add_executor_job(state.client.status)
            except TuyaLocalError:
                continue
            state.dps = dps
            state.online = True
            self.async_set_updated_data(
                {dev_id: st.dps for dev_id, st in self.devices.items()}
            )
            if _dp_matches(dps.get(str(dp)), expected):
                return
        await self.async_request_refresh()

    async def async_shutdown(self) -> None:
        """Close every device socket."""
        for state in self.devices.values():
            await self.hass.async_add_executor_job(state.close)


def _dp_matches(current: Any, expected: Any) -> bool:
    """Return True if a DP value already reflects the requested write."""
    if expected is True:
        return bool(current) is True
    if expected is False:
        return current is False or current == 0
    return str(current) == str(expected)
