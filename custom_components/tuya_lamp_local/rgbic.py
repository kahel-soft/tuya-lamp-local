"""Tuya RGBIC / Dreamcolor protocol codecs, preset catalog, and persistent DIY scene store."""
from __future__ import annotations

import base64
import logging
import re
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

# RGBIC Datapoint IDs (Tuya Dreamcolor / Strip Light category "dd")
DP_RGBIC_STRIP_LENGTH = "47"
DP_RGBIC_DREAM_SCENE = "51"
DP_RGBIC_MUSIC = "52"
DP_RGBIC_PIXEL_COUNT = "53"
DP_RGBIC_PAINT = "61"
DP_RGBIC_COLOR_ORDER = "101"

RGB_ORDER_VALUES: tuple[str, ...] = ("RGB", "RBG", "GRB", "GBR", "BRG", "BGR")
DEFAULT_SEGMENT_COUNT = 20

# DP 61 (paint_colour_data) smear modes
SMEAR_MODE_WHITE = 0
SMEAR_MODE_FILL = 1
SMEAR_MODE_BRUSH = 2
SMEAR_MODE_ERASER = 3

SMEAR_MODE_TO_TOOL: dict[int, str] = {
    SMEAR_MODE_WHITE: "white",
    SMEAR_MODE_FILL: "fill",
    SMEAR_MODE_BRUSH: "brush",
    SMEAR_MODE_ERASER: "eraser",
}

# DP 51 (dreamlight_scene_mode) animation modes
ANIMATION_NAME_TO_ID: dict[str, int] = {
    "static": 1,
    "jump": 2,
    "breathe": 3,
    "twinkle": 4,
    "rainbow": 5,
    "meteor": 6,
    "stack": 7,
    "falling": 8,
    "chase": 9,
    "flowing": 10,
    "marquee": 11,
    "fireworks": 12,
    "strobe": 13,
    "fade": 14,
    "opening_closing": 15,
    "shooting_star": 16,
}
ANIMATION_ID_TO_NAME: dict[int, str] = {v: k for k, v in ANIMATION_NAME_TO_ID.items()}

# DP 52 (dreamlightmic_music_data) local mic music modes
MUSIC_MODE_NAME_TO_ID: dict[str, int] = {
    "rock": 0,
    "jazz": 1,
    "classic": 2,
    "rolling": 3,
    "energy": 4,
    "spectrum": 5,
}
MUSIC_MODE_ID_TO_NAME: dict[int, str] = {v: k for k, v in MUSIC_MODE_NAME_TO_ID.items()}

