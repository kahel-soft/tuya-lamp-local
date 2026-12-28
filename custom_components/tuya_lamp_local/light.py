"""Home Assistant Light platform for Tuya Local Lamp."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_EFFECT,
    ATTR_HS_COLOR,
    ATTR_RGB_COLOR,
    ATTR_TRANSITION,
    ATTR_WHITE,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
try:
    from homeassistant.components.light import EFFECT_OFF
except ImportError:
    EFFECT_OFF = "off"
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    AMBIENT_MODES,
    AMBIENT_MODE_ID_TO_NAME,
    AURORA_MODES,
    AURORA_MODE_ID_TO_NAME,
    COLOR_TYPE_RGBHSV_HEX_14,
    COLOR_TYPE_RGB_HEX_6,
    DOMAIN,
    EFFECT_CUSTOM,
    EFFECT_MUSIC,
    MODE_COLOUR,
    MODE_MUSIC,
    MODE_SCENE,
    MODE_WHITE,
    SCENE_LIST_RGBW_1000,
    SCENE_LIST_RGBW_255,
    SCENE_LIST_RGB_1000,
    encode_hs_color,
    ha_brightness_to_tuya,
    ha_hs_to_rgb,
    ha_hs_to_tuya_hex,
    ha_hs_to_tuya_hex_14,
    ha_kelvin_to_hs,
    ha_kelvin_to_tuya,
    ha_rgb_to_hs,
    ha_rgb_to_tuya_hex,
    safe_int,
    to_bool,
    tuya_brightness_to_ha,
    tuya_hex_14_to_ha_hs,
    tuya_hex_to_ha_hs,
    tuya_hex_to_ha_rgb,
    tuya_to_ha_kelvin,
)
from .coordinator import TuyaLampCoordinator

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Tuya Local Lamp light platform."""
    coordinator: TuyaLampCoordinator = hass.data[DOMAIN][entry.entry_id]

    ent_reg = er.async_get(hass)
    old_light_uid = f"{coordinator.device_id}_light"
    old_entity_id = ent_reg.async_get_entity_id("light", DOMAIN, old_light_uid)

    # If the device is classified as a socket/switch, do not create light entities
    if not coordinator.is_light:
        if old_entity_id:
            _LOGGER.info(
                "Device %s is recognized as a socket/switch (%s). Removing legacy light entity %s",
                coordinator.device_id,
                coordinator.category or "switch",
                old_entity_id,
            )
            ent_reg.async_remove(old_entity_id)
        return

    known_unique_ids: set[str] = set()

    def _check_and_add_entities() -> None:
        """Inspect coordinator data and add newly discovered light entities."""
        new_entities: list[LightEntity] = []

        # 1. Main light entity (or White channel on 3-channel Aurora floor lamps)
        main_uid = f"{coordinator.device_id}_light"
        if main_uid not in known_unique_ids:
            known_unique_ids.add(main_uid)
            new_entities.append(TuyaLocalLight(coordinator, entry))

        # 2. 3-Channel Aurora Smart Floor Lamp: Ambient + Aurora entities (clean up any stale _aux)
        if coordinator.is_aurora_lamp:
            stale_aux_id = ent_reg.async_get_entity_id(
                "light", DOMAIN, f"{coordinator.device_id}_aux"
            )
            if stale_aux_id:
                _LOGGER.info(
                    "Device %s is a 3-channel Aurora lamp; removing stale aux entity %s",
                    coordinator.device_id,
                    stale_aux_id,
                )
                ent_reg.async_remove(stale_aux_id)

            ambient_uid = f"{coordinator.device_id}_ambient"
            if ambient_uid not in known_unique_ids:
                known_unique_ids.add(ambient_uid)
                new_entities.append(TuyaLocalAuroraAmbientLight(coordinator, entry))

            aurora_uid = f"{coordinator.device_id}_aurora"
            if aurora_uid not in known_unique_ids:
                known_unique_ids.add(aurora_uid)
                new_entities.append(TuyaLocalAuroraEffectLight(coordinator, entry))

        # 3. Auxiliary / Secondary light entity (e.g. Sockel / Base on 2-channel floor lamps)
        elif coordinator.has_aux_light:
            aux_uid = f"{coordinator.device_id}_aux"
            if aux_uid not in known_unique_ids:
                known_unique_ids.add(aux_uid)
                new_entities.append(TuyaLocalAuxLight(coordinator, entry))

        if new_entities:
            async_add_entities(new_entities)

    # Initial registration
    _check_and_add_entities()

    # Listen to subsequent coordinator data updates to dynamically add newly discovered channels
    entry.async_on_unload(coordinator.async_add_listener(_check_and_add_entities))


