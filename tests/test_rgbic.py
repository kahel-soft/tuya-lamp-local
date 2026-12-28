"""Comprehensive tests for Tuya RGBIC / Dreamcolor codecs, coordinator, entities, and services."""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.tuya_lamp_local import (
    SERVICE_DELETE_DIY_SCENE,
    SERVICE_GET_SCENES,
    SERVICE_PAINT_SEGMENTS,
    SERVICE_SAVE_DIY_SCENE,
    SERVICE_SET_DREAMLIGHT_SCENE,
    SERVICE_SET_MUSIC_MODE,
    _async_register_services,
)
from custom_components.tuya_lamp_local.const import DOMAIN
from custom_components.tuya_lamp_local.coordinator import TuyaLampCoordinator
from custom_components.tuya_lamp_local.light import TuyaLocalLight
from custom_components.tuya_lamp_local.number import TuyaLocalConfigNumber
from custom_components.tuya_lamp_local.rgbic import (
    DREAMLIGHT_PRESETS_BY_ID,
    TuyaDiySceneStore,
    build_combination_segments,
    decode_dreamlight_scene_dp51,
    decode_paint_dp61,
    encode_dreamlight_scene_dp51,
    encode_music_dp52,
    encode_paint_dp61,
    encode_segments_dp61_packets,
)
from custom_components.tuya_lamp_local.select import TuyaLocalConfigSelect


def _make_entry(
    *,
    entry_id: str = "entry_rgbic",
    title: str = "Gaming - LED Couch",
    device_id: str = "bfe072f30382ff5124vxs3",
    category: str = "",
) -> MagicMock:
    entry = MagicMock()
    entry.entry_id = entry_id
    entry.title = title
    entry.data = {
        "name": title,
        "host": "192.168.1.50",
        "device_id": device_id,
        "local_key": "0123456789abcdef",
        "protocol_version": "3.5",
        "category": category,
    }
    entry.options = {}
    return entry


def _make_coordinator(dps: dict, **entry_kwargs) -> tuple[TuyaLampCoordinator, MagicMock, MagicMock]:
    hass = MagicMock()
    hass.data = {}
    entry = _make_entry(**entry_kwargs)
    coord = TuyaLampCoordinator(hass, entry)
    coord.data = {"dps": dict(dps)}
    coord._confirmed_dps = dict(dps)
    coord._detect_datapoint_layout(dps)
    return coord, hass, entry


# ---------------------------------------------------------------------------
# 1. Exact bit-for-bit verification against live Smart Life captures
# ---------------------------------------------------------------------------


def test_dp61_matches_live_wandlicht_fill():
    """Exact bit-for-bit match against live Wandlicht DP 61 Fill capture."""
    encoded = encode_paint_dp61(
        tool="fill",
        hs_color=(28.0, 74.9),
        brightness_pct=100,
        gradient=False,
        segment_count=20,
        version=0,
    )
    assert encoded == "AAEAFAAAHALtA+g="

    decoded = decode_paint_dp61(encoded)
    assert decoded is not None
    assert decoded["version"] == 0
    assert decoded["tool"] == "fill"
    assert decoded["gradient"] is False
    assert decoded["segment_count"] == 20
    assert decoded["hs"] == [28, 75]
    assert decoded["brightness_pct"] == 100


def test_dp61_matches_live_gaming_led_couch_brush():
    """Exact bit-for-bit match against live Gaming - LED Couch DP 61 Brush capture."""
    encoded = encode_paint_dp61(
        tool="brush",
        hs_color=(0.0, 100.0),
        brightness_pct=100,
        segment_indices=[2],
        gradient=False,
        segment_count=20,
        version=0,
    )
    assert encoded == "AAIAFAEAAAPoA+iBAg=="

    decoded = decode_paint_dp61(encoded)
    assert decoded is not None
    assert decoded["tool"] == "brush"
    assert decoded["hs"] == [0, 100]
    assert decoded["brightness_pct"] == 100
    assert decoded["indices"] == [2]


