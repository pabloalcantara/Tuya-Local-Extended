"""Constants for the Tuya Local Extended integration.

Protocol notes (verified live against a Tuya Smart Power Strip, 2026-12-15):
  * The device answers ONLY on Tuya LAN protocol **v3.5**. v3.1/v3.2/v3.3 return
    error 904 ("Unexpected Payload from Device"); v3.4 returns 914 ("Check device
    key or version"). This is why `localtuya` (implements up to 3.4) cannot talk
    to this class of device — hence this integration, which delegates the wire
    protocol to `tinytuya` (supports 3.5+).
  * Control is fully local (TCP 6668, AES/HMAC with the device `local_key`).
    The Tuya cloud is used ONLY to list the account's devices and to fetch each
    device's `local_key` at configuration time.
"""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "tuya_local_ext"
NAME: Final = "Tuya Local Extended"
VERSION: Final = "0.7.0"

MANUFACTURER: Final = "Tuya"

# --- Tuya cloud endpoints ----------------------------------------------------
# The official Tuya OpenAPI hosts, one per data center. "us" == Western America.
CLOUD_REGIONS: Final = {
    "us": "https://openapi.tuyaus.com",
    "eu": "https://openapi.tuyaeu.com",
    "cn": "https://openapi.tuyacn.com",
    "in": "https://openapi.tuyain.com",
}

# --- Config entry keys -------------------------------------------------------
CONF_REGION: Final = "region"
CONF_CLIENT_ID: Final = "client_id"
CONF_CLIENT_SECRET: Final = "client_secret"
CONF_USER_ID: Final = "user_id"
CONF_DEVICES: Final = "devices"          # {device_id: {host, local_key, protocol, name, ...}}
CONF_SELECTED: Final = "selected_devices"  # [device_id, ...]
CONF_POLL_INTERVAL: Final = "poll_interval"

# Per-device config keys
CONF_DEVICE_ID: Final = "device_id"
CONF_HOST: Final = "host"
CONF_LOCAL_KEY: Final = "local_key"
CONF_PROTOCOL: Final = "protocol_version"
CONF_DEVICE_NAME: Final = "name"
CONF_CATEGORY: Final = "category"
CONF_PRODUCT_NAME: Final = "product_name"
CONF_MODEL: Final = "model"

# DP mapping — chosen per device at setup and editable in options.
# {kind: dp_id}; kind is one of the keys in DP_KINDS.
CONF_DP_MAP: Final = "dp_map"
CONF_SOCKET_DPS: Final = "socket_dps"   # list of DP ids exposed as switches
CONF_REFRESH_SPEC: Final = "refresh_spec"  # edit flow: re-fetch the cloud spec

# --- Connection mode ---------------------------------------------------------
# How a device is talked to. Most are on the LAN (local polling); battery/sleep
# devices (smart locks) are only reachable through the Tuya cloud, which queues
# reads and commands for them.
CONF_CONNECTION: Final = "connection"
CONNECTION_LOCAL: Final = "local"
CONNECTION_CLOUD: Final = "cloud"

# --- Protocol ----------------------------------------------------------------
SUPPORTED_PROTOCOLS: Final = ["3.3", "3.4", "3.5"]
DEFAULT_PROTOCOL: Final = "3.5"
# Sentinel used by the config flow: probe the device and store the version that
# actually answers. The protocol is a PROPERTY OF THE PRODUCT (a "Smart Power
# Strip" is 3.5, a "Smart plug 1G+" is 3.4), so it must never be assumed.
AUTO_PROTOCOL: Final = "auto"

LAN_PORT: Final = 6668
SOCKET_TIMEOUT: Final = 5.0

# Poll interval. The device does not push state (the tinytuya Device has no
# listener), so the UI is only as fresh as this interval. A persistent socket
# reads in ~11ms, so a short interval is cheap and keeps the UI nearly live.
DEFAULT_POLL_INTERVAL: Final = 10  # seconds
POLL_MIN: Final = 5
POLL_MAX: Final = 600