class TuyaLocalLight(CoordinatorEntity[TuyaLampCoordinator], RestoreEntity, LightEntity):
    """Representation of the main Tuya Local Lamp."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:lightbulb-multiple"

    def __init__(self, coordinator: TuyaLampCoordinator, entry: ConfigEntry) -> None:
        """Initialize the main light."""
        super().__init__(coordinator)
        self.entry = entry
        self._restored_is_on: bool | None = None
        self._transition_task: asyncio.Task[None] | None = None
        self._attr_unique_id = f"{coordinator.device_id}_light"

        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.device_id)},
            name=entry.title or f"Tuya Lamp {coordinator.device_id[-6:]}",
            manufacturer="Tuya",
            model=f"Wi-Fi Smart Lamp (Protocol {coordinator.protocol_str})",
        )

    def _cancel_transition(self) -> None:
        """Cancel any active software fade transition."""
        if self._transition_task is not None and not self._transition_task.done():
            self._transition_task.cancel()
        self._transition_task = None

    async def async_will_remove_from_hass(self) -> None:
        """Cancel running transition when entity is unloaded."""
        self._cancel_transition()
        await super().async_will_remove_from_hass()

    async def async_added_to_hass(self) -> None:
        """Restore previous state until live device data arrives."""
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is not None:
            self._restored_is_on = last_state.state == STATE_ON

    @property
    def translation_key(self) -> str | None:
        """Use localized channel name on multi-channel fixtures; device name on single lights."""
        if self.coordinator.is_aurora_lamp:
            return "white_light"
        if self.coordinator.has_aux_light:
            return "main_light"
        return None

    @property
    def min_color_temp_kelvin(self) -> int:
        """Return minimum supported color temperature in Kelvin."""
        return self.coordinator.min_kelvin

    @property
    def max_color_temp_kelvin(self) -> int:
        """Return maximum supported color temperature in Kelvin."""
        return self.coordinator.max_kelvin

    @property
    def _dps(self) -> dict[str, Any]:
        """Convenience property for current DPS map."""
        if self.coordinator.data and "dps" in self.coordinator.data:
            return self.coordinator.data["dps"]
        return {}

    def _get_dp(self, dp_id: str | None, default: Any = None) -> Any:
        """Safely fetch DP value supporting string or int key."""
        if not dp_id or not self._dps:
            return default
        if dp_id in self._dps:
            return self._dps[dp_id]
        if str(dp_id).isdigit() and int(dp_id) in self._dps:
            return self._dps[int(dp_id)]
        return default

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Expose structured RGBIC capabilities and live segment/scene state for dashboard cards."""
        if not self.coordinator.has_rgbic:
            return None
        return {
            "tuya_device_id": self.coordinator.device_id,
            "rgbic_capabilities": {
                "paint_dp": self.coordinator.dp_paint,
                "scene_dp": self.coordinator.dp_dream_scene,
                "music_dp": self.coordinator.dp_music,
                "segment_count": self.coordinator.rgbic_segment_count,
                "pixel_count": self.coordinator.pixel_count,
                "color_order": self.coordinator.color_order,
                "paint_version": self.coordinator.rgbic_paint_version,
            },
            "rgbic_state": {
                "mode": self.coordinator.rgbic_mode,
                "gradient": self.coordinator.rgbic_gradient,
                "active_scene_id": self.coordinator.rgbic_active_scene_id,
                "active_scene_colors": list(self.coordinator.rgbic_active_scene_colors),
                "segments": [
                    list(seg) if seg is not None else None
                    for seg in self.coordinator.rgbic_segments
                ],
            },
        }

    @property
    def is_on(self) -> bool:
        """Return True if the main light is on."""
        if not self._dps and self._restored_is_on is not None:
            return self._restored_is_on
        power_on = to_bool(self._get_dp(self.coordinator.dp_power, False))
        if self.coordinator.dp_master_power:
            master_on = to_bool(self._get_dp(self.coordinator.dp_master_power, True))
            return power_on and master_on
        return power_on

    def _scene_map(self) -> dict[str, str]:
        """Return matching Tuya scene presets for this lamp's protocol/range."""
        if self.coordinator.brightness_max <= 255:
            return SCENE_LIST_RGBW_255
        if not self.coordinator.has_physical_brightness:
            return SCENE_LIST_RGB_1000
        return SCENE_LIST_RGBW_1000

    @property
    def supported_features(self) -> LightEntityFeature:
        """Return supported light features (Effect/Scene and smooth software Transition)."""
        features = LightEntityFeature(0)
        if self.coordinator.dp_mode and (
            self.coordinator.dp_scene or self.coordinator.has_color
        ):
            features |= LightEntityFeature.EFFECT
        if self.coordinator.has_brightness or self.coordinator.has_color_temp:
            features |= LightEntityFeature.TRANSITION
        return features

    @property
    def effect_list(self) -> list[str] | None:
        """Return the list of available effects/scenes."""
        if not (self.supported_features & LightEntityFeature.EFFECT):
            return None
        effects = [EFFECT_OFF, *self._scene_map().keys(), EFFECT_MUSIC]
        return effects

    @property
    def effect(self) -> str | None:
        """Return the active effect/scene if the lamp is in scene or music mode."""
        if not (self.supported_features & LightEntityFeature.EFFECT):
            return None
        current_mode = str(self._get_dp(self.coordinator.dp_mode, "") or "")
        if current_mode == MODE_MUSIC:
            return EFFECT_MUSIC
        if current_mode.startswith(MODE_SCENE):
            scenes = self._scene_map()
            for name, payload_val in scenes.items():
                if payload_val == current_mode:
                    return name
            if self.coordinator.dp_scene:
                scene_val = str(self._get_dp(self.coordinator.dp_scene, "") or "")
                for name, payload_val in scenes.items():
                    if payload_val == scene_val:
                        return name
            return EFFECT_CUSTOM
        return EFFECT_OFF

    @property
    def supported_color_modes(self) -> set[ColorMode]:
        """Flag supported color modes based on detected/configured DPs."""
        modes: set[ColorMode] = set()

        if self.coordinator.has_color:
            if self.coordinator.color_type == COLOR_TYPE_RGB_HEX_6:
                modes.add(ColorMode.RGB)
            else:
                modes.add(ColorMode.HS)

            if self.coordinator.has_color_temp:
                modes.add(ColorMode.COLOR_TEMP)
            elif (
                self.coordinator.has_physical_brightness
                or (self.coordinator.dp_mode and self.coordinator.supports_white_mode)
            ):
                modes.add(ColorMode.WHITE)

        elif self.coordinator.has_color_temp:
            modes.add(ColorMode.COLOR_TEMP)

        if not modes:
            if self.coordinator.has_brightness:
                modes.add(ColorMode.BRIGHTNESS)
            else:
                modes.add(ColorMode.ONOFF)

        return modes

    @property
    def color_mode(self) -> ColorMode | None:
        """Return current operational color mode."""
        supported = self.supported_color_modes
        if not supported:
            return ColorMode.ONOFF

        current_tuya_mode = self._get_dp(self.coordinator.dp_mode, MODE_WHITE)

        if current_tuya_mode == MODE_COLOUR:
            if ColorMode.RGB in supported:
                return ColorMode.RGB
            if ColorMode.HS in supported:
                return ColorMode.HS

        if current_tuya_mode == MODE_WHITE:
            if ColorMode.COLOR_TEMP in supported and self._get_dp(self.coordinator.dp_color_temp) is not None:
                return ColorMode.COLOR_TEMP
            if ColorMode.WHITE in supported:
                return ColorMode.WHITE
            if ColorMode.BRIGHTNESS in supported:
                return ColorMode.BRIGHTNESS

        if ColorMode.COLOR_TEMP in supported and self._get_dp(self.coordinator.dp_color_temp) is not None:
            return ColorMode.COLOR_TEMP
        if ColorMode.WHITE in supported:
            return ColorMode.WHITE
        if ColorMode.HS in supported:
            return ColorMode.HS
        if ColorMode.RGB in supported:
            return ColorMode.RGB
        if ColorMode.BRIGHTNESS in supported:
            return ColorMode.BRIGHTNESS
        return ColorMode.ONOFF

    @property
    def brightness(self) -> int | None:
        """Return the current brightness (1-255)."""
        if not self.coordinator.has_brightness:
            return None

        current_tuya_mode = self._get_dp(self.coordinator.dp_mode, MODE_WHITE)

        # In white mode with physical brightness DP: read from brightness DP
        bright_num = safe_int(self._get_dp(self.coordinator.dp_brightness))
        if current_tuya_mode == MODE_WHITE and bright_num is not None:
            return tuya_brightness_to_ha(
                bright_num,
                min_tuya=self.coordinator.brightness_min,
                max_tuya=self.coordinator.brightness_max,
            )

        # In color mode or without separate brightness DP: read from HSV hex
        if (current_tuya_mode == MODE_COLOUR or bright_num is None) and self.coordinator.has_color and self.coordinator.color_type != COLOR_TYPE_RGB_HEX_6:
            hex_data = str(self._get_dp(self.coordinator.dp_color, ""))
            parsed = tuya_hex_to_ha_hs(hex_data)
            if parsed is not None:
                _, bright_ha = parsed
                return bright_ha

        if bright_num is None:
            return 255 if self.is_on else None
        return tuya_brightness_to_ha(
            bright_num,
            min_tuya=self.coordinator.brightness_min,
            max_tuya=self.coordinator.brightness_max,
        )

    @property
    def color_temp_kelvin(self) -> int | None:
        """Return the current color temperature in Kelvin."""
        if not self.coordinator.has_color_temp:
            return None

        val = safe_int(self._get_dp(self.coordinator.dp_color_temp))
        if val is None:
            return self.coordinator.min_kelvin if self.is_on else None
        return tuya_to_ha_kelvin(
            val,
            min_kelvin=self.coordinator.min_kelvin,
            max_kelvin=self.coordinator.max_kelvin,
            min_tuya=self.coordinator.color_temp_min,
            max_tuya=self.coordinator.color_temp_max,
            reverse=self.coordinator.color_temp_reverse,
        )

    @property
    def hs_color(self) -> tuple[float, float] | None:
        """Return the current HS color tuple."""
        if not self.coordinator.has_color:
            return None

        current_tuya_mode = self._get_dp(self.coordinator.dp_mode, MODE_WHITE)
        if current_tuya_mode == MODE_WHITE and ColorMode.WHITE in self.supported_color_modes:
            return None

        hex_data = str(self._get_dp(self.coordinator.dp_color, "")).strip()
        if not hex_data:
            return (0.0, 0.0) if (self.is_on and self.color_mode in (ColorMode.HS, ColorMode.RGB)) else None

        if self.coordinator.color_type == COLOR_TYPE_RGB_HEX_6:
            rgb = tuya_hex_to_ha_rgb(hex_data)
            if rgb is not None:
                return ha_rgb_to_hs(rgb)
            return None

        if self.coordinator.color_type == COLOR_TYPE_RGBHSV_HEX_14 or len(hex_data) == 14:
            parsed = tuya_hex_14_to_ha_hs(hex_data)
            if parsed is not None:
                hs, _ = parsed
                return hs
            return None

        parsed = tuya_hex_to_ha_hs(hex_data)
        if parsed is not None:
            hs, _ = parsed
            return hs
        return None

    @property
    def rgb_color(self) -> tuple[int, int, int] | None:
        """Return the current RGB color tuple."""
        if not self.coordinator.has_color:
            return None

        current_tuya_mode = self._get_dp(self.coordinator.dp_mode, MODE_WHITE)
        if current_tuya_mode == MODE_WHITE and ColorMode.WHITE in self.supported_color_modes:
            return None

        hex_data = str(self._get_dp(self.coordinator.dp_color, "")).strip()
        if hex_data and (self.coordinator.color_type in (COLOR_TYPE_RGB_HEX_6, COLOR_TYPE_RGBHSV_HEX_14) or len(hex_data) == 14):
            return tuya_hex_to_ha_rgb(hex_data)

        if self.hs_color is not None:
            return ha_hs_to_rgb(self.hs_color, brightness_ha=self.brightness or 255)

        return None

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the main lamp on with requested parameters (supports smooth transition)."""
        self._cancel_transition()
        transition = kwargs.pop(ATTR_TRANSITION, None)
        if (
            transition is not None
            and float(transition) > 0.4
            and (ATTR_BRIGHTNESS in kwargs or ATTR_COLOR_TEMP_KELVIN in kwargs)
            and ATTR_EFFECT not in kwargs
        ):
            duration = min(float(transition), 300.0)
            steps = max(2, min(20, int(round(duration * 2.5))))
            interval = duration / steps
            start_bright = self.brightness if self.is_on else 1
            if start_bright is None:
                start_bright = 1
            target_bright = kwargs.get(ATTR_BRIGHTNESS)
            start_kelvin = self.color_temp_kelvin or self.coordinator.min_kelvin
            target_kelvin = kwargs.get(ATTR_COLOR_TEMP_KELVIN)
            base_kwargs = {
                k: v
                for k, v in kwargs.items()
                if k not in (ATTR_BRIGHTNESS, ATTR_COLOR_TEMP_KELVIN)
            }

            async def _fade() -> None:
                try:
                    for idx in range(1, steps + 1):
                        ratio = idx / steps
                        step_kw = dict(base_kwargs) if idx == 1 else {}
                        if target_bright is not None:
                            step_kw[ATTR_BRIGHTNESS] = max(
                                1,
                                min(255, int(round(start_bright + (target_bright - start_bright) * ratio))),
                            )
                        if target_kelvin is not None:
                            step_kw[ATTR_COLOR_TEMP_KELVIN] = int(
                                round(start_kelvin + (target_kelvin - start_kelvin) * ratio)
                            )
                        await self._async_apply_turn_on(**step_kw)
                        if idx < steps:
                            await asyncio.sleep(interval)
                except asyncio.CancelledError:
                    return

            self._transition_task = asyncio.create_task(_fade())
            return

        await self._async_apply_turn_on(**kwargs)

    async def _async_apply_turn_on(self, **kwargs: Any) -> None:
        """Construct and transmit the DP payload for turning the main lamp on."""
        payload: dict[str, Any] = {
            self.coordinator.dp_power: True
        }
        if self.coordinator.dp_master_power:
            payload[self.coordinator.dp_master_power] = True

        has_physical_bright_dp = bool(
            self.coordinator.dp_brightness
            and (
                self._get_dp(self.coordinator.dp_brightness) is not None
                or self.coordinator.custom_dp_brightness
                or self.coordinator.has_physical_brightness
            )
        )

        # Handle Effect / Scene / Music mode
        if ATTR_EFFECT in kwargs and self.coordinator.dp_mode:
            req_effect = str(kwargs[ATTR_EFFECT])
            if req_effect == EFFECT_OFF:
                payload[self.coordinator.dp_mode] = (
                    MODE_WHITE
                    if (self.coordinator.has_physical_brightness or self.coordinator.supports_white_mode)
                    else MODE_COLOUR
                )
            elif req_effect == EFFECT_MUSIC:
                payload[self.coordinator.dp_mode] = MODE_MUSIC
            else:
                scene_val = self._scene_map().get(req_effect)
                if scene_val is not None:
                    if scene_val.startswith(MODE_SCENE):
                        payload[self.coordinator.dp_mode] = scene_val
                    else:
                        payload[self.coordinator.dp_mode] = MODE_SCENE
                        if self.coordinator.dp_scene:
                            payload[self.coordinator.dp_scene] = scene_val
                else:
                    payload[self.coordinator.dp_mode] = MODE_SCENE
                    if self.coordinator.dp_scene:
                        payload[self.coordinator.dp_scene] = req_effect

        # Handle Dedicated White Mode (ATTR_WHITE)
        elif ATTR_WHITE in kwargs:
            white_bright = kwargs[ATTR_WHITE]
            if has_physical_bright_dp:
                payload[self.coordinator.dp_brightness] = ha_brightness_to_tuya(
                    white_bright,
                    min_tuya=self.coordinator.brightness_min,
                    max_tuya=self.coordinator.brightness_max,
                )
                if self.coordinator.dp_mode:
                    payload[self.coordinator.dp_mode] = MODE_WHITE
            elif self.coordinator.has_color and self.coordinator.color_type != COLOR_TYPE_RGB_HEX_6:
                payload[self.coordinator.dp_color] = encode_hs_color(
                    (0.0, 0.0), brightness_ha=white_bright, color_type=self.coordinator.color_type
                )
                if self.coordinator.dp_mode:
                    payload[self.coordinator.dp_mode] = (
                        MODE_WHITE if self.coordinator.supports_white_mode else MODE_COLOUR
                    )
            elif self.coordinator.dp_mode:
                payload[self.coordinator.dp_mode] = MODE_WHITE

        # Handle Color (RGB)
        elif ATTR_RGB_COLOR in kwargs and self.coordinator.has_color:
            rgb = kwargs[ATTR_RGB_COLOR]
            bright = kwargs.get(ATTR_BRIGHTNESS, self.brightness or 255)
            # If user picks pure white (r == g == b) on color wheel
            if rgb[0] == rgb[1] == rgb[2] and ColorMode.WHITE in self.supported_color_modes:
                if has_physical_bright_dp:
                    payload[self.coordinator.dp_brightness] = ha_brightness_to_tuya(
                        bright,
                        min_tuya=self.coordinator.brightness_min,
                        max_tuya=self.coordinator.brightness_max,
                    )
                else:
                    payload[self.coordinator.dp_color] = encode_hs_color(
                        (0.0, 0.0), brightness_ha=bright, color_type=self.coordinator.color_type
                    )
                if self.coordinator.dp_mode:
                    payload[self.coordinator.dp_mode] = MODE_WHITE
            else:
                if self.coordinator.color_type == COLOR_TYPE_RGB_HEX_6:
                    hex_str = ha_rgb_to_tuya_hex(rgb)
                else:
                    hex_str = encode_hs_color(
                        ha_rgb_to_hs(rgb), brightness_ha=bright, color_type=self.coordinator.color_type
                    )
                payload[self.coordinator.dp_color] = hex_str
                if self.coordinator.dp_mode:
                    payload[self.coordinator.dp_mode] = MODE_COLOUR

        # Handle Color (HS)
        elif ATTR_HS_COLOR in kwargs and self.coordinator.has_color:
            hs = kwargs[ATTR_HS_COLOR]
            bright = kwargs.get(ATTR_BRIGHTNESS, self.brightness or 255)
            # If user picks pure white (saturation == 0) on color wheel
            if hs[1] == 0 and ColorMode.WHITE in self.supported_color_modes:
                if has_physical_bright_dp:
                    payload[self.coordinator.dp_brightness] = ha_brightness_to_tuya(
                        bright,
                        min_tuya=self.coordinator.brightness_min,
                        max_tuya=self.coordinator.brightness_max,
                    )
                else:
                    payload[self.coordinator.dp_color] = encode_hs_color(
                        (0.0, 0.0), brightness_ha=bright, color_type=self.coordinator.color_type
                    )
                if self.coordinator.dp_mode:
                    payload[self.coordinator.dp_mode] = MODE_WHITE
            else:
                payload[self.coordinator.dp_color] = encode_hs_color(
                    hs, brightness_ha=bright, color_type=self.coordinator.color_type
                )
                if self.coordinator.dp_mode:
                    payload[self.coordinator.dp_mode] = MODE_COLOUR

        # Handle Color Temperature (Kelvin)
        elif ATTR_COLOR_TEMP_KELVIN in kwargs and self.coordinator.has_color_temp and self.coordinator.dp_color_temp:
            kelvin = kwargs[ATTR_COLOR_TEMP_KELVIN]
            tuya_temp = ha_kelvin_to_tuya(
                kelvin,
                min_kelvin=self.coordinator.min_kelvin,
                max_kelvin=self.coordinator.max_kelvin,
                min_tuya=self.coordinator.color_temp_min,
                max_tuya=self.coordinator.color_temp_max,
                reverse=self.coordinator.color_temp_reverse,
            )
            payload[self.coordinator.dp_color_temp] = tuya_temp
            if self.coordinator.dp_mode:
                payload[self.coordinator.dp_mode] = MODE_WHITE

            if ATTR_BRIGHTNESS in kwargs and has_physical_bright_dp:
                bright = kwargs[ATTR_BRIGHTNESS]
                payload[self.coordinator.dp_brightness] = ha_brightness_to_tuya(
                    bright,
                    min_tuya=self.coordinator.brightness_min,
                    max_tuya=self.coordinator.brightness_max,
                )

        # Fallback: Color Temperature requested on an RGB-only lamp without DP 23
        elif ATTR_COLOR_TEMP_KELVIN in kwargs and self.coordinator.has_color and self.coordinator.dp_color:
            hs = ha_kelvin_to_hs(kwargs[ATTR_COLOR_TEMP_KELVIN])
            bright = kwargs.get(ATTR_BRIGHTNESS, self.brightness or 255)
            payload[self.coordinator.dp_color] = encode_hs_color(
                hs, brightness_ha=bright, color_type=self.coordinator.color_type
            )
            if self.coordinator.dp_mode:
                payload[self.coordinator.dp_mode] = MODE_COLOUR

        # Handle Brightness only
        elif ATTR_BRIGHTNESS in kwargs:
            bright = kwargs[ATTR_BRIGHTNESS]
            current_tuya_mode = self._get_dp(self.coordinator.dp_mode, MODE_WHITE)

            if current_tuya_mode == MODE_COLOUR and self.coordinator.has_color and self.coordinator.color_type != COLOR_TYPE_RGB_HEX_6:
                active_hs = self.hs_color or (0.0, 0.0)
                payload[self.coordinator.dp_color] = encode_hs_color(
                    active_hs, brightness_ha=bright, color_type=self.coordinator.color_type
                )
                if self.coordinator.dp_mode:
                    payload[self.coordinator.dp_mode] = MODE_COLOUR
            elif has_physical_bright_dp:
                payload[self.coordinator.dp_brightness] = ha_brightness_to_tuya(
                    bright,
                    min_tuya=self.coordinator.brightness_min,
                    max_tuya=self.coordinator.brightness_max,
                )
                if self.coordinator.dp_mode:
                    payload[self.coordinator.dp_mode] = MODE_WHITE
            elif self.coordinator.has_color and self.coordinator.color_type != COLOR_TYPE_RGB_HEX_6:
                active_hs = self.hs_color or (0.0, 0.0)
                payload[self.coordinator.dp_color] = encode_hs_color(
                    active_hs, brightness_ha=bright, color_type=self.coordinator.color_type
                )
                if self.coordinator.dp_mode and not self.coordinator.supports_white_mode:
                    payload[self.coordinator.dp_mode] = MODE_COLOUR

        await self.coordinator.async_send_dps(payload)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the main lamp off (supports smooth fade-out transition)."""
        self._cancel_transition()
        transition = kwargs.get(ATTR_TRANSITION)
        if transition is not None and float(transition) > 0.4 and self.is_on and self.coordinator.has_brightness:
            duration = min(float(transition), 300.0)
            steps = max(2, min(15, int(round(duration * 2.5))))
            interval = duration / steps
            start_bright = self.brightness or 255

            async def _fade_off() -> None:
                try:
                    for idx in range(1, steps):
                        ratio = 1.0 - (idx / steps)
                        b_val = max(1, int(round(start_bright * ratio)))
                        await self._async_apply_turn_on(brightness=b_val)
                        await asyncio.sleep(interval)
                    payload: dict[str, Any] = {self.coordinator.dp_power: False}
                    if self.coordinator.dp_master_power:
                        if self.coordinator.is_aurora_lamp:
                            aurora_on = to_bool(self._get_dp(self.coordinator.dp_aurora_power, False))
                            ambient_on = to_bool(self._get_dp(self.coordinator.dp_ambient_power, False))
                            if not aurora_on and not ambient_on:
                                payload[self.coordinator.dp_master_power] = False
                        elif self.coordinator.has_aux_light:
                            aux_is_on = to_bool(self._get_dp(self.coordinator.dp_aux_power, False))
                            if not aux_is_on:
                                payload[self.coordinator.dp_master_power] = False
                    await self.coordinator.async_send_dps(payload)
                except asyncio.CancelledError:
                    return

            self._transition_task = asyncio.create_task(_fade_off())
            return

        payload: dict[str, Any] = {self.coordinator.dp_power: False}
        if self.coordinator.dp_master_power:
            if self.coordinator.is_aurora_lamp:
                aurora_on = to_bool(self._get_dp(self.coordinator.dp_aurora_power, False))
                ambient_on = to_bool(self._get_dp(self.coordinator.dp_ambient_power, False))
                if not aurora_on and not ambient_on:
                    payload[self.coordinator.dp_master_power] = False
            elif self.coordinator.has_aux_light:
                aux_is_on = to_bool(self._get_dp(self.coordinator.dp_aux_power, False))
                if not aux_is_on:
                    payload[self.coordinator.dp_master_power] = False
        await self.coordinator.async_send_dps(payload)