def test_dp61_matches_live_wohnzimmer_led_couch_white_reset():
    """Exact bit-for-bit match against live Wohnzimmer - LED Couch DP 61 white reset."""
    encoded = encode_paint_dp61(tool="white", segment_count=20, version=0)
    assert encoded == "AAAAFAAAAAAA"

    decoded = decode_paint_dp61(encoded)
    assert decoded is not None
    assert decoded["tool"] == "white"
    assert decoded["segment_count"] == 20


def test_dp61_matches_live_floor_lamp_v1_gradient():
    """Exact bit-for-bit match against live Floor Lamp DP 61 v1 gradient capture."""
    encoded = encode_paint_dp61(
        tool="fill",
        hs_color=(30.0, 62.0),
        brightness_pct=51.0,
        gradient=True,
        segment_count=1,
        version=1,
    )
    assert encoded == "AQEBAQAAHgJsAf4="

    decoded = decode_paint_dp61(encoded)
    assert decoded is not None
    assert decoded["version"] == 1
    assert decoded["gradient"] is True
    assert decoded["segment_count"] == 1
    assert decoded["hs"] == [30, 62]
    assert decoded["brightness_pct"] == 51


def test_dp61_eraser_roundtrip():
    """Eraser encodes smearMode=3 with 1-based segment index list."""
    encoded = encode_paint_dp61(
        tool="eraser",
        segment_indices=[5, 3, 5, 19],
        gradient=True,
        segment_count=20,
        version=0,
    )
    decoded = decode_paint_dp61(encoded)
    assert decoded is not None
    assert decoded["tool"] == "eraser"
    assert decoded["gradient"] is True
    assert decoded["indices"] == [3, 5, 19]


def test_dp51_matches_live_iceland_blue():
    """Exact bit-for-bit match against live Gaming - LED Couch 'Iceland blue' DP 51 capture."""
    preset = DREAMLIGHT_PRESETS_BY_ID["iceland_blue"]
    encoded = encode_dreamlight_scene_dp51(
        scene_id=preset["scene_id"],
        animation=preset["animation"],
        speed=preset["speed"],
        brightness_pct=preset["brightness"],
        colors=preset["colors"],
        flags=preset["flags"],
    )
    assert encoded == "ARUKUlLgAABkAMFhALQwALVSAMRj"

    decoded = decode_dreamlight_scene_dp51(encoded)
    assert decoded is not None
    assert decoded["scene_id"] == 21
    assert decoded["animation"] == "flowing"
    assert decoded["speed"] == 82
    assert decoded["brightness"] == 100
    assert decoded["flags"] == 0xE0
    assert decoded["colors"] == [[193, 97], [180, 48], [181, 82], [196, 99]]


def test_dp51_matches_live_wandlicht_scene36():
    """Exact bit-for-bit match against live Wandlicht DP 51 Scene 36 capture."""
    encoded = encode_dreamlight_scene_dp51(
        scene_id=36,
        animation=10,
        speed=75,
        brightness_pct=100,
        flags=0x60,
        colors=[[188, 38], [214, 85], [280, 100], [249, 77]],
    )
    assert encoded == "ASQKS0tgAABkALwmANZVARhkAPlN"


def test_combination_and_minimal_dp61_batching():
    """Combination evenly slices 20 segments and encodes minimal Fill + Brush + Eraser packets."""
    segs = build_combination_segments([[0, 100], [120, 100], [240, 100], [60, 100]], brightness_pct=80)
    assert len(segs) == 20
    assert segs[0] == [0, 100, 80]
    assert segs[5] == [120, 100, 80]
    assert segs[10] == [240, 100, 80]
    assert segs[19] == [60, 100, 80]

    # Erase 2 segments and verify batching produces Fill + 3 Brush + 1 Eraser = 5 packets
    mixed = list(segs)
    mixed[2] = None
    mixed[17] = None
    packets = encode_segments_dp61_packets(mixed, gradient=True)
    assert len(packets) == 5
    decoded_tools = [decode_paint_dp61(p)["tool"] for p in packets]
    assert decoded_tools[0] == "fill"
    assert decoded_tools[-1] == "eraser"
    assert decode_paint_dp61(packets[-1])["indices"] == [3, 18]


