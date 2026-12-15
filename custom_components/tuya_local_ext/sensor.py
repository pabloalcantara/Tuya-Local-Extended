"""Sensor platform: voltage/current/power/energy from the device DP map."""
from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfPower,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    CONF_DEVICES,
    DOMAIN,
    KIND_CURRENT,
    KIND_ENERGY,
    KIND_POWER,
    KIND_VOLTAGE,
    SCALES,
)
from .coordinator import TuyaLocalCoordinator
from .entity import TuyaLocalEntity, resolve_dp_map


@dataclass(frozen=True, kw_only=True)
class TuyaSensorDescription(SensorEntityDescription):
    """Describes a sensor tied to a semantic DP kind."""

    kind: str


SENSOR_TYPES: tuple[TuyaSensorDescription, ...] = (
    TuyaSensorDescription(
        key="power",
        name="Power",
        kind=KIND_POWER,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    TuyaSensorDescription(
        key="voltage",
        name="Voltage",
        kind=KIND_VOLTAGE,
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
    ),
    TuyaSensorDescription(
        key="current",
        name="Current",
        kind=KIND_CURRENT,
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
    ),
    TuyaSensorDescription(
        key="energy",
        name="Total energy",
        kind=KIND_ENERGY,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: TuyaLocalCoordinator = hass.data[DOMAIN][entry.entry_id]
    entities: list[TuyaLocalSensor] = []

    for device_id, conf in (entry.data.get(CONF_DEVICES) or {}).items():
        dp_map = resolve_dp_map(conf)
        for desc in SENSOR_TYPES:
            if dp_map.get(desc.kind):
                entities.append(TuyaLocalSensor(coordinator, device_id, desc, dp_map))

    async_add_entities(entities)


class TuyaLocalSensor(TuyaLocalEntity, SensorEntity):
    """A DP-backed sensor with a scale factor."""

    entity_description: TuyaSensorDescription

    def __init__(
        self,
        coordinator: TuyaLocalCoordinator,
        device_id: str,
        description: TuyaSensorDescription,
        dp_map: dict[str, str],
    ) -> None:
        super().__init__(coordinator, device_id)
        self.entity_description = description
        self._dp = dp_map[description.kind]
        self._scale = SCALES.get(description.kind, 1.0)
        self._attr_name = description.name
        self._attr_unique_id = f"{DOMAIN}_{device_id}_{description.key}"

    @property
    def native_value(self):
        raw = self.dp(self._dp)
        if raw is None:
            return None
        try:
            value = float(raw) / self._scale
        except (TypeError, ValueError):
            return None
        return round(value, 3)
