"""Home Assistant Switch platform for Tuya Local Sockets, Switches, and Config toggles."""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.switch import (
    SwitchDeviceClass,
    SwitchEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, to_bool
from .coordinator import TuyaLampCoordinator

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Tuya Local Switch/Socket and optional Config switch entities."""
    coordinator: TuyaLampCoordinator = hass.data[DOMAIN][entry.entry_id]

    ent_reg = er.async_get(hass)

    # If the device is classified as a light, clean up any legacy main switch entities
    if not coordinator.is_switch:
        for dp_id in ["1", "2", "3", "4", "20"]:
            old_switch_uid = f"{coordinator.device_id}_switch_{dp_id}"
            old_entity_id = ent_reg.async_get_entity_id("switch", DOMAIN, old_switch_uid)
            if old_entity_id:
                _LOGGER.info(
                    "Device %s is recognized as a light (%s). Removing legacy switch entity %s",
                    coordinator.device_id,
                    coordinator.category or "light",
                    old_entity_id,
                )
                ent_reg.async_remove(old_entity_id)

    known_unique_ids: set[str] = set()

    def _check_and_add_switches() -> None:
        """Inspect coordinator data and add newly discovered switch/socket/config entities."""
        new_entities: list[SwitchEntity] = []

        # 1. Main socket / relay switch entities (only for switch/socket devices)
        if coordinator.is_switch:
            dps_to_setup = coordinator.switch_dps or {coordinator.dp_power: "Steckdose"}
            is_multi = len(dps_to_setup) > 1

            for dp_id, label in dps_to_setup.items():
                uid = f"{coordinator.device_id}_switch_{dp_id}"
                if uid not in known_unique_ids:
                    known_unique_ids.add(uid)
                    new_entities.append(
                        TuyaLocalSwitch(
                            coordinator,
                            entry,
                            dp_id=dp_id,
                            label=label if is_multi else None,
                        )
                    )

        # 2. Optional CONFIG switch entities (e.g. child_lock, do_not_disturb)
        for dp_id, meta in coordinator.config_switch_dps.items():
            uid = f"{coordinator.device_id}_config_switch_{dp_id}"
            if uid not in known_unique_ids:
                known_unique_ids.add(uid)
                new_entities.append(
                    TuyaLocalConfigSwitch(
                        coordinator,
                        entry,
                        dp_id=dp_id,
                        translation_key=meta.get("translation_key", meta["key"]),
                        icon=meta.get("icon", "mdi:cog"),
                    )
                )

        if new_entities:
            async_add_entities(new_entities)

    _check_and_add_switches()
    entry.async_on_unload(coordinator.async_add_listener(_check_and_add_switches))


class TuyaLocalSwitch(CoordinatorEntity[TuyaLampCoordinator], RestoreEntity, SwitchEntity):
    """Representation of a Tuya Local Socket / Switch."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: TuyaLampCoordinator,
        entry: ConfigEntry,
        dp_id: str,
        label: str | None = None,
    ) -> None:
        """Initialize the socket / switch entity."""
        super().__init__(coordinator)
        self.entry = entry
        self.dp_id = dp_id
        self._label = label
        self._restored_is_on: bool | None = None
        self._attr_unique_id = f"{coordinator.device_id}_switch_{dp_id}"

        if coordinator.is_socket:
            self._attr_device_class = SwitchDeviceClass.OUTLET
            self._attr_icon = "mdi:power-socket-de"
            model_type = "Smart Socket / Plug"
        else:
            self._attr_device_class = SwitchDeviceClass.SWITCH
            self._attr_icon = "mdi:toggle-switch"
            model_type = "Smart Switch"

        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.device_id)},
            name=entry.title or f"Tuya {model_type} {coordinator.device_id[-6:]}",
            manufacturer="Tuya",
            model=f"Wi-Fi {model_type} (Protocol {coordinator.protocol_str})",
        )

    async def async_added_to_hass(self) -> None:
        """Restore previous state until live device data arrives."""
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is not None:
            self._restored_is_on = last_state.state == STATE_ON

    @property
    def name(self) -> str | None:
        """Return socket name (e.g. 'Steckdose 1' or None for single socket)."""
        return self._label

    @property
    def is_on(self) -> bool:
        """Return True if the socket/switch is on."""
        dps = self.coordinator.data.get("dps", {}) if self.coordinator.data else {}
        if not dps and self._restored_is_on is not None:
            return self._restored_is_on
        val = dps.get(self.dp_id, dps.get(int(self.dp_id) if str(self.dp_id).isdigit() else None, False))
        return to_bool(val, default=False)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the socket/switch on."""
        await self.coordinator.async_send_dps({self.dp_id: True})

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the socket/switch off."""
        await self.coordinator.async_send_dps({self.dp_id: False})


class TuyaLocalConfigSwitch(CoordinatorEntity[TuyaLampCoordinator], SwitchEntity):
    """Configuration switch entity (e.g. child_lock or do_not_disturb)."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: TuyaLampCoordinator,
        entry: ConfigEntry,
        dp_id: str,
        translation_key: str,
        icon: str = "mdi:cog",
    ) -> None:
        """Initialize the config switch entity."""
        super().__init__(coordinator)
        self.entry = entry
        self.dp_id = dp_id
        self._attr_unique_id = f"{coordinator.device_id}_config_switch_{dp_id}"
        self._attr_translation_key = translation_key
        self._attr_icon = icon

        model_type = (
            "Smart Socket / Plug"
            if coordinator.is_socket
            else ("Smart Switch" if coordinator.is_switch else "Smart Lamp")
        )
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.device_id)},
            name=entry.title or f"Tuya {model_type} {coordinator.device_id[-6:]}",
            manufacturer="Tuya",
            model=f"Wi-Fi {model_type} (Protocol {coordinator.protocol_str})",
        )

    @property
    def is_on(self) -> bool:
        """Return True if the config toggle is enabled."""
        dps = self.coordinator.data.get("dps", {}) if self.coordinator.data else {}
        return to_bool(dps.get(self.dp_id), default=False)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable config option."""
        await self.coordinator.async_send_dps({self.dp_id: True})

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disable config option."""
        await self.coordinator.async_send_dps({self.dp_id: False})