# --- DP kinds and known maps -------------------------------------------------
# A "kind" is a semantic role an entity reads. The DP that fills each kind is
# product-specific and therefore CONFIGURABLE, with sensible defaults.
KIND_VOLTAGE: Final = "voltage"
KIND_CURRENT: Final = "current"
KIND_POWER: Final = "power"
KIND_ENERGY: Final = "energy"
KIND_POWER_ON_BEHAVIOR: Final = "power_on_behavior"
KIND_TEMPERATURE: Final = "temperature"
KIND_HUMIDITY: Final = "humidity"
KIND_SWITCH: Final = "switch"
KIND_SELECT: Final = "select"
KIND_NUMBER: Final = "number"
KIND_GAS_VALUE: Final = "gas_value"

# --- Cloud thing-model based entity detection --------------------------------
# The device config may carry `dp_spec`: a list of {dp, code, name, access,
# type, unit, scale, values} taken from the cloud thing model (whose `abilityId`
# is the local DP id). Entities are built from THIS list, so a temperature/
# humidity sensor is not mistaken for a power strip. See cloud_api.async_get_model.
CONF_DP_SPEC: Final = "dp_spec"

# Map the Tuya cloud property `code` (or a substring) to a semantic kind.
# Order matters: longest/most specific first when matching substrings.
CODE_TO_KIND: Final = {
    "temp_current": KIND_TEMPERATURE,
    "va_temperature": KIND_TEMPERATURE,
    "temp_indoor": KIND_TEMPERATURE,
    "humidity_value": KIND_HUMIDITY,
    "va_humidity": KIND_HUMIDITY,
    "humidity_indoor": KIND_HUMIDITY,
    "cur_voltage": KIND_VOLTAGE,
    "va_voltage": KIND_VOLTAGE,
    "cur_current": KIND_CURRENT,
    "va_current": KIND_CURRENT,
    "cur_power": KIND_POWER,
    "va_power": KIND_POWER,
    "add_ele": KIND_ENERGY,
    "forward_energy_total": KIND_ENERGY,
    # Lock / battery/sleep devices
    "battery_state": "battery",
    "battery_percentage": "battery",
    "alarm_lock": "alarm",
    "doorbell": "doorbell",
    "unlock_request": "unlock_request",
    "unlock_app": "unlock_count",
    "unlock_fingerprint": "unlock_count",
    "unlock_password": "unlock_count",
    "unlock_card": "unlock_count",
    "unlock_temporary": "unlock_count",
    "unlock_dynamic": "unlock_count",
    "hijack": "hijack",
    # Gas / CO detector
    "gas_sensor_state": "gas_state",
    "co_state": "co_state",
    "gas_sensor_value": "gas_value",
    "co_value": KIND_TEMPERATURE,   # despite the name, unit is ℃ — the ambient temp
    "checking_result": "self_check",
    "preheat": "preheat",
    "fault": "fault",
    "lifecycle": "lifecycle",
}

# Units that unambiguously identify a kind when the code is not recognised.
UNIT_TO_KIND: Final = {
    "\u2103": KIND_TEMPERATURE,  # ℃
    "\u00b0c": KIND_TEMPERATURE,
    "v": KIND_VOLTAGE,
    "a": KIND_CURRENT,
    "ma": KIND_CURRENT,
    "w": KIND_POWER,
    "kwh": KIND_ENERGY,
}

# Scale applied to a raw DP value -> SI unit, per kind, when the cloud does not
# give a `scale`. The cloud `typeSpec.scale` WINS when present (a value of 248
# with scale 1 is 24.8 ℃; the old fixed /10 for power was strip-specific).
FALLBACK_SCALE: Final = {
    KIND_CURRENT: 1000.0,   # mA -> A
    KIND_POWER: 10.0,       # 0.1 W -> W
    KIND_VOLTAGE: 10.0,     # 0.1 V -> V
    KIND_ENERGY: 100.0,     # 0.01 kWh -> kWh
}


def scale_for(kind: str, dp_scale: int | None) -> float:
    """Return the divisor for a DP value of `kind`.

    The Tuya cloud `typeSpec.scale` is NOT reliable across products for the
    electrical kinds: the same product family reports `cur_current` 505 (mA) and
    `cur_voltage` 1286 (0.1 V) while the cloud advertises scale 0 for both. So
    for voltage/current/power/energy we use the VERIFIED per-kind default
    (voltage /10, current /1000, power /10, energy /100). For temperature and
    humidity the cloud scale IS trustworthy (temp scale 1 -> 248/10 = 24.8 ℃;
    humidity scale 0 -> 76).
    """
    if kind in (KIND_TEMPERATURE, KIND_HUMIDITY) and dp_scale is not None:
        try:
            s = int(dp_scale)
            return float(10 ** s) if s > 0 else 1.0
        except (TypeError, ValueError):
            pass
    if kind in FALLBACK_SCALE:
        return FALLBACK_SCALE[kind]
    if dp_scale is not None:
        try:
            s = int(dp_scale)
            return float(10 ** s) if s > 0 else 1.0
        except (TypeError, ValueError):
            pass
    return 1.0


