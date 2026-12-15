"""Local communication with Tuya devices over the LAN (protocol 3.3–3.5).

This module wraps `tinytuya` — the library that speaks the Tuya LAN protocol.
Different products answer on DIFFERENT versions: a multi-socket "Smart Power
Strip" answers only on **3.5** while a "Smart plug 1G+" answers on **3.4**, and
the wrong version yields a misleading error (`904 Unexpected Payload` on
3.1–3.3, `914 Check device key or version` on 3.4/3.5) that reads like a dead
key but is not. So the version is never assumed — `detect_protocol()` PROVES it
by walking the ladder against the live device at configuration time.

All calls are blocking socket I/O and MUST be run in an executor thread
(`hass.async_add_executor_job`), never on the event loop.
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


# Protocol versions to try, newest first (most devices are 3.3/3.4/3.5).
PROTOCOL_LADDER: tuple[str, ...] = ("3.5", "3.4", "3.3", "3.1")


def detect_protocol(
    device_id: str,
    host: str,
    local_key: str,
    ladder: tuple[str, ...] = PROTOCOL_LADDER,
) -> tuple[str | None, dict[str, Any]]:
    """Return (protocol_version, dps) by PROVING the version against the device.

    Walks the ladder and returns the first version whose `status()` yields a
    `{"dps": ...}` map, together with that DP map. Returns `(None, {})` if no
    version works.

    The error distinguishes DOA cases: `904` on a version means the key
    authenticated but the payload shape was wrong (wrong version), `914` means
    the device answered but rejected the key/version, and a timeout/exception
    means it is not reachable at all.
    """
    last_err: str | None = None
    for ver in ladder:
        try:
            dev = tinytuya.Device(
                device_id, host, local_key, version=float(ver), port=LAN_PORT
            )
            dev.set_socketTimeout(SOCKET_TIMEOUT)
            dev.set_socketPersistent(False)
            result = dev.status()
        except Exception as err:  # noqa: BLE001
            last_err = f"{ver}: {type(err).__name__}: {err}"
            continue
        finally:
            try:
                dev.close()
            except Exception:  # noqa: BLE001
                pass
        if isinstance(result, dict) and "dps" in result:
            return ver, dict(result["dps"])
        if isinstance(result, dict):
            last_err = (
                f"{ver}: {result.get('Error') or result.get('Err') or result}"
            )
        else:
            last_err = f"{ver}: {result!r}"
    _LOGGER.debug(
        "protocol detection failed for %s (%s): %s", device_id, host, last_err
    )
    return None, {}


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