# Built-in Smart-Life-style Dreamlight scene presets (DP 51)
# "iceland_blue" uses the exact live-captured parameters and color stops from Smart Life.
DREAMLIGHT_PRESETS: list[dict[str, Any]] = [
    # --- Scenery ---
    {
        "id": "iceland_blue",
        "name": "Iceland blue",
        "category": "scenery",
        "scene_id": 21,
        "animation": "flowing",
        "speed": 82,
        "flags": 0xE0,
        "brightness": 100,
        "colors": [[193, 97], [180, 48], [181, 82], [196, 99]],
    },
    {
        "id": "glacier_express",
        "name": "Glacier express",
        "category": "scenery",
        "scene_id": 22,
        "animation": "flowing",
        "speed": 75,
        "flags": 0xE0,
        "brightness": 100,
        "colors": [[198, 90], [160, 88], [142, 92], [178, 80], [202, 94]],
    },
    {
        "id": "sea_of_clouds",
        "name": "Sea of clouds",
        "category": "scenery",
        "scene_id": 23,
        "animation": "flowing",
        "speed": 65,
        "flags": 0xE0,
        "brightness": 100,
        "colors": [[212, 82], [282, 76], [48, 86], [28, 92], [216, 78]],
    },
    {
        "id": "fireworks_at_sea",
        "name": "Fireworks at sea",
        "category": "scenery",
        "scene_id": 24,
        "animation": "fireworks",
        "speed": 80,
        "flags": 0xE0,
        "brightness": 100,
        "colors": [[220, 95], [330, 92], [45, 98], [185, 90]],
    },
    {
        "id": "sunset_glow",
        "name": "Sunset",
        "category": "scenery",
        "scene_id": 25,
        "animation": "flowing",
        "speed": 55,
        "flags": 0xE0,
        "brightness": 100,
        "colors": [[12, 96], [28, 92], [42, 88], [338, 80], [275, 72]],
    },
    {
        "id": "forest_breeze",
        "name": "Forest",
        "category": "scenery",
        "scene_id": 26,
        "animation": "breathe",
        "speed": 50,
        "flags": 0xE0,
        "brightness": 95,
        "colors": [[128, 90], [96, 82], [156, 76], [72, 65]],
    },
    {
        "id": "northern_aurora",
        "name": "Aurora",
        "category": "scenery",
        "scene_id": 27,
        "animation": "flowing",
        "speed": 68,
        "flags": 0xE0,
        "brightness": 100,
        "colors": [[152, 95], [182, 92], [268, 88], [295, 80]],
    },
    # --- Life ---
    {
        "id": "life_gaming",
        "name": "Gaming",
        "category": "life",
        "scene_id": 31,
        "animation": "flowing",
        "speed": 78,
        "flags": 0xE0,
        "brightness": 100,
        "colors": [[272, 96], [235, 95], [190, 95], [312, 92]],
    },
    {
        "id": "life_movie",
        "name": "Movie",
        "category": "life",
        "scene_id": 32,
        "animation": "breathe",
        "speed": 35,
        "flags": 0x60,
        "brightness": 65,
        "colors": [[232, 78], [255, 72], [210, 68]],
    },
    {
        "id": "life_reading",
        "name": "Reading",
        "category": "life",
        "scene_id": 33,
        "animation": "static",
        "speed": 50,
        "flags": 0x60,
        "brightness": 90,
        "colors": [[34, 38], [38, 28], [32, 42]],
    },
    {
        "id": "life_working",
        "name": "Working",
        "category": "life",
        "scene_id": 34,
        "animation": "static",
        "speed": 50,
        "flags": 0x60,
        "brightness": 100,
        "colors": [[205, 18], [210, 12], [198, 20]],
    },
    {
        "id": "life_night",
        "name": "Night",
        "category": "life",
        "scene_id": 35,
        "animation": "breathe",
        "speed": 25,
        "flags": 0x60,
        "brightness": 35,
        "colors": [[24, 88], [18, 92], [32, 82]],
    },
    # --- Festival ---
    {
        "id": "festival_party",
        "name": "Party",
        "category": "festival",
        "scene_id": 41,
        "animation": "rainbow",
        "speed": 90,
        "flags": 0xE0,
        "brightness": 100,
        "colors": [[0, 100], [55, 100], [120, 100], [195, 100], [280, 100], [325, 100]],
    },
    {
        "id": "festival_christmas",
        "name": "Christmas",
        "category": "festival",
        "scene_id": 42,
        "animation": "chase",
        "speed": 65,
        "flags": 0xE0,
        "brightness": 100,
        "colors": [[0, 98], [125, 96], [42, 88], [0, 98]],
    },
    {
        "id": "festival_halloween",
        "name": "Halloween",
        "category": "festival",
        "scene_id": 43,
        "animation": "twinkle",
        "speed": 72,
        "flags": 0xE0,
        "brightness": 100,
        "colors": [[24, 100], [278, 96], [12, 98], [290, 90]],
    },
    {
        "id": "festival_new_year",
        "name": "New Year",
        "category": "festival",
        "scene_id": 44,
        "animation": "fireworks",
        "speed": 85,
        "flags": 0xE0,
        "brightness": 100,
        "colors": [[45, 95], [350, 95], [200, 95], [285, 95]],
    },
    # --- Mood ---
    {
        "id": "mood_cyberpunk",
        "name": "Cyberpunk",
        "category": "mood",
        "scene_id": 51,
        "animation": "flowing",
        "speed": 75,
        "flags": 0xE0,
        "brightness": 100,
        "colors": [[315, 98], [186, 98], [268, 95], [335, 92]],
    },
    {
        "id": "mood_romance",
        "name": "Romance",
        "category": "mood",
        "scene_id": 52,
        "animation": "breathe",
        "speed": 45,
        "flags": 0xE0,
        "brightness": 85,
        "colors": [[335, 86], [300, 74], [352, 82], [280, 68]],
    },
    {
        "id": "mood_relax",
        "name": "Relax",
        "category": "mood",
        "scene_id": 53,
        "animation": "fade",
        "speed": 40,
        "flags": 0xE0,
        "brightness": 80,
        "colors": [[198, 72], [225, 68], [172, 60], [248, 62]],
    },
    {
        "id": "mood_warm_cozy",
        "name": "Warm Cozy",
        "category": "mood",
        "scene_id": 54,
        "animation": "flowing",
        "speed": 38,
        "flags": 0x60,
        "brightness": 85,
        "colors": [[24, 82], [32, 72], [16, 88], [38, 64]],
    },
]

