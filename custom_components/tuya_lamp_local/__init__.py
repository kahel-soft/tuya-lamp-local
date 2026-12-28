"""The Tuya Local Direct component."""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import HomeAssistant, ServiceCall
try:
    from homeassistant.core import ServiceResponse, SupportsResponse
except ImportError:  # pragma: no cover - fallback for older HA / mocks
    ServiceResponse = dict[str, Any]  # type: ignore[misc,assignment]
    SupportsResponse = None  # type: ignore[assignment]
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
import voluptuous as vol

from .config_flow import _validate_connection
from .const import DOMAIN
from .coordinator import TuyaCapabilityStore, TuyaLampCoordinator
from .discovery import TuyaDHCPDiscoveryManager
from .rgbic import DREAMLIGHT_PRESETS, DREAMLIGHT_PRESETS_BY_ID, TuyaDiySceneStore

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
SERVICE_PAINT_SEGMENTS = "paint_segments"
SERVICE_SET_DREAMLIGHT_SCENE = "set_dreamlight_scene"
SERVICE_SET_MUSIC_MODE = "set_music_mode"
SERVICE_SAVE_DIY_SCENE = "save_diy_scene"
SERVICE_DELETE_DIY_SCENE = "delete_diy_scene"
SERVICE_GET_SCENES = "get_scenes"

ALL_SERVICES = (
    SERVICE_SET_DP,
    SERVICE_SEND_DPS,
    SERVICE_RESCAN_DEVICE,
    SERVICE_PAINT_SEGMENTS,
    SERVICE_SET_DREAMLIGHT_SCENE,
    SERVICE_SET_MUSIC_MODE,
    SERVICE_SAVE_DIY_SCENE,
    SERVICE_DELETE_DIY_SCENE,
    SERVICE_GET_SCENES,
)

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

SERVICE_PAINT_SEGMENTS_SCHEMA = vol.Schema(
    {
        vol.Optional("entity_id"): str,
        vol.Optional("device_id"): str,
        vol.Optional("tool", default="fill"): vol.In(
            ["fill", "brush", "eraser", "combination", "segments", "white"]
        ),
        vol.Optional("hs_color"): list,
        vol.Optional("brightness_pct"): vol.All(vol.Coerce(int), vol.Range(min=1, max=100)),
        vol.Optional("segments"): list,
        vol.Optional("colors"): list,
        vol.Optional("gradient"): bool,
    }
)

SERVICE_SET_DREAMLIGHT_SCENE_SCHEMA = vol.Schema(
    {
        vol.Optional("entity_id"): str,
        vol.Optional("device_id"): str,
        vol.Optional("scene_id"): str,
        vol.Optional("animation"): object,
        vol.Optional("speed"): vol.All(vol.Coerce(int), vol.Range(min=1, max=100)),
        vol.Optional("brightness_pct"): vol.All(vol.Coerce(int), vol.Range(min=1, max=100)),
        vol.Optional("flags"): vol.All(vol.Coerce(int), vol.Range(min=0, max=255)),
        vol.Optional("expand"): bool,
        vol.Optional("segmented"): bool,
        vol.Optional("direction_reverse"): bool,
        vol.Optional("colors"): list,
    }
)

SERVICE_SET_MUSIC_MODE_SCHEMA = vol.Schema(
    {
        vol.Optional("entity_id"): str,
        vol.Optional("device_id"): str,
        vol.Optional("mode", default="rock"): object,
        vol.Optional("sensitivity", default=50): vol.All(vol.Coerce(int), vol.Range(min=1, max=100)),
        vol.Optional("speed", default=50): vol.All(vol.Coerce(int), vol.Range(min=1, max=100)),
        vol.Optional("brightness_pct", default=100): vol.All(vol.Coerce(int), vol.Range(min=1, max=100)),
        vol.Optional("colors"): list,
    }
)

SERVICE_SAVE_DIY_SCENE_SCHEMA = vol.Schema(
    {
        vol.Optional("id"): str,
        vol.Required("name"): str,
        vol.Optional("scene_type", default="dreamlight"): vol.In(["dreamlight", "segments"]),
        vol.Optional("entity_id"): str,
        vol.Optional("device_id"): str,
        vol.Optional("animation", default="flowing"): object,
        vol.Optional("speed", default=75): vol.All(vol.Coerce(int), vol.Range(min=1, max=100)),
        vol.Optional("brightness_pct", default=100): vol.All(vol.Coerce(int), vol.Range(min=1, max=100)),
        vol.Optional("expand", default=True): bool,
        vol.Optional("segmented", default=True): bool,
        vol.Optional("direction_reverse", default=False): bool,
        vol.Optional("colors"): list,
        vol.Optional("segments"): list,
        vol.Optional("gradient", default=False): bool,
    }
)

SERVICE_DELETE_DIY_SCENE_SCHEMA = vol.Schema(
    {
        vol.Required("id"): str,
    }
)

SERVICE_GET_SCENES_SCHEMA = vol.Schema(
    {
        vol.Optional("entity_id"): str,
        vol.Optional("device_id"): str,
    }
)