class TuyaLocalAuxLight(CoordinatorEntity[TuyaLampCoordinator], RestoreEntity, LightEntity):
    """Representation of an auxiliary Tuya Local Lamp light (Sockel / Base / Secondary light)."""

    _attr_has_entity_name = True
    _attr_translation_key = "aux_light"
    _attr_icon = "mdi:floor-lamp"

    def __init__(self, coordinator: TuyaLampCoordinator, entry: ConfigEntry) -> None:
        """Initialize the auxiliary light."""
        super().__init__(coordinator)
        self.entry = entry
        self._restored_is_on: bool | None = None
        self._transition_task: asyncio.Task[None] | None = None
        self._attr_unique_id = f"{coordinator.device_id}_aux"

        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.device_id)},
            name=entry.title or f"Tuya Lamp {coordinator.device_id[-6:]}",
            manufacturer="Tuya",
            model=f"Wi-Fi Smart Lamp (Protocol {coordinator.protocol_str})",
        )

    def _cancel_transition(self) -> None:
        """Cancel any active software fade transition."""
        if self._transition_task is not None and not self._transition_task.done():
            self._transition_task.cancel()
        self._transition_task = None

    async def async_will_remove_from_hass(self) -> None:
        """Cancel running transition when entity is unloaded."""
        self._cancel_transition()
        await super().async_will_remove_from_hass()

    async def async_added_to_hass(self) -> None:
        """Restore previous state until live device data arrives."""
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is not None:
            self._restored_is_on = last_state.state == STATE_ON

    @property
    def _dps(self) -> dict[str, Any]:
        """Convenience property for current DPS map."""
        if self.coordinator.data and "dps" in self.coordinator.data:
            return self.coordinator.data["dps"]
        return {}

    def _get_dp(self, dp_id: str | None, default: Any = None) -> Any:
        """Safely fetch DP value supporting string or int key."""
        if not dp_id or not self._dps:
            return default
        if dp_id in self._dps:
            return self._dps[dp_id]
        if str(dp_id).isdigit() and int(dp_id) in self._dps:
            return self._dps[int(dp_id)]
        return default

    @property
    def min_color_temp_kelvin(self) -> int:
        """Return minimum supported color temperature in Kelvin."""
        return self.coordinator.min_kelvin

    @property
    def max_color_temp_kelvin(self) -> int:
        """Return maximum supported color temperature in Kelvin."""
        return self.coordinator.max_kelvin

    @property
    def color_temp_kelvin(self) -> int | None:
        """Return current color temperature in Kelvin of the auxiliary light."""
        if not self.coordinator.has_aux_color_temp:
            return None

        val = safe_int(self._get_dp(self.coordinator.dp_aux_color_temp))
        if val is None:
            return None
        return tuya_to_ha_kelvin(
            val,
            min_kelvin=self.coordinator.min_kelvin,
            max_kelvin=self.coordinator.max_kelvin,
            min_tuya=self.coordinator.color_temp_min,
            max_tuya=self.coordinator.color_temp_max,
            reverse=self.coordinator.color_temp_reverse,
        )

    @property
    def is_on(self) -> bool:
        """Return True if the auxiliary light is on."""
        if not self._dps and self._restored_is_on is not None:
            return self._restored_is_on
        aux_on = to_bool(self._get_dp(self.coordinator.dp_aux_power, False))
        if self.coordinator.dp_master_power:
            master_on = to_bool(self._get_dp(self.coordinator.dp_master_power, True))
            return aux_on and master_on
        return aux_on

    @property
    def supported_features(self) -> LightEntityFeature:
        """Return supported features for the auxiliary light."""
        features = LightEntityFeature(0)
        if self.coordinator.dp_aux_mode and (
            self.coordinator.dp_aux_scene or self.coordinator.has_aux_color
        ):
            features |= LightEntityFeature.EFFECT
        if self.coordinator.has_aux_brightness or self.coordinator.has_aux_color_temp:
            features |= LightEntityFeature.TRANSITION
        return features

    @property
    def effect_list(self) -> list[str] | None:
        """Return available scenes/effects for the auxiliary light."""
        if not (self.supported_features & LightEntityFeature.EFFECT):
            return None
        scenes = SCENE_LIST_RGBW_1000 if self.coordinator.has_aux_brightness else SCENE_LIST_RGB_1000
        return [EFFECT_OFF, *scenes.keys(), EFFECT_MUSIC]

    @property
    def effect(self) -> str | None:
        """Return active scene/effect of the auxiliary light."""
        if not (self.supported_features & LightEntityFeature.EFFECT):
            return None
        current_mode = str(self._get_dp(self.coordinator.dp_aux_mode, "") or "")
        if current_mode == MODE_MUSIC:
            return EFFECT_MUSIC
        if current_mode.startswith(MODE_SCENE):
            scenes = SCENE_LIST_RGBW_1000 if self.coordinator.has_aux_brightness else SCENE_LIST_RGB_1000
            if self.coordinator.dp_aux_scene:
                scene_val = str(self._get_dp(self.coordinator.dp_aux_scene, "") or "")
                for name, payload_val in scenes.items():
                    if payload_val == scene_val:
                        return name
            return EFFECT_CUSTOM
        return EFFECT_OFF

    @property
    def supported_color_modes(self) -> set[ColorMode]:
        """Flag supported color modes based on detected aux DPs."""
        modes: set[ColorMode] = set()

        if self.coordinator.has_aux_color:
            if self.coordinator.color_type == COLOR_TYPE_RGB_HEX_6:
                modes.add(ColorMode.RGB)
            else:
                modes.add(ColorMode.HS)

            if self.coordinator.has_aux_color_temp:
                modes.add(ColorMode.COLOR_TEMP)
            elif self.coordinator.has_aux_brightness or self.coordinator.dp_aux_mode:
                modes.add(ColorMode.WHITE)

        elif self.coordinator.has_aux_color_temp:
            modes.add(ColorMode.COLOR_TEMP)

        if not modes:
            if self.coordinator.has_aux_brightness:
                modes.add(ColorMode.BRIGHTNESS)
            else:
                modes.add(ColorMode.ONOFF)

        return modes

    @property
    def color_mode(self) -> ColorMode | None:
        """Return current operational color mode."""
        supported = self.supported_color_modes
        if not supported:
            return ColorMode.ONOFF

        current_mode = self._get_dp(self.coordinator.dp_aux_mode, MODE_WHITE)

        if current_mode == MODE_COLOUR:
            if ColorMode.RGB in supported:
                return ColorMode.RGB
            if ColorMode.HS in supported:
                return ColorMode.HS

        if current_mode == MODE_WHITE:
            if ColorMode.COLOR_TEMP in supported and self._get_dp(self.coordinator.dp_aux_color_temp) is not None:
                return ColorMode.COLOR_TEMP
            if ColorMode.WHITE in supported:
                return ColorMode.WHITE
            if ColorMode.BRIGHTNESS in supported:
                return ColorMode.BRIGHTNESS

        if ColorMode.COLOR_TEMP in supported and self._get_dp(self.coordinator.dp_aux_color_temp) is not None:
            return ColorMode.COLOR_TEMP
        if ColorMode.WHITE in supported:
            return ColorMode.WHITE
        if ColorMode.HS in supported:
            return ColorMode.HS
        if ColorMode.RGB in supported:
            return ColorMode.RGB
        if ColorMode.BRIGHTNESS in supported:
            return ColorMode.BRIGHTNESS

        return ColorMode.ONOFF

    @property
    def brightness(self) -> int | None:
        """Return the current brightness of the auxiliary light (1-255)."""
        if not self.coordinator.has_aux_brightness and not self.coordinator.has_aux_color:
            return None

        current_mode = self._get_dp(self.coordinator.dp_aux_mode, MODE_WHITE)

        # In white mode: read from aux_brightness if present
        aux_bright_num = safe_int(self._get_dp(self.coordinator.dp_aux_brightness))
        if current_mode == MODE_WHITE and aux_bright_num is not None:
            return tuya_brightness_to_ha(
                aux_bright_num,
                min_tuya=self.coordinator.aux_brightness_min,
                max_tuya=self.coordinator.aux_brightness_max,
            )

        # In color mode with HSV hex, brightness is encoded in the V component.
        # Also use HSV value if no separate white brightness DP is available.
        if (current_mode == MODE_COLOUR or aux_bright_num is None) and self.coordinator.has_aux_color and self.coordinator.color_type != COLOR_TYPE_RGB_HEX_6:
            hex_data = str(self._get_dp(self.coordinator.dp_aux_color, ""))
            parsed = tuya_hex_to_ha_hs(hex_data)
            if parsed is not None:
                _, bright_ha = parsed
                return bright_ha

        if aux_bright_num is None:
            return 255 if self.is_on else None
        return tuya_brightness_to_ha(
            aux_bright_num,
            min_tuya=self.coordinator.aux_brightness_min,
            max_tuya=self.coordinator.aux_brightness_max,
        )

    @property
    def hs_color(self) -> tuple[float, float] | None:
        """Return the current HS color tuple of the auxiliary light."""
        if not self.coordinator.has_aux_color:
            return None

        current_mode = self._get_dp(self.coordinator.dp_aux_mode, MODE_WHITE)
        if current_mode == MODE_WHITE and ColorMode.WHITE in self.supported_color_modes:
            return None

        hex_data = str(self._get_dp(self.coordinator.dp_aux_color, "")).strip()
        if not hex_data:
            return (0.0, 0.0) if (self.is_on and self.color_mode in (ColorMode.HS, ColorMode.RGB)) else None

        if self.coordinator.color_type == COLOR_TYPE_RGB_HEX_6:
            rgb = tuya_hex_to_ha_rgb(hex_data)
            if rgb is not None:
                return ha_rgb_to_hs(rgb)
            return None

        if self.coordinator.color_type == COLOR_TYPE_RGBHSV_HEX_14 or len(hex_data) == 14:
            parsed = tuya_hex_14_to_ha_hs(hex_data)
            if parsed is not None:
                hs, _ = parsed
                return hs
            return None

        parsed = tuya_hex_to_ha_hs(hex_data)
        if parsed is not None:
            hs, _ = parsed
            return hs
        return None

    @property
    def rgb_color(self) -> tuple[int, int, int] | None:
        """Return the current RGB color tuple of the auxiliary light."""
        if not self.coordinator.has_aux_color:
            return None

        current_mode = self._get_dp(self.coordinator.dp_aux_mode, MODE_WHITE)
        if current_mode == MODE_WHITE and ColorMode.WHITE in self.supported_color_modes:
            return None

        hex_data = str(self._get_dp(self.coordinator.dp_aux_color, "")).strip()
        if hex_data and (self.coordinator.color_type in (COLOR_TYPE_RGB_HEX_6, COLOR_TYPE_RGBHSV_HEX_14) or len(hex_data) == 14):
            return tuya_hex_to_ha_rgb(hex_data)

        if self.hs_color is not None:
            return ha_hs_to_rgb(self.hs_color, brightness_ha=self.brightness or 255)

        return None

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the auxiliary light on with requested parameters (supports smooth transition)."""
        self._cancel_transition()
        transition = kwargs.pop(ATTR_TRANSITION, None)
        if (
            transition is not None
            and float(transition) > 0.4
            and (ATTR_BRIGHTNESS in kwargs or ATTR_COLOR_TEMP_KELVIN in kwargs)
            and ATTR_EFFECT not in kwargs
        ):
            duration = min(float(transition), 300.0)
            steps = max(2, min(20, int(round(duration * 2.5))))
            interval = duration / steps
            start_bright = self.brightness if self.is_on else 1
            if start_bright is None:
                start_bright = 1
            target_bright = kwargs.get(ATTR_BRIGHTNESS)
            start_kelvin = self.color_temp_kelvin or self.coordinator.min_kelvin
            target_kelvin = kwargs.get(ATTR_COLOR_TEMP_KELVIN)
            base_kwargs = {
                k: v
                for k, v in kwargs.items()
                if k not in (ATTR_BRIGHTNESS, ATTR_COLOR_TEMP_KELVIN)
            }

            async def _fade() -> None:
                try:
                    for idx in range(1, steps + 1):
                        ratio = idx / steps
                        step_kw = dict(base_kwargs) if idx == 1 else {}
                        if target_bright is not None:
                            step_kw[ATTR_BRIGHTNESS] = max(
                                1,
                                min(255, int(round(start_bright + (target_bright - start_bright) * ratio))),
                            )
                        if target_kelvin is not None:
                            step_kw[ATTR_COLOR_TEMP_KELVIN] = int(
                                round(start_kelvin + (target_kelvin - start_kelvin) * ratio)
                            )
                        await self._async_apply_turn_on(**step_kw)
                        if idx < steps:
                            await asyncio.sleep(interval)
                except asyncio.CancelledError:
                    return

            self._transition_task = asyncio.create_task(_fade())
            return

        await self._async_apply_turn_on(**kwargs)

    async def _async_apply_turn_on(self, **kwargs: Any) -> None:
        """Construct and transmit the DP payload for turning the auxiliary light on."""
        payload: dict[str, Any] = {
            self.coordinator.dp_aux_power: True
        }
        if self.coordinator.dp_master_power:
            payload[self.coordinator.dp_master_power] = True

        # Handle Effect / Scene / Music mode
        if ATTR_EFFECT in kwargs and self.coordinator.dp_aux_mode:
            req_effect = str(kwargs[ATTR_EFFECT])
            scenes = SCENE_LIST_RGBW_1000 if self.coordinator.has_aux_brightness else SCENE_LIST_RGB_1000
            if req_effect == EFFECT_OFF:
                payload[self.coordinator.dp_aux_mode] = MODE_WHITE if self.coordinator.has_aux_brightness else MODE_COLOUR
            elif req_effect == EFFECT_MUSIC:
                payload[self.coordinator.dp_aux_mode] = MODE_MUSIC
            else:
                scene_val = scenes.get(req_effect)
                payload[self.coordinator.dp_aux_mode] = MODE_SCENE
                if self.coordinator.dp_aux_scene:
                    payload[self.coordinator.dp_aux_scene] = scene_val if scene_val is not None else req_effect

        # Handle Dedicated White Mode (ATTR_WHITE)
        elif ATTR_WHITE in kwargs:
            white_bright = kwargs[ATTR_WHITE]
            if self.coordinator.dp_aux_brightness:
                payload[self.coordinator.dp_aux_brightness] = ha_brightness_to_tuya(
                    white_bright,
                    min_tuya=self.coordinator.aux_brightness_min,
                    max_tuya=self.coordinator.aux_brightness_max,
                )
            if self.coordinator.dp_aux_mode:
                payload[self.coordinator.dp_aux_mode] = MODE_WHITE

        # Handle Color (RGB)
        elif ATTR_RGB_COLOR in kwargs and self.coordinator.has_aux_color:
            rgb = kwargs[ATTR_RGB_COLOR]
            bright = kwargs.get(ATTR_BRIGHTNESS, self.brightness or 255)
            # If user picks pure white (r == g == b) on color wheel
            if rgb[0] == rgb[1] == rgb[2] and (self.coordinator.has_aux_brightness or self.coordinator.dp_aux_mode):
                if self.coordinator.dp_aux_brightness:
                    payload[self.coordinator.dp_aux_brightness] = ha_brightness_to_tuya(
                        bright,
                        min_tuya=self.coordinator.aux_brightness_min,
                        max_tuya=self.coordinator.aux_brightness_max,
                    )
                if self.coordinator.dp_aux_mode:
                    payload[self.coordinator.dp_aux_mode] = MODE_WHITE
            else:
                if self.coordinator.color_type == COLOR_TYPE_RGB_HEX_6:
                    hex_str = ha_rgb_to_tuya_hex(rgb)
                elif self.coordinator.color_type == COLOR_TYPE_RGBHSV_HEX_14:
                    hs = ha_rgb_to_hs(rgb)
                    hex_str = ha_hs_to_tuya_hex_14(hs, brightness_ha=bright)
                else:
                    hs = ha_rgb_to_hs(rgb)
                    hex_str = ha_hs_to_tuya_hex(hs, brightness_ha=bright)
                payload[self.coordinator.dp_aux_color] = hex_str
                if self.coordinator.dp_aux_mode:
                    payload[self.coordinator.dp_aux_mode] = MODE_COLOUR

        # Handle Color (HS)
        elif ATTR_HS_COLOR in kwargs and self.coordinator.has_aux_color:
            hs = kwargs[ATTR_HS_COLOR]
            bright = kwargs.get(ATTR_BRIGHTNESS, self.brightness or 255)
            # If user picks pure white (saturation == 0) on color wheel
            if hs[1] == 0 and (self.coordinator.has_aux_brightness or self.coordinator.dp_aux_mode):
                if self.coordinator.dp_aux_brightness:
                    payload[self.coordinator.dp_aux_brightness] = ha_brightness_to_tuya(
                        bright,
                        min_tuya=self.coordinator.aux_brightness_min,
                        max_tuya=self.coordinator.aux_brightness_max,
                    )
                if self.coordinator.dp_aux_mode:
                    payload[self.coordinator.dp_aux_mode] = MODE_WHITE
            else:
                if self.coordinator.color_type == COLOR_TYPE_RGB_HEX_6:
                    rgb = ha_hs_to_rgb(hs, brightness_ha=bright)
                    hex_str = ha_rgb_to_tuya_hex(rgb)
                elif self.coordinator.color_type == COLOR_TYPE_RGBHSV_HEX_14:
                    hex_str = ha_hs_to_tuya_hex_14(hs, brightness_ha=bright)
                else:
                    hex_str = ha_hs_to_tuya_hex(hs, brightness_ha=bright)
                payload[self.coordinator.dp_aux_color] = hex_str
                if self.coordinator.dp_aux_mode:
                    payload[self.coordinator.dp_aux_mode] = MODE_COLOUR

        # Handle Color Temperature (Kelvin)
        elif ATTR_COLOR_TEMP_KELVIN in kwargs and self.coordinator.has_aux_color_temp:
            kelvin = kwargs[ATTR_COLOR_TEMP_KELVIN]
            tuya_temp = ha_kelvin_to_tuya(
                kelvin,
                min_kelvin=self.coordinator.min_kelvin,
                max_kelvin=self.coordinator.max_kelvin,
                min_tuya=self.coordinator.color_temp_min,
                max_tuya=self.coordinator.color_temp_max,
                reverse=self.coordinator.color_temp_reverse,
            )
            payload[self.coordinator.dp_aux_color_temp] = tuya_temp
            if self.coordinator.dp_aux_mode:
                payload[self.coordinator.dp_aux_mode] = MODE_WHITE

            if ATTR_BRIGHTNESS in kwargs and self.coordinator.has_aux_brightness:
                bright = kwargs[ATTR_BRIGHTNESS]
                payload[self.coordinator.dp_aux_brightness] = ha_brightness_to_tuya(
                    bright,
                    min_tuya=self.coordinator.aux_brightness_min,
                    max_tuya=self.coordinator.aux_brightness_max,
                )

        # Handle Brightness only
        elif ATTR_BRIGHTNESS in kwargs:
            bright = kwargs[ATTR_BRIGHTNESS]
            current_mode = self._get_dp(self.coordinator.dp_aux_mode, MODE_WHITE)

            if current_mode == MODE_COLOUR and self.coordinator.has_aux_color and self.coordinator.color_type != COLOR_TYPE_RGB_HEX_6:
                active_hs = self.hs_color or (0.0, 0.0)
                if self.coordinator.color_type == COLOR_TYPE_RGBHSV_HEX_14:
                    hex_str = ha_hs_to_tuya_hex_14(active_hs, brightness_ha=bright)
                else:
                    hex_str = ha_hs_to_tuya_hex(active_hs, brightness_ha=bright)
                payload[self.coordinator.dp_aux_color] = hex_str
                if self.coordinator.dp_aux_mode:
                    payload[self.coordinator.dp_aux_mode] = MODE_COLOUR
            elif self.coordinator.has_aux_brightness:
                payload[self.coordinator.dp_aux_brightness] = ha_brightness_to_tuya(
                    bright,
                    min_tuya=self.coordinator.aux_brightness_min,
                    max_tuya=self.coordinator.aux_brightness_max,
                )
                if self.coordinator.dp_aux_mode:
                    payload[self.coordinator.dp_aux_mode] = MODE_WHITE

        await self.coordinator.async_send_dps(payload)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the auxiliary light off (supports smooth fade-out transition)."""
        self._cancel_transition()
        transition = kwargs.get(ATTR_TRANSITION)
        if transition is not None and float(transition) > 0.4 and self.is_on and self.coordinator.has_aux_brightness:
            duration = min(float(transition), 300.0)
            steps = max(2, min(15, int(round(duration * 2.5))))
            interval = duration / steps
            start_bright = self.brightness or 255

            async def _fade_off() -> None:
                try:
                    for idx in range(1, steps):
                        ratio = 1.0 - (idx / steps)
                        b_val = max(1, int(round(start_bright * ratio)))
                        await self._async_apply_turn_on(brightness=b_val)
                        await asyncio.sleep(interval)
                    payload: dict[str, Any] = {self.coordinator.dp_aux_power: False}
                    if self.coordinator.dp_master_power:
                        main_is_on = to_bool(self._get_dp(self.coordinator.dp_power, False))
                        if not main_is_on:
                            payload[self.coordinator.dp_master_power] = False
                    await self.coordinator.async_send_dps(payload)
                except asyncio.CancelledError:
                    return

            self._transition_task = asyncio.create_task(_fade_off())
            return

        payload: dict[str, Any] = {self.coordinator.dp_aux_power: False}
        if self.coordinator.dp_master_power:
            main_is_on = to_bool(self._get_dp(self.coordinator.dp_power, False))
            if not main_is_on:
                payload[self.coordinator.dp_master_power] = False
        await self.coordinator.async_send_dps(payload)