def test_dp52_music_encoder():
    """DP 52 encoder produces valid Base64 payload with mode, speed, sensitivity, and colors."""
    b64 = encode_music_dp52(mode="spectrum", sensitivity=75, speed=60, colors=[[280, 100], [190, 90]])
    assert isinstance(b64, str) and len(b64) >= 12


# ---------------------------------------------------------------------------
# 2. Coordinator Auto-Detection & Entity Safety
# ---------------------------------------------------------------------------


def test_coordinator_detects_rgbic_strip_and_config_entities():
    """Wohnzimmer LED Couch detects RGBIC, pixel_count (DP 53), and color_order (DP 101 str) without Aux collision."""
    dps = {
        "20": True,
        "21": "colour",
        "24": "0017028003e8",
        "26": 0,
        "47": 150,
        "53": 150,
        "101": "BGR",
        "61": "AAAAFAAAAAAA",
    }
    coord, _, entry = _make_coordinator(dps, title="Wohnzimmer - LED Couch")
    assert coord.is_light is True
    assert coord.has_aux_light is False
    assert coord.has_rgbic is True
    assert coord.dp_paint == "61"
    assert coord.dp_dream_scene == "51"
    assert coord.dp_music == "52"
    assert coord.pixel_count == 150
    assert coord.color_order == "BGR"
    assert "53" in coord.config_number_dps
    assert "101" in coord.config_select_dps

    # Verify config entities preserve casing and clamp values
    sel = TuyaLocalConfigSelect(
        coordinator=coord,
        entry=entry,
        dp_id="101",
        translation_key="color_order",
        options=coord.config_select_dps["101"]["options"],
    )
    assert sel.current_option == "BGR"

    num = TuyaLocalConfigNumber(
        coordinator=coord,
        entry=entry,
        dp_id="53",
        translation_key="pixel_count",
        min_value=1,
        max_value=1000,
    )
    assert num.native_value == 150.0


def test_dual_channel_floor_lamp_does_not_treat_bool_dp101_as_color_order():
    """Floor lamp with DP 101=True (main power) and DP 102=True (aux power) stays dual-channel."""
    dps = {
        "20": True,
        "21": "white",
        "24": "001e026c01fe",
        "26": 0,
        "101": True,
        "102": True,
        "103": 464,
        "105": "001e026c014d",
        "106": "white",
        "61": "AQEBAQAAHgJsAf4=",
    }
    coord, _, _ = _make_coordinator(dps, title="Wohnzimmer - Floor lamp")
    assert coord.has_aux_light is True
    assert coord.dp_power == "101"
    assert coord.dp_color_order is None
    assert "101" not in coord.config_select_dps
    assert coord.has_rgbic is True
    assert coord.rgbic_paint_version == 1
    assert coord.rgbic_segment_count == 1


def test_standard_non_rgbic_lamp_has_no_rgbic_attributes():
    """Non-RGBIC standard bulb exposes None for extra_state_attributes."""
    dps = {"20": True, "21": "white", "22": 500, "23": 300, "24": "00f003e803e8"}
    coord, _, entry = _make_coordinator(dps, title="Flur - Lampe OG")
    assert coord.has_rgbic is False
    light = TuyaLocalLight(coord, entry)
    assert light.extra_state_attributes is None