DREAMLIGHT_PRESETS_BY_ID: dict[str, dict[str, Any]] = {
    p["id"]: p for p in DREAMLIGHT_PRESETS
}


def _clamp_int(val: Any, lo: int, hi: int, default: int) -> int:
    """Safely parse and clamp an integer."""
    try:
        num = int(round(float(val)))
    except (ValueError, TypeError):
        return default
    return max(lo, min(hi, num))


def _hs_to_tuya_hsv(
    hs_color: tuple[float, float] | list[float],
    brightness_pct: int | float = 100,
) -> tuple[int, int, int]:
    """Convert HA HS ([0..360], [0..100]) + brightness_pct (0..100) to Tuya (H 0..360, S 0..1000, V 0..1000)."""
    h = _clamp_int(hs_color[0], 0, 360, 0) % 360
    s = _clamp_int(float(hs_color[1]) * 10.0, 0, 1000, 1000)
    v = _clamp_int(float(brightness_pct) * 10.0, 0, 1000, 1000)
    return h, s, v


def _tuya_hsv_to_ha(h: int, s: int, v: int) -> tuple[int, int, int]:
    """Convert Tuya (H 0..360, S 0..1000, V 0..1000) to compact integer [H, S_pct, V_pct]."""
    return (
        h % 360,
        _clamp_int(s / 10.0, 0, 100, 0),
        _clamp_int(v / 10.0, 0, 100, 0),
    )


def encode_paint_dp61(
    *,
    tool: str,
    hs_color: tuple[float, float] | list[float] = (0.0, 100.0),
    brightness_pct: int | float = 100,
    segment_indices: list[int] | None = None,
    gradient: bool = False,
    segment_count: int = DEFAULT_SEGMENT_COUNT,
    version: int = 0,
) -> str:
    """Encode a DP 61 (paint_colour_data) Base64 payload.

    Verified byte structure against live Tuya RGBIC strips & wall lights:
      Fill:   [ver, 0x01, grad, segs, 0x00, H_hi, H_lo, S_hi, S_lo, V_hi, V_lo]
      Brush:  [ver, 0x02, grad, segs, 0x01, H_hi, H_lo, S_hi, S_lo, V_hi, V_lo, (0x80|N), idx1..idxN]
      Eraser: [ver, 0x03, grad, segs, 0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, (0x80|N), idx1..idxN]
      White:  [ver, 0x00, 0x00, segs, 0x00, 0x00, 0x00, 0x00, 0x00]
    """
    ver = _clamp_int(version, 0, 255, 0)
    segs = _clamp_int(segment_count, 1, 255, DEFAULT_SEGMENT_COUNT)
    grad = 1 if gradient else 0
    tool_norm = str(tool or "fill").strip().lower()

    if tool_norm == "white":
        raw = bytes([ver, SMEAR_MODE_WHITE, 0x00, segs, 0x00, 0x00, 0x00, 0x00, 0x00])
        return base64.b64encode(raw).decode("ascii")

    h, s, v = _hs_to_tuya_hsv(hs_color, brightness_pct)

    if tool_norm == "fill":
        raw = bytes(
            [
                ver,
                SMEAR_MODE_FILL,
                grad,
                segs,
                0x00,
                (h >> 8) & 0xFF,
                h & 0xFF,
                (s >> 8) & 0xFF,
                s & 0xFF,
                (v >> 8) & 0xFF,
                v & 0xFF,
            ]
        )
        return base64.b64encode(raw).decode("ascii")

    # Normalize 1-based segment indices for brush / eraser
    clean_indices: list[int] = []
    for raw_idx in segment_indices or []:
        idx = _clamp_int(raw_idx, 1, segs, 1)
        if idx not in clean_indices:
            clean_indices.append(idx)
    clean_indices.sort()
    if not clean_indices:
        clean_indices = [1]

    # Single-type flag (0x80) + count (max 127 indices per packet)
    clean_indices = clean_indices[:127]
    index_header = 0x80 | len(clean_indices)

    if tool_norm == "eraser":
        raw = bytes(
            [
                ver,
                SMEAR_MODE_ERASER,
                grad,
                segs,
                0x01,
                0x00,
                0x00,
                0x00,
                0x00,
                0x00,
                0x00,
                index_header,
                *clean_indices,
            ]
        )
        return base64.b64encode(raw).decode("ascii")

    # Default: brush
    raw = bytes(
        [
            ver,
            SMEAR_MODE_BRUSH,
            grad,
            segs,
            0x01,
            (h >> 8) & 0xFF,
            h & 0xFF,
            (s >> 8) & 0xFF,
            s & 0xFF,
            (v >> 8) & 0xFF,
            v & 0xFF,
            index_header,
            *clean_indices,
        ]
    )
    return base64.b64encode(raw).decode("ascii")


