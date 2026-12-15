"""Tuya OpenAPI client — used ONLY to list devices and fetch local keys.

The signing algorithm below is the documented Tuya "HMAC-SHA256" scheme and was
verified live against openapi.tuyaus.com. Notes that cost time to get right:

  * The payload signed is:
        client_id + access_token + timestamp + method + "\n"
        + sha256(body) + "\n"
        + <signature-headers block> + "\n"
        + "/" + path_without_leading_slash
    The path used in the signature is everything after the host, WITHOUT a
    leading slash. A stray extra "/" makes the API answer code 1004
    ("sign invalid") — which looks like a bad credential and is not.
  * `access_token` is empty for the token-grant call.
  * The token endpoint is GET /v1.0/token?grant_type=1 and does not need auth.

Cloud errors are surfaced as TuyaCloudError with the numeric `code` so the
config flow can tell a credential problem (1004) from a region problem (2007
"cross-region access is not allowed").
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from typing import Any

import aiohttp

from .const import CLOUD_REGIONS

_LOGGER = logging.getLogger(__name__)

# Tuya API error codes we react to specifically.
CODE_SIGN_INVALID = 1004
CODE_CROSS_REGION = 2007


class TuyaCloudError(Exception):
    """Generic cloud failure."""

    def __init__(self, code: int | None, msg: str) -> None:
        super().__init__(f"{code}: {msg}" if code else msg)
        self.code = code
        self.msg = msg


class TuyaAuthError(TuyaCloudError):
    """Credential / signing failure."""


class TuyaCloudApi:
    """Minimal async client for the Tuya OpenAPI device endpoints."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        region: str,
        client_id: str,
        client_secret: str,
        user_id: str | None = None,
        access_token: str = "",
    ) -> None:
        self._session = session
        self._base = CLOUD_REGIONS.get(region, CLOUD_REGIONS["us"])
        self._client_id = client_id
        self._secret = client_secret
        self._user_id = user_id
        self._access_token = access_token

    # -- signing -------------------------------------------------------------
    @staticmethod
    def _calc_sign(payload: str, secret: str) -> str:
        return hmac.new(
            msg=bytes(payload, "latin-1"),
            key=bytes(secret, "latin-1"),
            digestmod=hashlib.sha256,
        ).hexdigest().upper()

    def _headers(self, method: str, path: str, body: str | None = None) -> dict[str, str]:
        ts = str(int(time.time() * 1000))
        sha = hashlib.sha256(bytes((body or "").encode("utf-8"))).hexdigest()
        # path for the signature: after the host, no leading slash
        sign_path = path.lstrip("/")
        payload = (
            self._client_id
            + self._access_token
            + ts
            + method
            + "\n"
            + sha
            + "\n"
            + "\n/"  # no Signature-Headers in these calls
            + sign_path
        )
        return {
            "client_id": self._client_id,
            "access_token": self._access_token,
            "sign": self._calc_sign(payload, self._secret),
            "t": ts,
            "sign_method": "HMAC-SHA256",
        }

    async def _request(self, method: str, path: str, body: dict | None = None) -> Any:
        url = self._base + path
        data = json.dumps(body) if body is not None else None
        headers = self._headers(method, path, data)
        try:
            async with self._session.request(
                method, url, headers=headers, data=data, timeout=aiohttp.ClientTimeout(total=20)
            ) as resp:
                result = await resp.json(content_type=None)
        except Exception as err:  # noqa: BLE001
            raise TuyaCloudError(None, f"request failed: {err}") from err

        if not result.get("success"):
            code = result.get("code")
            msg = result.get("msg", "unknown error")
            if code in (CODE_SIGN_INVALID,):
                raise TuyaAuthError(code, msg)
            raise TuyaCloudError(code, msg)
        return result.get("result")

    # -- public API ----------------------------------------------------------
    async def async_get_token(self) -> tuple[str, int]:
        """Grant a fresh access token. Returns (token, expire_seconds)."""
        result = await self._request("GET", "/v1.0/token?grant_type=1")
        self._access_token = result["access_token"]
        return self._access_token, int(result.get("expire_time", 7200))

    async def async_get_user_devices(self) -> list[dict[str, Any]]:
        """List every device bound to the configured user."""
        if not self._user_id:
            raise TuyaCloudError(None, "user_id is required to list devices")
        result = await self._request("GET", f"/v1.0/users/{self._user_id}/devices")
        return list(result or [])

    async def async_get_device(self, device_id: str) -> dict[str, Any]:
        """Fetch a single device's detail, including `local_key`."""
        result = await self._request("GET", f"/v1.0/devices/{device_id}")
        return dict(result or {})

    async def async_get_local_key(self, device_id: str) -> str:
        """Return the device's local_key (empty string if absent)."""
        detail = await self.async_get_device(device_id)
        return detail.get("local_key", "")

    async def async_get_status(self, device_id: str) -> dict[str, str]:
        """Return the device's cloud status as {dp_code: value}.

        Used for battery/sleep devices that are not on the LAN: the cloud holds
        the last reported state. Note the keys are the cloud CODES, not the
        local DP ids — the device's `dp_spec` maps code <-> dp.
        """
        detail = await self.async_get_device(device_id)
        out: dict[str, Any] = {}
        for item in detail.get("status", []) or []:
            code = item.get("code")
            if code is not None:
                out[code] = item.get("value")
        return out

    async def async_send_command(self, device_id: str, code: str, value: Any) -> None:
        """Send a command to a device THROUGH THE CLOUD.

        For LAN devices we write DPs directly, but a battery/sleep device that
        is only reachable via the cloud needs the cloud to queue the command on
        its next wake-up. Raises TuyaCloudError on failure.
        """
        await self._request(
            "POST",
            f"/v1.0/devices/{device_id}/commands",
            {"commands": [{"code": code, "value": value}]},
        )

    async def async_get_model(self, device_id: str) -> list[dict[str, Any]]:
        """Return the device's property spec, one dict per DP.

        The cloud "thing model" endpoint gives, for every property, the
        **`abilityId`** (which IS the local DP id) plus its `code`, access mode
        and `typeSpec` (type / unit / scale / range). That is the authoritative
        source for building the right entities — unlike guessing from the
        product category. Returns [] if the endpoint is unavailable.

        Each item: {dp, code, name, access, type, unit, scale, values}
        """
        result = await self._request("GET", f"/v2.0/cloud/thing/{device_id}/model")
        raw = result.get("model") if isinstance(result, dict) else None
        if not raw:
            return []
        try:
            model = json.loads(raw)
        except (TypeError, ValueError):
            return []

        props: list[dict[str, Any]] = []
        for service in model.get("services", []) or []:
            for prop in service.get("properties", []) or []:
                ability = prop.get("abilityId")
                if ability is None:
                    continue
                type_spec = prop.get("typeSpec") or {}
                values = type_spec.get("range") or type_spec.get("values")
                props.append(
                    {
                        "dp": str(ability),
                        "code": prop.get("code"),
                        "name": prop.get("name"),
                        "access": prop.get("accessMode"),  # ro / rw / wr
                        "type": type_spec.get("type"),     # value/bool/enum/raw
                        "unit": type_spec.get("unit"),
                        "scale": type_spec.get("scale"),
                        "values": values,
                    }
                )
        return props
