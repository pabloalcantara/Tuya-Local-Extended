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
        self._optimistic: dict[str, bool] = {}
        self._optimistic_dp: str | None = None

    @property
    def is_on(self) -> bool | None:
        # Prefer the value the coordinator just confirmed after a command; fall
        # back to the last polled DP map.
        if self._dp in self._optimistic and self._optimistic_dp == self._dp:
            return self._optimistic[self._dp]
        value = self.dp(self._dp)
        return None if value is None else bool(value)

    def _apply(self, value: bool) -> None:
        # Reflect the change in this entity immediately and push a state write,
        # so the frontend gets a state_changed event now instead of showing a
        # stale value until the next poll (or a manual page reload).
        self._optimistic = {self._dp: value}
        self._optimistic_dp = self._dp
        self.async_write_ha_state()

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.async_set_dp(self._device_id, self._dp, True)
        self._apply(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.async_set_dp(self._device_id, self._dp, False)
        self._apply(False)

    def _handle_coordinator_update(self) -> None:
        # A fresh poll wins over the optimistic value.
        self._optimistic = {}
        self._optimistic_dp = None
        super()._handle_coordinator_update()