def test_rgbic_light_exposes_capabilities_and_updates_on_paint():
    """RGBIC light exposes structured capabilities & live segment buffer after paint/scene calls."""
    dps = {
        "20": True,
        "21": "colour",
        "22": 1000,
        "24": "00f0032003e8",
        "26": 0,
        "47": 36,
        "53": 36,
    }
    coord, _, entry = _make_coordinator(dps)
    coord.async_send_dps = AsyncMock()
    light = TuyaLocalLight(coord, entry)

    attrs = light.extra_state_attributes
    assert attrs is not None
    assert attrs["rgbic_capabilities"]["paint_dp"] == "61"
    assert attrs["rgbic_capabilities"]["scene_dp"] == "51"
    assert attrs["rgbic_capabilities"]["segment_count"] == 20
    assert len(attrs["rgbic_state"]["segments"]) == 20

    # Brush segments 1 and 2 in Red
    asyncio.run(
        coord.async_paint_segments(
            tool="brush", hs_color=[0, 100], brightness_pct=100, segments=[1, 2], gradient=False
        )
    )
    assert coord.rgbic_mode == "paint"
    assert coord.rgbic_segments[0] == [0, 100, 100]
    assert coord.rgbic_segments[1] == [0, 100, 100]
    sent_payload = coord.async_send_dps.call_args.args[0]
    assert sent_payload["21"] == "colour"
    assert decode_paint_dp61(sent_payload["61"])["indices"] == [1, 2]

    # Activate Iceland blue Dreamlight scene
    preset = DREAMLIGHT_PRESETS_BY_ID["iceland_blue"]
    asyncio.run(
        coord.async_set_dreamlight_scene(
            scene_id_str="iceland_blue",
            numeric_scene_id=preset["scene_id"],
            animation=preset["animation"],
            speed=preset["speed"],
            brightness_pct=preset["brightness"],
            colors=preset["colors"],
            flags=preset["flags"],
        )
    )
    assert coord.rgbic_mode == "dreamlight_scene"
    assert coord.rgbic_active_scene_id == "iceland_blue"
    sent_scene = coord.async_send_dps.call_args.args[0]
    assert sent_scene["21"] == "scene"
    assert sent_scene["51"] == "ARUKUlLgAABkAMFhALQwALVSAMRj"


# ---------------------------------------------------------------------------
# 3. Persistent DIY Scene Store & Services
# ---------------------------------------------------------------------------


def test_diy_scene_store_persistence_and_scoping():
    """DIY scenes persist across store reloads and filter cleanly by device_id."""
    backing: dict = {}

    class FakeStore:
        def __init__(self, _hass, _ver, _key):
            pass

        async def async_load(self):
            return dict(backing) if backing else None

        async def async_save(self, data):
            backing.clear()
            backing.update(data)

    import custom_components.tuya_lamp_local.rgbic as rgbic_mod

    orig_store = rgbic_mod.Store
    rgbic_mod.Store = FakeStore
    try:
        hass = MagicMock()
        store = TuyaDiySceneStore(hass)

        saved_global = asyncio.run(
            store.async_save_scene(
                {
                    "name": "Neon Wave",
                    "scene_type": "dreamlight",
                    "animation": "flowing",
                    "speed": 80,
                    "brightness_pct": 95,
                    "colors": [[300, 100], [190, 100]],
                }
            )
        )
        assert saved_global["id"] == "diy_neon_wave"
        assert saved_global["category"] == "diy"

        saved_scoped = asyncio.run(
            store.async_save_scene(
                {
                    "name": "Couch Split",
                    "scene_type": "segments",
                    "device_id": "dev_a",
                    "segments": [[0, 100, 100]] * 10 + [[240, 100, 100]] * 10,
                    "gradient": True,
                }
            )
        )
        assert saved_scoped["scene_type"] == "segments"
        assert len(saved_scoped["segments"]) == 20

        # Reload into fresh store instance
        store2 = TuyaDiySceneStore(hass)
        asyncio.run(store2.async_load())
        assert len(store2.list_scenes(device_id="dev_a")) == 2
        assert len(store2.list_scenes(device_id="dev_b")) == 1  # only global scene

        deleted = asyncio.run(store2.async_delete_scene("diy_neon_wave"))
        assert deleted is True
        assert store2.get_scene("diy_neon_wave") is None
    finally:
        rgbic_mod.Store = orig_store


