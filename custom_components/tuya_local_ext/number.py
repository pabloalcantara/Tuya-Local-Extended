"""Number platform: one entity per writable numeric setpoint DP.

From the cloud spec (`control_numbers`): writable `value` properties that are
NOT sensor readings — alarm thresholds, calibration offsets, snooze time, etc.
Sensor kinds (temperature/humidity/power/...) are read-only and excluded.
"""
from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CONF_DEVICES, DOMAIN
from .coordinator import TuyaLocalCoordinator
from .entity import TuyaLocalEntity, control_numbers

# Map a Tuya unit to the HA unit string we expose (best effort).
UNIT_MAP = {"\u2103": "\u00b0C", "min": "min", "%": "%", "": None}


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: TuyaLocalCoordinator = hass.data[DOMAIN][entry.entry_id]
    entities: list[TuyaLocalNumber] = []

    for device_id, conf in (entry.data.get(CONF_DEVICES) or {}).items():
        for item in control_numbers(conf):
            entities.append(
                TuyaLocalNumber(
                    coordinator,
                    device_id,
                    item["dp"],
                    item["name"],
                    item["code"],
                    item.get("unit"),
                    float(item.get("scale") or 1.0),
                )
            )

    async_add_entities(entities)


class TuyaLocalNumber(TuyaLocalEntity, NumberEntity):
    """A writable numeric DP (setpoint) backed by one DP."""

    _attr_mode = NumberMode.BOX
    _attr_native_step = 1
    _attr_native_min_value = -1000000
    _attr_native_max_value = 1000000

    def __init__(
        self,
        coordinator: TuyaLocalCoordinator,
        device_id: str,
        dp: str,
        label: str,
        code: str,
        unit: str | None,
        scale: float,
    ) -> None:
        super().__init__(coordinator, device_id)
        self._dp = dp
        self._scale = scale or 1.0
        self._attr_name = label
        self._attr_unique_id = f"{DOMAIN}_{device_id}_num{dp}"
        self._attr_native_unit_of_measurement = UNIT_MAP.get((unit or "").strip(), unit)
        self._attr_extra_state_attributes = {"tuya_code": code}
        self._optimistic: float | None = None

    @property
    def native_value(self) -> float | None:
        if self._optimistic is not None:
            return self._optimistic
        raw = self.dp(self._dp)
        if raw is None:
            return None
        try:
            return round(float(raw) / self._scale, 3)
        except (TypeError, ValueError):
            return None

    async def async_set_native_value(self, value: float) -> None:
        raw = int(round(value * self._scale))
        await self.coordinator.async_set_dp(self._device_id, self._dp, raw)
        self._optimistic = value
        self.async_write_ha_state()

    def _handle_coordinator_update(self) -> None:
        self._optimistic = None
        super()._handle_coordinator_update()
