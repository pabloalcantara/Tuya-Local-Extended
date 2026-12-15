"""Select platform: one entity per writable enum DP on a device.

From the cloud spec (`control_selects`): writable `enum` properties — power-on
behavior, temperature unit, volume, ringtone, etc. Devices without a spec fall
back to the legacy power-on-behavior DP (default 38) with the on/off/memory
options.
"""
from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    CONF_DEVICES,
    CONF_DP_MAP,
    DOMAIN,
    KIND_POWER_ON_BEHAVIOR,
    POWER_ON_BEHAVIORS,
)
from .coordinator import TuyaLocalCoordinator
from .entity import TuyaLocalEntity, control_selects, has_spec


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: TuyaLocalCoordinator = hass.data[DOMAIN][entry.entry_id]
    entities: list[TuyaLocalSelect] = []

    for device_id, conf in (entry.data.get(CONF_DEVICES) or {}).items():
        selects = control_selects(conf)
        if selects:
            for item in selects:
                entities.append(
                    TuyaLocalSelect(
                        coordinator,
                        device_id,
                        item["dp"],
                        item["name"],
                        item["code"],
                        item["options"],
                    )
                )
        elif not has_spec(conf):
            # Legacy device: the fixed power-on-behavior select.
            dp = (conf.get(CONF_DP_MAP) or {}).get(KIND_POWER_ON_BEHAVIOR)
            if dp:
                entities.append(
                    TuyaLocalSelect(
                        coordinator,
                        device_id,
                        dp,
                        "Power-on behavior",
                        KIND_POWER_ON_BEHAVIOR,
                        list(POWER_ON_BEHAVIORS),
                    )
                )

    async_add_entities(entities)


class TuyaLocalSelect(TuyaLocalEntity, SelectEntity):
    """A writable enum DP backed by one DP."""

    def __init__(
        self,
        coordinator: TuyaLocalCoordinator,
        device_id: str,
        dp: str,
        label: str,
        code: str,
        options: list[str],
    ) -> None:
        super().__init__(coordinator, device_id)
        self._dp = dp
        self._attr_name = label
        self._attr_options = list(options)
        self._attr_unique_id = f"{DOMAIN}_{device_id}_sel{dp}"
        self._attr_extra_state_attributes = {"tuya_code": code}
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