class TuyaLocalAuroraAmbientLight(CoordinatorEntity[TuyaLampCoordinator], RestoreEntity, LightEntity):
    """Ambient RGB light channel (DP 102 power, DP 24 HSV color+brightness, DP 107 mode) on 3-channel Aurora floor lamps."""

    _attr_has_entity_name = True
    _attr_translation_key = "ambient_light"
    _attr_icon = "mdi:led-strip-variant"

    def __init__(self, coordinator: TuyaLampCoordinator, entry: ConfigEntry) -> None:
        """Initialize the Ambient light channel."""
        super().__init__(coordinator)
        self.entry = entry
        self._restored_is_on: bool | None = None
        self._attr_unique_id = f"{coordinator.device_id}_ambient"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.device_id)},
            name=entry.title or f"Tuya Lamp {coordinator.device_id[-6:]}",
            manufacturer="Tuya",
            model=f"Wi-Fi Smart Lamp (Protocol {coordinator.protocol_str})",
        )

    async def async_added_to_hass(self) -> None:
        """Restore previous state until live device data arrives."""
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is not None:
            self._restored_is_on = last_state.state == STATE_ON

    @property
    def _dps(self) -> dict[str, Any]:
        if self.coordinator.data and "dps" in self.coordinator.data:
            return self.coordinator.data["dps"]
        return {}

    def _get_dp(self, dp_id: str | None, default: Any = None) -> Any:
        if not dp_id or not self._dps:
            return default
        return self._dps.get(dp_id, default)

    @property
    def is_on(self) -> bool:
        if not self._dps and self._restored_is_on is not None:
            return self._restored_is_on
        chan_on = to_bool(self._get_dp(self.coordinator.dp_ambient_power, False))
        if self.coordinator.dp_master_power:
            return chan_on and to_bool(self._get_dp(self.coordinator.dp_master_power, True))
        return chan_on

    @property
    def supported_color_modes(self) -> set[ColorMode]:
        return {ColorMode.HS}

    @property
    def color_mode(self) -> ColorMode:
        return ColorMode.HS

    @property
    def supported_features(self) -> LightEntityFeature:
        if self.coordinator.dp_ambient_mode:
            return LightEntityFeature.EFFECT
        return LightEntityFeature(0)

    @property
    def effect_list(self) -> list[str] | None:
        if not self.coordinator.dp_ambient_mode:
            return None
        return [EFFECT_OFF, *AMBIENT_MODES.keys()]

    @property
    def effect(self) -> str | None:
        if not self.coordinator.dp_ambient_mode:
            return None
        raw = self._get_dp(self.coordinator.dp_ambient_mode)
        if raw is None:
            return EFFECT_OFF
        return AMBIENT_MODE_ID_TO_NAME.get(str(raw).strip(), EFFECT_OFF)

    @property
    def brightness(self) -> int | None:
        hex_data = str(self._get_dp(self.coordinator.dp_ambient_color, "")).strip()
        parsed = tuya_hex_to_ha_hs(hex_data)
        if parsed is not None:
            _, bright_ha = parsed
            return bright_ha
        return 255 if self.is_on else None

    @property
    def hs_color(self) -> tuple[float, float] | None:
        hex_data = str(self._get_dp(self.coordinator.dp_ambient_color, "")).strip()
        parsed = tuya_hex_to_ha_hs(hex_data)
        if parsed is not None:
            hs, _ = parsed
            return hs
        return (0.0, 0.0) if self.is_on else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        dp_power = self.coordinator.dp_ambient_power or "102"
        payload: dict[str, Any] = {dp_power: True}
        if self.coordinator.dp_master_power:
            payload[self.coordinator.dp_master_power] = True

        dp_color = self.coordinator.dp_ambient_color or "24"
        if ATTR_EFFECT in kwargs and self.coordinator.dp_ambient_mode:
            req_effect = str(kwargs[ATTR_EFFECT])
            if req_effect != EFFECT_OFF:
                mode_id = AMBIENT_MODES.get(req_effect)
                if mode_id is not None:
                    payload[self.coordinator.dp_ambient_mode] = mode_id
            else:
                hs = self.hs_color or (0.0, 100.0)
                bright = kwargs.get(ATTR_BRIGHTNESS, self.brightness or 255)
                payload[dp_color] = encode_hs_color(hs, brightness_ha=bright)
        elif ATTR_HS_COLOR in kwargs:
            hs = kwargs[ATTR_HS_COLOR]
            bright = kwargs.get(ATTR_BRIGHTNESS, self.brightness or 255)
            payload[dp_color] = encode_hs_color(hs, brightness_ha=bright)
        elif ATTR_RGB_COLOR in kwargs:
            hs = ha_rgb_to_hs(kwargs[ATTR_RGB_COLOR])
            bright = kwargs.get(ATTR_BRIGHTNESS, self.brightness or 255)
            payload[dp_color] = encode_hs_color(hs, brightness_ha=bright)
        elif ATTR_BRIGHTNESS in kwargs:
            hs = self.hs_color or (0.0, 100.0)
            payload[dp_color] = encode_hs_color(hs, brightness_ha=kwargs[ATTR_BRIGHTNESS])

        await self.coordinator.async_send_dps(payload)

    async def async_turn_off(self, **kwargs: Any) -> None:
        dp_power = self.coordinator.dp_ambient_power or "102"
        payload: dict[str, Any] = {dp_power: False}
        if self.coordinator.dp_master_power:
            aurora_on = to_bool(self._get_dp(self.coordinator.dp_aurora_power, False))
            white_on = to_bool(self._get_dp(self.coordinator.dp_white_power, False))
            if not aurora_on and not white_on:
                payload[self.coordinator.dp_master_power] = False
        await self.coordinator.async_send_dps(payload)


