"""Button platform: one entity per write-only boolean trigger DP.

A `wr` bool reports nothing (its last value is meaningless) and triggers an
action — the canonical case is a smart lock's `reply_unlock_request`, which
asks the device (through the cloud, for a battery/sleep lock) to unlock. Each
becomes a Button that sends the DP once.
"""
from __future__ import annotations

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CONF_DEVICES, DOMAIN
from .coordinator import TuyaLocalCoordinator
from .entity import TuyaLocalEntity, control_buttons


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: TuyaLocalCoordinator = hass.data[DOMAIN][entry.entry_id]
    entities: list[TuyaLocalButton] = []

    for device_id, conf in (entry.data.get(CONF_DEVICES) or {}).items():
        for item in control_buttons(conf):
            entities.append(
                TuyaLocalButton(
                    coordinator, device_id, item["dp"], item["name"], item["code"]
                )
            )

    async_add_entities(entities)


class TuyaLocalButton(TuyaLocalEntity, ButtonEntity):
    """A momentary trigger backed by a write-only bool DP."""

    _attr_device_class = ButtonDeviceClass.IDENTIFY

    def __init__(
        self,
        coordinator: TuyaLocalCoordinator,
        device_id: str,
        dp: str,
        label: str,
        code: str,
    ) -> None:
        super().__init__(coordinator, device_id)
        self._dp = dp
        self._attr_name = label
        self._attr_unique_id = f"{DOMAIN}_{device_id}_btn{dp}"
        self._attr_extra_state_attributes = {"tuya_code": code}

    async def async_press(self) -> None:
        # A momentary trigger: sending True is the action. The device may be
        # asleep, so state is only refreshed on the next poll.
        await self.coordinator.async_set_dp(self._device_id, self._dp, True)
