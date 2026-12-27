"""Home Assistant Select platform for Tuya Local configuration entities."""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, decode_power_memory_dp33, encode_power_memory_dp33
from .coordinator import TuyaLampCoordinator

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Tuya Local configuration select entities dynamically."""
    coordinator: TuyaLampCoordinator = hass.data[DOMAIN][entry.entry_id]
    known_unique_ids: set[str] = set()

    def _check_and_add_selects() -> None:
        new_entities: list[SelectEntity] = []
        for dp_id, meta in coordinator.config_select_dps.items():
            uid = f"{coordinator.device_id}_select_{dp_id}"
            if uid not in known_unique_ids:
                known_unique_ids.add(uid)
                new_entities.append(
                    TuyaLocalConfigSelect(
                        coordinator=coordinator,
                        entry=entry,
                        dp_id=dp_id,
                        translation_key=meta.get("translation_key", meta["key"]),
                        options=list(meta["options"]),
                        icon=meta.get("icon", "mdi:tune"),
                        codec=meta.get("codec"),
                    )
                )
        if new_entities:
            async_add_entities(new_entities)

    _check_and_add_selects()
    entry.async_on_unload(coordinator.async_add_listener(_check_and_add_selects))


class TuyaLocalConfigSelect(CoordinatorEntity[TuyaLampCoordinator], SelectEntity):
    """Configuration select entity (e.g. relay power-on behavior or status LED)."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: TuyaLampCoordinator,
        entry: ConfigEntry,
        dp_id: str,
        translation_key: str,
        options: list[str],
        icon: str = "mdi:tune",
        codec: str | None = None,
    ) -> None:
        """Initialize the config select entity."""
        super().__init__(coordinator)
        self.entry = entry
        self.dp_id = dp_id
        self.codec = codec
        self._attr_unique_id = f"{coordinator.device_id}_select_{dp_id}"
        self._attr_translation_key = translation_key
        self._attr_options = options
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
    def current_option(self) -> str | None:
        """Return currently active enum value."""
        dps = self.coordinator.data.get("dps", {}) if self.coordinator.data else {}
        val = dps.get(self.dp_id)
        if val is None:
            return None
        if self.codec == "power_memory_dp33":
            decoded = decode_power_memory_dp33(val)
            return decoded if decoded in self._attr_options else None
        s = str(val).strip()
        if s in self._attr_options:
            return s
        low = s.lower()
        for opt in self._attr_options:
            if opt.lower() == low:
                return opt
        return None

    async def async_select_option(self, option: str) -> None:
        """Send selected option value to the device."""
        if self.codec == "power_memory_dp33":
            dps = self.coordinator.data.get("dps", {}) if self.coordinator.data else {}
            encoded = encode_power_memory_dp33(option, existing_b64=dps.get(self.dp_id))
            await self.coordinator.async_send_dps({self.dp_id: encoded})
            return
        await self.coordinator.async_send_dps({self.dp_id: option})
