"""Diagnostics support for Tuya Local Direct."""
from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import REDACTED
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntry
import tinytuya

from .const import (
    CONF_API_KEY,
    CONF_API_SECRET,
    CONF_DEVICE_ID,
    CONF_HOST,
    CONF_LOCAL_KEY,
    DOMAIN,
)
from .coordinator import TuyaLampCoordinator

SENSITIVE_KEYS = {
    CONF_LOCAL_KEY,
    CONF_DEVICE_ID,
    CONF_HOST,
    CONF_API_KEY,
    CONF_API_SECRET,
}


def _redact_mapping(mapping: dict[str, Any]) -> dict[str, Any]:
    """Return a shallow copy with sensitive fields replaced by REDACTED."""
    return {
        k: (REDACTED if k in SENSITIVE_KEYS and v else v)
        for k, v in mapping.items()
    }


def _build_diagnostics(
    hass: HomeAssistant,
    entry: ConfigEntry,
    device_entry: DeviceEntry | None = None,
) -> dict[str, Any]:
    """Collect redacted diagnostics for a config entry or device."""
    coordinator: TuyaLampCoordinator | None = hass.data.get(DOMAIN, {}).get(entry.entry_id)

    data: dict[str, Any] = {
        "entry_title": entry.title,
        "entry_data": _redact_mapping(dict(entry.data or {})),
        "entry_options": _redact_mapping(dict(entry.options or {})),
        "tinytuya_version": getattr(tinytuya, "__version__", "unknown"),
    }

    if coordinator is not None:
        data["coordinator"] = {
            "protocol_configured": coordinator.protocol_configured,
            "protocol_active": coordinator.protocol_str,
            "device22": coordinator.force_device22,
            "poll_only": coordinator.poll_only,
            "push_running": coordinator.push_running,
            "consecutive_failures": coordinator.consecutive_failures,
            "device_type": coordinator.device_type,
            "category": coordinator.category,
            "is_light": coordinator.is_light,
            "is_switch": coordinator.is_switch,
            "is_socket": coordinator.is_socket,
            "force_dps": list(coordinator.force_dps),
            "layout": {
                "dp_power": coordinator.dp_power,
                "dp_master_power": coordinator.dp_master_power,
                "dp_mode": coordinator.dp_mode,
                "dp_brightness": coordinator.dp_brightness,
                "dp_color_temp": coordinator.dp_color_temp,
                "dp_color": coordinator.dp_color,
                "dp_scene": coordinator.dp_scene,
                "color_type": coordinator.color_type,
                "brightness_range": [coordinator.brightness_min, coordinator.brightness_max],
                "color_temp_range": [coordinator.color_temp_min, coordinator.color_temp_max],
                "kelvin_range": [coordinator.min_kelvin, coordinator.max_kelvin],
                "supports_white_mode": coordinator.supports_white_mode,
                "is_aurora_lamp": coordinator.is_aurora_lamp,
                "aurora_layout": {
                    "dp_aurora_power": coordinator.dp_aurora_power,
                    "dp_ambient_power": coordinator.dp_ambient_power,
                    "dp_white_power": coordinator.dp_white_power,
                    "dp_aurora_mode": coordinator.dp_aurora_mode,
                    "dp_ambient_mode": coordinator.dp_ambient_mode,
                    "dp_ambient_color": coordinator.dp_ambient_color,
                    "dp_aurora_speed": coordinator.dp_aurora_speed,
                    "dp_aurora_brightness": coordinator.dp_aurora_brightness,
                }
                if coordinator.is_aurora_lamp
                else None,
                "has_aux_light": coordinator.has_aux_light,
                "aux_layout": {
                    "dp_aux_power": coordinator.dp_aux_power,
                    "dp_aux_brightness": coordinator.dp_aux_brightness,
                    "dp_aux_color": coordinator.dp_aux_color,
                    "dp_aux_color_temp": coordinator.dp_aux_color_temp,
                    "dp_aux_mode": coordinator.dp_aux_mode,
                    "dp_aux_scene": coordinator.dp_aux_scene,
                }
                if coordinator.has_aux_light
                else None,
                "switch_dps": dict(coordinator.switch_dps),
                "config_select_dps": list(coordinator.config_select_dps.keys()),
                "config_switch_dps": list(coordinator.config_switch_dps.keys()),
                "config_number_dps": list(coordinator.config_number_dps.keys()),
                "countdown_dps": list(coordinator.countdown_dps.keys()),
                "rgbic": {
                    "has_rgbic": coordinator.has_rgbic,
                    "dp_paint": coordinator.dp_paint,
                    "dp_dream_scene": coordinator.dp_dream_scene,
                    "dp_music": coordinator.dp_music,
                    "dp_pixel_count": coordinator.dp_pixel_count,
                    "dp_strip_length": coordinator.dp_strip_length,
                    "dp_color_order": coordinator.dp_color_order,
                    "paint_version": coordinator.rgbic_paint_version,
                    "segment_count": coordinator.rgbic_segment_count,
                    "mode": coordinator.rgbic_mode,
                    "gradient": coordinator.rgbic_gradient,
                    "active_scene_id": coordinator.rgbic_active_scene_id,
                },
                "sensor_scales": {
                    "power": coordinator.power_scale,
                    "voltage": coordinator.voltage_scale,
                    "current": coordinator.current_scale,
                    "energy": coordinator.energy_scale,
                },
            },
            "confirmed_dps": dict(coordinator._confirmed_dps),
            "pending_dps": dict(coordinator._pending_dps),
            "live_dps": dict(coordinator.data.get("dps", {})) if coordinator.data else {},
        }

    if device_entry is not None:
        ent_reg = er.async_get(hass)
        entities_info = []
        for ent in er.async_entries_for_device(ent_reg, device_entry.id, include_disabled_entities=True):
            st = hass.states.get(ent.entity_id)
            entities_info.append(
                {
                    "entity_id": ent.entity_id,
                    "platform": ent.platform,
                    "disabled": ent.disabled,
                    "device_class": ent.device_class,
                    "entity_category": str(ent.entity_category) if ent.entity_category else None,
                    "state": st.state if st else None,
                    "attributes": dict(st.attributes) if st else None,
                }
            )
        data["home_assistant"] = {
            "device_name": device_entry.name_by_user or device_entry.name,
            "model": device_entry.model,
            "entities": entities_info,
        }

    return data


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    return _build_diagnostics(hass, entry)


async def async_get_device_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry, device_entry: DeviceEntry
) -> dict[str, Any]:
    """Return diagnostics for a device entry."""
    return _build_diagnostics(hass, entry, device_entry)