def test_domain_services_register_and_dispatch():
    """All RGBIC services register cleanly and resolve coordinators by entity_id/device_id."""
    dps = {"20": True, "21": "colour", "24": "00f0032003e8", "47": 36, "53": 36}
    coord, hass, entry = _make_coordinator(dps, device_id="dev_strip_1")
    coord.async_send_dps = AsyncMock()
    hass.data[DOMAIN] = {entry.entry_id: coord}

    # Fake service registry
    registered: dict[tuple[str, str], object] = {}
    hass.services = MagicMock()
    hass.services.has_service = lambda dom, svc: (dom, svc) in registered
    hass.services.async_register = lambda dom, svc, handler, **kw: registered.__setitem__((dom, svc), handler)

    # Fake state lookup with tuya_device_id attribute
    state_obj = MagicMock()
    state_obj.attributes = {"tuya_device_id": "dev_strip_1"}
    hass.states = MagicMock()
    hass.states.get = lambda eid: state_obj if eid == "light.gaming_led_couch" else None

    # Fake DIY store backing
    diy_store = TuyaDiySceneStore(hass)
    diy_store._loaded = True
    diy_store._async_persist = AsyncMock()
    hass.data[DOMAIN]["_diy_scenes"] = diy_store

    _async_register_services(hass)

    for svc in (
        SERVICE_PAINT_SEGMENTS,
        SERVICE_SET_DREAMLIGHT_SCENE,
        SERVICE_SET_MUSIC_MODE,
        SERVICE_SAVE_DIY_SCENE,
        SERVICE_DELETE_DIY_SCENE,
        SERVICE_GET_SCENES,
    ):
        assert (DOMAIN, svc) in registered

    # Call paint_segments via entity_id
    call_paint = MagicMock()
    call_paint.data = {
        "entity_id": "light.gaming_led_couch",
        "tool": "combination",
        "colors": [[0, 100], [220, 100]],
        "gradient": True,
    }
    asyncio.run(registered[(DOMAIN, SERVICE_PAINT_SEGMENTS)](call_paint))
    assert coord.rgbic_mode == "paint"
    assert coord.rgbic_gradient is True

    # Save a DIY scene and retrieve it via get_scenes
    call_save = MagicMock()
    call_save.data = {
        "name": "My Cyan",
        "scene_type": "dreamlight",
        "animation": "flowing",
        "speed": 70,
        "brightness_pct": 90,
        "colors": [[190, 95], [220, 85]],
    }
    save_res = asyncio.run(registered[(DOMAIN, SERVICE_SAVE_DIY_SCENE)](call_save))
    assert save_res["scene"]["id"] == "diy_my_cyan"

    call_get = MagicMock()
    call_get.data = {"entity_id": "light.gaming_led_couch"}
    get_res = asyncio.run(registered[(DOMAIN, SERVICE_GET_SCENES)](call_get))
    assert any(p["id"] == "iceland_blue" for p in get_res["presets"])
    assert any(d["id"] == "diy_my_cyan" for d in get_res["diy_scenes"])

    # Activate the saved DIY scene via set_dreamlight_scene
    call_apply = MagicMock()
    call_apply.data = {"entity_id": "light.gaming_led_couch", "scene_id": "diy_my_cyan"}
    asyncio.run(registered[(DOMAIN, SERVICE_SET_DREAMLIGHT_SCENE)](call_apply))
    assert coord.rgbic_mode == "dreamlight_scene"
    assert coord.rgbic_active_scene_id == "diy_my_cyan"

    # Activate music mode
    call_music = MagicMock()
    call_music.data = {"entity_id": "light.gaming_led_couch", "mode": "rock", "sensitivity": 70}
    asyncio.run(registered[(DOMAIN, SERVICE_SET_MUSIC_MODE)](call_music))
    assert coord.rgbic_mode == "music"

    # Delete DIY scene
    call_del = MagicMock()
    call_del.data = {"id": "diy_my_cyan"}
    asyncio.run(registered[(DOMAIN, SERVICE_DELETE_DIY_SCENE)](call_del))
    assert diy_store.get_scene("diy_my_cyan") is None
