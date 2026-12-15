"""Shared entity base and DP-spec helpers for Tuya Local Extended."""
from __future__ import annotations

from typing import Any, Final

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    CODE_LABELS,
    CONF_DEVICES,
    CONF_DP_MAP,
    CONF_DP_SPEC,
    CONF_SOCKET_DPS,
    DEFAULT_DP_MAP,
    DEFAULT_SOCKET_DPS,
    DOMAIN,
    MANUFACTURER,
    code_to_kind,
    scale_for,
)
from .coordinator import TuyaDeviceState, TuyaLocalCoordinator

# Read-only kinds that become sensors (as opposed to writable controls).
SENSOR_KINDS = ("temperature", "humidity", "voltage", "current", "power", "gas_value")


def device_conf(coordinator: TuyaLocalCoordinator, device_id: str) -> dict[str, Any]:
    """Return the stored config dict for one device."""
    return (coordinator.entry.data.get(CONF_DEVICES) or {}).get(device_id, {})


def has_spec(conf: dict[str, Any]) -> bool:
    """True if the device carries a cloud thing-model spec."""
    return bool(conf.get(CONF_DP_SPEC))


def resolve_meter_power_dp(dp_info: dict[str, Any]) -> dict:
    """Return a {kind: dp} map suitable for `default_meters` (power only).

    `default_meters` expects the legacy {kind: dp} shape; we only have the
    sensor info here, so expose the power DP (if any) under its kind.
    """
    if "power" in dp_info:
        return {"power": dp_info["power"]["dp"]}
    return {}