def code_to_kind(code: str | None, unit: str | None = None) -> str | None:
    """Best-effort mapping of a cloud property code (+ unit) to a kind.

    Setpoint / calibration / alarm codes are NOT sensor readings even when they
    share a unit with one: `maxtemp_set`, `minitemp_set`, `temp_calibration`,
    `maxhum_set`, `hum_calibration`, `temp_alarm`. They must not become sensors,
    so they are rejected before the substring match.
    """
    if code:
        low = code.lower()
        if _is_setpoint(low):
            return None
        if code in CODE_TO_KIND:
            return CODE_TO_KIND[code]
        for key, kind in CODE_TO_KIND.items():
            if key in low:
                return kind
    if unit:
        kind = UNIT_TO_KIND.get(unit.strip().lower())
        if kind:
            return kind
    return None


# Suffixes that mark a writable setpoint/threshold/calibration rather than a
# live reading (they still report a value, but it is a target, not a measure).
_SETPOINT_SUFFIXES: Final = (
    "_set", "_calibration", "_alarm", "_setting", "_threshold", "_max", "_min",
)


def _is_setpoint(code_lower: str) -> bool:
    return code_lower.endswith(_SETPOINT_SUFFIXES)


# Readable labels for known enum values from the spec (battery state, lock
# alarm codes). Keyed by cloud code; value is {raw: human label}.
VALUE_LABELS: Final = {
    "battery_state": {
        "high": "High",
        "medium": "Medium",
        "low": "Low",
        "poweroff": "Off",
    },
    "alarm_lock": {
        "wrong_finger": "Wrong finger",
        "wrong_password": "Wrong password",
        "wrong_card": "Wrong card",
        "wrong_face": "Wrong face",
        "tongue_bad": "Tongue not detected",
        "too_hot": "Too hot",
        "unclosed_time": "Left open too long",
        "tongue_not_out": "Tongue not out",
        "pry": "Pried",
        "key_in": "Key inserted",
        "low_battery": "Low battery",
        "power_off": "Power off",
        "shock": "Shock",
    },
    # Gas/CO detectors: some firmwares report numeric codes ('0'/'1'/'2')
    # instead of the enum strings, so both spellings are accepted.
    "gas_sensor_state": {
        "normal": "Normal", "0": "Normal", "2": "Normal",
        "alarm": "Gas alarm", "1": "Gas alarm",
    },
    "co_state": {
        "normal": "Normal", "0": "Normal",
        "alarm": "CO alarm", "1": "CO alarm",
    },
    "checking_result": {
        "checking": "Checking",
        "check_success": "OK",
        "check_failure": "Failed",
        "others": "Other",
    },
}


# Friendly labels for known Tuya codes (the cloud `name` is localized, so we do
# not use it). Anything not listed is title-cased from the code.
CODE_LABELS: Final = {
    "switch_1": "Switch",
    "switch_2": "Switch 2",
    "switch_3": "Switch 3",
    "switch_4": "Switch 4",
    "switch_5": "Switch 5",
    "switch_usb1": "USB",
    "snooze": "Snooze",
    "snooze_time": "Snooze time",
    "volume": "Volume",
    "chime_settings": "Chime",
    "temp_unit_convert": "Temperature unit",
    "screen_bright_value": "Screen brightness",
    "maxtemp_set": "Max temperature",
    "minitemp_set": "Min temperature",
    "maxhum_set": "Max humidity",
    "minihum_set": "Min humidity",
    "temp_calibration": "Temperature calibration",
    "hum_calibration": "Humidity calibration",
    "child_lock": "Child lock",
    "reply_unlock_request": "Unlock",
    "unlock_request": "Unlock request",
    "battery_state": "Battery",
    "alarm_lock": "Lock alarm",
    "doorbell": "Doorbell",
    "hijack": "Hijack",
    "unlock_app": "Unlock (app)",
    "unlock_fingerprint": "Unlock (fingerprint)",
    "unlock_password": "Unlock (password)",
    "unlock_card": "Unlock (card)",
    "unlock_temporary": "Unlock (temporary)",
    "unlock_dynamic": "Unlock (dynamic)",
    "gas_sensor_state": "Gas",
    "gas_sensor_value": "Gas level",
    "co_state": "CO",
    "co_value": "Temperature",
    "checking_result": "Self-test",
    "preheat": "Preheating",
    "fault": "Fault",
    "lifecycle": "Lifetime",
    "alarm_time": "Alarm duration",
    "muffling": "Mute",
    "self_checking": "Self-test",
    "temperature_max": "Temperature threshold",
    "language": "Language",
    "temp_current": "Temperature",
    "humidity_value": "Humidity",
    "cur_voltage": "Voltage",
    "cur_current": "Current",
    "cur_power": "Power",
    "countdown_1": "Countdown",
}



