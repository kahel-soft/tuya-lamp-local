"""Home Assistant Number platform for Tuya Local hardware countdown timers."""
from __future__ import annotations

import logging

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import TuyaLampCoordinator

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Tuya Local hardware countdown timer entities dynamically."""
    coordinator: TuyaLampCoordinator = hass.data[DOMAIN][entry.entry_id]
    known_unique_ids: set[str] = set()

    def _check_and_add_numbers() -> None:
        new_entities: list[NumberEntity] = []
        for dp_id, meta in coordinator.countdown_dps.items():
            uid = f"{coordinator.device_id}_countdown_{dp_id}"
            if uid not in known_unique_ids:
                known_unique_ids.add(uid)
                new_entities.append(
                    TuyaLocalCountdownNumber(
                        coordinator=coordinator,
                        entry=entry,
                        dp_id=dp_id,
                        max_value=int(meta.get("max_value", 86400)),
                        suffix=str(meta.get("suffix", "")),
                        icon=str(meta.get("icon", "mdi:timer-outline")),
                    )
                )
        for dp_id, meta in coordinator.config_number_dps.items():
            uid = f"{coordinator.device_id}_number_{dp_id}"
            if uid not in known_unique_ids:
                known_unique_ids.add(uid)
                new_entities.append(
                    TuyaLocalConfigNumber(
                        coordinator=coordinator,
                        entry=entry,
                        dp_id=dp_id,
                        translation_key=str(meta.get("translation_key", meta["key"])),
                        min_value=int(meta.get("min_value", 1)),
                        max_value=int(meta.get("max_value", 1000)),
                        icon=str(meta.get("icon", "mdi:tune")),
                    )
                )
        if new_entities:
            async_add_entities(new_entities)

    _check_and_add_numbers()
    entry.async_on_unload(coordinator.async_add_listener(_check_and_add_numbers))


class TuyaLocalCountdownNumber(CoordinatorEntity[TuyaLampCoordinator], NumberEntity):
    """Hardware auto-off/toggle countdown timer in seconds."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = 0.0
    _attr_native_step = 1.0
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_mode = NumberMode.BOX

    def __init__(
        self,
        coordinator: TuyaLampCoordinator,
        entry: ConfigEntry,
        dp_id: str,
        max_value: int = 86400,
        suffix: str = "",
        icon: str = "mdi:timer-outline",
    ) -> None:
        """Initialize the countdown timer entity."""
        super().__init__(coordinator)
        self.entry = entry
        self.dp_id = dp_id
        self._attr_unique_id = f"{coordinator.device_id}_countdown_{dp_id}"
        self._attr_native_max_value = float(max(60, max_value))
        self._attr_icon = icon
        if suffix:
            self._attr_translation_key = "countdown_channel"
            self._attr_translation_placeholders = {"channel": suffix.strip()}
        else:
            self._attr_translation_key = "countdown"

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
    def native_value(self) -> float | None:
        """Return remaining hardware countdown seconds."""
        dps = self.coordinator.data.get("dps", {}) if self.coordinator.data else {}
        val = dps.get(self.dp_id)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            return float(val)
        return None

    async def async_set_native_value(self, value: float) -> None:
        """Set hardware countdown timer in seconds (0 disables the timer)."""
        seconds = max(0, min(int(self._attr_native_max_value), int(round(value))))
        await self.coordinator.async_send_dps({self.dp_id: seconds})


class TuyaLocalConfigNumber(CoordinatorEntity[TuyaLampCoordinator], NumberEntity):
    """Generic hardware configuration number entity (e.g. RGBIC pixel count)."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_step = 1.0
    _attr_mode = NumberMode.BOX

    def __init__(
        self,
        coordinator: TuyaLampCoordinator,
        entry: ConfigEntry,
        dp_id: str,
        translation_key: str,
        min_value: int = 1,
        max_value: int = 1000,
        icon: str = "mdi:tune",
    ) -> None:
        """Initialize the config number entity."""
        super().__init__(coordinator)
        self.entry = entry
        self.dp_id = dp_id
        self._attr_unique_id = f"{coordinator.device_id}_number_{dp_id}"
        self._attr_translation_key = translation_key
        self._attr_native_min_value = float(min_value)
        self._attr_native_max_value = float(max(min_value, max_value))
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
    def native_value(self) -> float | None:
        """Return current hardware configuration integer value."""
        dps = self.coordinator.data.get("dps", {}) if self.coordinator.data else {}
        val = dps.get(self.dp_id)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            return float(val)
        return None

    async def async_set_native_value(self, value: float) -> None:
        """Write integer configuration value to the device."""
        clamped = max(
            int(self._attr_native_min_value),
            min(int(self._attr_native_max_value), int(round(value))),
        )
        await self.coordinator.async_send_dps({self.dp_id: clamped})
