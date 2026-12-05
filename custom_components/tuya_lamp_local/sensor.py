"""Home Assistant Sensor platform for Tuya Local energy monitoring sockets."""
from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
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
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    DOMAIN,
    DP_CURRENT,
    DP_ENERGY,
    DP_POWER,
    DP_VOLTAGE,
)
from .coordinator import TuyaLampCoordinator

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class TuyaSensorSpec:
    """Description of a standard Tuya energy monitoring sensor."""

    dp_id: str
    key: str
    name: str
    device_class: SensorDeviceClass
    state_class: SensorStateClass
    unit: str
    scale_attr: str
    icon: str
    precision: int = 1


ENERGY_SENSOR_SPECS: tuple[TuyaSensorSpec, ...] = (
    TuyaSensorSpec(
        dp_id=DP_POWER,
        key="power",
        name="Leistung",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        unit=UnitOfPower.WATT,
        scale_attr="power_scale",
        icon="mdi:flash",
        precision=1,
    ),
    TuyaSensorSpec(
        dp_id=DP_VOLTAGE,
        key="voltage",
        name="Spannung",
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        unit=UnitOfElectricPotential.VOLT,
        scale_attr="voltage_scale",
        icon="mdi:sine-wave",
        precision=1,
    ),
    TuyaSensorSpec(
        dp_id=DP_CURRENT,
        key="current",
        name="Strom",
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
        unit=UnitOfElectricCurrent.MILLIAMPERE,
        scale_attr="current_scale",
        icon="mdi:current-ac",
        precision=0,
    ),
    TuyaSensorSpec(
        dp_id=DP_ENERGY,
        key="energy",
        name="Energie",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        unit=UnitOfEnergy.KILO_WATT_HOUR,
        scale_attr="energy_scale",
        icon="mdi:lightning-bolt-circle",
        precision=3,
    ),
)


def _is_numeric_dp_value(val: Any) -> bool:
    """Return True if value is a numeric sensor reading (and explicitly NOT a bool)."""
    return isinstance(val, (int, float)) and not isinstance(val, bool)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Tuya Local energy monitoring sensors dynamically."""
    coordinator: TuyaLampCoordinator = hass.data[DOMAIN][entry.entry_id]
    known_unique_ids: set[str] = set()

    def _check_and_add_sensors() -> None:
        if not coordinator.is_switch:
            return
        dps = coordinator.data.get("dps", {}) if coordinator.data else {}
        if not isinstance(dps, dict):
            return

        new_entities: list[SensorEntity] = []
        for spec in ENERGY_SENSOR_SPECS:
            # Never create an energy sensor on a DP that is actually used as a relay switch
            if spec.dp_id in coordinator.switch_dps:
                continue
            raw_val = dps.get(spec.dp_id)
            if raw_val is None or not _is_numeric_dp_value(raw_val):
                continue

            uid = f"{coordinator.device_id}_sensor_{spec.dp_id}"
            if uid not in known_unique_ids:
                known_unique_ids.add(uid)
                new_entities.append(TuyaLocalEnergySensor(coordinator, entry, spec))

        if new_entities:
            async_add_entities(new_entities)

    _check_and_add_sensors()
    entry.async_on_unload(coordinator.async_add_listener(_check_and_add_sensors))


class TuyaLocalEnergySensor(CoordinatorEntity[TuyaLampCoordinator], SensorEntity):
    """Representation of a Tuya Local energy monitoring sensor."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: TuyaLampCoordinator,
        entry: ConfigEntry,
        spec: TuyaSensorSpec,
    ) -> None:
        """Initialize the energy sensor."""
        super().__init__(coordinator)
        self.entry = entry
        self.spec = spec
        self._attr_unique_id = f"{coordinator.device_id}_sensor_{spec.dp_id}"
        self._attr_translation_key = spec.key
        self._attr_device_class = spec.device_class
        self._attr_state_class = spec.state_class
        self._attr_native_unit_of_measurement = spec.unit
        self._attr_icon = spec.icon
        self._attr_suggested_display_precision = spec.precision

        model_type = "Smart Socket / Plug" if coordinator.is_socket else "Smart Switch"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.device_id)},
            name=entry.title or f"Tuya {model_type} {coordinator.device_id[-6:]}",
            manufacturer="Tuya",
            model=f"Wi-Fi {model_type} (Protocol {coordinator.protocol_str})",
        )

    @property
    def native_value(self) -> float | int | None:
        """Return the scaled sensor value."""
        dps = self.coordinator.data.get("dps", {}) if self.coordinator.data else {}
        raw = dps.get(self.spec.dp_id)
        if not _is_numeric_dp_value(raw):
            return None
        scale = float(getattr(self.coordinator, self.spec.scale_attr, 1.0))
        scaled = round(float(raw) * scale, self.spec.precision)
        if self.spec.precision == 0:
            return int(round(scaled))
        return scaled