_INTERNAL_DATA_KEYS = {"cached_devices", "_discovery", "_stop_unsub", "_diy_scenes", "_capabilities"}


def _iter_coordinators(hass: HomeAssistant) -> list[TuyaLampCoordinator]:
    """Return all active TuyaLampCoordinator instances."""
    domain_data = hass.data.get(DOMAIN, {})
    return [
        val
        for key, val in domain_data.items()
        if key not in _INTERNAL_DATA_KEYS and isinstance(val, TuyaLampCoordinator)
    ]


def _get_diy_store(hass: HomeAssistant) -> TuyaDiySceneStore:
    """Return or create the domain-level persistent DIY scene store."""
    domain_data = hass.data.setdefault(DOMAIN, {})
    store = domain_data.get("_diy_scenes")
    if not isinstance(store, TuyaDiySceneStore):
        store = TuyaDiySceneStore(hass)
        domain_data["_diy_scenes"] = store
    return store


def _get_capability_store(hass: HomeAssistant) -> TuyaCapabilityStore:
    """Return or create the domain-level persistent capability cache."""
    domain_data = hass.data.setdefault(DOMAIN, {})
    store = domain_data.get("_capabilities")
    if not isinstance(store, TuyaCapabilityStore):
        store = TuyaCapabilityStore(hass)
        domain_data["_capabilities"] = store
    return store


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