class TuyaLocalAuroraEffectLight(CoordinatorEntity[TuyaLampCoordinator], RestoreEntity, LightEntity):
    """Aurora projection light channel (DP 101 power, DP 104 effects, DP 110 brightness) on 3-channel Aurora floor lamps."""

    _attr_has_entity_name = True
    _attr_translation_key = "aurora_light"
    _attr_icon = "mdi:aurora"

    def __init__(self, coordinator: TuyaLampCoordinator, entry: ConfigEntry) -> None:
        """Initialize the Aurora projection light channel."""
        super().__init__(coordinator)
        self.entry = entry
        self._restored_is_on: bool | None = None
        self._attr_unique_id = f"{coordinator.device_id}_aurora"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.device_id)},
            name=entry.title or f"Tuya Lamp {coordinator.device_id[-6:]}",
            manufacturer="Tuya",
            model=f"Wi-Fi Smart Lamp (Protocol {coordinator.protocol_str})",
        )

    async def async_added_to_hass(self) -> None:
        """Restore previous state until live device data arrives."""
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is not None:
            self._restored_is_on = last_state.state == STATE_ON

    @property
    def _dps(self) -> dict[str, Any]:
        if self.coordinator.data and "dps" in self.coordinator.data:
            return self.coordinator.data["dps"]
        return {}

    def _get_dp(self, dp_id: str | None, default: Any = None) -> Any:
        if not dp_id or not self._dps:
            return default
        return self._dps.get(dp_id, default)

    @property
    def is_on(self) -> bool:
        if not self._dps and self._restored_is_on is not None:
            return self._restored_is_on
        chan_on = to_bool(self._get_dp(self.coordinator.dp_aurora_power, False))
        if self.coordinator.dp_master_power:
            return chan_on and to_bool(self._get_dp(self.coordinator.dp_master_power, True))
        return chan_on

    @property
    def supported_color_modes(self) -> set[ColorMode]:
        if self.coordinator.has_aurora_brightness:
            return {ColorMode.BRIGHTNESS}
        return {ColorMode.ONOFF}

    @property
    def color_mode(self) -> ColorMode:
        if self.coordinator.has_aurora_brightness:
            return ColorMode.BRIGHTNESS
        return ColorMode.ONOFF

    @property
    def supported_features(self) -> LightEntityFeature:
        if self.coordinator.dp_aurora_mode:
            return LightEntityFeature.EFFECT
        return LightEntityFeature(0)

    @property
    def effect_list(self) -> list[str] | None:
        if not self.coordinator.dp_aurora_mode:
            return None
        return list(AURORA_MODES.keys())

    @property
    def effect(self) -> str | None:
        if not self.coordinator.dp_aurora_mode:
            return None
        raw = self._get_dp(self.coordinator.dp_aurora_mode)
        if raw is None:
            return None
        return AURORA_MODE_ID_TO_NAME.get(str(raw).strip(), str(raw))

    @property
    def brightness(self) -> int | None:
        if not self.coordinator.has_aurora_brightness:
            return None
        val = safe_int(self._get_dp(self.coordinator.dp_aurora_brightness))
        if val is None:
            return 255 if self.is_on else None
        return tuya_brightness_to_ha(
            val,
            min_tuya=self.coordinator.brightness_min,
            max_tuya=self.coordinator.brightness_max,
        )

    async def async_turn_on(self, **kwargs: Any) -> None:
        dp_power = self.coordinator.dp_aurora_power or "101"
        payload: dict[str, Any] = {dp_power: True}
        if self.coordinator.dp_master_power:
            payload[self.coordinator.dp_master_power] = True

        if ATTR_EFFECT in kwargs and self.coordinator.dp_aurora_mode:
            req_effect = str(kwargs[ATTR_EFFECT])
            mode_id = AURORA_MODES.get(req_effect)
            if mode_id is not None:
                payload[self.coordinator.dp_aurora_mode] = mode_id
            elif req_effect.isdigit():
                payload[self.coordinator.dp_aurora_mode] = req_effect

        if ATTR_BRIGHTNESS in kwargs and self.coordinator.has_aurora_brightness and self.coordinator.dp_aurora_brightness:
            payload[self.coordinator.dp_aurora_brightness] = ha_brightness_to_tuya(
                kwargs[ATTR_BRIGHTNESS],
                min_tuya=self.coordinator.brightness_min,
                max_tuya=self.coordinator.brightness_max,
            )

        await self.coordinator.async_send_dps(payload)

    async def async_turn_off(self, **kwargs: Any) -> None:
        dp_power = self.coordinator.dp_aurora_power or "101"
        payload: dict[str, Any] = {dp_power: False}
        if self.coordinator.dp_master_power:
            ambient_on = to_bool(self._get_dp(self.coordinator.dp_ambient_power, False))
            white_on = to_bool(self._get_dp(self.coordinator.dp_white_power, False))
            if not ambient_on and not white_on:
                payload[self.coordinator.dp_master_power] = False
        await self.coordinator.async_send_dps(payload)
