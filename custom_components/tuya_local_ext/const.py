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
VERSION: Final = "0.3.1"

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