def decode_paint_dp61(b64_str: str | None) -> dict[str, Any] | None:
    """Decode a DP 61 (paint_colour_data) Base64 string into structured fields."""
    if not b64_str or not isinstance(b64_str, str):
        return None
    try:
        raw = base64.b64decode(b64_str.strip())
    except Exception:
        return None
    if len(raw) < 9:
        return None

    version = raw[0]
    smear_mode = raw[1]
    gradient = bool(raw[2])
    segment_count = raw[3] if raw[3] > 0 else DEFAULT_SEGMENT_COUNT
    color_mode = raw[4]
    tool = SMEAR_MODE_TO_TOOL.get(smear_mode, "fill")

    result: dict[str, Any] = {
        "version": version,
        "smear_mode": smear_mode,
        "tool": tool,
        "gradient": gradient,
        "segment_count": segment_count,
        "color_mode": color_mode,
        "hs": None,
        "brightness_pct": None,
        "indices": [],
    }

    if smear_mode == SMEAR_MODE_WHITE or len(raw) < 11:
        return result

    h = (raw[5] << 8) | raw[6]
    s = (raw[7] << 8) | raw[8]
    v = (raw[9] << 8) | raw[10]
    ha_h, ha_s, ha_v = _tuya_hsv_to_ha(h, s, v)
    result["hs"] = [ha_h, ha_s]
    result["brightness_pct"] = ha_v

    if len(raw) >= 13 and smear_mode in (SMEAR_MODE_BRUSH, SMEAR_MODE_ERASER):
        count = raw[11] & 0x7F
        indices = [int(b) for b in raw[12 : 12 + count] if 1 <= b <= segment_count]
        result["indices"] = indices

    return result


