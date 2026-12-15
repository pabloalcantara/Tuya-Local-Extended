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
import threading
from typing import Any

import tinytuya

from .const import (
    DEFAULT_PROTOCOL,
    LAN_PORT,
    SOCKET_TIMEOUT,
)

_LOGGER = logging.getLogger(__name__)


def _dp_matches(current: Any, expected: Any) -> bool:
    """Return True if a DP value already reflects the requested write."""
    if expected is True:
        return current is True
    if expected is False:
        return current is False or current == 0
    return str(current) == str(expected)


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
        # Serialize all socket access. The coordinator polls on a timer while a
        # UI command may run at the same time; both share this object, and a
        # reconnect during an in-flight read corrupts one of them — that race is
        # how the UI could show a state the hardware never had.
        self._lock = threading.RLock()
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
        """Return the raw `dps` map, or raise TuyaLocalError.

        A persistent socket can go stale (the device or an intermediary drops
        an idle connection). On the first failure we reconnect once before
        giving up — without this, the first poll after a (re)load fails and the
        entities stay `unavailable` until the next interval.
        """
        last_err: str | None = None
        with self._lock:
            for attempt in range(2):
                try:
                    result = self._device.status()
                except Exception as err:  # noqa: BLE001
                    last_err = f"{type(err).__name__}: {err}"
                    result = None
                if isinstance(result, dict) and "dps" in result:
                    return result["dps"]
                if isinstance(result, dict):
                    last_err = str(result.get("Error") or result.get("Err") or result)
                else:
                    last_err = str(result)
                # Reconnect and retry once.
                self._reconnect_locked()
        raise TuyaLocalError(f"device error: {last_err}")

    def _reconnect_locked(self) -> None:
        """Reconnect; caller must hold self._lock."""
        try:
            self._device.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            self._device = tinytuya.Device(
                self.device_id,
                self.host,
                self.local_key,
                version=float(self.protocol),
                port=LAN_PORT,
            )
            self._device.set_socketTimeout(SOCKET_TIMEOUT)
            self._device.set_socketPersistent(True)
        except Exception:  # noqa: BLE001
            pass

    # -- writes --------------------------------------------------------------
    def set_value(self, dp: str | int, value: Any) -> bool:
        """Set a DP and return True only if the device confirms the new value.

        `tinytuya.set_value()` returns the OPTIMISTIC echo of what was sent —
        `{'dps': {'2': True}}` — even when the socket is dead and the command
        never reached the device. Treating that as success is how the UI ends
        up showing a state the hardware never entered. So after writing we
        re-read on a FRESH socket and only report success if the device agrees.
        """
        with self._lock:
            try:
                result = self._device.set_value(dp, value)
            except Exception as err:  # noqa: BLE001
                raise TuyaLocalError(f"set_value failed: {err}") from err
            if isinstance(result, dict) and result.get("Error"):
                raise TuyaLocalError(f"set_value rejected: {result['Error']}")

            # Confirm against a fresh connection (never trust the write echo).
            self._reconnect_locked()
            actual = self.status().get(str(dp))
            if not _dp_matches(actual, value):
                raise TuyaLocalError(
                    f"device did not apply dp {dp}={value!r} (reported {actual!r})"
                )
            return True

    def close(self) -> None:
        """Close the socket (called on unload)."""
        with self._lock:
            try:
                self._device.close()
            except Exception:  # noqa: BLE001
                pass

    def debug_status(self) -> str:
        """Return the raw, unparsed result of a status() call (diagnostics)."""
        try:
            result = self._device.status()
            return repr(result)[:500]
        except Exception as err:  # noqa: BLE001
            return f"EXC {type(err).__name__}: {err}"
