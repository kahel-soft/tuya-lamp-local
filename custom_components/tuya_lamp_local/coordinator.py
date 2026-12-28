"""DataUpdateCoordinator for managing Tuya local device connection, push updates, and state."""
from __future__ import annotations

import asyncio
from datetime import timedelta
import json
import logging
import select
import socket
import time
from typing import Any, Callable

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
import ipaddress
import tinytuya

from .const import (
    AUTO_PROTOCOL_CANDIDATES,
    CATEGORY_LIGHTS,
    CATEGORY_SOCKETS,
    COLOR_TYPE_HSV_HEX_12,
    COLOR_TYPE_RGBHSV_HEX_14,
    COLOR_TYPE_RGB_HEX_6,
    CONF_AUX_BRIGHTNESS_MAX,
    CONF_AUX_BRIGHTNESS_MIN,
    CONF_BRIGHTNESS_MAX,
    CONF_BRIGHTNESS_MIN,
    CONF_CATEGORY,
    CONF_COLOR_TEMP_MAX,
    CONF_COLOR_TEMP_MIN,
    CONF_COLOR_TEMP_REVERSE,
    CONF_COLOR_TYPE,
    CONF_CURRENT_SCALE,
    CONF_DATAMODEL,
    CONF_DEVICE_ID,
    CONF_DEVICE_TYPE,
    CONF_DP_AUX_BRIGHTNESS,
    CONF_DP_AUX_COLOR,
    CONF_DP_AUX_COLOR_TEMP,
    CONF_DP_AUX_MODE,
    CONF_DP_AUX_POWER,
    CONF_DP_AUX_SCENE,
    CONF_DP_BRIGHTNESS,
    CONF_DP_COLOR,
    CONF_DP_COLOR_TEMP,
    CONF_DP_MODE,
    CONF_DP_POWER,
    CONF_DP_SCENE,
    CONF_ENERGY_SCALE,
    CONF_HOST,
    CONF_LOCAL_KEY,
    CONF_MAX_KELVIN,
    CONF_MIN_KELVIN,
    CONF_POLL_INTERVAL,
    CONF_POLL_ONLY,
    CONF_POWER_SCALE,
    CONF_PROTOCOL_VERSION,
    CONF_RESET_DPIDS,
    CONF_VOLTAGE_SCALE,
    DEFAULT_AUX_BRIGHTNESS_MAX,
    DEFAULT_AUX_BRIGHTNESS_MIN,
    DEFAULT_BRIGHTNESS_MAX,
    DEFAULT_BRIGHTNESS_MIN,
    DEFAULT_COLOR_TEMP_MAX,
    DEFAULT_COLOR_TEMP_MIN,
    DEFAULT_CURRENT_SCALE,
    DEFAULT_ENERGY_SCALE,
    DEFAULT_HEARTBEAT_INTERVAL,
    DEFAULT_MAX_KELVIN,
    DEFAULT_MIN_KELVIN,
    DEFAULT_POLL_INTERVAL,
    DEFAULT_POLL_ONLY_INTERVAL,
    DEFAULT_POWER_SCALE,
    DEFAULT_VOLTAGE_SCALE,
    DEVICE_TYPE_AUTO,
    DEVICE_TYPE_LIGHT,
    DEVICE_TYPE_SWITCH,
    DOMAIN,
    DP_AMBIENT_MODE,
    DP_AMBIENT_POWER,
    DP_AURORA_BRIGHTNESS,
    DP_AURORA_MODE,
    DP_AURORA_POWER,
    DP_AURORA_SPEED,
    DP_AUX_BRIGHTNESS,
    DP_AUX_COLOR,
    DP_AUX_COLOR_TEMP,
    DP_AUX_MODE,
    DP_AUX_POWER,
    DP_AUX_SCENE,
    DP_CHILD_LOCK,
    DP_CHILD_LOCK_ALT,
    DP_COUNTDOWN_LIGHT,
    DP_COUNTDOWN_SOCKET_1,
    DP_CURRENT,
    DP_DO_NOT_DISTURB,
    DP_ENERGY,
    DP_LEGACY_BRIGHTNESS,
    DP_LEGACY_COLOR,
    DP_LEGACY_COLOR_TEMP,
    DP_LEGACY_MODE,
    DP_LEGACY_POWER,
    DP_LEGACY_SCENE,
    DP_LIGHT_MODE,
    DP_MAIN_POWER,
    DP_MODERN_BRIGHTNESS,
    DP_MODERN_COLOR,
    DP_MODERN_COLOR_TEMP,
    DP_MODERN_MODE,
    DP_MODERN_POWER,
    DP_MODERN_SCENE,
    DP_POWER,
    DP_POWER_MEMORY,
    DP_RELAY_STATUS,
    DP_RGBIC_COLOR_ORDER,
    DP_RGBIC_DREAM_SCENE,
    DP_RGBIC_MUSIC,
    DP_RGBIC_PAINT,
    DP_RGBIC_PIXEL_COUNT,
    DP_RGBIC_STRIP_LENGTH,
    DP_VOLTAGE,
    DP_WHITE_POWER,
    LIGHT_MODE_VALUES,
    MODE_COLOUR,
    MODE_MUSIC,
    MODE_SCENE,
    MODE_WHITE,
    POWER_MEMORY_VALUES,
    PROTOCOL_33,
    PROTOCOL_AUTO,
    RELAY_STATUS_VALUES,
    RGB_ORDER_VALUES,
    decode_power_memory_dp33,
    encode_hs_color,
    parse_protocol_version,
    tuya_hex_to_ha_hs,
)
from .rgbic import (
    DEFAULT_SEGMENT_COUNT,
    DREAMLIGHT_PRESETS,
    build_combination_segments,
    decode_dreamlight_scene_dp51,
    decode_paint_dp61,
    encode_dreamlight_scene_dp51,
    encode_music_dp52,
    encode_paint_dp61,
    encode_segments_dp61_packets,
)

_LOGGER = logging.getLogger(__name__)

# TinyTuya error codes that indicate a broken/dropped connection
_DISCONNECT_ERRORS = {"901", "902", "905", "906", "914"}
_BACKOFF_STEPS = (2.0, 5.0, 15.0, 30.0)


def _parse_int_list(raw: Any) -> list[int]:
    """Parse comma-separated string or iterable into a sorted list of positive integers."""
    if not raw:
        return []
    if isinstance(raw, (list, tuple, set)):
        items = raw
    else:
        items = str(raw).split(",")
    result: list[int] = []
    for item in items:
        s = str(item).strip()
        if s.isdigit():
            val = int(s)
            if val not in result:
                result.append(val)
    return result


def _is_non_bool_number(val: Any) -> bool:
    """Return True if val is an int or float and explicitly NOT a bool."""
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _is_private_ip(addr: Any) -> bool:
    """Return True if addr is a valid private/link-local LAN IP address."""
    if not isinstance(addr, str) or not addr.strip():
        return False
    try:
        ip_obj = ipaddress.ip_address(addr.strip())
        return ip_obj.is_private or ip_obj.is_link_local
    except ValueError:
        return False


class TuyaCapabilityStore:
    """Persistent cache of lazily-reported device capabilities (RGBIC DPs, DP 33 power_memory)."""

    STORAGE_VERSION = 1
    STORAGE_KEY = f"{DOMAIN}.capabilities"

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._store: Store[dict[str, Any]] = Store(hass, self.STORAGE_VERSION, self.STORAGE_KEY)
        self._data: dict[str, dict[str, Any]] = {}
        self._loaded: bool = False

    async def async_load(self) -> None:
        if self._loaded:
            return
        try:
            raw = await self._store.async_load()
        except Exception as err:
            _LOGGER.debug("Failed to load capability cache: %s", err)
            raw = None
        if isinstance(raw, dict) and isinstance(raw.get("devices"), dict):
            self._data = dict(raw["devices"])
        else:
            self._data = {}
        self._loaded = True

    def get(self, device_id: str) -> dict[str, Any]:
        entry = self._data.get(device_id)
        return dict(entry) if isinstance(entry, dict) else {}

    def update(self, device_id: str, updates: dict[str, Any]) -> None:
        if not device_id or not updates:
            return
        current = dict(self._data.get(device_id) or {})
        merged = {**current, **updates}
        if merged == current:
            return
        self._data[device_id] = merged
        if self._loaded:
            coro = self._async_save()
            create_bg = getattr(self._hass, "async_create_background_task", None)
            if callable(create_bg):
                create_bg(coro, name=f"{DOMAIN}_cap_save")
            elif hasattr(self._hass, "async_create_task") and callable(self._hass.async_create_task):
                self._hass.async_create_task(coro)
            else:
                coro.close()

    async def _async_save(self) -> None:
        try:
            await self._store.async_save({"devices": self._data})
        except Exception as err:
            _LOGGER.debug("Failed to persist capability cache: %s", err)


class TuyaLampCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinator to manage Tuya device push updates, fallback polling, and command execution."""

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry,
        capability_store: TuyaCapabilityStore | None = None,
    ) -> None:
        """Initialize the coordinator."""
        self.entry = config_entry
        self._capability_store: TuyaCapabilityStore | None = capability_store

        # Merge data and options (options take precedence for updates via Web UI)
        opts = config_entry.options or {}
        data = config_entry.data or {}

        self.host: str = opts.get(CONF_HOST, data.get(CONF_HOST, "")).strip()
        self.device_id: str = data.get(CONF_DEVICE_ID, "").strip()
        self.local_key: str = opts.get(CONF_LOCAL_KEY, data.get(CONF_LOCAL_KEY, "")).strip()
        self.protocol_configured: str = str(
            opts.get(CONF_PROTOCOL_VERSION, data.get(CONF_PROTOCOL_VERSION, PROTOCOL_AUTO))
        ).strip()
        self.protocol_str: str = self.protocol_configured
        _, self.force_device22 = parse_protocol_version(self.protocol_str)

        self.poll_only: bool = bool(opts.get(CONF_POLL_ONLY, data.get(CONF_POLL_ONLY, False)))
        default_poll = DEFAULT_POLL_ONLY_INTERVAL if self.poll_only else DEFAULT_POLL_INTERVAL
        poll_interval: int = int(opts.get(CONF_POLL_INTERVAL, data.get(CONF_POLL_INTERVAL, default_poll)))

        self.reset_dpids: list[int] = _parse_int_list(
            opts.get(CONF_RESET_DPIDS, data.get(CONF_RESET_DPIDS, ""))
        )
        raw_dm = data.get(CONF_DATAMODEL)
        self.datamodel: list[dict[str, Any]] = raw_dm if isinstance(raw_dm, list) else []

        # User-configured granular DP mappings
        def _parse_dp_opt(raw_val: Any) -> tuple[str | None, bool]:
            s = str(raw_val or "").strip()
            low = s.lower()
            if low in ("none", "off", "-"):
                return None, True
            if not s or low == "auto":
                return None, False
            return s, False

        self.custom_dp_power, _ = _parse_dp_opt(opts.get(CONF_DP_POWER, data.get(CONF_DP_POWER, "")))
        self.custom_dp_mode, self.disabled_dp_mode = _parse_dp_opt(
            opts.get(CONF_DP_MODE, data.get(CONF_DP_MODE, ""))
        )
        self.custom_dp_brightness, self.disabled_dp_brightness = _parse_dp_opt(
            opts.get(CONF_DP_BRIGHTNESS, data.get(CONF_DP_BRIGHTNESS, ""))
        )
        self.custom_dp_color_temp, self.disabled_dp_color_temp = _parse_dp_opt(
            opts.get(CONF_DP_COLOR_TEMP, data.get(CONF_DP_COLOR_TEMP, ""))
        )
        self.custom_dp_color, self.disabled_dp_color = _parse_dp_opt(
            opts.get(CONF_DP_COLOR, data.get(CONF_DP_COLOR, ""))
        )
        self.custom_dp_scene, self.disabled_dp_scene = _parse_dp_opt(
            opts.get(CONF_DP_SCENE, data.get(CONF_DP_SCENE, ""))
        )

        # User-configured auxiliary / secondary light DP mappings
        user_aux_power = str(opts.get(CONF_DP_AUX_POWER, data.get(CONF_DP_AUX_POWER, ""))).strip()
        user_aux_bright = str(opts.get(CONF_DP_AUX_BRIGHTNESS, data.get(CONF_DP_AUX_BRIGHTNESS, ""))).strip()
        user_aux_color = str(opts.get(CONF_DP_AUX_COLOR, data.get(CONF_DP_AUX_COLOR, ""))).strip()
        user_aux_mode = str(opts.get(CONF_DP_AUX_MODE, data.get(CONF_DP_AUX_MODE, ""))).strip()
        user_aux_temp = str(opts.get(CONF_DP_AUX_COLOR_TEMP, data.get(CONF_DP_AUX_COLOR_TEMP, ""))).strip()
        user_aux_scene = str(opts.get(CONF_DP_AUX_SCENE, data.get(CONF_DP_AUX_SCENE, ""))).strip()

        self.custom_dp_aux_power = user_aux_power if user_aux_power and user_aux_power != "auto" else None
        self.custom_dp_aux_brightness = user_aux_bright if user_aux_bright and user_aux_bright != "auto" else None
        self.custom_dp_aux_color = user_aux_color if user_aux_color and user_aux_color != "auto" else None
        self.custom_dp_aux_mode = user_aux_mode if user_aux_mode and user_aux_mode != "auto" else None
        self.custom_dp_aux_color_temp = user_aux_temp if user_aux_temp and user_aux_temp != "auto" else None
        self.custom_dp_aux_scene = user_aux_scene if user_aux_scene and user_aux_scene != "auto" else None

        self.aux_brightness_min: int = int(
            opts.get(CONF_AUX_BRIGHTNESS_MIN, data.get(CONF_AUX_BRIGHTNESS_MIN, DEFAULT_AUX_BRIGHTNESS_MIN))
        )
        self.aux_brightness_max: int = int(
            opts.get(CONF_AUX_BRIGHTNESS_MAX, data.get(CONF_AUX_BRIGHTNESS_MAX, DEFAULT_AUX_BRIGHTNESS_MAX))
        )

        # Value ranges & scaling
        self.brightness_min: int = int(
            opts.get(CONF_BRIGHTNESS_MIN, data.get(CONF_BRIGHTNESS_MIN, DEFAULT_BRIGHTNESS_MIN))
        )
        self.brightness_max: int = int(
            opts.get(CONF_BRIGHTNESS_MAX, data.get(CONF_BRIGHTNESS_MAX, DEFAULT_BRIGHTNESS_MAX))
        )

        self.color_temp_min: int = int(
            opts.get(CONF_COLOR_TEMP_MIN, data.get(CONF_COLOR_TEMP_MIN, DEFAULT_COLOR_TEMP_MIN))
        )
        self.color_temp_max: int = int(
            opts.get(CONF_COLOR_TEMP_MAX, data.get(CONF_COLOR_TEMP_MAX, DEFAULT_COLOR_TEMP_MAX))
        )
        self.color_temp_reverse: bool = bool(
            opts.get(CONF_COLOR_TEMP_REVERSE, data.get(CONF_COLOR_TEMP_REVERSE, False))
        )

        self.min_kelvin: int = int(opts.get(CONF_MIN_KELVIN, data.get(CONF_MIN_KELVIN, DEFAULT_MIN_KELVIN)))
        self.max_kelvin: int = int(opts.get(CONF_MAX_KELVIN, data.get(CONF_MAX_KELVIN, DEFAULT_MAX_KELVIN)))

        self.color_type: str = str(
            opts.get(CONF_COLOR_TYPE, data.get(CONF_COLOR_TYPE, COLOR_TYPE_HSV_HEX_12))
        )

        # Energy sensor scaling factors
        self.power_scale: float = float(opts.get(CONF_POWER_SCALE, data.get(CONF_POWER_SCALE, DEFAULT_POWER_SCALE)))
        self.voltage_scale: float = float(
            opts.get(CONF_VOLTAGE_SCALE, data.get(CONF_VOLTAGE_SCALE, DEFAULT_VOLTAGE_SCALE))
        )
        self.current_scale: float = float(
            opts.get(CONF_CURRENT_SCALE, data.get(CONF_CURRENT_SCALE, DEFAULT_CURRENT_SCALE))
        )
        self.energy_scale: float = float(
            opts.get(CONF_ENERGY_SCALE, data.get(CONF_ENERGY_SCALE, DEFAULT_ENERGY_SCALE))
        )

        # Apply hints from imported Tuya datamodel (if available and not overridden in options)
        self._apply_datamodel_hints(opts)

        # Device categorization (Sockets / Switches vs Lights)
        self.category: str = str(opts.get(CONF_CATEGORY, data.get(CONF_CATEGORY, ""))).strip().lower()
        self.configured_device_type: str = str(
            opts.get(CONF_DEVICE_TYPE, data.get(CONF_DEVICE_TYPE, DEVICE_TYPE_AUTO))
        ).strip().lower()
        self.device_type: str = DEVICE_TYPE_LIGHT  # Auto-detected in _detect_datapoint_layout
        self.switch_dps: dict[str, str] = {}
        self.config_select_dps: dict[str, dict[str, Any]] = {}
        self.config_switch_dps: dict[str, dict[str, Any]] = {}
        self.config_number_dps: dict[str, dict[str, Any]] = {}
        self.countdown_dps: dict[str, dict[str, Any]] = {}
        self.force_dps: list[int] = list(self.reset_dpids)

        # RGBIC / Dreamcolor layout & live state
        self.has_rgbic: bool = False
        self.dp_paint: str | None = None
        self.dp_dream_scene: str | None = None
        self.dp_music: str | None = None
        self.dp_pixel_count: str | None = None
        self.dp_strip_length: str | None = None
        self.dp_color_order: str | None = None
        self.rgbic_paint_version: int = 0
        self.rgbic_segment_count: int = DEFAULT_SEGMENT_COUNT
        self.rgbic_gradient: bool = False
        self.rgbic_mode: str = "solid"
        self.rgbic_segments: list[list[int] | None] = []
        self.rgbic_active_scene_id: str | None = None
        self.rgbic_active_scene_colors: list[list[int]] = []
        self.rgbic_active_scene_data: dict[str, Any] | None = None

        # Socket lock & command coalescing: Tuya devices only allow 1 concurrent connection
        self._lock = asyncio.Lock()
        self._device: tinytuya.BulbDevice | None = None
        self._pending_dps: dict[str, Any] = {}
        self._pending_futures: list[asyncio.Future[None]] = []
        self._flush_in_progress: bool = False
        self._confirmed_dps: dict[str, Any] = {}
        self._known_dp_keys: set[str] = set()

        # Hybrid push state
        self._push_task: asyncio.Task[None] | None = None
        self._push_running: bool = False
        self._consecutive_failures: int = 0
        self._last_heartbeat: float = 0.0
        self._dps_updated_toggle: bool = False
        self._refresh_force_dps_next: bool = False
        self._rediscovery_callback: Callable[[str], None] | None = None

        # Datapoint layout mapping (defaults before detection)
        self.dp_power: str = self.custom_dp_power or DP_MODERN_POWER
        self.dp_master_power: str | None = None
        self.dp_mode: str | None = self.custom_dp_mode or DP_MODERN_MODE
        self.dp_brightness: str | None = self.custom_dp_brightness or DP_MODERN_BRIGHTNESS
        self.dp_color_temp: str | None = self.custom_dp_color_temp or DP_MODERN_COLOR_TEMP
        self.dp_color: str | None = self.custom_dp_color or DP_MODERN_COLOR
        self.dp_scene: str | None = None if self.disabled_dp_scene else (self.custom_dp_scene or DP_MODERN_SCENE)

        self.has_brightness: bool = False
        self.has_physical_brightness: bool = False
        self.has_color_temp: bool = False
        self.has_color: bool = False
        self.supports_white_mode: bool = True

        # Secondary / Aux light layout mapping
        self.has_aux_light: bool = bool(self.custom_dp_aux_power)
        self.dp_aux_power: str = self.custom_dp_aux_power or DP_AUX_POWER
        self.dp_aux_brightness: str | None = self.custom_dp_aux_brightness or DP_AUX_BRIGHTNESS
        self.dp_aux_color: str | None = self.custom_dp_aux_color or DP_AUX_COLOR
        self.dp_aux_mode: str | None = self.custom_dp_aux_mode or DP_AUX_MODE
        self.dp_aux_color_temp: str | None = self.custom_dp_aux_color_temp or DP_AUX_COLOR_TEMP
        self.dp_aux_scene: str | None = self.custom_dp_aux_scene or DP_AUX_SCENE
        self.has_aux_brightness: bool = False
        self.has_aux_color: bool = False
        self.has_aux_color_temp: bool = False

        # 3-Channel Aurora / Ambient / White Smart Floor Lamp layout mapping
        self.is_aurora_lamp: bool = False
        self.dp_aurora_power: str | None = None
        self.dp_ambient_power: str | None = None
        self.dp_white_power: str | None = None
        self.dp_aurora_mode: str | None = None
        self.dp_ambient_mode: str | None = None
        self.dp_ambient_color: str | None = None
        self.dp_aurora_speed: str | None = None
        self.dp_aurora_brightness: str | None = None
        self.has_aurora_brightness: bool = False

        self._initialized: bool = False

        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{self.device_id}",
            update_interval=timedelta(seconds=max(5, poll_interval)),
        )

    def _apply_datamodel_hints(self, opts: dict[str, Any]) -> None:
        """Apply min/max/scale metadata imported from Tuya's dpStatusRelationDTOS."""
        if not self.datamodel:
            return
        for entry in self.datamodel:
            if not isinstance(entry, dict):
                continue
            code = str(entry.get("name") or entry.get("dpCode") or "").strip().lower()
            fmt_raw = entry.get("format") or entry.get("valueDesc")
            fmt: dict[str, Any] = {}
            if isinstance(fmt_raw, dict):
                fmt = fmt_raw
            elif isinstance(fmt_raw, str) and fmt_raw.strip().startswith("{"):
                try:
                    fmt = json.loads(fmt_raw)
                except Exception:
                    fmt = {}

            if code in ("bright_value", "bright_value_v2"):
                if not self.custom_dp_brightness and not self.disabled_dp_brightness and entry.get("id") is not None:
                    self.custom_dp_brightness = str(entry["id"])
                if CONF_BRIGHTNESS_MIN not in opts and "min" in fmt:
                    try:
                        self.brightness_min = int(fmt["min"])
                    except (ValueError, TypeError):
                        pass
                if CONF_BRIGHTNESS_MAX not in opts and "max" in fmt:
                    try:
                        self.brightness_max = int(fmt["max"])
                    except (ValueError, TypeError):
                        pass
            elif code in ("temp_value", "temp_value_v2"):
                if not self.custom_dp_color_temp and not self.disabled_dp_color_temp and entry.get("id") is not None:
                    self.custom_dp_color_temp = str(entry["id"])
                if CONF_COLOR_TEMP_MIN not in opts and "min" in fmt:
                    try:
                        self.color_temp_min = int(fmt["min"])
                    except (ValueError, TypeError):
                        pass
                if CONF_COLOR_TEMP_MAX not in opts and "max" in fmt:
                    try:
                        self.color_temp_max = int(fmt["max"])
                    except (ValueError, TypeError):
                        pass
            elif code in ("colour_data", "colour_data_v2"):
                if not self.custom_dp_color and not self.disabled_dp_color and entry.get("id") is not None:
                    self.custom_dp_color = str(entry["id"])
                if CONF_COLOR_TYPE not in opts:
                    if code == "colour_data_v2":
                        self.color_type = COLOR_TYPE_HSV_HEX_12
                    elif code == "colour_data":
                        self.color_type = COLOR_TYPE_RGBHSV_HEX_14
            elif code == "work_mode":
                if not self.custom_dp_mode and not self.disabled_dp_mode and entry.get("id") is not None:
                    self.custom_dp_mode = str(entry["id"])
            elif code in ("scene_data", "scene_data_v2"):
                if not self.custom_dp_scene and not self.disabled_dp_scene and entry.get("id") is not None:
                    self.custom_dp_scene = str(entry["id"])
            elif code == "cur_power" and CONF_POWER_SCALE not in opts and "scale" in fmt:
                try:
                    self.power_scale = float(10 ** (-int(fmt["scale"])))
                except (ValueError, TypeError):
                    pass
            elif code == "cur_voltage" and CONF_VOLTAGE_SCALE not in opts and "scale" in fmt:
                try:
                    self.voltage_scale = float(10 ** (-int(fmt["scale"])))
                except (ValueError, TypeError):
                    pass
            elif code == "cur_current" and CONF_CURRENT_SCALE not in opts and "scale" in fmt:
                try:
                    self.current_scale = float(10 ** (-int(fmt["scale"])))
                except (ValueError, TypeError):
                    pass
            elif code == "add_ele" and CONF_ENERGY_SCALE not in opts and "scale" in fmt:
                try:
                    self.energy_scale = float(10 ** (-int(fmt["scale"])))
                except (ValueError, TypeError):
                    pass

    @property
    def push_running(self) -> bool:
        """Return True if the local_push background task is active."""
        return self._push_running and self._push_task is not None and not self._push_task.done()

    @property
    def consecutive_failures(self) -> int:
        """Return count of consecutive communication failures."""
        return self._consecutive_failures

    def set_rediscovery_callback(self, callback: Callable[[str], None] | None) -> None:
        """Register callback notified when the device fails repeatedly (DHCP recovery)."""
        self._rediscovery_callback = callback

    @property
    def is_light(self) -> bool:
        """Return True if device is classified as a light."""
        return self.device_type == DEVICE_TYPE_LIGHT

    @property
    def is_switch(self) -> bool:
        """Return True if device is classified as a switch or socket."""
        return self.device_type == DEVICE_TYPE_SWITCH

    @property
    def is_socket(self) -> bool:
        """Return True if switch entity represents a smart socket / plug."""
        if not self.is_switch:
            return False
        if self.category in CATEGORY_SOCKETS:
            return True
        name_lower = (self.entry.title or "").lower()
        return any(w in name_lower for w in ["steck", "socket", "plug", "outlet"]) or not self.category

    def _get_device(self) -> tinytuya.BulbDevice:
        """Get or initialize the TinyTuya BulbDevice instance."""
        if self._device is None:
            version_val, is_dev22 = parse_protocol_version(self.protocol_str)
            self.force_device22 = is_dev22

            # Use persistent socket unless poll_only is explicitly enabled
            persist = not self.poll_only
            target_addr = self.host if self.host else "Auto"
            dev = tinytuya.BulbDevice(
                dev_id=self.device_id,
                address=target_addr,
                local_key=self.local_key,
                version=version_val,
                persist=persist,
            )
            # Cache auto-resolved LAN IP in memory so subsequent reconnects avoid UDP scans
            resolved_addr = getattr(dev, "address", None)
            if not self.host and _is_private_ip(resolved_addr):
                self.host = str(resolved_addr).strip()
            dev.set_socketTimeout(2.0)
            dev.set_socketRetryLimit(1)
            dev.set_socketRetryDelay(0.2)
            if is_dev22:
                dev.dev_type = "device22"
                dps_map = {str(dp): None for dp in self.force_dps} if self.force_dps else {"1": None}
                dev.set_dpsUsed(dps_map)
            else:
                dev.set_dpsUsed({})
            self._device = dev
        return self._device

    def _drain_device_socket(self, device: tinytuya.BulbDevice) -> dict[str, Any]:
        """Drain unsolicited frames or detect peer-closed sockets on a persistent connection."""
        drained_dps: dict[str, Any] = {}
        sock = getattr(device, "socket", None)
        if not isinstance(sock, socket.socket):
            return drained_dps
        try:
            if sock.fileno() < 0:
                return drained_dps
        except Exception:
            return drained_dps

        for _ in range(20):
            try:
                readable, _, _ = select.select([sock], [], [], 0)
            except Exception:
                device.close()
                break
            if not readable:
                break
            try:
                peek = sock.recv(1, socket.MSG_PEEK)
            except Exception:
                peek = b""
            if not peek:
                _LOGGER.debug("[%s] Persistent socket closed by peer; resetting connection", self.device_id)
                device.close()
                break
            try:
                msg = device.receive()
            except Exception:
                device.close()
                break
            if isinstance(msg, dict):
                if str(msg.get("Err", "")) == "904":
                    continue
                if "Err" in msg or "Error" in msg:
                    device.close()
                    break
                if isinstance(msg.get("dps"), dict):
                    for k, v in msg["dps"].items():
                        drained_dps[str(k)] = v
        return drained_dps

    def _sync_fetch_status(self) -> dict[str, Any]:
        """Synchronously query device status via TinyTuya (runs in executor)."""
        device = self._get_device()
        self._drain_device_socket(device)

        refresh_force_dps = self._refresh_force_dps_next
        self._refresh_force_dps_next = False

        # Periodically trigger updatedps() for energy monitoring sockets so power/voltage refresh
        if refresh_force_dps and self.force_dps and self._initialized:
            try:
                device.updatedps(self.force_dps)
            except Exception as err:
                _LOGGER.debug("[%s] updatedps(%s) failed: %s", self.device_id, self.force_dps, err)

        last_error: str | None = None
        try:
            data = device.status()
        except Exception as err:
            data = None
            last_error = str(err)

        # Zombie-recovery: if status failed on an offline/internet-blocked device and reset_dpids exist
        if (not isinstance(data, dict) or "dps" not in data) and (
            self.reset_dpids or (self.is_switch and self.force_dps)
        ):
            recovery_dps = self.reset_dpids or self.force_dps
            _LOGGER.debug("[%s] Attempting zombie recovery via updatedps(%s)", self.device_id, recovery_dps)
            try:
                device.updatedps(recovery_dps)
                retry_data = device.status()
                if isinstance(retry_data, dict) and "dps" in retry_data:
                    data = retry_data
            except Exception:
                pass

        # Auto-probe alternative protocols whenever PROTOCOL_AUTO is configured and the current
        # protocol failed (including None responses, exceptions, or stuck fallback versions like 3.2)
        needs_probe = not isinstance(data, dict) or "dps" not in data or "Error" in data
        if needs_probe and self.protocol_configured == PROTOCOL_AUTO:
            initial_err = (
                str(data.get("Error", "")) if isinstance(data, dict) else (last_error or "")
            )
            err_code = str(data.get("Err", "")) if isinstance(data, dict) else ""
            is_unreachable = err_code in ("901", "905") and any(
                k in initial_err.lower()
                for k in ("unreachable", "unable to connect", "refused", "timed out", "timeout")
            )
            if not is_unreachable:
                initial_tried = PROTOCOL_33 if self.protocol_str == PROTOCOL_AUTO else self.protocol_str
                for candidate_proto in AUTO_PROTOCOL_CANDIDATES:
                    if candidate_proto == initial_tried:
                        continue
                    candidate_ver, is_dev22 = parse_protocol_version(candidate_proto)
                    _LOGGER.debug(
                        "Auto-probing protocol %s (v%s, dev22=%s) for device %s",
                        candidate_proto,
                        candidate_ver,
                        is_dev22,
                        self.device_id,
                    )
                    try:
                        device.close()
                    except Exception:
                        pass
                    if hasattr(device, "real_local_key"):
                        device.local_key = device.real_local_key
                    device.dev_type = "device22" if is_dev22 else "default"
                    if is_dev22:
                        device.set_dpsUsed({"1": None})
                    else:
                        device.set_dpsUsed({})
                    device.set_version(candidate_ver)
                    try:
                        probe_data = device.status()
                    except Exception as probe_err:
                        last_error = str(probe_err)
                        continue
                    if isinstance(probe_data, dict) and "dps" in probe_data:
                        _LOGGER.info(
                            "Discovered working protocol %s for device %s",
                            candidate_proto,
                            self.device_id,
                        )
                        self.protocol_str = candidate_proto
                        self.force_device22 = is_dev22
                        data = probe_data
                        break
                    if isinstance(probe_data, dict) and "Error" in probe_data:
                        last_error = str(probe_data["Error"])

        if not isinstance(data, dict) or "dps" not in data:
            error_msg = (
                data.get("Error", "No DPS data returned")
                if isinstance(data, dict)
                else (last_error or f"Invalid response from Tuya device: {data}")
            )
            try:
                device.close()
            except Exception:
                pass
            self._device = None
            raise UpdateFailed(f"Device communication failed ({self.host}): {error_msg}")

        # Normalize DPS dictionary keys to strings
        if isinstance(data.get("dps"), dict):
            data["dps"] = {str(k): v for k, v in data["dps"].items()}

        return data

    def _detect_config_and_energy_dps(self, dps: dict[str, Any]) -> None:
        """Detect optional energy monitoring and configuration DPs."""
        # 1. Energy monitoring force_dps (for switches/sockets)
        if self.device_type == DEVICE_TYPE_SWITCH:
            for dp_str in (DP_CURRENT, DP_POWER, DP_VOLTAGE):
                if dp_str in self.switch_dps:
                    continue
                val = dps.get(dp_str)
                if isinstance(val, (int, float)) and not isinstance(val, bool):
                    dp_int = int(dp_str)
                    if dp_int not in self.force_dps:
                        self.force_dps.append(dp_int)

        # 2. Config select, switch, number, and countdown DPs
        self.config_select_dps = {}
        self.config_switch_dps = {}
        self.config_number_dps = {}
        self.countdown_dps = {}

        # Build lookup from imported datamodel if available
        dm_by_id: dict[str, dict[str, Any]] = {}
        for item in self.datamodel:
            if isinstance(item, dict) and item.get("id") is not None:
                dm_by_id[str(item["id"])] = item

        def _extract_enum_range(dm_entry: dict[str, Any] | None, defaults: tuple[str, ...]) -> list[str]:
            if isinstance(dm_entry, dict):
                fmt_raw = dm_entry.get("format")
                fmt: dict[str, Any] = {}
                if isinstance(fmt_raw, dict):
                    fmt = fmt_raw
                elif isinstance(fmt_raw, str) and fmt_raw.strip().startswith("{"):
                    try:
                        fmt = json.loads(fmt_raw)
                    except Exception:
                        fmt = {}
                rng = fmt.get("range")
                if isinstance(rng, list) and rng:
                    return [str(x).strip().lower() for x in rng if str(x).strip()]
            return list(defaults)

        def _extract_int_max(dm_entry: dict[str, Any] | None, default_max: int = 86400) -> int:
            if isinstance(dm_entry, dict):
                fmt_raw = dm_entry.get("format")
                fmt: dict[str, Any] = {}
                if isinstance(fmt_raw, dict):
                    fmt = fmt_raw
                elif isinstance(fmt_raw, str) and fmt_raw.strip().startswith("{"):
                    try:
                        fmt = json.loads(fmt_raw)
                    except Exception:
                        fmt = {}
                if "max" in fmt:
                    try:
                        return max(60, int(fmt["max"]))
                    except (ValueError, TypeError):
                        pass
            return default_max

        # Relay power-on status (DP 38 or datamodel dpCode == relay_status)
        for dp_id, val in dps.items():
            dm_entry = dm_by_id.get(dp_id)
            dm_code = str((dm_entry or {}).get("name") or "").lower()
            if (dp_id == DP_RELAY_STATUS or dm_code == "relay_status") and isinstance(val, str):
                low_val = val.lower()
                options = _extract_enum_range(dm_entry, RELAY_STATUS_VALUES)
                if low_val in options or dm_code == "relay_status":
                    if low_val not in options:
                        options.append(low_val)
                    self.config_select_dps[dp_id] = {
                        "key": "relay_status",
                        "translation_key": "relay_status",
                        "icon": "mdi:power-settings",
                        "options": options,
                    }
            elif (dp_id == DP_LIGHT_MODE or dm_code == "light_mode") and isinstance(val, str):
                low_val = val.lower()
                options = _extract_enum_range(dm_entry, LIGHT_MODE_VALUES)
                if low_val in options or dm_code == "light_mode":
                    if low_val not in options:
                        options.append(low_val)
                    self.config_select_dps[dp_id] = {
                        "key": "light_mode",
                        "translation_key": "light_mode",
                        "icon": "mdi:led-on",
                        "options": options,
                    }
            elif (
                (dp_id == DP_POWER_MEMORY or dm_code == "power_memory")
                and self.device_type == DEVICE_TYPE_LIGHT
                and isinstance(val, str)
                and decode_power_memory_dp33(val) is not None
            ):
                self.config_select_dps[dp_id] = {
                    "key": "power_memory",
                    "translation_key": "power_memory",
                    "icon": "mdi:power-settings",
                    "options": list(POWER_MEMORY_VALUES),
                    "codec": "power_memory_dp33",
                }
                if self._capability_store is not None:
                    self._capability_store.update(self.device_id, {"power_memory_dp": dp_id})
            elif (
                self.is_aurora_lamp
                and dp_id == DP_AURORA_SPEED
                and _is_non_bool_number(val)
            ):
                self.config_number_dps[dp_id] = {
                    "key": "aurora_speed",
                    "translation_key": "aurora_speed",
                    "min_value": 0,
                    "max_value": _extract_int_max(dm_entry, 100),
                    "icon": "mdi:speedometer",
                }
            elif (dp_id == DP_DO_NOT_DISTURB or dm_code == "do_not_disturb") and isinstance(val, bool):
                if self.device_type == DEVICE_TYPE_LIGHT or dm_code == "do_not_disturb":
                    self.config_switch_dps[dp_id] = {
                        "key": "do_not_disturb",
                        "translation_key": "do_not_disturb",
                        "icon": "mdi:bell-sleep",
                    }
            elif (
                (dp_id in (DP_CHILD_LOCK, DP_CHILD_LOCK_ALT) and self.device_type == DEVICE_TYPE_SWITCH)
                or dm_code == "child_lock"
            ) and isinstance(val, bool):
                if dp_id not in self.switch_dps:
                    self.config_switch_dps[dp_id] = {
                        "key": "child_lock",
                        "translation_key": "child_lock",
                        "icon": "mdi:human-child",
                    }
            elif (
                self.device_type == DEVICE_TYPE_LIGHT
                and not self.has_aux_light
                and (dp_id == DP_RGBIC_COLOR_ORDER or dm_code in ("rgb_order", "color_order"))
                and isinstance(val, str)
                and val.strip().upper() in RGB_ORDER_VALUES
            ):
                self.config_select_dps[dp_id] = {
                    "key": "color_order",
                    "translation_key": "color_order",
                    "icon": "mdi:palette-outline",
                    "options": list(RGB_ORDER_VALUES),
                    "case_sensitive": True,
                }
            elif (
                self.device_type == DEVICE_TYPE_LIGHT
                and (dp_id == DP_RGBIC_PIXEL_COUNT or dm_code == "lightpixel_number_set")
                and isinstance(val, int)
                and not isinstance(val, bool)
            ):
                self.config_number_dps[dp_id] = {
                    "key": "pixel_count",
                    "translation_key": "pixel_count",
                    "min_value": 1,
                    "max_value": _extract_int_max(dm_entry, 1000),
                    "icon": "mdi:led-strip-variant",
                }
            elif isinstance(val, int) and not isinstance(val, bool):
                is_light_countdown = self.device_type == DEVICE_TYPE_LIGHT and (
                    dp_id == DP_COUNTDOWN_LIGHT or dm_code.startswith("countdown")
                )
                is_socket_countdown = self.device_type == DEVICE_TYPE_SWITCH and (
                    dp_id == DP_COUNTDOWN_SOCKET_1
                    or dm_code.startswith("countdown")
                    or (len(self.switch_dps) > 1 and dp_id in ("9", "10", "11", "12", "13", "14", "15"))
                )
                if (is_light_countdown or is_socket_countdown) and dp_id not in self.switch_dps:
                    suffix = ""
                    if is_socket_countdown and len(self.switch_dps) > 1 and dp_id.isdigit() and 9 <= int(dp_id) <= 15:
                        idx = int(dp_id) - 8
                        suffix = f" {idx}"
                    self.countdown_dps[dp_id] = {
                        "key": f"countdown_{dp_id}",
                        "translation_key": "countdown",
                        "suffix": suffix,
                        "max_value": _extract_int_max(dm_entry, 86400),
                        "icon": "mdi:timer-outline",
                    }

        # Restore lazily-reported DP 33 (power_memory) from capability cache after HA restart
        if (
            self.device_type == DEVICE_TYPE_LIGHT
            and DP_POWER_MEMORY not in self.config_select_dps
            and self._capability_store is not None
        ):
            cached = self._capability_store.get(self.device_id)
            cached_pm_dp = cached.get("power_memory_dp")
            if isinstance(cached_pm_dp, str) and cached_pm_dp:
                self.config_select_dps[cached_pm_dp] = {
                    "key": "power_memory",
                    "translation_key": "power_memory",
                    "icon": "mdi:power-settings",
                    "options": list(POWER_MEMORY_VALUES),
                    "codec": "power_memory_dp33",
                }

    def _detect_datapoint_layout(self, dps: dict[str, Any]) -> None:
        """Inspect DPS dictionary to identify device type (Light vs Switch/Socket) and layout."""
        # Ensure all DP keys are strings
        dps = {str(k): v for k, v in dps.items()}

        # 1. Determine device classification (Light vs Switch/Socket)
        if (DP_MAIN_POWER in dps and DP_AUX_POWER in dps) or DP_AUX_POWER in dps or self.custom_dp_aux_power:
            self.device_type = DEVICE_TYPE_LIGHT
        elif self.configured_device_type == DEVICE_TYPE_SWITCH:
            self.device_type = DEVICE_TYPE_SWITCH
        elif self.configured_device_type == DEVICE_TYPE_LIGHT:
            self.device_type = DEVICE_TYPE_LIGHT
        else:
            if self.category in CATEGORY_SOCKETS:
                self.device_type = DEVICE_TYPE_SWITCH
            elif self.category in CATEGORY_LIGHTS:
                self.device_type = DEVICE_TYPE_LIGHT
            else:
                title_lower = (self.entry.title or "").lower()
                if any(w in title_lower for w in ["steckdose", "socket", "plug", "outlet", "power strip", "stecker"]):
                    self.device_type = DEVICE_TYPE_SWITCH
                elif any(w in title_lower for w in ["lampe", "lamp", "light", "leuchte", "birne", "bulb", "stripe", "strip"]):
                    self.device_type = DEVICE_TYPE_LIGHT
                else:
                    has_light_features = False
                    if "21" in dps and isinstance(dps["21"], str) and dps["21"] in ("white", "colour", "scene", "music"):
                        has_light_features = True
                    elif "24" in dps and isinstance(dps["24"], str) and len(dps["24"]) >= 6:
                        has_light_features = True
                    elif "20" in dps and isinstance(dps["20"], bool) and ("22" in dps or "23" in dps):
                        has_light_features = True
                    elif "101" in dps or "102" in dps or "103" in dps or "105" in dps:
                        has_light_features = True
                    elif "1" in dps and isinstance(dps["1"], bool) and ("3" in dps or "4" in dps or "5" in dps):
                        has_light_features = True

                    self.device_type = DEVICE_TYPE_LIGHT if has_light_features else DEVICE_TYPE_SWITCH

        # Handle Switch / Socket devices
        if self.device_type == DEVICE_TYPE_SWITCH:
            self.switch_dps = {}
            if self.custom_dp_power:
                self.switch_dps[self.custom_dp_power] = "Steckdose"
                self.dp_power = self.custom_dp_power
            else:
                found_switches = []
                for candidate in ["1", "2", "3", "4", "5", "6", "7"]:
                    if candidate in dps and isinstance(dps[candidate], bool):
                        found_switches.append(candidate)

                if found_switches:
                    if len(found_switches) == 1:
                        self.switch_dps[found_switches[0]] = "Steckdose"
                    else:
                        for s_id in found_switches:
                            if s_id == "7":
                                self.switch_dps[s_id] = "USB"
                            else:
                                self.switch_dps[s_id] = f"Steckdose {s_id}"
                    self.dp_power = found_switches[0]
                elif "20" in dps and isinstance(dps["20"], bool):
                    self.switch_dps["20"] = "Steckdose"
                    self.dp_power = "20"
                else:
                    self.switch_dps["1"] = "Steckdose"
                    self.dp_power = "1"

            self._detect_config_and_energy_dps(dps)
            _LOGGER.info(
                "Tuya device (%s) configured as %s (Category=%s): Switch DPs=%s, ForceDPs=%s",
                self.device_id,
                "Steckdose / Socket" if self.is_socket else "Switch",
                self.category,
                self.switch_dps,
                self.force_dps,
            )
            self._initialized = True
            return

        # 2. Main light switch & Master hardware switch (for Light devices)
        # Detect 3-Channel Aurora / Ambient / White Smart Floor Lamp:
        # DP 101 (Aurora), DP 102 (Ambient), DP 103 (White) are ALL booleans!
        # (Whereas dual-channel Leinwand lamps have DP 103 as an integer brightness 10..1000.)
        is_aurora_3ch = (
            not self.custom_dp_aux_power
            and isinstance(dps.get(DP_AURORA_POWER), bool)
            and isinstance(dps.get(DP_AMBIENT_POWER), bool)
            and isinstance(dps.get(DP_WHITE_POWER), bool)
        )
        self.is_aurora_lamp = is_aurora_3ch

        is_dual_fixture = (
            not is_aurora_3ch
            and (
                bool(self.custom_dp_aux_power)
                or (
                    DP_AUX_POWER in dps
                    and isinstance(dps.get(DP_AUX_POWER), bool)
                )
            )
        )

        # Detect Legacy Type A Lamp (DP 1-5 layout)
        is_type_a = False
        if not is_dual_fixture and not is_aurora_3ch:
            if self.custom_dp_power == DP_LEGACY_POWER:
                is_type_a = True
            elif DP_LEGACY_POWER in dps and DP_MODERN_POWER not in dps:
                is_type_a = True
            elif (self.category in ("dj", "dc")) and DP_MODERN_POWER not in dps:
                is_type_a = True
            elif (self.category in CATEGORY_LIGHTS) and (DP_MODERN_POWER not in dps and DP_MAIN_POWER not in dps):
                is_type_a = True

        if is_aurora_3ch:
            # 3-Channel Aurora Smart Floor Lamp:
            # - Main entity (TuyaLocalLight) = White channel (DP 103 power, DP 22 brightness, DP 23 CCT)
            # - Ambient entity = DP 102 power, DP 24 HSV color+brightness, DP 107 ambient mode
            # - Aurora entity  = DP 101 power, DP 104 aurora mode ("1".."8"), DP 110 brightness, DP 109 speed
            self.has_aux_light = False
            self.dp_power = DP_WHITE_POWER
            self.dp_master_power = DP_MODERN_POWER if DP_MODERN_POWER in dps else None
            self.dp_mode = None
            self.dp_brightness = (
                DP_MODERN_BRIGHTNESS if _is_non_bool_number(dps.get(DP_MODERN_BRIGHTNESS)) else None
            )
            self.dp_color_temp = (
                DP_MODERN_COLOR_TEMP if _is_non_bool_number(dps.get(DP_MODERN_COLOR_TEMP)) else None
            )
            self.dp_color = None
            self.dp_scene = None
            self.has_physical_brightness = bool(self.dp_brightness)
            self.has_brightness = bool(self.dp_brightness)
            self.has_color_temp = bool(self.dp_color_temp)
            self.has_color = False

            self.dp_aurora_power = DP_AURORA_POWER
            self.dp_ambient_power = DP_AMBIENT_POWER
            self.dp_white_power = DP_WHITE_POWER
            self.dp_aurora_mode = (
                DP_AURORA_MODE if isinstance(dps.get(DP_AURORA_MODE), str) else DP_AURORA_MODE
            )
            self.dp_ambient_mode = (
                DP_AMBIENT_MODE if isinstance(dps.get(DP_AMBIENT_MODE), str) else None
            )
            self.dp_ambient_color = (
                DP_MODERN_COLOR if isinstance(dps.get(DP_MODERN_COLOR), str) else DP_MODERN_COLOR
            )
            self.dp_aurora_speed = (
                DP_AURORA_SPEED if _is_non_bool_number(dps.get(DP_AURORA_SPEED)) else None
            )
            self.dp_aurora_brightness = (
                DP_AURORA_BRIGHTNESS if _is_non_bool_number(dps.get(DP_AURORA_BRIGHTNESS)) else None
            )
            self.has_aurora_brightness = bool(self.dp_aurora_brightness)

        elif is_type_a:
            self.dp_power = (
                self.custom_dp_power
                if self.custom_dp_power and self.custom_dp_power not in (DP_MODERN_POWER, "auto")
                else DP_LEGACY_POWER
            )
            self.dp_master_power = None
            self.dp_mode = (
                self.custom_dp_mode
                if self.custom_dp_mode and self.custom_dp_mode not in (DP_MODERN_MODE, "auto")
                else DP_LEGACY_MODE
            )
            self.dp_brightness = (
                self.custom_dp_brightness
                if self.custom_dp_brightness and self.custom_dp_brightness not in (DP_MODERN_BRIGHTNESS, "auto")
                else DP_LEGACY_BRIGHTNESS
            )
            self.dp_color_temp = (
                self.custom_dp_color_temp
                if self.custom_dp_color_temp and self.custom_dp_color_temp not in (DP_MODERN_COLOR_TEMP, "auto")
                else DP_LEGACY_COLOR_TEMP
            )
            self.dp_color = (
                self.custom_dp_color
                if self.custom_dp_color and self.custom_dp_color not in (DP_MODERN_COLOR, "auto")
                else DP_LEGACY_COLOR
            )
            self.dp_scene = (
                None
                if self.disabled_dp_scene
                else (self.custom_dp_scene or (DP_LEGACY_SCENE if DP_LEGACY_SCENE in dps else None))
            )

            if self.brightness_max == DEFAULT_BRIGHTNESS_MAX or self.brightness_max > 255:
                self.brightness_min = 25
                self.brightness_max = 255

            if self.color_temp_max == DEFAULT_COLOR_TEMP_MAX or self.color_temp_max > 255:
                self.color_temp_min = 0
                self.color_temp_max = 255

            if self.color_type in (COLOR_TYPE_HSV_HEX_12, "rgb8", "auto"):
                self.color_type = COLOR_TYPE_RGBHSV_HEX_14

            self.has_physical_brightness = True
            self.has_brightness = True
            self.has_color_temp = True
            self.has_color = True

        elif is_dual_fixture and DP_MAIN_POWER in dps:
            self.dp_power = DP_MAIN_POWER
            self.dp_master_power = DP_MODERN_POWER if DP_MODERN_POWER in dps else None
            self.dp_mode = None if self.disabled_dp_mode else (self.custom_dp_mode or (DP_MODERN_MODE if DP_MODERN_MODE in dps else None))
            self.dp_brightness = None if self.disabled_dp_brightness else (self.custom_dp_brightness or (DP_MODERN_BRIGHTNESS if DP_MODERN_BRIGHTNESS in dps else None))
            self.dp_color_temp = None if self.disabled_dp_color_temp else (self.custom_dp_color_temp or (DP_MODERN_COLOR_TEMP if DP_MODERN_COLOR_TEMP in dps else None))
            self.dp_color = None if self.disabled_dp_color else (self.custom_dp_color or (DP_MODERN_COLOR if DP_MODERN_COLOR in dps else None))
            self.dp_scene = None if self.disabled_dp_scene else (self.custom_dp_scene or (DP_MODERN_SCENE if DP_MODERN_SCENE in dps else None))
            self.has_physical_brightness = bool(self.dp_brightness)
            self.has_brightness = bool(self.dp_brightness or (self.dp_color and self.color_type != COLOR_TYPE_RGB_HEX_6))
            self.has_color_temp = bool(self.dp_color_temp)
            self.has_color = bool(self.dp_color)

        else:
            self.dp_power = self.custom_dp_power or DP_MODERN_POWER
            self.dp_master_power = None

            has_reported_light_dps = any(
                dp in dps
                for dp in (
                    DP_MODERN_MODE,
                    DP_MODERN_BRIGHTNESS,
                    DP_MODERN_COLOR_TEMP,
                    DP_MODERN_COLOR,
                    DP_LEGACY_MODE,
                    DP_LEGACY_BRIGHTNESS,
                    DP_LEGACY_COLOR_TEMP,
                    DP_LEGACY_COLOR,
                )
            )

            def _resolve_dp(
                custom: str | None,
                disabled: bool,
                modern: str,
                legacy: str,
                fallback: str,
            ) -> str | None:
                if disabled:
                    return None
                if custom:
                    return custom
                if modern in dps:
                    return modern
                if legacy in dps:
                    return legacy
                return None if has_reported_light_dps else fallback

            self.dp_mode = _resolve_dp(
                self.custom_dp_mode, self.disabled_dp_mode, DP_MODERN_MODE, DP_LEGACY_MODE, DP_MODERN_MODE
            )
            self.dp_brightness = _resolve_dp(
                self.custom_dp_brightness, self.disabled_dp_brightness, DP_MODERN_BRIGHTNESS, DP_LEGACY_BRIGHTNESS, DP_MODERN_BRIGHTNESS
            )
            self.dp_color_temp = _resolve_dp(
                self.custom_dp_color_temp, self.disabled_dp_color_temp, DP_MODERN_COLOR_TEMP, DP_LEGACY_COLOR_TEMP, DP_MODERN_COLOR_TEMP
            )
            self.dp_color = _resolve_dp(
                self.custom_dp_color, self.disabled_dp_color, DP_MODERN_COLOR, DP_LEGACY_COLOR, DP_MODERN_COLOR
            )
            self.dp_scene = _resolve_dp(
                self.custom_dp_scene, self.disabled_dp_scene, DP_MODERN_SCENE, DP_LEGACY_SCENE, DP_MODERN_SCENE
            )

            if has_reported_light_dps:
                self.has_physical_brightness = bool(self.dp_brightness)
                self.has_brightness = bool(self.dp_brightness)
                self.has_color_temp = bool(self.dp_color_temp)
                self.has_color = bool(self.dp_color)
            else:
                is_cat_light = self.category in CATEGORY_LIGHTS
                self.has_physical_brightness = bool(
                    not self.disabled_dp_brightness and (self.custom_dp_brightness or is_cat_light)
                )
                self.has_brightness = self.has_physical_brightness
                self.has_color_temp = bool(
                    not self.disabled_dp_color_temp and (self.custom_dp_color_temp or is_cat_light)
                )
                self.has_color = bool(
                    not self.disabled_dp_color and (self.custom_dp_color or is_cat_light)
                )

        if not self.has_brightness and self.has_color and self.color_type != COLOR_TYPE_RGB_HEX_6:
            self.has_brightness = True

        # 3. Auxiliary / Secondary light detection (Sockel / Base)
        if is_dual_fixture and (self.custom_dp_aux_power or DP_AUX_POWER in dps):
            self.has_aux_light = True
            self.dp_aux_power = self.custom_dp_aux_power or DP_AUX_POWER

            has_aux_bright_live = _is_non_bool_number(dps.get(DP_AUX_BRIGHTNESS))
            has_aux_cct_live = _is_non_bool_number(dps.get(DP_AUX_COLOR_TEMP))
            has_aux_color_live = isinstance(dps.get(DP_AUX_COLOR), str)
            has_aux_mode_live = isinstance(dps.get(DP_AUX_MODE), str)
            has_reported_aux_dps = any(
                (has_aux_bright_live, has_aux_cct_live, has_aux_color_live, has_aux_mode_live)
            )

            self.dp_aux_brightness = (
                self.custom_dp_aux_brightness
                or (DP_AUX_BRIGHTNESS if (has_aux_bright_live or not has_reported_aux_dps) else None)
            )
            self.dp_aux_color = (
                self.custom_dp_aux_color
                or (DP_AUX_COLOR if (has_aux_color_live or not has_reported_aux_dps) else None)
            )
            self.dp_aux_mode = (
                self.custom_dp_aux_mode
                or (DP_AUX_MODE if (has_aux_mode_live or not has_reported_aux_dps) else None)
            )
            self.dp_aux_color_temp = (
                self.custom_dp_aux_color_temp
                or (DP_AUX_COLOR_TEMP if has_aux_cct_live else None)
            )
            self.dp_aux_scene = (
                self.custom_dp_aux_scene
                or (DP_AUX_SCENE if isinstance(dps.get(DP_AUX_SCENE), str) and len(str(dps.get(DP_AUX_SCENE))) >= 6 else None)
            )

            self.has_aux_brightness = bool(self.dp_aux_brightness)
            self.has_aux_color = bool(self.dp_aux_color)
            self.has_aux_color_temp = bool(self.dp_aux_color_temp)

            if not self.has_aux_brightness and self.has_aux_color:
                self.has_aux_brightness = True
        elif not is_dual_fixture:
            self.has_aux_light = False

        self._detect_config_and_energy_dps(dps)
        self._detect_rgbic_layout(dps)
        self._sync_rgbic_state_from_dps(dps, dps)
        self._initialized = True

    def _detect_rgbic_layout(self, dps: dict[str, Any]) -> None:
        """Detect RGBIC / Dreamcolor strip capabilities (DP 47, 51, 52, 53, 61, 101)."""
        dm_by_code: dict[str, str] = {}
        for item in self.datamodel:
            if isinstance(item, dict) and item.get("id") is not None:
                code = str(item.get("name") or item.get("dpCode") or "").strip().lower()
                if code:
                    dm_by_code[code] = str(item["id"])

        dp_paint_dm = dm_by_code.get("paint_colour_data")
        dp_scene_dm = dm_by_code.get("dreamlight_scene_mode")
        dp_music_dm = dm_by_code.get("dreamlightmic_music_data")
        dp_pixel_dm = dm_by_code.get("lightpixel_number_set")
        dp_length_dm = dm_by_code.get("light_length")
        dp_order_dm = dm_by_code.get("rgb_order") or dm_by_code.get("color_order")

        self.dp_pixel_count = (
            dp_pixel_dm
            if dp_pixel_dm
            else (
                DP_RGBIC_PIXEL_COUNT
                if isinstance(dps.get(DP_RGBIC_PIXEL_COUNT), int)
                and not isinstance(dps.get(DP_RGBIC_PIXEL_COUNT), bool)
                else None
            )
        )
        self.dp_strip_length = (
            dp_length_dm
            if dp_length_dm
            else (
                DP_RGBIC_STRIP_LENGTH
                if isinstance(dps.get(DP_RGBIC_STRIP_LENGTH), int)
                and not isinstance(dps.get(DP_RGBIC_STRIP_LENGTH), bool)
                else None
            )
        )
        if dp_order_dm:
            self.dp_color_order = dp_order_dm
        elif (
            not self.has_aux_light
            and isinstance(dps.get(DP_RGBIC_COLOR_ORDER), str)
            and str(dps[DP_RGBIC_COLOR_ORDER]).strip().upper() in RGB_ORDER_VALUES
        ):
            self.dp_color_order = DP_RGBIC_COLOR_ORDER
        else:
            self.dp_color_order = None

        cached_caps = (
            self._capability_store.get(self.device_id)
            if self._capability_store is not None
            else {}
        )
        cached_rgbic = bool(cached_caps.get("has_rgbic")) and not self.is_aurora_lamp

        has_live_rgbic_dp = bool(
            DP_RGBIC_PAINT in dps
            or DP_RGBIC_DREAM_SCENE in dps
            or DP_RGBIC_MUSIC in dps
            or self.dp_pixel_count is not None
            or self.dp_strip_length is not None
            or dp_paint_dm
            or dp_scene_dm
            or dp_music_dm
        )

        # 3-channel Aurora lamps share category "dd" but do NOT have DP 51/52/61 unless reported live
        is_rgbic_strip = bool(
            has_live_rgbic_dp
            or cached_rgbic
            or (self.category == "dd" and not self.is_aurora_lamp)
        )

        if dp_paint_dm:
            self.dp_paint = dp_paint_dm
        elif DP_RGBIC_PAINT in dps or is_rgbic_strip:
            self.dp_paint = cached_caps.get("dp_paint") or DP_RGBIC_PAINT
        else:
            self.dp_paint = None

        if dp_scene_dm:
            self.dp_dream_scene = dp_scene_dm
        elif DP_RGBIC_DREAM_SCENE in dps or (
            is_rgbic_strip
            and (
                self.dp_pixel_count is not None
                or cached_rgbic
                or (self.category == "dd" and not self.is_aurora_lamp)
                or DP_RGBIC_PAINT in dps
            )
        ):
            self.dp_dream_scene = cached_caps.get("dp_dream_scene") or DP_RGBIC_DREAM_SCENE
        else:
            self.dp_dream_scene = None

        if dp_music_dm:
            self.dp_music = dp_music_dm
        elif DP_RGBIC_MUSIC in dps or (
            is_rgbic_strip
            and (
                self.dp_pixel_count is not None
                or cached_rgbic
                or (self.category == "dd" and not self.is_aurora_lamp)
                or DP_RGBIC_PAINT in dps
                or DP_RGBIC_DREAM_SCENE in dps
            )
        ):
            self.dp_music = cached_caps.get("dp_music") or DP_RGBIC_MUSIC
        else:
            self.dp_music = None

        self.has_rgbic = bool(self.dp_paint or self.dp_dream_scene or self.dp_music)

        # Persist confirmed RGBIC capability so cold HA restarts never drop DP 51/52/61 on dual fixtures
        if has_live_rgbic_dp and self.has_rgbic and self._capability_store is not None:
            self._capability_store.update(
                self.device_id,
                {
                    "has_rgbic": True,
                    "dp_paint": self.dp_paint,
                    "dp_dream_scene": self.dp_dream_scene,
                    "dp_music": self.dp_music,
                },
            )

    def _default_solid_segment(self, merged_dps: dict[str, Any]) -> list[int]:
        """Derive a fallback [h, s, v_pct] tuple from standard color/white DPs."""
        mode = str(merged_dps.get(self.dp_mode or "", "") or "")
        if mode == MODE_WHITE:
            bright_raw = merged_dps.get(self.dp_brightness or "")
            if isinstance(bright_raw, (int, float)) and not isinstance(bright_raw, bool):
                v_pct = max(
                    1,
                    min(
                        100,
                        int(
                            round(
                                (float(bright_raw) - self.brightness_min)
                                / max(1.0, float(self.brightness_max - self.brightness_min))
                                * 100.0
                            )
                        ),
                    ),
                )
                return [0, 0, v_pct]
            return [0, 0, 100]
        if self.dp_color and merged_dps.get(self.dp_color):
            parsed = tuya_hex_to_ha_hs(str(merged_dps[self.dp_color]))
            if parsed is not None:
                (h, s), b_ha = parsed
                return [
                    int(round(h)) % 360,
                    int(round(s)),
                    max(1, min(100, int(round(b_ha / 2.55)))),
                ]
        return [0, 0, 100]

    def _ensure_segment_buffer(self, merged_dps: dict[str, Any]) -> None:
        """Ensure rgbic_segments matches rgbic_segment_count."""
        target = max(1, int(self.rgbic_segment_count or DEFAULT_SEGMENT_COUNT))
        if len(self.rgbic_segments) != target:
            base = self._default_solid_segment(merged_dps)
            self.rgbic_segments = [list(base) for _ in range(target)]

    def _sync_rgbic_state_from_dps(
        self, raw_dps: dict[str, Any], merged_dps: dict[str, Any]
    ) -> None:
        """Update cached RGBIC segment, scene, and mode state from incoming DPs."""
        if not self.has_rgbic:
            return

        # 1. Decode DP 61 (paint_colour_data)
        if self.dp_paint and self.dp_paint in raw_dps:
            decoded = decode_paint_dp61(raw_dps[self.dp_paint])
            if decoded is not None:
                self.rgbic_paint_version = int(decoded["version"])
                seg_count = int(decoded["segment_count"])
                if seg_count >= 1:
                    self.rgbic_segment_count = seg_count
                self.rgbic_gradient = bool(decoded["gradient"])
                self._ensure_segment_buffer(merged_dps)
                tool = decoded["tool"]
                hs = decoded.get("hs")
                v_pct = decoded.get("brightness_pct")
                if tool == "fill" and hs is not None and v_pct is not None:
                    fill_val = [int(hs[0]) % 360, int(hs[1]), int(v_pct)]
                    self.rgbic_segments = [list(fill_val) for _ in range(self.rgbic_segment_count)]
                    self.rgbic_mode = "paint"
                elif tool == "brush" and hs is not None and v_pct is not None:
                    brush_val = [int(hs[0]) % 360, int(hs[1]), int(v_pct)]
                    for idx_1 in decoded.get("indices", []):
                        if 1 <= idx_1 <= self.rgbic_segment_count:
                            self.rgbic_segments[idx_1 - 1] = list(brush_val)
                    self.rgbic_mode = "paint"
                elif tool == "eraser":
                    for idx_1 in decoded.get("indices", []):
                        if 1 <= idx_1 <= self.rgbic_segment_count:
                            self.rgbic_segments[idx_1 - 1] = None
                    self.rgbic_mode = "paint"
                elif tool == "white":
                    base = self._default_solid_segment(merged_dps)
                    self.rgbic_segments = [list(base) for _ in range(self.rgbic_segment_count)]
                    self.rgbic_mode = "solid"

        # 2. Decode DP 51 (dreamlight_scene_mode)
        if self.dp_dream_scene and self.dp_dream_scene in raw_dps:
            decoded_scene = decode_dreamlight_scene_dp51(raw_dps[self.dp_dream_scene])
            if decoded_scene is not None:
                self.rgbic_active_scene_data = decoded_scene
                self.rgbic_active_scene_colors = list(decoded_scene.get("colors", []))
                matched_id: str | None = None
                for preset in DREAMLIGHT_PRESETS:
                    if preset["scene_id"] == decoded_scene["scene_id"]:
                        matched_id = preset["id"]
                        break
                if matched_id is not None:
                    self.rgbic_active_scene_id = matched_id
                elif not self.rgbic_active_scene_id:
                    self.rgbic_active_scene_id = f"scene_{decoded_scene['scene_id']}"

        # 3. Synchronize mode & solid color updates from standard DPs
        self._ensure_segment_buffer(merged_dps)
        current_mode = str(merged_dps.get(self.dp_mode or "", "") or "")
        if current_mode == MODE_MUSIC:
            self.rgbic_mode = "music"
        elif current_mode == MODE_SCENE and self.rgbic_active_scene_data is not None:
            self.rgbic_mode = "dreamlight_scene"
        elif current_mode == MODE_WHITE and (not self.dp_paint or self.dp_paint not in raw_dps):
            base = self._default_solid_segment(merged_dps)
            self.rgbic_segments = [list(base) for _ in range(self.rgbic_segment_count)]
            self.rgbic_mode = "solid"
        elif (
            current_mode == MODE_COLOUR
            and self.dp_color
            and self.dp_color in raw_dps
            and (not self.dp_paint or self.dp_paint not in raw_dps)
        ):
            base = self._default_solid_segment(merged_dps)
            self.rgbic_segments = [list(base) for _ in range(self.rgbic_segment_count)]
            self.rgbic_mode = "solid"

    @property
    def pixel_count(self) -> int | None:
        """Return reported RGBIC pixel count (DP 53 or DP 47)."""
        dps = self.data.get("dps", {}) if self.data else {}
        for dp_id in (self.dp_pixel_count, self.dp_strip_length):
            if dp_id and isinstance(dps.get(dp_id), int) and not isinstance(dps.get(dp_id), bool):
                return int(dps[dp_id])
        return None

    @property
    def color_order(self) -> str | None:
        """Return reported RGBIC wire color order (DP 101, e.g. 'BGR')."""
        dps = self.data.get("dps", {}) if self.data else {}
        if self.dp_color_order and isinstance(dps.get(self.dp_color_order), str):
            return str(dps[self.dp_color_order]).strip().upper()
        return None

    async def async_paint_segments(
        self,
        *,
        tool: str = "fill",
        hs_color: tuple[float, float] | list[float] | None = None,
        brightness_pct: int | float | None = None,
        segments: list[Any] | None = None,
        colors: list[list[float] | tuple[float, float]] | None = None,
        gradient: bool | None = None,
    ) -> None:
        """Send structured DP 61 paint / brush / eraser / combination commands."""
        dp_paint = self.dp_paint or DP_RGBIC_PAINT
        grad = self.rgbic_gradient if gradient is None else bool(gradient)
        seg_count = max(1, int(self.rgbic_segment_count or DEFAULT_SEGMENT_COUNT))
        merged = dict(self.data.get("dps", {})) if self.data else {}
        self._ensure_segment_buffer(merged)

        default_seg = self._default_solid_segment(merged)
        active_hs = list(hs_color) if hs_color is not None else [default_seg[0], default_seg[1]]
        active_v = int(round(brightness_pct)) if brightness_pct is not None else default_seg[2]
        active_v = max(1, min(100, active_v))

        tool_norm = str(tool or "fill").strip().lower()
        base_header: dict[str, Any] = {self.dp_power: True}
        if self.dp_master_power:
            base_header[self.dp_master_power] = True
        if self.dp_mode:
            base_header[self.dp_mode] = MODE_COLOUR

        if tool_norm == "combination":
            palette = colors or [[0, 100], [220, 100]]
            seg_array = build_combination_segments(
                palette, brightness_pct=active_v, segment_count=seg_count
            )
            packets = encode_segments_dp61_packets(
                seg_array, gradient=grad, version=self.rgbic_paint_version
            )
            for idx, pkt in enumerate(packets):
                payload = dict(base_header) if idx == 0 else {}
                payload[dp_paint] = pkt
                await self.async_send_dps(payload)
            self.rgbic_segments = seg_array
            self.rgbic_gradient = grad
            self.rgbic_mode = "paint"
            self.async_set_updated_data(self.data)
            return

        if tool_norm == "segments":
            raw_segs = list(segments or [])
            norm_segs: list[list[int] | None] = []
            for idx_0 in range(seg_count):
                if idx_0 < len(raw_segs) and raw_segs[idx_0] is not None:
                    item = raw_segs[idx_0]
                    norm_segs.append(
                        [
                            int(round(float(item[0]))) % 360,
                            max(0, min(100, int(round(float(item[1]))))),
                            max(0, min(100, int(round(float(item[2]))))) if len(item) >= 3 else active_v,
                        ]
                    )
                elif idx_0 < len(raw_segs):
                    norm_segs.append(None)
                else:
                    norm_segs.append(list(self.rgbic_segments[idx_0]) if self.rgbic_segments[idx_0] else None)
            packets = encode_segments_dp61_packets(
                norm_segs, gradient=grad, version=self.rgbic_paint_version
            )
            for idx, pkt in enumerate(packets):
                payload = dict(base_header) if idx == 0 else {}
                payload[dp_paint] = pkt
                await self.async_send_dps(payload)
            self.rgbic_segments = norm_segs
            self.rgbic_gradient = grad
            self.rgbic_mode = "paint"
            self.async_set_updated_data(self.data)
            return

        indices = [int(i) for i in (segments or []) if isinstance(i, (int, float))]
        pkt = encode_paint_dp61(
            tool=tool_norm,
            hs_color=(active_hs[0], active_hs[1]),
            brightness_pct=active_v,
            segment_indices=indices if tool_norm in ("brush", "eraser") else None,
            gradient=grad,
            segment_count=seg_count,
            version=self.rgbic_paint_version,
        )
        payload = dict(base_header)
        payload[dp_paint] = pkt
        await self.async_send_dps(payload)

        # Immediately update local segment cache
        self.rgbic_gradient = grad
        if tool_norm == "fill":
            fill_val = [int(round(float(active_hs[0]))) % 360, max(0, min(100, int(round(float(active_hs[1]))))), active_v]
            self.rgbic_segments = [list(fill_val) for _ in range(seg_count)]
            self.rgbic_mode = "paint"
        elif tool_norm == "brush":
            brush_val = [int(round(float(active_hs[0]))) % 360, max(0, min(100, int(round(float(active_hs[1]))))), active_v]
            for idx_1 in indices or [1]:
                if 1 <= idx_1 <= seg_count:
                    self.rgbic_segments[idx_1 - 1] = list(brush_val)
            self.rgbic_mode = "paint"
        elif tool_norm == "eraser":
            for idx_1 in indices or [1]:
                if 1 <= idx_1 <= seg_count:
                    self.rgbic_segments[idx_1 - 1] = None
            self.rgbic_mode = "paint"
        self.async_set_updated_data(self.data)

    async def async_set_dreamlight_scene(
        self,
        *,
        scene_id_str: str | None = None,
        numeric_scene_id: int = 200,
        animation: int | str = "flowing",
        speed: int = 75,
        brightness_pct: int = 100,
        colors: list[list[float] | tuple[float, float]] | None = None,
        flags: int | None = None,
        expand: bool = True,
        segmented: bool = True,
        direction_reverse: bool = False,
    ) -> None:
        """Activate a dynamic Dreamlight scene via DP 51."""
        dp_dream = self.dp_dream_scene or DP_RGBIC_DREAM_SCENE
        b64_payload = encode_dreamlight_scene_dp51(
            scene_id=numeric_scene_id,
            animation=animation,
            speed=speed,
            brightness_pct=brightness_pct,
            colors=colors,
            flags=flags,
            expand=expand,
            segmented=segmented,
            direction_reverse=direction_reverse,
        )
        payload: dict[str, Any] = {self.dp_power: True}
        if self.dp_master_power:
            payload[self.dp_master_power] = True
        if self.dp_mode:
            payload[self.dp_mode] = MODE_SCENE
        payload[dp_dream] = b64_payload
        await self.async_send_dps(payload)

        decoded = decode_dreamlight_scene_dp51(b64_payload)
        self.rgbic_active_scene_data = decoded
        self.rgbic_active_scene_id = scene_id_str or f"scene_{numeric_scene_id}"
        self.rgbic_active_scene_colors = list(decoded["colors"]) if decoded else []
        self.rgbic_mode = "dreamlight_scene"
        self.async_set_updated_data(self.data)

    async def async_set_music_mode(
        self,
        *,
        mode: int | str = "rock",
        sensitivity: int = 50,
        speed: int = 50,
        brightness_pct: int = 100,
        colors: list[list[float] | tuple[float, float]] | None = None,
    ) -> None:
        """Activate local microphone music sync via DP 21='music' (+ DP 52 if supported)."""
        payload: dict[str, Any] = {self.dp_power: True}
        if self.dp_master_power:
            payload[self.dp_master_power] = True
        if self.dp_mode:
            payload[self.dp_mode] = MODE_MUSIC
        if self.dp_music:
            payload[self.dp_music] = encode_music_dp52(
                mode=mode,
                sensitivity=sensitivity,
                speed=speed,
                brightness_pct=brightness_pct,
                colors=colors,
                enabled=True,
            )
        await self.async_send_dps(payload)
        self.rgbic_mode = "music"
        self.async_set_updated_data(self.data)

    def _merge_incoming_dps(self, raw_dps: dict[str, Any]) -> dict[str, Any]:
        """Merge incoming DPS into confirmed state and re-detect layout when new keys arrive."""
        raw_norm = {str(k): v for k, v in raw_dps.items()}
        self._confirmed_dps.update(raw_norm)
        merged_dps = dict(self._confirmed_dps)
        if self._pending_dps:
            merged_dps.update(self._pending_dps)

        new_keys = set(raw_norm.keys()) - self._known_dp_keys
        if not self._initialized or new_keys or (DP_AUX_POWER in merged_dps and not self.has_aux_light):
            self._known_dp_keys.update(raw_norm.keys())
            self._detect_datapoint_layout(merged_dps)
        else:
            self._sync_rgbic_state_from_dps(raw_norm, merged_dps)

        return merged_dps

    def _record_failure(self) -> None:
        """Increment failure counter and trigger conservative DHCP rediscovery when offline."""
        self._consecutive_failures += 1
        if self._consecutive_failures >= 3 and self._rediscovery_callback is not None:
            try:
                self._rediscovery_callback(self.device_id)
            except Exception as err:
                _LOGGER.debug("[%s] Rediscovery callback error: %s", self.device_id, err)

    def _record_success(self) -> None:
        """Reset failure counter after successful device communication."""
        self._consecutive_failures = 0

    def start_push(self) -> None:
        """Start the background local_push receive & heartbeat loop (unless poll_only)."""
        if self.poll_only:
            return
        if self._push_running and self._push_task and not self._push_task.done():
            return
        self._push_running = True
        coro = self._async_push_loop()
        task_name = f"{DOMAIN}_push_{self.device_id}"
        create_entry_bg = getattr(self.entry, "async_create_background_task", None)
        create_hass_bg = getattr(self.hass, "async_create_background_task", None)
        if callable(create_entry_bg):
            self._push_task = create_entry_bg(self.hass, coro, name=task_name)
        elif callable(create_hass_bg):
            self._push_task = create_hass_bg(coro, name=task_name)
        else:
            self._push_task = self.hass.async_create_task(coro)

    def stop_push(self) -> None:
        """Stop the background local_push task."""
        self._push_running = False
        if self._push_task is not None and not self._push_task.done():
            self._push_task.cancel()
        self._push_task = None

    def _sync_socket_wait_readable(self, device: tinytuya.BulbDevice, timeout: float = 0.25) -> bool | None:
        """Fallback blocking select() for platforms without asyncio loop.add_reader()."""
        sock = getattr(device, "socket", None)
        if not isinstance(sock, socket.socket):
            return None
        try:
            if sock.fileno() < 0:
                return None
            readable, _, _ = select.select([sock], [], [], timeout)
            return bool(readable)
        except Exception:
            return None

    async def _async_wait_socket_readable(
        self, device: tinytuya.BulbDevice, timeout: float
    ) -> bool | None:
        """Wait for incoming bytes using zero-thread asyncio loop.add_reader() (epoll on Linux/HOAS).

        Returns True if readable, False on timeout, or None if socket is closed/unavailable.
        """
        sock = getattr(device, "socket", None)
        if not isinstance(sock, socket.socket):
            return None
        try:
            fd = sock.fileno()
            if fd < 0:
                return None
        except Exception:
            return None

        loop = asyncio.get_running_loop()
        ready_event = asyncio.Event()
        try:
            loop.add_reader(fd, ready_event.set)
        except (NotImplementedError, AttributeError, RuntimeError):
            return await self.hass.async_add_executor_job(
                self._sync_socket_wait_readable, device, min(timeout, 0.25)
            )
        except Exception:
            return None

        try:
            await asyncio.wait_for(ready_event.wait(), timeout=max(0.05, timeout))
            return True
        except asyncio.TimeoutError:
            return False
        finally:
            try:
                loop.remove_reader(fd)
            except Exception:
                pass

    def _sync_receive_push_frame(self, device: tinytuya.BulbDevice) -> dict[str, Any] | None:
        """Read a single frame from an already-readable persistent socket."""
        sock = getattr(device, "socket", None)
        if not isinstance(sock, socket.socket):
            return {"Err": "901", "Error": "Socket closed"}
        try:
            peek = sock.recv(1, socket.MSG_PEEK)
        except Exception:
            peek = b""
        if not peek:
            return {"Err": "905", "Error": "Socket closed by peer"}
        try:
            msg = device.receive()
        except Exception as err:
            return {"Err": "901", "Error": str(err)}
        return msg if isinstance(msg, dict) else None

    def _sync_send_heartbeat(self, device: tinytuya.BulbDevice) -> dict[str, Any] | None:
        """Send a non-blocking heartbeat packet to keep the persistent TCP connection alive."""
        try:
            return device.heartbeat(nowait=True)
        except TypeError:
            try:
                return device.heartbeat(True)
            except Exception as err:
                return {"Err": "901", "Error": str(err)}
        except Exception as err:
            return {"Err": "901", "Error": str(err)}

    async def _async_push_loop(self) -> None:
        """Background loop receiving instant local push frames and sending keepalive heartbeats."""
        _LOGGER.debug("[%s] Starting local_push loop (%s)", self.device_id, self.host)
        backoff_idx = 0
        try:
            while self._push_running:
                if self._flush_in_progress or self._pending_dps:
                    await asyncio.sleep(0.1)
                    continue

                device = self._device
                if device is None or getattr(device, "socket", None) is None:
                    # Wait for next scheduled refresh or attempt gentle reconnect
                    delay = _BACKOFF_STEPS[min(backoff_idx, len(_BACKOFF_STEPS) - 1)]
                    await asyncio.sleep(delay)
                    if not self._push_running:
                        break
                    try:
                        async with self._lock:
                            data = await self.hass.async_add_executor_job(self._sync_fetch_status)
                        if isinstance(data, dict) and isinstance(data.get("dps"), dict):
                            merged = self._merge_incoming_dps(data["dps"])
                            data["dps"] = merged
                            self.async_set_updated_data(data)
                            self._last_heartbeat = time.monotonic()
                            backoff_idx = 0
                            self._record_success()
                    except Exception as err:
                        _LOGGER.debug("[%s] Push reconnect attempt failed: %s", self.device_id, err)
                        backoff_idx = min(backoff_idx + 1, len(_BACKOFF_STEPS) - 1)
                        self._record_failure()
                    continue

                # Zero-thread epoll wait outside the command lock until data arrives or heartbeat is due
                time_until_hb = max(
                    0.1,
                    DEFAULT_HEARTBEAT_INTERVAL - (time.monotonic() - self._last_heartbeat),
                )
                readable = await self._async_wait_socket_readable(
                    device, min(time_until_hb, 1.0)
                )
                if not self._push_running:
                    break

                if readable is None:
                    async with self._lock:
                        if self._device is device:
                            try:
                                device.close()
                            except Exception:
                                pass
                            self._device = None
                    continue

                if readable:
                    async with self._lock:
                        if self._device is not device:
                            continue
                        msg = await self.hass.async_add_executor_job(
                            self._sync_receive_push_frame, device
                        )
                    if isinstance(msg, dict):
                        err_code = str(msg.get("Err", ""))
                        if err_code == "904":
                            # Protocol 3.4 returns 904 when no new push data is pending
                            continue
                        if err_code in _DISCONNECT_ERRORS or "Error" in msg:
                            _LOGGER.debug("[%s] Push socket error (%s); reconnecting", self.device_id, msg)
                            async with self._lock:
                                if self._device is device:
                                    try:
                                        device.close()
                                    except Exception:
                                        pass
                                    self._device = None
                            self._record_failure()
                            continue
                        if isinstance(msg.get("dps"), dict) and not self._pending_dps:
                            merged = self._merge_incoming_dps(msg["dps"])
                            payload_data = dict(self.data or {})
                            payload_data["dps"] = merged
                            self.async_set_updated_data(payload_data)
                            self._last_heartbeat = time.monotonic()
                            backoff_idx = 0
                            self._record_success()
                    continue

                # Periodic heartbeat every 5s when idle
                now = time.monotonic()
                if now - self._last_heartbeat >= DEFAULT_HEARTBEAT_INTERVAL:
                    if not self._lock.locked() and not self._flush_in_progress:
                        async with self._lock:
                            if self._device is device:
                                hb_res = await self.hass.async_add_executor_job(
                                    self._sync_send_heartbeat, device
                                )
                                if isinstance(hb_res, dict) and str(hb_res.get("Err", "")) in _DISCONNECT_ERRORS:
                                    try:
                                        device.close()
                                    except Exception:
                                        pass
                                    self._device = None
                                    self._record_failure()
                                else:
                                    self._last_heartbeat = now
        except asyncio.CancelledError:
            _LOGGER.debug("[%s] local_push loop cancelled", self.device_id)
        except Exception as err:
            _LOGGER.warning("[%s] local_push loop exited unexpectedly: %s", self.device_id, err)
        finally:
            self._push_running = False

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch latest state from the device (initial refresh & periodic fallback poll)."""
        if (self._flush_in_progress or self._pending_dps) and self._initialized and self.data:
            return self.data

        async with self._lock:
            if self._pending_dps and self._initialized and self.data:
                return self.data

            # Alternate updatedps() on energy monitoring sockets every other poll
            self._refresh_force_dps_next = bool(self.force_dps and self._dps_updated_toggle)
            self._dps_updated_toggle = not self._dps_updated_toggle

            try:
                data = await self.hass.async_add_executor_job(self._sync_fetch_status)
            except Exception as err:
                if self._device is not None:
                    try:
                        self._device.close()
                    except Exception:
                        pass
                    self._device = None
                self._record_failure()
                raise UpdateFailed(f"Error communicating with Tuya device ({self.host}): {err}") from err

            self._record_success()
            self._last_heartbeat = time.monotonic()

            raw_dps = data.get("dps", {})
            if isinstance(raw_dps, dict):
                data["dps"] = self._merge_incoming_dps(raw_dps)

            return data

    def _sync_send_dps(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        """Synchronously send DP payload to Tuya device with auto-reconnect."""
        _LOGGER.debug("[%s] SENDING DPS to %s: %s", self.device_id, self.host, payload)
        device = self._get_device()
        self._drain_device_socket(device)
        try:
            result = device.set_multiple_values(payload)
            _LOGGER.debug("[%s] RESULT from %s: %s", self.device_id, self.host, result)
        except Exception as err:
            _LOGGER.debug("Socket error during command send to %s: %s; retrying with fresh connection", self.host, err)
            result = {"Error": str(err)}

        if isinstance(result, dict) and "Error" in result:
            try:
                device.close()
            except Exception:
                pass
            self._device = None
            device = self._get_device()
            try:
                result = device.set_multiple_values(payload)
                _LOGGER.debug("[%s] RETRY RESULT from %s: %s", self.device_id, self.host, result)
            except Exception as err:
                _LOGGER.warning("Retry command send to %s failed: %s", self.host, err)
                raise
            if isinstance(result, dict) and "Error" in result:
                try:
                    device.close()
                except Exception:
                    pass
                self._device = None
                raise UpdateFailed(f"Command failed ({self.host}): {result.get('Error')}")
        return result

    async def _async_verify_white_mode_after_send(self, batch: dict[str, Any]) -> None:
        """Verify whether MODE_WHITE took effect on lamps without dedicated white DPs."""
        if not (
            self.dp_mode
            and batch.get(self.dp_mode) == MODE_WHITE
            and not self.has_physical_brightness
            and not self.has_color_temp
            and self.has_color
        ):
            return
        try:
            status = await self.hass.async_add_executor_job(self._sync_fetch_status)
        except Exception:
            return
        status_dps = status.get("dps") if isinstance(status, dict) else None
        if not isinstance(status_dps, dict):
            return
        norm_status = {str(k): v for k, v in status_dps.items()}
        self._confirmed_dps.update(norm_status)
        if norm_status.get(self.dp_mode) != MODE_WHITE:
            _LOGGER.info(
                "[%s] Device does not support %s=%s; switching to RGB/HS color emulation",
                self.device_id,
                self.dp_mode,
                MODE_WHITE,
            )
            self.supports_white_mode = False
            if self.dp_color and self.dp_color not in batch:
                fallback_payload = {
                    k: v for k, v in batch.items() if k != self.dp_mode
                }
                fallback_payload[self.dp_mode] = MODE_COLOUR
                fallback_payload[self.dp_color] = encode_hs_color(
                    (0.0, 0.0), brightness_ha=255, color_type=self.color_type
                )
                try:
                    await self.hass.async_add_executor_job(self._sync_send_dps, fallback_payload)
                except Exception:
                    pass
                norm_status.update(fallback_payload)
            if self.data and "dps" in self.data:
                updated_dps = dict(self._confirmed_dps)
                updated_dps.update(norm_status)
                self.data["dps"] = updated_dps
                self.async_set_updated_data(self.data)

    async def async_send_dps(self, payload: dict[str, Any]) -> None:
        """Send DPS changes to device, coalescing rapid bursts into the latest state."""
        norm_payload = {str(k): v for k, v in payload.items()}

        if self.data and isinstance(self.data.get("dps"), dict):
            if not self._confirmed_dps:
                self._confirmed_dps = dict(self.data["dps"])
            updated_dps = dict(self.data["dps"])
            updated_dps.update(norm_payload)
            self.data["dps"] = updated_dps
            self.async_set_updated_data(self.data)

        self._pending_dps.update(norm_payload)
        fut = asyncio.get_running_loop().create_future()
        self._pending_futures.append(fut)

        if self._flush_in_progress:
            return await fut

        self._flush_in_progress = True
        batch_futures: list[asyncio.Future[None]] = []
        try:
            while self._pending_dps:
                batch = dict(self._pending_dps)
                self._pending_dps.clear()
                batch_futures = list(self._pending_futures)
                self._pending_futures.clear()

                try:
                    async with self._lock:
                        result = await self.hass.async_add_executor_job(self._sync_send_dps, batch)
                        self._last_heartbeat = time.monotonic()
                        self._record_success()
                        if isinstance(result, dict) and isinstance(result.get("dps"), dict):
                            confirmed = {str(k): v for k, v in result["dps"].items()}
                            self._confirmed_dps.update(confirmed)
                            if (
                                self.dp_mode
                                and batch.get(self.dp_mode) == MODE_WHITE
                                and self.dp_mode in confirmed
                                and confirmed[self.dp_mode] != MODE_WHITE
                                and not self.has_physical_brightness
                                and not self.has_color_temp
                            ):
                                self.supports_white_mode = False
                            if not self._pending_dps and self.data and isinstance(self.data.get("dps"), dict):
                                synced_dps = dict(self.data["dps"])
                                synced_dps.update(confirmed)
                                self.data["dps"] = synced_dps
                                self.async_set_updated_data(self.data)
                        elif result is None:
                            await self._async_verify_white_mode_after_send(batch)
                except Exception as err:
                    _LOGGER.error("Failed to send command to Tuya device (%s): %s", self.host, err)
                    self._record_failure()
                    if not self._pending_dps and self._confirmed_dps and self.data and isinstance(self.data.get("dps"), dict):
                        self.data["dps"] = dict(self._confirmed_dps)
                        self.async_set_updated_data(self.data)
                    for f in batch_futures:
                        if not f.done():
                            f.set_exception(err)
                else:
                    for f in batch_futures:
                        if not f.done():
                            f.set_result(None)
                finally:
                    batch_futures = []
        finally:
            self._flush_in_progress = False
            for f in batch_futures:
                if not f.done():
                    f.set_exception(asyncio.CancelledError())
            for f in self._pending_futures:
                if not f.done():
                    f.set_exception(asyncio.CancelledError())
            self._pending_futures.clear()
            self._pending_dps.clear()

        return await fut

    async def async_rescan_live(self) -> dict[str, Any]:
        """Force an immediate live status query and re-run automatic layout detection."""
        async with self._lock:
            self._refresh_force_dps_next = True
            data = await self.hass.async_add_executor_job(self._sync_fetch_status)
        if isinstance(data, dict) and isinstance(data.get("dps"), dict):
            merged = self._merge_incoming_dps(data["dps"])
            self._detect_datapoint_layout(merged)
            data["dps"] = merged
            self.async_set_updated_data(data)
            self._record_success()
        return data

    def close(self) -> None:
        """Stop push loop, close socket connection, and cleanup resources."""
        self.stop_push()
        if self._device is not None:
            try:
                self._device.close()
            except Exception as err:
                _LOGGER.debug("Error while closing TinyTuya device: %s", err)
            self._device = None