def _resolve_coordinator(
    hass: HomeAssistant,
    *,
    device_id: str | None = None,
    entity_id: str | None = None,
) -> TuyaLampCoordinator:
    """Resolve a coordinator from either device_id or entity_id."""
    if device_id:
        coord = _find_coordinator(hass, device_id)
        if coord is not None:
            return coord

    if entity_id:
        ent_id = str(entity_id).strip()
        try:
            ent_reg = er.async_get(hass)
            ent_entry = ent_reg.async_get(ent_id)
            if ent_entry:
                if ent_entry.config_entry_id:
                    candidate = hass.data.get(DOMAIN, {}).get(ent_entry.config_entry_id)
                    if isinstance(candidate, TuyaLampCoordinator):
                        return candidate
                if ent_entry.device_id:
                    coord = _find_coordinator(hass, ent_entry.device_id)
                    if coord is not None:
                        return coord
        except Exception:
            pass

        try:
            state = hass.states.get(ent_id)
            if state is not None:
                tuya_dev_id = state.attributes.get("tuya_device_id")
                if tuya_dev_id:
                    coord = _find_coordinator(hass, str(tuya_dev_id))
                    if coord is not None:
                        return coord
        except Exception:
            pass

    ref = entity_id or device_id or "<missing>"
    raise HomeAssistantError(f"Unknown Tuya target (entity_id/device_id): {ref}")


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

    if not hass.services.has_service(DOMAIN, SERVICE_PAINT_SEGMENTS):

        async def _handle_paint_segments(call: ServiceCall) -> None:
            coord = _resolve_coordinator(
                hass,
                device_id=call.data.get("device_id"),
                entity_id=call.data.get("entity_id"),
            )
            await coord.async_paint_segments(
                tool=call.data.get("tool", "fill"),
                hs_color=call.data.get("hs_color"),
                brightness_pct=call.data.get("brightness_pct"),
                segments=call.data.get("segments"),
                colors=call.data.get("colors"),
                gradient=call.data.get("gradient"),
            )

        hass.services.async_register(
            DOMAIN,
            SERVICE_PAINT_SEGMENTS,
            _handle_paint_segments,
            schema=SERVICE_PAINT_SEGMENTS_SCHEMA,
        )

    if not hass.services.has_service(DOMAIN, SERVICE_SET_DREAMLIGHT_SCENE):

        async def _handle_set_dreamlight_scene(call: ServiceCall) -> None:
            coord = _resolve_coordinator(
                hass,
                device_id=call.data.get("device_id"),
                entity_id=call.data.get("entity_id"),
            )
            scene_id_str = call.data.get("scene_id")
            scene_def: dict[str, Any] | None = None

            if scene_id_str:
                if scene_id_str in DREAMLIGHT_PRESETS_BY_ID:
                    scene_def = DREAMLIGHT_PRESETS_BY_ID[scene_id_str]
                else:
                    store = _get_diy_store(hass)
                    await store.async_load()
                    scene_def = store.get_scene(scene_id_str)
                    if scene_def is None:
                        raise HomeAssistantError(f"Unknown Dreamlight or DIY scene_id: {scene_id_str}")

            if scene_def is not None and scene_def.get("scene_type") == "segments":
                await coord.async_paint_segments(
                    tool="segments",
                    segments=scene_def.get("segments"),
                    brightness_pct=call.data.get("brightness_pct", scene_def.get("brightness", 100)),
                    gradient=scene_def.get("gradient", False),
                )
                coord.rgbic_active_scene_id = scene_def["id"]
                coord.async_set_updated_data(coord.data)
                return

            base = scene_def or {}
            await coord.async_set_dreamlight_scene(
                scene_id_str=scene_id_str or base.get("id"),
                numeric_scene_id=int(base.get("scene_id", 200)),
                animation=call.data.get("animation", base.get("animation", "flowing")),
                speed=int(call.data.get("speed", base.get("speed", 75))),
                brightness_pct=int(call.data.get("brightness_pct", base.get("brightness", 100))),
                colors=call.data.get("colors", base.get("colors")),
                flags=call.data.get("flags", base.get("flags")),
                expand=bool(call.data.get("expand", base.get("expand", True))),
                segmented=bool(call.data.get("segmented", base.get("segmented", True))),
                direction_reverse=bool(
                    call.data.get("direction_reverse", base.get("direction_reverse", False))
                ),
            )

        hass.services.async_register(
            DOMAIN,
            SERVICE_SET_DREAMLIGHT_SCENE,
            _handle_set_dreamlight_scene,
            schema=SERVICE_SET_DREAMLIGHT_SCENE_SCHEMA,
        )

    if not hass.services.has_service(DOMAIN, SERVICE_SET_MUSIC_MODE):

        async def _handle_set_music_mode(call: ServiceCall) -> None:
            coord = _resolve_coordinator(
                hass,
                device_id=call.data.get("device_id"),
                entity_id=call.data.get("entity_id"),
            )
            await coord.async_set_music_mode(
                mode=call.data.get("mode", "rock"),
                sensitivity=int(call.data.get("sensitivity", 50)),
                speed=int(call.data.get("speed", 50)),
                brightness_pct=int(call.data.get("brightness_pct", 100)),
                colors=call.data.get("colors"),
            )

        hass.services.async_register(
            DOMAIN,
            SERVICE_SET_MUSIC_MODE,
            _handle_set_music_mode,
            schema=SERVICE_SET_MUSIC_MODE_SCHEMA,
        )

    if not hass.services.has_service(DOMAIN, SERVICE_SAVE_DIY_SCENE):

        async def _handle_save_diy_scene(call: ServiceCall) -> ServiceResponse:
            store = _get_diy_store(hass)
            payload = dict(call.data)
            if payload.get("entity_id") and not payload.get("device_id"):
                coord = _resolve_coordinator(hass, entity_id=payload["entity_id"])
                payload["device_id"] = coord.device_id
            saved = await store.async_save_scene(payload)
            return {"scene": saved}

        reg_kwargs: dict[str, Any] = {"schema": SERVICE_SAVE_DIY_SCENE_SCHEMA}
        if SupportsResponse is not None:
            reg_kwargs["supports_response"] = SupportsResponse.OPTIONAL
        hass.services.async_register(
            DOMAIN, SERVICE_SAVE_DIY_SCENE, _handle_save_diy_scene, **reg_kwargs
        )

    if not hass.services.has_service(DOMAIN, SERVICE_DELETE_DIY_SCENE):

        async def _handle_delete_diy_scene(call: ServiceCall) -> None:
            store = _get_diy_store(hass)
            deleted = await store.async_delete_scene(str(call.data["id"]))
            if not deleted:
                raise HomeAssistantError(f"DIY scene not found: {call.data['id']}")

        hass.services.async_register(
            DOMAIN,
            SERVICE_DELETE_DIY_SCENE,
            _handle_delete_diy_scene,
            schema=SERVICE_DELETE_DIY_SCENE_SCHEMA,
        )

    if not hass.services.has_service(DOMAIN, SERVICE_GET_SCENES):

        async def _handle_get_scenes(call: ServiceCall) -> ServiceResponse:
            store = _get_diy_store(hass)
            await store.async_load()
            dev_id = call.data.get("device_id")
            if not dev_id and call.data.get("entity_id"):
                try:
                    coord = _resolve_coordinator(hass, entity_id=call.data["entity_id"])
                    dev_id = coord.device_id
                except HomeAssistantError:
                    dev_id = None
            return {
                "presets": [dict(p) for p in DREAMLIGHT_PRESETS],
                "diy_scenes": store.list_scenes(device_id=dev_id),
            }

        reg_kwargs = {"schema": SERVICE_GET_SCENES_SCHEMA}
        if SupportsResponse is not None:
            reg_kwargs["supports_response"] = SupportsResponse.ONLY
        hass.services.async_register(
            DOMAIN, SERVICE_GET_SCENES, _handle_get_scenes, **reg_kwargs
        )


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Tuya Local Direct from a config entry."""
    domain_data = hass.data.setdefault(DOMAIN, {})

    # Pre-load persistent DIY scene store and capability cache once
    diy_store = _get_diy_store(hass)
    await diy_store.async_load()
    cap_store = _get_capability_store(hass)
    await cap_store.async_load()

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

    coordinator = TuyaLampCoordinator(hass, entry, capability_store=cap_store)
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
            for svc in ALL_SERVICES:
                if hass.services.has_service(DOMAIN, svc):
                    hass.services.async_remove(DOMAIN, svc)

    return unload_ok


async def async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload config entry when options are updated via the Web UI."""
    await hass.config_entries.async_reload(entry.entry_id)
