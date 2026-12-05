"""The Tuya Local Direct component."""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
import voluptuous as vol

from .config_flow import _validate_connection
from .const import DOMAIN
from .coordinator import TuyaLampCoordinator
from .discovery import TuyaDHCPDiscoveryManager

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.LIGHT,
    Platform.SWITCH,
    Platform.SENSOR,
    Platform.SELECT,
    Platform.NUMBER,
]

SERVICE_SET_DP = "set_dp"
SERVICE_SEND_DPS = "send_dps"
SERVICE_RESCAN_DEVICE = "rescan_device"

SERVICE_SET_DP_SCHEMA = vol.Schema(
    {
        vol.Required("device_id"): str,
        vol.Required("dp"): vol.Coerce(str),
        vol.Required("value"): object,
    }
)

SERVICE_SEND_DPS_SCHEMA = vol.Schema(
    {
        vol.Required("device_id"): str,
        vol.Required("dps"): dict,
    }
)

SERVICE_RESCAN_SCHEMA = vol.Schema(
    {
        vol.Optional("device_id"): str,
    }
)

_INTERNAL_DATA_KEYS = {"cached_devices", "_discovery", "_stop_unsub"}


def _iter_coordinators(hass: HomeAssistant) -> list[TuyaLampCoordinator]:
    """Return all active TuyaLampCoordinator instances."""
    domain_data = hass.data.get(DOMAIN, {})
    return [
        val
        for key, val in domain_data.items()
        if key not in _INTERNAL_DATA_KEYS and isinstance(val, TuyaLampCoordinator)
    ]


def _find_coordinator(hass: HomeAssistant, device_id: str) -> TuyaLampCoordinator | None:
    """Resolve a coordinator by Tuya device_id or Home Assistant device_registry ID."""
    target = str(device_id).strip()
    for coord in _iter_coordinators(hass):
        if coord.device_id == target:
            return coord

    # Fallback: resolve HA device_registry ID
    try:
        dev_reg = dr.async_get(hass)
        dev_entry = dev_reg.async_get(target)
        if dev_entry:
            for ident_domain, ident_val in dev_entry.identifiers:
                if ident_domain == DOMAIN:
                    for coord in _iter_coordinators(hass):
                        if coord.device_id == ident_val:
                            return coord
    except Exception:
        pass
    return None


def _async_register_services(hass: HomeAssistant) -> None:
    """Register domain services once."""
    if not hass.services.has_service(DOMAIN, SERVICE_SET_DP):

        async def _handle_set_dp(call: ServiceCall) -> None:
            dev_id = call.data["device_id"]
            coord = _find_coordinator(hass, dev_id)
            if coord is None:
                raise HomeAssistantError(f"Unknown Tuya device_id: {dev_id}")
            dp = str(call.data["dp"]).strip()
            value: Any = call.data["value"]
            await coord.async_send_dps({dp: value})

        hass.services.async_register(
            DOMAIN, SERVICE_SET_DP, _handle_set_dp, schema=SERVICE_SET_DP_SCHEMA
        )

    if not hass.services.has_service(DOMAIN, SERVICE_SEND_DPS):

        async def _handle_send_dps(call: ServiceCall) -> None:
            dev_id = call.data["device_id"]
            coord = _find_coordinator(hass, dev_id)
            if coord is None:
                raise HomeAssistantError(f"Unknown Tuya device_id: {dev_id}")
            raw_dps = call.data["dps"]
            if not isinstance(raw_dps, dict) or not raw_dps:
                raise HomeAssistantError("Parameter 'dps' must be a non-empty dictionary")
            payload = {str(k): v for k, v in raw_dps.items()}
            await coord.async_send_dps(payload)

        hass.services.async_register(
            DOMAIN, SERVICE_SEND_DPS, _handle_send_dps, schema=SERVICE_SEND_DPS_SCHEMA
        )

    if not hass.services.has_service(DOMAIN, SERVICE_RESCAN_DEVICE):

        async def _handle_rescan(call: ServiceCall) -> None:
            dev_id = call.data.get("device_id")
            if dev_id:
                coord = _find_coordinator(hass, dev_id)
                if coord is None:
                    raise HomeAssistantError(f"Unknown Tuya device_id: {dev_id}")
                await coord.async_rescan_live()
            else:
                for coord in _iter_coordinators(hass):
                    try:
                        await coord.async_rescan_live()
                    except Exception as err:
                        _LOGGER.warning("Rescan failed for %s: %s", coord.device_id, err)

        hass.services.async_register(
            DOMAIN, SERVICE_RESCAN_DEVICE, _handle_rescan, schema=SERVICE_RESCAN_SCHEMA
        )


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Tuya Local Direct from a config entry."""
    domain_data = hass.data.setdefault(DOMAIN, {})

    if "_discovery" not in domain_data:
        discovery_mgr = TuyaDHCPDiscoveryManager(hass, _validate_connection)
        domain_data["_discovery"] = discovery_mgr

        def _on_ha_stop(_event: Any) -> None:
            discovery_mgr.stop()
            for coord in _iter_coordinators(hass):
                coord.close()

        domain_data["_stop_unsub"] = hass.bus.async_listen_once(
            EVENT_HOMEASSISTANT_STOP, _on_ha_stop
        )
    else:
        discovery_mgr = domain_data["_discovery"]

    coordinator = TuyaLampCoordinator(hass, entry)
    coordinator.set_rediscovery_callback(discovery_mgr.notify_device_offline)

    # Perform initial state query
    await coordinator.async_config_entry_first_refresh()

    domain_data[entry.entry_id] = coordinator

    # Forward setup to all platforms
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Start hybrid local_push receive loop (skipped automatically if poll_only=True)
    coordinator.start_push()

    # Register services once
    _async_register_services(hass)

    # Listen for options updates from the Web UI
    entry.async_on_unload(entry.add_update_listener(async_reload_entry))

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a Tuya Local Direct config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

    if unload_ok:
        domain_data = hass.data.get(DOMAIN, {})
        coordinator: TuyaLampCoordinator | None = domain_data.pop(entry.entry_id, None)
        if coordinator:
            coordinator.close()

        # If no configured devices remain, clean up services and discovery manager
        if not _iter_coordinators(hass):
            discovery_mgr = domain_data.pop("_discovery", None)
            if discovery_mgr is not None:
                discovery_mgr.stop()
            stop_unsub = domain_data.pop("_stop_unsub", None)
            if callable(stop_unsub):
                stop_unsub()
            for svc in (SERVICE_SET_DP, SERVICE_SEND_DPS, SERVICE_RESCAN_DEVICE):
                if hass.services.has_service(DOMAIN, svc):
                    hass.services.async_remove(DOMAIN, svc)

    return unload_ok


async def async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload config entry when options are updated via the Web UI."""
    await hass.config_entries.async_reload(entry.entry_id)
