"""Sensor platform: instantaneous metrics + locally integrated energy meters.

Sensors are built from the device's cloud thing-model spec (`dp_spec`): a
temperature/humidity clock yields a temperature and a humidity sensor, a power
plug yields voltage/current/power. Devices configured before the spec existed
fall back to the legacy power-strip DP map, so their behaviour is unchanged.

Tuya LAN devices expose instantaneous power (W) but no usable energy
accumulator — the "today" number in the Tuya app is computed in the cloud. So
energy is DERIVED here by time-integrating a power DP (a trapezoidal Riemann
sum), yielding a `total_increasing` kWh sensor per meter. A device may expose
several power meters (one per socket plus an aggregate); each configured meter
becomes its own accumulator.

The accumulator state is restored across restarts (`RestoreEntity`) so the
running total is not lost, and it uses the coordinator's poll timestamp for the
integration step.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    PERCENTAGE,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util

from .const import (
    CONF_DEVICES,
    CONF_METERS,
    DOMAIN,
    KIND_CURRENT,
    KIND_GAS_VALUE,
    KIND_HUMIDITY,
    KIND_POWER,
    KIND_TEMPERATURE,
    KIND_VOLTAGE,
    VALUE_LABELS,
    default_meters,
    text_to_meters,
)
from .coordinator import TuyaLocalCoordinator
from .entity import (
    TuyaLocalEntity,
    resolve_meter_power_dp,
    sensor_dps,
    state_sensors,
)


@dataclass(frozen=True, kw_only=True)
class TuyaSensorDescription(SensorEntityDescription):
    """Describes an instantaneous sensor tied to a semantic DP kind."""

    kind: str


SENSOR_TYPES: tuple[TuyaSensorDescription, ...] = (
    TuyaSensorDescription(
        key="temperature",
        name="Temperature",
        kind=KIND_TEMPERATURE,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    ),
    TuyaSensorDescription(
        key="humidity",
        name="Humidity",
        kind=KIND_HUMIDITY,
        device_class=SensorDeviceClass.HUMIDITY,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
    ),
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
        key="gas_value",
        name="Gas level",
        kind=KIND_GAS_VALUE,
        icon="mdi:gas-cylinder",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="%LEL",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: TuyaLocalCoordinator = hass.data[DOMAIN][entry.entry_id]
    entities: list[SensorEntity] = []

    for device_id, conf in (entry.data.get(CONF_DEVICES) or {}).items():
        dp_info = sensor_dps(conf)

        for desc in SENSOR_TYPES:
            info = dp_info.get(desc.kind)
            if not info:
                continue
            entities.append(TuyaLocalSensor(coordinator, device_id, desc, info))

        # Generic state sensors (battery, alarms, unlock counters, doorbell) —
        # read-only DPs with no numeric unit; the value is surfaced as-is.
        for item in state_sensors(conf):
            entities.append(TuyaStateSensor(coordinator, device_id, item))

        # One locally-integrated energy accumulator per configured meter, but
        # ONLY for devices that actually measure power — a temperature sensor
        # must not get a bogus energy meter. Options win over data; a meters
        # value may be a list or (legacy) text.
        if KIND_POWER in dp_info:
            meters = entry.options.get(CONF_METERS)
            if meters is None:
                meters = conf.get(CONF_METERS)
            meters = _normalize_meters(meters, dp_info)
            for index, meter in enumerate(meters):
                if not meter.get("power_dp"):
                    continue
                entities.append(
                    TuyaEnergyAccumulator(coordinator, device_id, meter, index)
                )

    async_add_entities(entities)


def _normalize_meters(meters, dp_info: dict[str, dict[str, Any]]) -> list[dict]:
    """Return a list of meter dicts from list / text / None input."""
    if isinstance(meters, str):
        return text_to_meters(meters)
    if isinstance(meters, list) and meters:
        return meters
    return default_meters(resolve_meter_power_dp(dp_info))


class TuyaLocalSensor(TuyaLocalEntity, SensorEntity):
    """A DP-backed instantaneous sensor with a scale factor."""
    entity_description: TuyaSensorDescription

    def __init__(
        self,
        coordinator: TuyaLocalCoordinator,
        device_id: str,
        description: TuyaSensorDescription,
        info: dict[str, Any],
    ) -> None:
        super().__init__(coordinator, device_id)
        self.entity_description = description
        self._dp = info["dp"]
        self._scale = float(info.get("scale") or 1.0)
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


class TuyaStateSensor(TuyaLocalEntity, SensorEntity):
    """A read-only DP surfaced as a state sensor (battery, alarm, gas, CO).

    No unit/scale: the raw value is shown as-is. Known enums (battery state,
    lock alarms, gas/CO state) are mapped to readable labels — some firmwares
    report numeric codes ('2') where the spec says 'normal', so both spellings
    are accepted. The raw value stays available in the `raw` attribute.
    """

    _attr_should_poll = False

    def __init__(
        self,
        coordinator: TuyaLocalCoordinator,
        device_id: str,
        item: dict[str, Any],
    ) -> None:
        super().__init__(coordinator, device_id)
        self._dp = item["dp"]
        self._kind = item["kind"]
        self._code = item.get("code") or ""
        self._map = VALUE_LABELS.get(self._code, {})
        self._attr_name = item["name"]
        self._attr_unique_id = f"{DOMAIN}_{device_id}_st{self._dp}"
        self._attr_extra_state_attributes = {"tuya_code": self._code}
        # Battery renders in the HA battery overview as an enum of its states.
        if self._kind == "battery":
            self._attr_device_class = SensorDeviceClass.ENUM
            labels = sorted(set(self._map.values()))
            self._attr_options = labels or ["High", "Medium", "Low"]

    @property
    def native_value(self):
        raw = self.dp(self._dp)
        if raw is None:
            return None
        if self._map:
            # Prefer the human label (the state is what a user reads); unknown
            # values fall back to the raw value so nothing is silently hidden.
            return self._map.get(str(raw).lower(), raw)
        return raw

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        raw = self.dp(self._dp)
        attrs = dict(self._attr_extra_state_attributes)
        if raw is not None:
            attrs["raw"] = raw
        return attrs


class TuyaEnergyAccumulator(TuyaLocalEntity, SensorEntity, RestoreEntity):
    """Energy (kWh) derived by integrating a power DP over time.

    Trapezoidal integration over the coordinator's poll interval. The running
    total is restored across restarts so the Energy dashboard keeps a
    monotonic series.
    """

    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_suggested_display_precision = 3
    _attr_should_poll = False

    def __init__(
        self,
        coordinator: TuyaLocalCoordinator,
        device_id: str,
        meter: dict[str, Any],
        index: int,
    ) -> None:
        super().__init__(coordinator, device_id)
        self._power_dp = str(meter["power_dp"])
        self._power_scale = float(meter.get("power_scale") or 1.0)
        self._meter_name = meter.get("name") or f"Meter {index + 1}"
        # unique_id must be stable and specific to this meter.
        self._attr_unique_id = f"{DOMAIN}_{device_id}_energy_{self._power_dp}"
        self._attr_name = self._meter_name

        self._total_kwh: float = 0.0          # accumulated energy
        self._last_power_w: float | None = None
        self._last_ts: datetime | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) is not None:
            try:
                self._total_kwh = float(last.state)
            except (TypeError, ValueError):
                self._total_kwh = 0.0

    def _power_w(self) -> float | None:
        """Current power of this meter in Watts."""
        raw = self.dp(self._power_dp)
        if raw is None:
            return None
        try:
            return float(raw) / self._power_scale
        except (TypeError, ValueError):
            return None

    def _handle_coordinator_update(self) -> None:
        """Integrate power over the elapsed interval (trapezoidal)."""
        now = dt_util.utcnow()
        power = self._power_w()

        if power is not None and self._last_power_w is not None and self._last_ts is not None:
            elapsed_h = (now - self._last_ts).total_seconds() / 3600.0
            # Guard against absurd gaps (e.g. after a long offline period).
            if 0 < elapsed_h <= 6.0:
                avg_w = (self._last_power_w + power) / 2.0
                self._total_kwh += (avg_w * elapsed_h) / 1000.0

        if power is not None:
            self._last_power_w = power
        self._last_ts = now
        super()._handle_coordinator_update()

    @property
    def native_value(self) -> float:
        return round(self._total_kwh, 4)

    @property
    def available(self) -> bool:
        # Keep the accumulator available as long as the device is reachable;
        # an unavailable meter would otherwise break the energy series.
        return super().available
