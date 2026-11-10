"""DataUpdateCoordinator for managing Tuya local lamp connection and state."""
from __future__ import annotations

import asyncio
from datetime import timedelta
import logging
import select
import socket
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
import tinytuya

from .const import (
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
    CONF_DEVICE_ID,
    CONF_DEVICE_TYPE,
    CONF_DP_AUX_BRIGHTNESS,
    CONF_DP_AUX_COLOR,
    CONF_DP_AUX_COLOR_TEMP,
    CONF_DP_AUX_MODE,
    CONF_DP_AUX_POWER,
    CONF_DP_BRIGHTNESS,
    CONF_DP_COLOR,
    CONF_DP_COLOR_TEMP,
    CONF_DP_MAIN_POWER,
    CONF_DP_MODE,
    CONF_DP_POWER,
    CONF_HOST,
    CONF_LOCAL_KEY,
    CONF_MAX_KELVIN,
    CONF_MIN_KELVIN,
    CONF_POLL_INTERVAL,
    CONF_PROTOCOL_VERSION,
    DEFAULT_AUX_BRIGHTNESS_MAX,
    DEFAULT_AUX_BRIGHTNESS_MIN,
    DEFAULT_BRIGHTNESS_MAX,
    DEFAULT_BRIGHTNESS_MIN,
    DEFAULT_COLOR_TEMP_MAX,
    DEFAULT_COLOR_TEMP_MIN,
    DEFAULT_MAX_KELVIN,
    DEFAULT_MIN_KELVIN,
    DEFAULT_POLL_INTERVAL,
    DEVICE_TYPE_AUTO,
    DEVICE_TYPE_LIGHT,
    DEVICE_TYPE_SWITCH,
    DOMAIN,
    DP_AUX_BRIGHTNESS,
    DP_AUX_COLOR,
    DP_AUX_COLOR_TEMP,
    DP_AUX_MODE,
    DP_AUX_POWER,
    DP_AUX_SCENE,
    DP_LEGACY_BRIGHTNESS,
    DP_LEGACY_COLOR,
    DP_LEGACY_COLOR_TEMP,
    DP_LEGACY_MODE,
    DP_LEGACY_POWER,
    DP_MAIN_POWER,
    DP_MODERN_BRIGHTNESS,
    DP_MODERN_COLOR,
    DP_MODERN_COLOR_TEMP,
    DP_MODERN_MODE,
    DP_MODERN_POWER,
    MODE_COLOUR,
    MODE_WHITE,
    PROTOCOL_AUTO,
    encode_hs_color,
)

_LOGGER = logging.getLogger(__name__)


class TuyaLampCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinator to manage Tuya device polling and command execution."""

    def __init__(self, hass: HomeAssistant, config_entry) -> None:
        """Initialize the coordinator."""
        self.entry = config_entry

        # Merge data and options (options take precedence for updates via Web UI)
        opts = config_entry.options or {}
        data = config_entry.data or {}

        self.host: str = opts.get(CONF_HOST, data.get(CONF_HOST, "")).strip()
        self.device_id: str = data.get(CONF_DEVICE_ID, "").strip()
        self.local_key: str = opts.get(CONF_LOCAL_KEY, data.get(CONF_LOCAL_KEY, "")).strip()
        self.protocol_str: str = opts.get(
            CONF_PROTOCOL_VERSION, data.get(CONF_PROTOCOL_VERSION, PROTOCOL_AUTO)
        )
        poll_interval: int = opts.get(CONF_POLL_INTERVAL, data.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL))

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

        # User-configured auxiliary / secondary light DP mappings
        user_aux_power = str(opts.get(CONF_DP_AUX_POWER, data.get(CONF_DP_AUX_POWER, ""))).strip()
        user_aux_bright = str(opts.get(CONF_DP_AUX_BRIGHTNESS, data.get(CONF_DP_AUX_BRIGHTNESS, ""))).strip()
        user_aux_color = str(opts.get(CONF_DP_AUX_COLOR, data.get(CONF_DP_AUX_COLOR, ""))).strip()
        user_aux_mode = str(opts.get(CONF_DP_AUX_MODE, data.get(CONF_DP_AUX_MODE, ""))).strip()
        user_aux_temp = str(opts.get(CONF_DP_AUX_COLOR_TEMP, data.get(CONF_DP_AUX_COLOR_TEMP, ""))).strip()

        self.custom_dp_aux_power = user_aux_power if user_aux_power and user_aux_power != "auto" else None
        self.custom_dp_aux_brightness = user_aux_bright if user_aux_bright and user_aux_bright != "auto" else None
        self.custom_dp_aux_color = user_aux_color if user_aux_color and user_aux_color != "auto" else None
        self.custom_dp_aux_mode = user_aux_mode if user_aux_mode and user_aux_mode != "auto" else None
        self.custom_dp_aux_color_temp = user_aux_temp if user_aux_temp and user_aux_temp != "auto" else None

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

        # Device categorization (Sockets / Switches vs Lights)
        self.category: str = str(opts.get(CONF_CATEGORY, data.get(CONF_CATEGORY, ""))).strip().lower()
        self.configured_device_type: str = str(
            opts.get(CONF_DEVICE_TYPE, data.get(CONF_DEVICE_TYPE, DEVICE_TYPE_AUTO))
        ).strip().lower()
        self.device_type: str = DEVICE_TYPE_LIGHT  # Auto-detected in _detect_datapoint_layout
        self.switch_dps: dict[str, str] = {}

        # Socket lock & command coalescing: Tuya devices only allow 1 concurrent connection
        self._lock = asyncio.Lock()
        self._device: tinytuya.BulbDevice | None = None
        self._pending_dps: dict[str, Any] = {}
        self._pending_futures: list[asyncio.Future[None]] = []
        self._flush_in_progress: bool = False
        self._confirmed_dps: dict[str, Any] = {}
        self._known_dp_keys: set[str] = set()

        # Datapoint layout mapping (defaults before detection)
        self.dp_power: str = self.custom_dp_power or DP_MODERN_POWER
        self.dp_master_power: str | None = None
        self.dp_mode: str | None = self.custom_dp_mode or DP_MODERN_MODE
        self.dp_brightness: str | None = self.custom_dp_brightness or DP_MODERN_BRIGHTNESS
        self.dp_color_temp: str | None = self.custom_dp_color_temp or DP_MODERN_COLOR_TEMP
        self.dp_color: str | None = self.custom_dp_color or DP_MODERN_COLOR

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
        self.has_aux_brightness: bool = False
        self.has_aux_color: bool = False
        self.has_aux_color_temp: bool = False

        self._initialized: bool = False

        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{self.device_id}",
            update_interval=timedelta(seconds=max(5, poll_interval)),
        )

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
        """Get or initialize the TinyTuya BulbDevice instance with a persistent socket."""
        if self._device is None:
            version_val = 3.3
            if self.protocol_str != PROTOCOL_AUTO:
                try:
                    version_val = float(self.protocol_str)
                except ValueError:
                    version_val = 3.3

            dev = tinytuya.BulbDevice(
                dev_id=self.device_id,
                address=self.host,
                local_key=self.local_key,
                version=version_val,
                persist=True,
            )
            dev.set_socketTimeout(2.0)
            dev.set_socketRetryLimit(1)
            dev.set_socketRetryDelay(0.2)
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
        try:
            data = device.status()
        except Exception as err:
            try:
                device.close()
            except Exception:
                pass
            self._device = None
            raise UpdateFailed(f"Device communication failed ({self.host}): {err}") from err

        if not isinstance(data, dict):
            try:
                device.close()
            except Exception:
                pass
            self._device = None
            raise UpdateFailed(f"Invalid response from Tuya device: {data}")

        if "Error" in data:
            if self.protocol_str == PROTOCOL_AUTO:
                for candidate_version in [3.4, 3.5, 3.1]:
                    _LOGGER.debug(
                        "Auto-probing protocol %s for device %s",
                        candidate_version,
                        self.device_id,
                    )
                    try:
                        device.close()
                    except Exception:
                        pass
                    if hasattr(device, "real_local_key"):
                        device.local_key = device.real_local_key
                    device.set_version(candidate_version)
                    try:
                        data = device.status()
                    except Exception:
                        continue
                    if isinstance(data, dict) and "dps" in data:
                        _LOGGER.info(
                            "Discovered working protocol %s for device %s",
                            candidate_version,
                            self.device_id,
                        )
                        self.protocol_str = str(candidate_version)
                        break

        if "dps" not in data:
            error_msg = data.get("Error", "No DPS data returned")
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

    def _detect_datapoint_layout(self, dps: dict[str, Any]) -> None:
        """Inspect DPS dictionary to identify device type (Light vs Switch/Socket) and layout."""
        # Ensure all DP keys are strings
        dps = {str(k): v for k, v in dps.items()}

        # 1. Determine device classification (Light vs Switch/Socket)
        # Any device with aux light (DP 102) or dual light controls (101 & 102) is definitively a light fixture!
        if (DP_MAIN_POWER in dps and DP_AUX_POWER in dps) or DP_AUX_POWER in dps or self.custom_dp_aux_power:
            self.device_type = DEVICE_TYPE_LIGHT
        elif self.configured_device_type == DEVICE_TYPE_SWITCH:
            self.device_type = DEVICE_TYPE_SWITCH
        elif self.configured_device_type == DEVICE_TYPE_LIGHT:
            self.device_type = DEVICE_TYPE_LIGHT
        else:
            # Auto-detection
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
                    # Check for presence of lighting-specific DPs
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
                # Check for socket relays (e.g. 1..7)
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

            _LOGGER.info(
                "Tuya device (%s) configured as %s (Category=%s): Switch DPs=%s",
                self.device_id,
                "Steckdose / Socket" if self.is_socket else "Switch",
                self.category,
                self.switch_dps,
            )
            self._initialized = True
            return

        # 2. Main light switch & Master hardware switch (for Light devices)
        is_dual_fixture = (
            (DP_MAIN_POWER in dps and DP_AUX_POWER in dps)
            or (DP_AUX_POWER in dps)
            or bool(self.custom_dp_aux_power)
        )

        # Detect Legacy Type A Lamp (DP 1-5 layout)
        # Type A lamps: Power=1, Mode=2, Brightness=3 (25-255), ColorTemp=4 (0-255), Color=5 (14-char hex)
        is_type_a = False
        if not is_dual_fixture:
            if self.custom_dp_power == DP_LEGACY_POWER:
                is_type_a = True
            elif DP_LEGACY_POWER in dps and DP_MODERN_POWER not in dps:
                is_type_a = True
            elif (self.category in ("dj", "dc")) and DP_MODERN_POWER not in dps:
                is_type_a = True
            elif (self.category in CATEGORY_LIGHTS) and (DP_MODERN_POWER not in dps and DP_MAIN_POWER not in dps):
                is_type_a = True

        if is_type_a:
            # On Type A lamps, default Type B DPs (20, 21, 22, 23, 24) must NOT override Type A DPs (1, 2, 3, 4, 5)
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

            # For Type A lamps, default brightness range is 25 - 255 unless explicitly customized (not 1000)
            if self.brightness_max == DEFAULT_BRIGHTNESS_MAX or self.brightness_max > 255:
                self.brightness_min = 25
                self.brightness_max = 255

            # For Type A lamps, default color temp range is 0 - 255 unless explicitly customized (not 1000)
            if self.color_temp_max == DEFAULT_COLOR_TEMP_MAX or self.color_temp_max > 255:
                self.color_temp_min = 0
                self.color_temp_max = 255

            # For Type A lamps, default color format is 14-char hex (RRGGBBHHHHSSVV)
            if self.color_type in (COLOR_TYPE_HSV_HEX_12, "rgb8", "auto"):
                self.color_type = COLOR_TYPE_RGBHSV_HEX_14

            self.has_physical_brightness = True
            self.has_brightness = True
            self.has_color_temp = True
            self.has_color = True
            _LOGGER.debug(
                "[%s] Configured as Type A lamp: power=%s, mode=%s, bright=%s (%s-%s), cct=%s (%s-%s), color=%s (%s)",
                self.device_id, self.dp_power, self.dp_mode, self.dp_brightness,
                self.brightness_min, self.brightness_max, self.dp_color_temp,
                self.color_temp_min, self.color_temp_max, self.dp_color, self.color_type
            )

        elif is_dual_fixture and DP_MAIN_POWER in dps:
            # Dual-source fixture: DP 101 is main light switch, DP 20 is master hardware switch
            self.dp_power = DP_MAIN_POWER
            self.dp_master_power = DP_MODERN_POWER if DP_MODERN_POWER in dps else None
            self.dp_mode = None if self.disabled_dp_mode else (self.custom_dp_mode or (DP_MODERN_MODE if DP_MODERN_MODE in dps else None))
            self.dp_brightness = None if self.disabled_dp_brightness else (self.custom_dp_brightness or (DP_MODERN_BRIGHTNESS if DP_MODERN_BRIGHTNESS in dps else None))
            self.dp_color_temp = None if self.disabled_dp_color_temp else (self.custom_dp_color_temp or (DP_MODERN_COLOR_TEMP if DP_MODERN_COLOR_TEMP in dps else None))
            self.dp_color = None if self.disabled_dp_color else (self.custom_dp_color or (DP_MODERN_COLOR if DP_MODERN_COLOR in dps else None))
            self.has_physical_brightness = bool(self.dp_brightness)
            self.has_brightness = bool(self.dp_brightness or (self.dp_color and self.color_type != COLOR_TYPE_RGB_HEX_6))
            self.has_color_temp = bool(self.dp_color_temp)
            self.has_color = bool(self.dp_color)

        else:
            # Modern Type B lamp (DP 20-25)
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

            if has_reported_light_dps:
                # Device already reported its feature DPs: do NOT synthesize absent DPs (e.g. DP 22/23 on RGB-only wall washers)
                self.has_physical_brightness = bool(self.dp_brightness)
                self.has_brightness = bool(self.dp_brightness)
                self.has_color_temp = bool(self.dp_color_temp)
                self.has_color = bool(self.dp_color)
            else:
                # Standby / minimal status fallback (e.g. only DP 20 reported so far)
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
            _LOGGER.debug(
                "[%s] Configured as Type B lamp: power=%s, mode=%s, bright=%s (%s-%s), cct=%s (%s-%s), color=%s (%s)",
                self.device_id, self.dp_power, self.dp_mode, self.dp_brightness,
                self.brightness_min, self.brightness_max, self.dp_color_temp,
                self.color_temp_min, self.color_temp_max, self.dp_color, self.color_type
            )

        # If lamp has color (HSV) but no separate white brightness DP (e.g. floor lamps where brightness is in DP 24),
        # brightness is supported through the HSV color value
        if not self.has_brightness and self.has_color and self.color_type != COLOR_TYPE_RGB_HEX_6:
            self.has_brightness = True

        # 3. Auxiliary / Secondary light detection (e.g. Sockel / Base / Aux light)
        if self.custom_dp_aux_power or DP_AUX_POWER in dps:
            self.has_aux_light = True
            self.dp_aux_power = self.custom_dp_aux_power or DP_AUX_POWER
            self.dp_aux_brightness = self.custom_dp_aux_brightness or DP_AUX_BRIGHTNESS
            self.dp_aux_color = self.custom_dp_aux_color or DP_AUX_COLOR
            self.dp_aux_mode = self.custom_dp_aux_mode or DP_AUX_MODE
            self.dp_aux_color_temp = self.custom_dp_aux_color_temp or DP_AUX_COLOR_TEMP

            self.has_aux_brightness = bool(
                self.custom_dp_aux_brightness
                or (self.dp_aux_brightness and self.dp_aux_brightness in dps)
                or DP_AUX_BRIGHTNESS in dps
                or True
            )
            self.has_aux_color = bool(
                self.custom_dp_color
                or (self.dp_aux_color and self.dp_aux_color in dps)
                or DP_AUX_COLOR in dps
                or True
            )
            self.has_aux_color_temp = bool(
                self.custom_dp_aux_color_temp
                or (self.dp_aux_color_temp and self.dp_aux_color_temp in dps)
                or DP_AUX_COLOR_TEMP in dps
            )

            if not self.has_aux_brightness and self.has_aux_color:
                self.has_aux_brightness = True

            _LOGGER.info(
                "Tuya lamp (%s): Detected auxiliary light (Sockel/Base) -> Power=%s, Bright=%s (has=%s), Color=%s (has=%s), Mode=%s",
                self.device_id,
                self.dp_aux_power,
                self.dp_aux_brightness,
                self.has_aux_brightness,
                self.dp_aux_color,
                self.has_aux_color,
                self.dp_aux_mode,
            )

        _LOGGER.info(
            "Tuya lamp (%s) configured: Power=%s (master=%s), Bright=%s (min=%s, max=%s, has=%s), Temp=%s (min=%s, max=%s, rev=%s, has=%s), Color=%s (type=%s, has=%s), AuxLight=%s",
            self.device_id,
            self.dp_power,
            self.dp_master_power,
            self.dp_brightness,
            self.brightness_min,
            self.brightness_max,
            self.has_brightness,
            self.dp_color_temp,
            self.color_temp_min,
            self.color_temp_max,
            self.color_temp_reverse,
            self.has_color_temp,
            self.dp_color,
            self.color_type,
            self.has_color,
            self.has_aux_light,
        )
        self._initialized = True

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch latest state from the bulb."""
        if (self._flush_in_progress or self._pending_dps) and self._initialized and self.data:
            return self.data

        async with self._lock:
            if self._pending_dps and self._initialized and self.data:
                return self.data

            try:
                data = await self.hass.async_add_executor_job(self._sync_fetch_status)
            except Exception as err:
                if self._device is not None:
                    try:
                        self._device.close()
                    except Exception:
                        pass
                    self._device = None
                raise UpdateFailed(f"Error communicating with Tuya lamp ({self.host}): {err}") from err

            raw_dps = data.get("dps", {})
            if isinstance(raw_dps, dict):
                raw_norm = {str(k): v for k, v in raw_dps.items()}
                # Preserve previously confirmed DPs if new response is a delta or partial status
                # (essential for Type A legacy lamps which only report DP 1 in standby),
                # without keeping unconfirmed optimistic DPs.
                self._confirmed_dps.update(raw_norm)
                merged_dps = dict(self._confirmed_dps)
                if self._pending_dps:
                    merged_dps.update(self._pending_dps)
                data["dps"] = merged_dps

                new_keys = set(raw_norm.keys()) - self._known_dp_keys
                if not self._initialized or new_keys or (DP_AUX_POWER in merged_dps and not self.has_aux_light):
                    self._known_dp_keys.update(raw_norm.keys())
                    self._detect_datapoint_layout(merged_dps)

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
            # Stale connection recovery: close and retry once with fresh connection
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

        # Apply optimistic update immediately so concurrent calls (e.g. rapid slider drags)
        # observe the latest target color/brightness when constructing subsequent payloads.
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
                    _LOGGER.error("Failed to send command to Tuya lamp (%s): %s", self.host, err)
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

    def close(self) -> None:
        """Close socket connection and cleanup resources."""
        if self._device is not None:
            try:
                self._device.close()
            except Exception as err:
                _LOGGER.debug("Error while closing TinyTuya device: %s", err)
            self._device = None
