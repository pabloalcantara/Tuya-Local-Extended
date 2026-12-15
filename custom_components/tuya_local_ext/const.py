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
VERSION: Final = "0.1.0"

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

# Verified default map for the "Smart Power Strip" (product jatybh8sb83pkmpt).
# DP 20 (voltage, /10) is confirmed live (1283 -> 128.3 V). The energy/power DP
# numbers below are DEFAULTS: a device whose idle DP values do not match its
# cloud entities should override them in the options flow.
DEFAULT_DP_MAP: Final = {
    KIND_VOLTAGE: "20",
    KIND_CURRENT: "18",
    KIND_POWER: "19",
    KIND_ENERGY: "22",
    KIND_POWER_ON_BEHAVIOR: "38",
}

# DPs exposed as switches by default for a multi-socket strip.
DEFAULT_SOCKET_DPS: Final = ["1", "2", "3", "4", "5"]

POWER_ON_BEHAVIORS: Final = ["on", "off", "memory"]
