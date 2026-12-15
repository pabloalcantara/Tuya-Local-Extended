"""Select platform: power-on behavior (configurable DP, default 38)."""
from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CONF_DEVICES, DOMAIN, KIND_POWER_ON_BEHAVIOR, POWER_ON_BEHAVIORS
from .coordinator import TuyaLocalCoordinator
from .entity import TuyaLocalEntity, resolve_dp_map


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: TuyaLocalCoordinator = hass.data[DOMAIN][entry.entry_id]
    entities: list[TuyaLocalSelect] = []

    for device_id, conf in (entry.data.get(CONF_DEVICES) or {}).items():
        dp = resolve_dp_map(conf).get(KIND_POWER_ON_BEHAVIOR)
        if dp:
            entities.append(TuyaLocalSelect(coordinator, device_id, dp))

    async_add_entities(entities)


class TuyaLocalSelect(TuyaLocalEntity, SelectEntity):
    """Power-on behavior: on / off / memory."""

    _attr_name = "Power-on behavior"
    _attr_options = POWER_ON_BEHAVIORS

    def __init__(
        self, coordinator: TuyaLocalCoordinator, device_id: str, dp: str
    ) -> None:
        super().__init__(coordinator, device_id)
        self._dp = dp
        self._attr_unique_id = f"{DOMAIN}_{device_id}_power_on_behavior"
        self._optimistic: str | None = None

    @property
    def current_option(self) -> str | None:
        if self._optimistic in self._attr_options:
            return self._optimistic
        value = self.dp(self._dp)
        if value in self._attr_options:
            return value
        return None

    async def async_select_option(self, option: str) -> None:
        await self.coordinator.async_set_dp(self._device_id, self._dp, option)
        # Push the new option now so the frontend updates without a reload.
        self._optimistic = option
        self.async_write_ha_state()

    def _handle_coordinator_update(self) -> None:
        self._optimistic = None
        super()._handle_coordinator_update()
