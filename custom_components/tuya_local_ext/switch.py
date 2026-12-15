"""Switch platform: one entity per socket relay (DP) on a device."""
from __future__ import annotations

from homeassistant.components.switch import SwitchDeviceClass, SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CONF_DEVICES, DOMAIN
from .coordinator import TuyaLocalCoordinator
from .entity import TuyaLocalEntity, resolve_socket_dps


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: TuyaLocalCoordinator = hass.data[DOMAIN][entry.entry_id]
    entities: list[TuyaLocalSwitch] = []

    for device_id, conf in (entry.data.get(CONF_DEVICES) or {}).items():
        for index, dp in enumerate(resolve_socket_dps(conf), start=1):
            entities.append(
                TuyaLocalSwitch(coordinator, device_id, dp, f"Socket {index}")
            )

    async_add_entities(entities)


class TuyaLocalSwitch(TuyaLocalEntity, SwitchEntity):
    """A single relay/socket backed by one DP."""

    _attr_device_class = SwitchDeviceClass.OUTLET

    def __init__(
        self,
        coordinator: TuyaLocalCoordinator,
        device_id: str,
        dp: str,
        label: str,
    ) -> None:
        super().__init__(coordinator, device_id)
        self._dp = dp
        self._attr_name = label
        self._attr_unique_id = f"{DOMAIN}_{device_id}_dp{dp}"

    @property
    def is_on(self) -> bool | None:
        value = self.dp(self._dp)
        return None if value is None else bool(value)

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.async_set_dp(self._device_id, self._dp, True)

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.async_set_dp(self._device_id, self._dp, False)
