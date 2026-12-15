"""Shared entity base and DP-map helpers for Tuya Local Extended."""
from __future__ import annotations

from typing import Any

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    CONF_DEVICES,
    CONF_DP_MAP,
    CONF_SOCKET_DPS,
    DEFAULT_DP_MAP,
    DEFAULT_SOCKET_DPS,
    DOMAIN,
    MANUFACTURER,
)
from .coordinator import TuyaDeviceState, TuyaLocalCoordinator


def resolve_dp_map(conf: dict[str, Any]) -> dict[str, str]:
    """Return the effective {kind: dp} map for a device (user overrides win)."""
    return {**DEFAULT_DP_MAP, **(conf.get(CONF_DP_MAP) or {})}


def resolve_socket_dps(conf: dict[str, Any]) -> list[str]:
    """Return the DP ids to expose as switches for a device."""
    return list(conf.get(CONF_SOCKET_DPS) or DEFAULT_SOCKET_DPS)


def device_conf(coordinator: TuyaLocalCoordinator, device_id: str) -> dict[str, Any]:
    """Return the stored config dict for one device."""
    return (coordinator.entry.data.get(CONF_DEVICES) or {}).get(device_id, {})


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
        return DeviceInfo(
            identifiers={(DOMAIN, self._device_id)},
            name=name,
            manufacturer=MANUFACTURER,
            model=device.model if device and device.model else "Tuya LAN device",
            configuration_url=f"http://{device.host}" if device else None,
        )

    def dp(self, dp_id: str | None, default=None):
        """Read a DP from the last poll."""
        if dp_id is None:
            return default
        device = self.device
        if not device:
            return default
        return device.dps.get(dp_id, default)