# Scale factors (raw DP value -> SI unit) per kind.
SCALES: Final = {
    KIND_CURRENT: 1000.0,   # mA -> A
    KIND_POWER: 10.0,       # 0.1 W -> W
    KIND_VOLTAGE: 10.0,     # 0.1 V -> V
    KIND_ENERGY: 100.0,     # 0.01 kWh -> kWh
}

# --- Energy meters -----------------------------------------------------------
# The device does NOT publish a usable energy accumulator over LAN: a Tuya
# power strip exposes instantaneous power only, and the "today" figure in the
# app is computed in Tuya's CLOUD. So the integration derives energy locally by
# time-integrating the power DP (trapezoidal Riemann sum), producing a
# `total_increasing` kWh sensor the Energy dashboard can consume.
#
# A device may have SEVERAL power meters (one per socket) plus an aggregate.
# `meters` on the device config is a list of:
#     {"name": "<label>", "power_dp": "<dp>", "power_scale": <float>}
# Every entry becomes one energy accumulator entity.
CONF_METERS: Final = "meters"

# Default set of power meters for a multi-socket strip: DP 23/24/25 look like
# per-channel power and DP 19 is the aggregate, but these are DEFAULTS only —
# a device whose DPs differ must override them in the options flow. The safest
# universal default is a single aggregate meter on the known power DP.
def default_meters(dp_map: dict) -> list[dict]:
    """Return the default meter list for a device from its resolved DP map."""
    power_dp = dp_map.get(KIND_POWER)
    if not power_dp:
        return []
    return [
        {
            "name": "Total energy",
            "power_dp": power_dp,
            "power_scale": SCALES.get(KIND_POWER, 1.0),
        }
    ]


# Verified default map for the "Smart Power Strip" (product jatybh8sb83pkmpt).
# DP 20 (voltage, /10) is confirmed live (1283 -> 128.3 V); DP 18 (current
# mA->A) and DP 19 (power 0.1W->W) also match. DP 22 is NOT a live accumulator
# (it stays fixed), so no KIND_ENERGY default is set — energy is integrated.
DEFAULT_DP_MAP: Final = {
    KIND_VOLTAGE: "20",
    KIND_CURRENT: "18",
    KIND_POWER: "19",
    KIND_POWER_ON_BEHAVIOR: "38",
}

# DPs exposed as switches by default for a multi-socket strip.
DEFAULT_SOCKET_DPS: Final = ["1", "2", "3", "4", "5"]


def meters_to_text(meters: list[dict] | None) -> str:
    """Render a meter list as editable text (one '<name>=<dp>' per line)."""
    if not meters:
        return ""
    return "\n".join(f"{m.get('name', '')}={m.get('power_dp', '')}" for m in meters)


def text_to_meters(text: str) -> list[dict]:
    """Parse the meters text into the config list structure."""
    out: list[dict] = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or "=" not in line:
            continue
        name, _, dp = line.partition("=")
        name = name.strip() or f"Meter {len(out) + 1}"
        dp = dp.strip()
        if dp:
            out.append(
                {
                    "name": name,
                    "power_dp": dp,
                    "power_scale": SCALES.get(KIND_POWER, 1.0),
                }
            )
    return out

POWER_ON_BEHAVIORS: Final = ["on", "off", "memory"]
