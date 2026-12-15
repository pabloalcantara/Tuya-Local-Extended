"""Local communication with Tuya devices over the LAN (protocol 3.5+).

This module wraps `tinytuya` — the only library in this project that speaks
Tuya LAN protocol **3.5**, which is what the power-strip class of devices
requires. All calls are blocking socket I/O and MUST be run in an executor
thread (`hass.async_add_executor_job`), never on the event loop.

Verified live: with protocol 3.5 and the device `local_key`, `status()` returns
a `{"dps": {...}}` map and `set_value(dp, value)` flips the relay.
"""

from __future__ import annotations

import logging
from typing import Any

import tinytuya

from .const import (
    DEFAULT_PROTOCOL,
    LAN_PORT,
    SOCKET_TIMEOUT,
)

_LOGGER = logging.getLogger(__name__)


class TuyaLocalError(Exception):
    """Raised when the local device cannot be reached or controlled."""


class TuyaLocalDevice:
    """Thin, synchronous wrapper around one LAN device."""

    def __init__(
        self,
        device_id: str,
        host: str,
        local_key: str,
        protocol: str = DEFAULT_PROTOCOL,
    ) -> None:
        self.device_id = device_id
        self.host = host
        self.local_key = local_key
        self.protocol = protocol
        self._device = tinytuya.Device(
            device_id,
            host,
            local_key,
            version=float(protocol),
            port=LAN_PORT,
        )
        self._device.set_socketTimeout(SOCKET_TIMEOUT)
        # Keep the socket open between polls: reconnecting every cycle is slow
        # and some firmwares rate-limit rapid reconnects.
        self._device.set_socketPersistent(True)

    # -- reads ---------------------------------------------------------------
    def status(self) -> dict[str, Any]:
        """Return the raw `dps` map, or raise TuyaLocalError."""
        try:
            result = self._device.status()
        except Exception as err:  # noqa: BLE001
            raise TuyaLocalError(f"status failed: {err}") from err
        if not isinstance(result, dict) or "dps" not in result:
            err = result.get("Error") if isinstance(result, dict) else result
            raise TuyaLocalError(f"device error: {err}")
        return result["dps"]

    # -- writes --------------------------------------------------------------
    def set_value(self, dp: str | int, value: Any) -> None:
        """Set a single DP and confirm the device accepted it."""
        try:
            result = self._device.set_value(dp, value)
        except Exception as err:  # noqa: BLE001
            raise TuyaLocalError(f"set_value failed: {err}") from err
        if isinstance(result, dict) and result.get("Error"):
            raise TuyaLocalError(f"set_value rejected: {result['Error']}")

    def close(self) -> None:
        """Close the socket (called on unload)."""
        try:
            self._device.close()
        except Exception:  # noqa: BLE001
            pass