def build_combination_segments(
    colors: list[list[float] | tuple[float, float]],
    *,
    brightness_pct: int = 100,
    segment_count: int = DEFAULT_SEGMENT_COUNT,
) -> list[list[int]]:
    """Distribute a 2..N color palette evenly across all segments."""
    segs = max(1, int(segment_count))
    if not colors:
        return [[0, 0, _clamp_int(brightness_pct, 1, 100, 100)] for _ in range(segs)]
    v_pct = _clamp_int(brightness_pct, 1, 100, 100)
    norm_colors = [
        [
            _clamp_int(c[0], 0, 360, 0) % 360,
            _clamp_int(c[1], 0, 100, 100),
            _clamp_int(c[2], 1, 100, v_pct) if len(c) >= 3 else v_pct,
        ]
        for c in colors
    ]
    n = len(norm_colors)
    result: list[list[int]] = []
    for idx in range(segs):
        palette_idx = min(n - 1, (idx * n) // segs)
        result.append(list(norm_colors[palette_idx]))
    return result


def encode_segments_dp61_packets(
    segments: list[list[int] | None],
    *,
    gradient: bool = False,
    version: int = 0,
) -> list[str]:
    """Encode an arbitrary 20-segment state array into the minimal sequence of DP 61 packets.

    Uses the most frequent non-null color as a baseline Fill packet, then Brush packets
    for remaining color groups and an Eraser packet for any null (off) segments.
    """
    if not segments:
        return []
    seg_count = len(segments)

    color_groups: dict[tuple[int, int, int], list[int]] = {}
    erased_indices: list[int] = []
    for idx_0, entry in enumerate(segments):
        idx_1 = idx_0 + 1
        if entry is None:
            erased_indices.append(idx_1)
            continue
        h = _clamp_int(entry[0], 0, 360, 0) % 360
        s = _clamp_int(entry[1], 0, 100, 100)
        v = _clamp_int(entry[2], 0, 100, 100) if len(entry) >= 3 else 100
        if v <= 0:
            erased_indices.append(idx_1)
        else:
            color_groups.setdefault((h, s, v), []).append(idx_1)

    packets: list[str] = []

    if not color_groups:
        # All segments erased
        packets.append(
            encode_paint_dp61(
                tool="eraser",
                segment_indices=erased_indices,
                gradient=gradient,
                segment_count=seg_count,
                version=version,
            )
        )
        return packets

    # Pick the largest color group as Fill baseline so fewer packets are sent
    sorted_groups = sorted(color_groups.items(), key=lambda item: len(item[1]), reverse=True)
    base_color, _ = sorted_groups[0]
    packets.append(
        encode_paint_dp61(
            tool="fill",
            hs_color=(base_color[0], base_color[1]),
            brightness_pct=base_color[2],
            gradient=gradient,
            segment_count=seg_count,
            version=version,
        )
    )

    for color_key, indices in sorted_groups[1:]:
        packets.append(
            encode_paint_dp61(
                tool="brush",
                hs_color=(color_key[0], color_key[1]),
                brightness_pct=color_key[2],
                segment_indices=indices,
                gradient=gradient,
                segment_count=seg_count,
                version=version,
            )
        )

    if erased_indices:
        packets.append(
            encode_paint_dp61(
                tool="eraser",
                segment_indices=erased_indices,
                gradient=gradient,
                segment_count=seg_count,
                version=version,
            )
        )

    return packets


def resolve_animation_id(animation: int | str | None, default: int = 10) -> int:
    """Resolve an animation mode name or integer into a Tuya DP 51 animation ID."""
    if animation is None:
        return default
    if isinstance(animation, int) and not isinstance(animation, bool):
        return _clamp_int(animation, 1, 255, default)
    s = str(animation).strip().lower()
    if s in ANIMATION_NAME_TO_ID:
        return ANIMATION_NAME_TO_ID[s]
    if s.isdigit():
        return _clamp_int(int(s), 1, 255, default)
    return default


def encode_dreamlight_scene_dp51(
    *,
    scene_id: int = 200,
    animation: int | str = "flowing",
    speed: int = 75,
    speed_2: int | None = None,
    brightness_pct: int = 100,
    colors: list[list[float] | tuple[float, float]] | None = None,
    flags: int | None = None,
    expand: bool = True,
    segmented: bool = True,
    direction_reverse: bool = True,
    version: int = 1,
) -> str:
    """Encode a DP 51 (dreamlight_scene_mode) Base64 payload.

    Verified byte structure against live Smart Life capture ("Iceland blue"):
      [ver=0x01, scene_id, anim_id, speed1, speed2, flags, 0x00, 0x00, brightness, (H_hi, H_lo, S_pct)...]
    """
    ver = _clamp_int(version, 0, 255, 1)
    sid = _clamp_int(scene_id, 1, 255, 200)
    anim = resolve_animation_id(animation, default=10)
    sp1 = _clamp_int(speed, 1, 100, 75)
    sp2 = _clamp_int(speed_2 if speed_2 is not None else sp1, 1, 100, sp1)
    bright = _clamp_int(brightness_pct, 1, 100, 100)

    if flags is not None:
        flag_byte = _clamp_int(flags, 0, 255, 0xE0)
    else:
        flag_byte = (
            (0x80 if expand else 0x00)
            | (0x40 if segmented else 0x00)
            | (0x20 if direction_reverse else 0x00)
        )

    palette = colors if colors else [[193, 97], [180, 48], [181, 82], [196, 99]]
    buf = bytearray([ver, sid, anim, sp1, sp2, flag_byte, 0x00, 0x00, bright])

    for color in palette[:8]:
        h = _clamp_int(color[0], 0, 360, 0) % 360
        s_pct = _clamp_int(color[1], 0, 100, 100)
        buf.extend([(h >> 8) & 0xFF, h & 0xFF, s_pct])

    return base64.b64encode(bytes(buf)).decode("ascii")


def decode_dreamlight_scene_dp51(b64_str: str | None) -> dict[str, Any] | None:
    """Decode a DP 51 (dreamlight_scene_mode) Base64 string into structured fields."""
    if not b64_str or not isinstance(b64_str, str):
        return None
    try:
        raw = base64.b64decode(b64_str.strip())
    except Exception:
        return None
    if len(raw) < 12:
        return None

    version = raw[0]
    scene_id = raw[1]
    anim_id = raw[2]
    speed_1 = raw[3]
    speed_2 = raw[4]
    flags = raw[5]
    brightness = raw[8]

    colors: list[list[int]] = []
    pos = 9
    while pos + 2 < len(raw):
        h = ((raw[pos] << 8) | raw[pos + 1]) % 360
        s = min(100, raw[pos + 2])
        colors.append([h, s])
        pos += 3

    return {
        "version": version,
        "scene_id": scene_id,
        "animation_id": anim_id,
        "animation": ANIMATION_ID_TO_NAME.get(anim_id, str(anim_id)),
        "speed": speed_1,
        "speed_2": speed_2,
        "flags": flags,
        "expand": bool(flags & 0x80),
        "segmented": bool(flags & 0x40),
        "direction_reverse": bool(flags & 0x20),
        "brightness": brightness,
        "colors": colors,
    }


def encode_music_dp52(
    *,
    mode: int | str = "rock",
    sensitivity: int = 50,
    speed: int = 50,
    brightness_pct: int = 100,
    colors: list[list[float] | tuple[float, float]] | None = None,
    enabled: bool = True,
) -> str:
    """Encode a DP 52 (dreamlightmic_music_data) Base64 payload."""
    if isinstance(mode, int) and not isinstance(mode, bool):
        mode_id = _clamp_int(mode, 0, 20, 0)
    else:
        m_str = str(mode or "rock").strip().lower()
        mode_id = MUSIC_MODE_NAME_TO_ID.get(m_str, _clamp_int(m_str, 0, 20, 0))

    sens = _clamp_int(sensitivity, 1, 100, 50)
    sp = _clamp_int(speed, 1, 100, 50)
    bright = _clamp_int(brightness_pct, 1, 100, 100)

    # Standard Tuya dreamlightmic_music_data header:
    # [ver=0x01, on/off, mode_id, speed, sensitivity, effect_opt=0x00, brightness, color tuples...]
    buf = bytearray([0x01, 0x01 if enabled else 0x00, mode_id, sp, sens, 0x00, bright])
    for color in (colors or [])[:6]:
        h = _clamp_int(color[0], 0, 360, 0) % 360
        s_pct = _clamp_int(color[1], 0, 100, 100)
        buf.extend([(h >> 8) & 0xFF, h & 0xFF, s_pct])

    return base64.b64encode(bytes(buf)).decode("ascii")


def slugify_scene_id(name: str) -> str:
    """Generate a safe lowercase slug ID from a scene name."""
    slug = re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")
    return f"diy_{slug}" if slug else "diy_scene"


class TuyaDiySceneStore:
    """Persistent storage for user-defined RGBIC DIY scenes (survives HA restarts)."""

    STORAGE_VERSION = 1
    STORAGE_KEY = f"{DOMAIN}.diy_scenes"

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize the persistent DIY scene store."""
        self._store: Store[dict[str, Any]] = Store(
            hass, self.STORAGE_VERSION, self.STORAGE_KEY
        )
        self._scenes: dict[str, dict[str, Any]] = {}
        self._loaded: bool = False

    async def async_load(self) -> None:
        """Load saved DIY scenes from Home Assistant storage."""
        if self._loaded:
            return
        try:
            data = await self._store.async_load()
        except Exception as err:
            _LOGGER.warning("Failed to load DIY scene store: %s", err)
            data = None
        if isinstance(data, dict) and isinstance(data.get("scenes"), dict):
            self._scenes = dict(data["scenes"])
        else:
            self._scenes = {}
        self._loaded = True

    async def _async_persist(self) -> None:
        """Save current DIY scenes dictionary to Home Assistant storage."""
        await self._store.async_save({"scenes": self._scenes})

    def get_scene(self, scene_id: str) -> dict[str, Any] | None:
        """Return a single DIY scene by ID."""
        scene = self._scenes.get(scene_id)
        return dict(scene) if isinstance(scene, dict) else None

    def list_scenes(self, device_id: str | None = None) -> list[dict[str, Any]]:
        """List saved DIY scenes (global scenes + optional device-scoped scenes)."""
        result: list[dict[str, Any]] = []
        for scene in self._scenes.values():
            if not isinstance(scene, dict):
                continue
            scoped_dev = scene.get("device_id")
            if device_id and scoped_dev and scoped_dev != device_id:
                continue
            result.append(dict(scene))
        result.sort(key=lambda s: str(s.get("name", "")).lower())
        return result

    async def async_save_scene(self, scene_data: dict[str, Any]) -> dict[str, Any]:
        """Create or update a DIY scene and persist it to disk."""
        await self.async_load()
        name = str(scene_data.get("name") or "New scene").strip()
        scene_id = str(scene_data.get("id") or "").strip()
        if not scene_id:
            base = slugify_scene_id(name)
            scene_id = base
            counter = 2
            while scene_id in self._scenes:
                scene_id = f"{base}_{counter}"
                counter += 1

        scene_type = str(scene_data.get("scene_type") or "dreamlight").strip().lower()
        if scene_type not in ("dreamlight", "segments"):
            scene_type = "dreamlight"

        record: dict[str, Any] = {
            "id": scene_id,
            "name": name,
            "category": "diy",
            "scene_type": scene_type,
            "device_id": scene_data.get("device_id") or None,
            "brightness": _clamp_int(
                scene_data.get("brightness_pct", scene_data.get("brightness", 100)),
                1,
                100,
                100,
            ),
        }

        if scene_type == "segments":
            raw_segs = scene_data.get("segments") or []
            norm_segs: list[list[int] | None] = []
            for item in raw_segs[:64]:
                if item is None:
                    norm_segs.append(None)
                elif isinstance(item, (list, tuple)) and len(item) >= 2:
                    norm_segs.append(
                        [
                            _clamp_int(item[0], 0, 360, 0) % 360,
                            _clamp_int(item[1], 0, 100, 100),
                            _clamp_int(item[2], 0, 100, record["brightness"])
                            if len(item) >= 3
                            else record["brightness"],
                        ]
                    )
            record["segments"] = norm_segs
            record["gradient"] = bool(scene_data.get("gradient", False))
            # Derive compact preview colors for wavy dot preview
            preview_colors: list[list[int]] = [
                [seg[0], seg[1]] for seg in norm_segs if seg is not None
            ]
            record["colors"] = preview_colors[:20] if preview_colors else [[0, 0]]
        else:
            anim_id = resolve_animation_id(scene_data.get("animation"), default=10)
            raw_colors = scene_data.get("colors") or [[193, 97], [180, 48]]
            norm_colors = [
                [
                    _clamp_int(c[0], 0, 360, 0) % 360,
                    _clamp_int(c[1], 0, 100, 100),
                ]
                for c in raw_colors[:8]
                if isinstance(c, (list, tuple)) and len(c) >= 2
            ]
            if not norm_colors:
                norm_colors = [[193, 97], [180, 48]]

            # Assign a numeric DP 51 scene_id in DIY range (200..254)
            numeric_sid = _clamp_int(
                scene_data.get("numeric_scene_id", 200 + (abs(hash(scene_id)) % 50)),
                1,
                255,
                200,
            )
            record["scene_id"] = numeric_sid
            record["animation"] = ANIMATION_ID_TO_NAME.get(anim_id, str(anim_id))
            record["animation_id"] = anim_id
            record["speed"] = _clamp_int(scene_data.get("speed", 75), 1, 100, 75)
            record["expand"] = bool(scene_data.get("expand", True))
            record["segmented"] = bool(scene_data.get("segmented", True))
            record["direction_reverse"] = bool(scene_data.get("direction_reverse", False))
            record["colors"] = norm_colors

        self._scenes[scene_id] = record
        await self._async_persist()
        return dict(record)

    async def async_delete_scene(self, scene_id: str) -> bool:
        """Delete a saved DIY scene by ID."""
        await self.async_load()
        if scene_id in self._scenes:
            del self._scenes[scene_id]
            await self._async_persist()
            return True
        return False