def spec_entries(conf: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the device's DP spec list (may be empty for legacy configs)."""
    spec = conf.get(CONF_DP_SPEC)
    return list(spec) if isinstance(spec, list) else []


def _label(entry: dict[str, Any]) -> str:
    """Human label for a DP: prefer a friendly name for the code, else the code.

    The cloud `name` is LOCALIZED (often Chinese: 开关1, 贪睡时间) so it must not
    be used directly. Known codes get a clean name; anything else is title-cased
    from the code.
    """
    code = entry.get("code") or str(entry.get("dp"))
    if code in CODE_LABELS:
        return CODE_LABELS[code]
    return code.replace("_", " ").strip().title()


def sensor_dps(conf: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Return {kind: {dp, scale, unit, code, name}} of readable sensor DPs.

    Only one DP per kind is returned (the first match). Built from the cloud
    spec; falls back to the legacy DEFAULT_DP_MAP for devices added before
    v0.4.0 (which had no spec) so their behaviour is unchanged.
    """
    out: dict[str, dict[str, Any]] = {}
    for entry in spec_entries(conf):
        if entry.get("type") == "raw":
            continue
        kind = code_to_kind(entry.get("code"), entry.get("unit"))
        if kind is None or kind not in SENSOR_KINDS:
            continue
        if kind in out:
            continue
        out[kind] = {
            "dp": str(entry["dp"]),
            "scale": scale_for(kind, entry.get("scale")),
            "unit": entry.get("unit"),
            "code": entry.get("code"),
            "name": _label(entry),
        }
    if not out and not has_spec(conf):
        # Legacy device (pre-v0.4.0): keep the old fixed strip-style map.
        for kind, dp in {**DEFAULT_DP_MAP, **(conf.get(CONF_DP_MAP) or {})}.items():
            if kind in SENSOR_KINDS:
                out[kind] = {"dp": dp, "scale": _legacy_scale(kind), "unit": None,
                             "code": kind, "name": kind.title()}
    return out


def _legacy_scale(kind: str) -> float:
    from .const import SCALES

    return SCALES.get(kind, 1.0)


def control_switches(conf: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the boolean DPs to expose as switches.

    From the spec: writable `bool` properties (relays, toggles) — a `value`
    DP (like a temperature) is NEVER a switch. Falls back to the legacy socket
    DPs for devices without a spec.
    """
    out: list[dict[str, Any]] = []
    for entry in spec_entries(conf):
        if entry.get("type") != "bool":
            continue
        # Only READ-WRITE bools become switches: a `wr`-only bool reports no
        # state (its value is meaningless), so it is a trigger (a Button) — see
        # control_buttons — and must not also appear as a switch.
        if entry.get("access") != "rw":
            continue
        code = entry.get("code") or str(entry.get("dp"))
        # A bool that is really an alarm/state flag (ro) is skipped above; here
        # every writable bool is a control.
        out.append({
            "dp": str(entry["dp"]),
            "name": _label(entry),
            "code": code,
        })
    if not out and not has_spec(conf):
        for index, dp in enumerate(
            conf.get(CONF_SOCKET_DPS) or DEFAULT_SOCKET_DPS, start=1
        ):
            out.append({"dp": dp, "name": f"Socket {index}", "code": f"dp{dp}"})
    return out


def control_selects(conf: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the enumerable DPs to expose as selects (writable enums)."""
    out: list[dict[str, Any]] = []
    for entry in spec_entries(conf):
        if entry.get("type") != "enum":
            continue
        if entry.get("access") not in ("rw", "wr"):
            continue
        values = entry.get("values")
        if not isinstance(values, (list, tuple)) or not values:
            continue
        out.append({
            "dp": str(entry["dp"]),
            "name": _label(entry),
            "code": entry.get("code") or str(entry["dp"]),
            "options": [str(v) for v in values],
        })
    return out


def control_numbers(conf: dict[str, Any]) -> list[dict[str, Any]]:
    """Return writable numeric DPs that are NOT sensor kinds (setpoints)."""
    out: list[dict[str, Any]] = []
    for entry in spec_entries(conf):
        if entry.get("type") != "value":
            continue
        if entry.get("access") not in ("rw", "wr"):
            continue
        kind = code_to_kind(entry.get("code"), entry.get("unit"))
        if kind in SENSOR_KINDS:
            continue
        out.append({
            "dp": str(entry["dp"]),
            "name": _label(entry),
            "code": entry.get("code") or str(entry["dp"]),
            "unit": entry.get("unit"),
            "scale": scale_for("number", entry.get("scale")),
        })
    return out


# Read-only kinds from the spec that become generic "state" sensors (battery,
# alarms, unlock counters, doorbell). They have no numeric unit; the value is
# surfaced as-is (e.g. battery_state 'medium', alarm_lock 'wrong_finger').
STATE_KINDS: Final = (
    "battery", "alarm", "doorbell", "unlock_request", "unlock_count", "hijack",
    "gas_state", "co_state", "self_check", "preheat", "fault", "lifecycle",
)


def state_sensors(conf: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the read-only DPs to expose as generic state sensors."""
    out: list[dict[str, Any]] = []
    for entry in spec_entries(conf):
        if entry.get("access") not in ("ro", None):
            continue
        kind = code_to_kind(entry.get("code"), entry.get("unit"))
        if kind not in STATE_KINDS:
            continue
        out.append({
            "dp": str(entry["dp"]),
            "name": _label(entry),
            "code": entry.get("code") or str(entry["dp"]),
            "kind": kind,
            "values": entry.get("values"),
        })
    return out


def control_buttons(conf: dict[str, Any]) -> list[dict[str, Any]]:
    """Return write-only boolean DPs that act as momentary triggers.

    A `wr` bool reports nothing (its last value is meaningless) and triggers an
    action — e.g. a lock's `reply_unlock_request`. It becomes a Button.
    """
    out: list[dict[str, Any]] = []
    for entry in spec_entries(conf):
        if entry.get("type") != "bool":
            continue
        if entry.get("access") != "wr":
            continue
        out.append({
            "dp": str(entry["dp"]),
            "name": _label(entry),
            "code": entry.get("code") or str(entry["dp"]),
        })
    return out


class TuyaLocalEntity(CoordinatorEntity[TuyaLocalCoordinator]):
    """Bind an entity to one local device."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: TuyaLocalCoordinator, device_id: str) -> None:
        super().__init__(coordinator)
        self._device_id = device_id
        self._conf = device_conf(coordinator, device_id)

    @property
    def device(self) -> TuyaDeviceState | None:
        return self.coordinator.devices.get(self._device_id)

    @property
    def available(self) -> bool:
        device = self.device
        return bool(device and device.online)

    @property
    def device_info(self) -> DeviceInfo:
        device = self.device
        name = device.name if device else self._device_id
        # A cloud device has no LAN host, and Home Assistant rejects an empty
        # configuration_url ('http://') — only set it when there is a host.
        url = f"http://{device.host}" if device and device.host else None
        return DeviceInfo(
            identifiers={(DOMAIN, self._device_id)},
            name=name,
            manufacturer=MANUFACTURER,
            model=device.model if device and device.model else "Tuya LAN device",
            configuration_url=url,
        )

    def dp(self, dp_id: str | None, default=None):
        """Read a DP from the last poll."""
        if dp_id is None:
            return default
        device = self.device
        if not device:
            return default
        return device.dps.get(dp_id, default)
