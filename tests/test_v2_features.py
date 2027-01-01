"""Unit tests for Tuya Local Direct v2.0 features."""
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from custom_components.tuya_lamp_local.cloud_qr import parse_datamodel_response
from custom_components.tuya_lamp_local.const import (
    CONF_CATEGORY,
    CONF_DATAMODEL,
    CONF_DEVICE_ID,
    CONF_HOST,
    CONF_LOCAL_KEY,
    CONF_POLL_ONLY,
    CONF_PROTOCOL_VERSION,
    DOMAIN,
    EFFECT_MUSIC,
    MODE_MUSIC,
    MODE_SCENE,
    MODE_WHITE,
    PROTOCOL_322,
    PROTOCOL_342,
    PROTOCOL_352,
    SCENE_LIST_RGBW_1000,
    parse_protocol_version,
)
from custom_components.tuya_lamp_local.coordinator import TuyaCapabilityStore, TuyaLampCoordinator
from custom_components.tuya_lamp_local.diagnostics import async_get_config_entry_diagnostics
from custom_components.tuya_lamp_local.discovery import TuyaDHCPDiscoveryManager
from custom_components.tuya_lamp_local.light import (
    EFFECT_OFF,
    TuyaLocalAuroraAmbientLight,
    TuyaLocalAuroraEffectLight,
    TuyaLocalAuxLight,
    TuyaLocalLight,
)
from custom_components.tuya_lamp_local.number import TuyaLocalCountdownNumber
from custom_components.tuya_lamp_local.select import TuyaLocalConfigSelect
from custom_components.tuya_lamp_local.sensor import ENERGY_SENSOR_SPECS, TuyaLocalEnergySensor
from custom_components.tuya_lamp_local.switch import TuyaLocalConfigSwitch, TuyaLocalSwitch


def _make_entry(data=None, options=None, title="Test Device", entry_id="entry_1"):
    entry = MagicMock()
    entry.entry_id = entry_id
    entry.title = title
    entry.data = {
        CONF_HOST: "192.168.1.50",
        CONF_DEVICE_ID: "bf1234567890abcdef",
        CONF_LOCAL_KEY: "0123456789abcdef",
        CONF_PROTOCOL_VERSION: "3.4",
        **(data or {}),
    }
    entry.options = options or {}
    return entry


def _make_hass():
    hass = MagicMock()
    hass.data = {DOMAIN: {}}

    async def _run_in_executor(fn, *args):
        return fn(*args)

    hass.async_add_executor_job = _run_in_executor
    return hass


def test_parse_protocol_version_and_device22():
    assert parse_protocol_version("3.3") == (3.3, False)
    assert parse_protocol_version("3.5") == (3.5, False)
    assert parse_protocol_version("3.2") == (3.2, False)
    assert parse_protocol_version(PROTOCOL_322) == (3.3, True)
    assert parse_protocol_version(PROTOCOL_342) == (3.4, True)
    assert parse_protocol_version(PROTOCOL_352) == (3.5, True)
    assert parse_protocol_version("auto") == (3.3, False)


def test_energy_sensors_and_force_dps_detection():
    hass = _make_hass()
    entry = _make_entry(data={CONF_CATEGORY: "cz"}, title="Waschmaschine Steckdose")
    coord = TuyaLampCoordinator(hass, entry)

    dps = {
        "1": True,
        "17": 1250,   # 1.250 kWh (scale 0.001)
        "18": 450,    # 450 mA (scale 1.0)
        "19": 1025,   # 102.5 W (scale 0.1)
        "20": 2314,   # 231.4 V (scale 0.1)
    }
    coord._detect_datapoint_layout(dps)
    coord.data = {"dps": dps}

    assert coord.is_switch is True
    assert coord.switch_dps == {"1": "Steckdose"}
    assert set(coord.force_dps) == {18, 19, 20}

    spec_by_dp = {s.dp_id: s for s in ENERGY_SENSOR_SPECS}
    power_sensor = TuyaLocalEnergySensor(coord, entry, spec_by_dp["19"])
    voltage_sensor = TuyaLocalEnergySensor(coord, entry, spec_by_dp["20"])
    current_sensor = TuyaLocalEnergySensor(coord, entry, spec_by_dp["18"])
    energy_sensor = TuyaLocalEnergySensor(coord, entry, spec_by_dp["17"])

    assert power_sensor.native_value == 102.5
    assert voltage_sensor.native_value == 231.4
    assert current_sensor.native_value == 450
    assert energy_sensor.native_value == 1.25


def test_datamodel_hints_override_ranges_and_scales():
    raw_cloud_resp = {
        "result": {
            "dpStatusRelationDTOS": [
                {
                    "dpId": 19,
                    "dpCode": "cur_power",
                    "supportLocal": True,
                    "valueType": "Integer",
                    "valueDesc": '{"min":0,"max":50000,"scale":2,"step":1,"unit":"W"}',
                },
                {
                    "dpId": 22,
                    "dpCode": "bright_value_v2",
                    "supportLocal": True,
                    "valueType": "Integer",
                    "valueDesc": '{"min":20,"max":800,"scale":0,"step":1}',
                },
                {
                    "dpId": 99,
                    "dpCode": "cloud_only_flag",
                    "supportLocal": False,
                    "valueType": "Boolean",
                    "valueDesc": "{}",
                },
            ]
        }
    }
    parsed = parse_datamodel_response(raw_cloud_resp)
    assert len(parsed) == 2
    assert parsed[0]["id"] == "19"
    assert parsed[0]["name"] == "cur_power"

    hass = _make_hass()
    entry = _make_entry(data={CONF_DATAMODEL: parsed})
    coord = TuyaLampCoordinator(hass, entry)

    assert coord.power_scale == pytest.approx(0.01)
    assert coord.brightness_min == 20
    assert coord.brightness_max == 800


@pytest.mark.asyncio
async def test_light_effects_and_music_mode():
    hass = _make_hass()
    entry = _make_entry(data={CONF_CATEGORY: "dj"}, title="Wohnzimmer Lampe")
    coord = TuyaLampCoordinator(hass, entry)
    dps = {
        "20": True,
        "21": "white",
        "22": 500,
        "23": 500,
        "24": "007803e803e8",
        "25": SCENE_LIST_RGBW_1000["Night"],
    }
    coord._detect_datapoint_layout(dps)
    coord.data = {"dps": dps}
    coord.async_send_dps = AsyncMock()

    light = TuyaLocalLight(coord, entry)
    assert "Rainbow" in (light.effect_list or [])
    assert EFFECT_MUSIC in (light.effect_list or [])
    assert light.effect == EFFECT_OFF

    await light.async_turn_on(effect="Rainbow")
    coord.async_send_dps.assert_awaited_with(
        {"20": True, "21": MODE_SCENE, "25": SCENE_LIST_RGBW_1000["Rainbow"]}
    )

    coord.data["dps"]["21"] = MODE_SCENE
    coord.data["dps"]["25"] = SCENE_LIST_RGBW_1000["Rainbow"]
    assert light.effect == "Rainbow"

    await light.async_turn_on(effect=EFFECT_MUSIC)
    coord.async_send_dps.assert_awaited_with({"20": True, "21": MODE_MUSIC})

    coord.data["dps"]["21"] = MODE_MUSIC
    assert light.effect == EFFECT_MUSIC

    await light.async_turn_on(effect=EFFECT_OFF)
    coord.async_send_dps.assert_awaited_with({"20": True, "21": MODE_WHITE})


@pytest.mark.asyncio
async def test_aux_light_effects():
    hass = _make_hass()
    entry = _make_entry(title="Stehlampe")
    coord = TuyaLampCoordinator(hass, entry)
    dps = {
        "20": True,
        "101": True,
        "102": True,
        "103": 800,
        "105": "00f003e803e8",
        "106": "white",
        "107": SCENE_LIST_RGBW_1000["Soft"],
    }
    coord._detect_datapoint_layout(dps)
    coord.data = {"dps": dps}
    coord.async_send_dps = AsyncMock()

    aux = TuyaLocalAuxLight(coord, entry)
    await aux.async_turn_on(effect="Soft")
    coord.async_send_dps.assert_awaited_with(
        {"102": True, "20": True, "106": MODE_SCENE, "107": SCENE_LIST_RGBW_1000["Soft"]}
    )


@pytest.mark.asyncio
async def test_config_select_and_config_switch_entities():
    hass = _make_hass()
    entry = _make_entry(data={CONF_CATEGORY: "cz"}, title="Steckdose Flur")
    coord = TuyaLampCoordinator(hass, entry)
    dps = {
        "1": True,
        "38": "memory",
        "40": "relay",
        "41": False,
    }
    coord._detect_datapoint_layout(dps)
    coord.data = {"dps": dps}
    coord.async_send_dps = AsyncMock()

    assert "38" in coord.config_select_dps
    assert "40" in coord.config_select_dps
    assert "41" in coord.config_switch_dps

    sel = TuyaLocalConfigSelect(
        coord,
        entry,
        dp_id="38",
        translation_key=coord.config_select_dps["38"]["translation_key"],
        options=coord.config_select_dps["38"]["options"],
    )
    assert sel.current_option == "memory"
    await sel.async_select_option("off")
    coord.async_send_dps.assert_awaited_with({"38": "off"})

    cfg_sw = TuyaLocalConfigSwitch(
        coord,
        entry,
        dp_id="41",
        translation_key=coord.config_switch_dps["41"]["translation_key"],
    )
    assert cfg_sw.is_on is False
    await cfg_sw.async_turn_on()
    coord.async_send_dps.assert_awaited_with({"41": True})


@pytest.mark.asyncio
async def test_diagnostics_redacts_sensitive_fields():
    hass = _make_hass()
    entry = _make_entry(data={CONF_CATEGORY: "dj"}, title="Deckenlampe")
    coord = TuyaLampCoordinator(hass, entry)
    coord._detect_datapoint_layout({"20": True, "21": "white", "22": 600})
    coord.data = {"dps": {"20": True, "21": "white", "22": 600}}
    hass.data[DOMAIN][entry.entry_id] = coord

    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["entry_data"][CONF_LOCAL_KEY] == "**REDACTED**"
    assert diag["entry_data"][CONF_DEVICE_ID] == "**REDACTED**"
    assert diag["entry_data"][CONF_HOST] == "**REDACTED**"
    assert diag["coordinator"]["layout"]["dp_power"] == "20"
    assert diag["coordinator"]["live_dps"]["22"] == 600


@pytest.mark.asyncio
async def test_conservative_dhcp_ip_recovery_verifies_before_updating():
    hass = _make_hass()
    entry = _make_entry(data={CONF_HOST: "192.168.1.50", CONF_DEVICE_ID: "dev_abc"})
    hass.config_entries.async_entries.return_value = [entry]

    validate_mock = MagicMock(return_value=(True, "3.4", {"dps": {"20": True}}))
    mgr = TuyaDHCPDiscoveryManager(hass, validate_mock)

    with patch(
        "custom_components.tuya_lamp_local.discovery._sync_active_lan_scan",
        return_value={"dev_abc": {"ip": "192.168.1.99", "version": "3.4"}},
    ):
        mgr._pending_ids.add("dev_abc")
        with patch("asyncio.sleep", new_callable=AsyncMock):
            await mgr._async_run_recovery()

    validate_mock.assert_called_once()
    hass.config_entries.async_update_entry.assert_called_once()
    updated_data = hass.config_entries.async_update_entry.call_args.kwargs["data"]
    assert updated_data[CONF_HOST] == "192.168.1.99"


@pytest.mark.asyncio
async def test_switch_restore_entity_fallback_before_live_data():
    hass = _make_hass()
    entry = _make_entry(data={CONF_CATEGORY: "cz"}, title="Steckdose")
    coord = TuyaLampCoordinator(hass, entry)
    coord.data = {}

    sw = TuyaLocalSwitch(coord, entry, dp_id="1")
    fake_state = MagicMock()
    fake_state.state = "on"
    sw.async_get_last_state = AsyncMock(return_value=fake_state)

    await sw.async_added_to_hass()
    assert sw.is_on is True

    # Once live data arrives, live DP takes precedence
    coord.data = {"dps": {"1": False}}
    assert sw.is_on is False


def test_coordinator_poll_only_and_failure_callback():
    hass = _make_hass()
    entry = _make_entry(options={CONF_POLL_ONLY: True})
    coord = TuyaLampCoordinator(hass, entry)
    assert coord.poll_only is True

    # start_push must be a no-op when poll_only=True
    coord.start_push()
    assert coord.push_running is False

    cb = MagicMock()
    coord.set_rediscovery_callback(cb)
    coord._record_failure()
    coord._record_failure()
    cb.assert_not_called()
    coord._record_failure()
    cb.assert_called_once_with(coord.device_id)
    coord._record_success()
    assert coord.consecutive_failures == 0


@pytest.mark.asyncio
async def test_countdown_timer_number_entity_for_socket_and_light():
    hass = _make_hass()
    entry = _make_entry(data={CONF_CATEGORY: "cz"}, title="Steckdose")
    coord = TuyaLampCoordinator(hass, entry)
    dps = {"1": True, "9": 300}
    coord._detect_datapoint_layout(dps)
    coord.data = {"dps": dps}
    coord.async_send_dps = AsyncMock()

    assert "9" in coord.countdown_dps
    num = TuyaLocalCountdownNumber(
        coord,
        entry,
        dp_id="9",
        max_value=coord.countdown_dps["9"]["max_value"],
    )
    assert num.native_value == 300.0
    await num.async_set_native_value(600)
    coord.async_send_dps.assert_awaited_with({"9": 600})

    # Light countdown on DP 26
    entry_light = _make_entry(data={CONF_CATEGORY: "dj"}, title="Lampe")
    coord_light = TuyaLampCoordinator(hass, entry_light)
    dps_light = {"20": True, "21": "white", "22": 500, "26": 120}
    coord_light._detect_datapoint_layout(dps_light)
    assert "26" in coord_light.countdown_dps


@pytest.mark.asyncio
async def test_light_smooth_transition_steps_and_cancels():
    hass = _make_hass()
    entry = _make_entry(data={CONF_CATEGORY: "dj"}, title="Deckenlampe")
    coord = TuyaLampCoordinator(hass, entry)
    dps = {"20": True, "21": "white", "22": 100, "23": 500}
    coord._detect_datapoint_layout(dps)
    coord.data = {"dps": dps}
    sent = []

    async def fake_send(payload):
        sent.append(dict(payload))
        coord.data["dps"].update(payload)

    coord.async_send_dps = fake_send

    light = TuyaLocalLight(coord, entry)
    with patch("asyncio.sleep", new_callable=AsyncMock):
        await light.async_turn_on(brightness=255, transition=1.0)
        assert light._transition_task is not None
        await light._transition_task

    assert len(sent) >= 2
    assert sent[-1]["22"] == 1000
    assert light.translation_key is None


def test_dual_fixture_cct_only_aux_light_and_translation_keys():
    hass = _make_hass()
    entry = _make_entry(title="Stehlampe")
    coord = TuyaLampCoordinator(hass, entry)
    # Aux reports power 102, brightness 103, cct 104, mode 106, but NO color DP 105
    dps = {
        "20": True,
        "101": True,
        "21": "white",
        "22": 800,
        "102": True,
        "103": 500,
        "104": 400,
        "106": "white",
    }
    coord._detect_datapoint_layout(dps)
    assert coord.has_aux_light is True
    assert coord.has_aux_brightness is True
    assert coord.has_aux_color_temp is True
    assert coord.has_aux_color is False

    main = TuyaLocalLight(coord, entry)
    aux = TuyaLocalAuxLight(coord, entry)
    assert main.translation_key == "main_light"
    assert aux._attr_translation_key == "aux_light"


def test_start_push_and_discovery_use_background_task():
    hass = _make_hass()
    entry = _make_entry(data={CONF_PROTOCOL_VERSION: "3.3"})
    coord = TuyaLampCoordinator(hass, entry)

    def _capture_entry_bg(_hass, coro, name=None):
        coro.close()
        task = MagicMock()
        task.done.return_value = False
        return task

    entry.async_create_background_task = MagicMock(side_effect=_capture_entry_bg)
    hass.async_create_task = MagicMock()

    coord.start_push()
    entry.async_create_background_task.assert_called_once()
    hass.async_create_task.assert_not_called()
    assert coord.push_running is True

    # Discovery manager must also use hass.async_create_background_task
    def _capture_hass_bg(coro, name=None):
        coro.close()
        task = MagicMock()
        task.done.return_value = False
        return task

    hass.async_create_background_task = MagicMock(side_effect=_capture_hass_bg)
    mgr = TuyaDHCPDiscoveryManager(hass, MagicMock())
    # Must work even right after system boot when time.monotonic() < RECOVERY_COOLDOWN_SECONDS
    with patch("custom_components.tuya_lamp_local.discovery.time.monotonic", return_value=12.0):
        mgr.notify_device_offline("dev_123")
    hass.async_create_background_task.assert_called_once()
    hass.async_create_task.assert_not_called()


def test_protocol_auto_recovers_from_none_and_stuck_32():
    from homeassistant.helpers.update_coordinator import UpdateFailed

    hass = _make_hass()
    entry = _make_entry(data={CONF_PROTOCOL_VERSION: "auto"}, title="Gaming - LED Couch")
    coord = TuyaLampCoordinator(hass, entry)
    # Simulate device stuck on 3.2 where status() returns None
    coord.protocol_str = "3.2"

    fake_dev = MagicMock()
    fake_dev.real_local_key = b"0123456789abcdef"
    fake_dev.socket = None
    versions_tried = []

    def _set_ver(v):
        versions_tried.append(v)

    fake_dev.set_version.side_effect = _set_ver
    # First call (3.2) returns None; next probe (3.3) succeeds with DPS
    fake_dev.status.side_effect = [None, {"dps": {"20": True, "21": "colour"}}]
    coord._device = fake_dev

    res = coord._sync_fetch_status()
    assert res["dps"] == {"20": True, "21": "colour"}
    assert coord.protocol_str == "3.3"
    assert 3.3 in versions_tried

    # If ALL candidates return None, must raise UpdateFailed cleanly (never TypeError)
    coord2 = TuyaLampCoordinator(hass, entry)
    fake_dev2 = MagicMock()
    fake_dev2.socket = None
    fake_dev2.status.return_value = None
    coord2._device = fake_dev2
    with pytest.raises(UpdateFailed):
        coord2._sync_fetch_status()


@pytest.mark.asyncio
async def test_power_memory_dp33_select_roundtrip():
    hass = _make_hass()
    entry = _make_entry(data={CONF_CATEGORY: "dj"}, title="Garten - Grilllicht")
    coord = TuyaLampCoordinator(hass, entry)
    live_b64 = "AAEAIgNvAiUB/wPo"  # ver=0, mode=1 (memory), H=34, S=879, V=549, B=511, T=1000
    dps = {"20": False, "21": "white", "22": 1000, "24": "0022036f0225", "33": live_b64}
    coord._detect_datapoint_layout(dps)
    coord.data = {"dps": dps}
    coord.async_send_dps = AsyncMock()

    assert "33" in coord.config_select_dps
    meta = coord.config_select_dps["33"]
    assert meta["codec"] == "power_memory_dp33"

    sel = TuyaLocalConfigSelect(
        coord,
        entry,
        dp_id="33",
        translation_key=meta["translation_key"],
        options=meta["options"],
        codec=meta["codec"],
    )
    assert sel.current_option == "memory"

    await sel.async_select_option("initial")
    sent = coord.async_send_dps.call_args.args[0]
    assert "33" in sent
    import base64

    orig_bytes = base64.b64decode(live_b64)
    new_bytes = base64.b64decode(sent["33"])
    assert new_bytes[0] == orig_bytes[0]
    assert new_bytes[1] == 0  # initial
    assert new_bytes[2:] == orig_bytes[2:]  # color/brightness bytes preserved


def test_dual_fixture_without_dp104_does_not_default_aux_color_temp():
    hass = _make_hass()
    entry = _make_entry(title="Wohnzimmer - Floor lamp 2")
    coord = TuyaLampCoordinator(hass, entry)
    dps = {
        "20": False,
        "21": "white",
        "24": "001e032003e8",
        "101": False,
        "102": False,
        "103": 1000,
        "105": "001e032003e8",
        "106": "white",
        "107": "01464601000003e803e800000000",
    }
    coord._detect_datapoint_layout(dps)
    assert coord.has_aux_light is True
    assert coord.has_aux_color_temp is False
    assert coord.dp_aux_color_temp is None
    assert coord.has_aux_brightness is True
    assert coord.has_aux_color is True


@pytest.mark.asyncio
async def test_aurora_3channel_smart_floor_lamp_full_workflow():
    from homeassistant.components.light import ColorMode

    hass = _make_hass()
    entry = _make_entry(
        data={CONF_CATEGORY: "dd", CONF_PROTOCOL_VERSION: "3.5"},
        title="Aurora Lampe Couch",
    )
    coord = TuyaLampCoordinator(hass, entry)
    # Live payload captured from Aurora Lampe Couch (.72) + optional DP 110 from (.69)
    dps = {
        "20": True,
        "22": 238,
        "23": 0,
        "24": "002B02C803E8",
        "26": 0,
        "101": True,
        "102": True,
        "103": False,
        "104": "3",
        "107": "4",
        "109": 30,
        "110": 1000,
    }
    coord._detect_datapoint_layout(dps)
    coord.data = {"dps": dict(dps)}
    coord.async_send_dps = AsyncMock()

    assert coord.is_aurora_lamp is True
    assert coord.has_aux_light is False
    assert coord.has_rgbic is False  # Must NOT fabricate DP 51/52/61 despite category='dd'
    assert "109" in coord.config_number_dps
    assert "26" in coord.countdown_dps

    white = TuyaLocalLight(coord, entry)
    ambient = TuyaLocalAuroraAmbientLight(coord, entry)
    aurora = TuyaLocalAuroraEffectLight(coord, entry)

    assert white.translation_key == "white_light"
    assert white.is_on is False
    assert ColorMode.COLOR_TEMP in white.supported_color_modes
    assert white.brightness == 59  # 238/1000 -> ~23%

    assert ambient.is_on is True
    assert ambient.supported_color_modes == {ColorMode.HS}
    assert ambient.hs_color == (43.0, 71.2)
    assert ambient.brightness == 255
    assert ambient.effect == "Ambient Mode 4"

    assert aurora.is_on is True
    assert aurora.supported_color_modes == {ColorMode.BRIGHTNESS}
    assert aurora.effect == "Blue"
    assert "Green & Blue" in (aurora.effect_list or [])

    # Turning on Aurora with new effect sends DP 101 + master DP 20 + DP 104
    await aurora.async_turn_on(effect="Green & Blue", brightness=128)
    sent_aurora = coord.async_send_dps.call_args.args[0]
    assert sent_aurora["101"] is True
    assert sent_aurora["20"] is True
    assert sent_aurora["104"] == "6"
    assert "110" in sent_aurora

    # Turning off Aurora while Ambient is still ON must NOT turn off master DP 20
    await aurora.async_turn_off()
    assert coord.async_send_dps.call_args.args[0] == {"101": False}

    # Turning off Ambient when Aurora and White are OFF must also turn off master DP 20
    coord.data["dps"]["101"] = False
    coord.data["dps"]["103"] = False
    await ambient.async_turn_off()
    assert coord.async_send_dps.call_args.args[0] == {"102": False, "20": False}

    # Turning on Ambient with color sends DP 102 + DP 20 + DP 24
    await ambient.async_turn_on(hs_color=(240.0, 100.0), brightness=255)
    sent_amb = coord.async_send_dps.call_args.args[0]
    assert sent_amb["102"] is True
    assert sent_amb["20"] is True
    assert sent_amb["24"] == "00f003e803e8"


def test_safe_int_prevents_crash_on_string_or_bool_dps():
    hass = _make_hass()
    entry = _make_entry(data={CONF_CATEGORY: "dj"}, title="Faulty DP Test")
    coord = TuyaLampCoordinator(hass, entry)
    coord._detect_datapoint_layout({"20": True, "21": "white", "22": 500, "23": 500})
    # Inject invalid types (bool and non-numeric string) at runtime
    coord.data = {"dps": {"20": True, "21": "white", "22": False, "23": "invalid"}}

    light = TuyaLocalLight(coord, entry)
    # Must not raise ValueError or treat False as brightness 0
    assert light.brightness == 255
    assert light.color_temp_kelvin == 2700


def test_capability_store_persists_rgbic_and_power_memory_across_restart():
    hass = _make_hass()
    hass.async_create_background_task = MagicMock(side_effect=lambda coro, name=None: (coro.close(), MagicMock())[1])
    store = TuyaCapabilityStore(hass)
    store._loaded = True

    # 1. Dual-channel Leinwand L sees DP 51/52/61 at runtime
    entry1 = _make_entry(data={CONF_DEVICE_ID: "leinwand_l_id", CONF_CATEGORY: ""}, title="Leinwand L")
    coord1 = TuyaLampCoordinator(hass, entry1, capability_store=store)
    coord1._detect_datapoint_layout({
        "20": True, "21": "white", "24": "001e032003e8",
        "101": True, "102": False, "103": 1000, "105": "001e032003e8", "106": "white",
        "51": "AWMAMjIAAABkACBk", "52": "AQEDEGQyAQ==", "61": "AQEAAQAAHgMgA+g=",
    })
    assert coord1.has_rgbic is True

    # Simulate HA restart: cold status() omits DP 51/52/61
    coord1_restarted = TuyaLampCoordinator(hass, entry1, capability_store=store)
    coord1_restarted._detect_datapoint_layout({
        "20": True, "21": "white", "24": "001e032003e8",
        "101": True, "102": False, "103": 1000, "105": "001e032003e8", "106": "white",
    })
    assert coord1_restarted.has_rgbic is True
    assert coord1_restarted.dp_paint == "61"
    assert coord1_restarted.dp_dream_scene == "51"
    assert coord1_restarted.dp_music == "52"

    # 2. Ambilight sees DP 33 power_memory, then restarts without DP 33 in cold status()
    entry2 = _make_entry(data={CONF_DEVICE_ID: "ambilight_id", CONF_CATEGORY: "dj"}, title="Ambilight")
    coord2 = TuyaLampCoordinator(hass, entry2, capability_store=store)
    coord2._detect_datapoint_layout({"20": True, "21": "colour", "22": 400, "24": "00b6026c03e8", "33": "AAEA8gF8A+gDogPo"})
    assert "33" in coord2.config_select_dps

    coord2_restarted = TuyaLampCoordinator(hass, entry2, capability_store=store)
    coord2_restarted._detect_datapoint_layout({"20": False, "21": "colour", "22": 400, "24": "00b6026c03e8"})
    assert "33" in coord2_restarted.config_select_dps


def test_empty_host_uses_auto_and_caches_resolved_ip():
    hass = _make_hass()
    entry = _make_entry(data={CONF_HOST: "", CONF_PROTOCOL_VERSION: "3.5"}, title="Light Bar 2")
    coord = TuyaLampCoordinator(hass, entry)

    fake_bulb = MagicMock()
    fake_bulb.address = "192.168.178.145"
    with patch("custom_components.tuya_lamp_local.coordinator.tinytuya.BulbDevice", return_value=fake_bulb) as mock_cls:
        coord._get_device()
        assert mock_cls.call_args.kwargs["address"] == "Auto"
        assert coord.host == "192.168.178.145"


@pytest.mark.asyncio
async def test_resolve_devices_ips_probes_v35_and_skips_configured_ips():
    from custom_components.tuya_lamp_local.config_flow import _async_resolve_devices_ips

    hass = _make_hass()
    existing = _make_entry(
        data={CONF_DEVICE_ID: "existing_dev", CONF_HOST: "192.168.178.144"},
        title="Light Bar 1",
    )
    hass.config_entries.async_entries.return_value = [existing]

    devices = [
        {"id": "new_v35_dev", "key": "1234567890abcdef", "ip": "", "version": "auto"},
    ]

    probed_calls = []

    def _fake_bulb(dev_id, address, local_key, version):
        probed_calls.append((address, version))
        bulb = MagicMock()
        # Only succeeds on v3.5 at 192.168.178.145 (fails on v3.3!)
        if address == "192.168.178.145" and version == 3.5:
            bulb.status.return_value = {"dps": {"20": True}}
        else:
            bulb.status.return_value = {"Error": "Wrong protocol"}
        return bulb

    with (
        patch(
            "custom_components.tuya_lamp_local.config_flow._async_scan_subnet_tuya_ports",
            new=AsyncMock(return_value=["192.168.178.145", "192.168.178.199"]),
        ) as scan_mock,
        patch(
            "custom_components.tuya_lamp_local.config_flow.tinytuya.BulbDevice",
            side_effect=_fake_bulb,
        ),
    ):
        await _async_resolve_devices_ips(hass, devices, lan_mapping={})

    # Verify already-configured IP 192.168.178.144 was passed in skip_ips
    assert "192.168.178.144" in scan_mock.call_args.kwargs["skip_ips"]
    assert devices[0]["ip"] == "192.168.178.145"
    assert devices[0]["version"] == "3.5"


@pytest.mark.asyncio
async def test_save_cached_devices_preserves_known_ip_and_version():
    from custom_components.tuya_lamp_local.config_flow import _async_save_cached_devices

    hass = _make_hass()
    hass.data[DOMAIN]["cached_devices"] = {
        "dev_1": {
            "id": "dev_1",
            "name": "Aurora Lampe Couch",
            "key": "k1",
            "ip": "192.168.178.72",
            "version": "3.5",
            "datamodel": [{"id": "20", "name": "switch_led"}],
        }
    }

    fake_store = MagicMock()
    fake_store.async_save = AsyncMock()
    with patch("custom_components.tuya_lamp_local.config_flow.Store", return_value=fake_store):
        await _async_save_cached_devices(
            hass,
            {
                "dev_1": {
                    "id": "dev_1",
                    "name": "Aurora Lampe Couch",
                    "key": "k1",
                    "ip": "",
                    "version": "auto",
                    "datamodel": [],
                }
            },
        )

    saved = hass.data[DOMAIN]["cached_devices"]["dev_1"]
    assert saved["ip"] == "192.168.178.72"
    assert saved["version"] == "3.5"
    assert saved["datamodel"] == [{"id": "20", "name": "switch_led"}]


def test_sync_scan_lan_uses_poll_false_and_wantids():
    from custom_components.tuya_lamp_local.config_flow import _sync_scan_lan

    fake_scanner = MagicMock()
    fake_scanner.devices.return_value = {
        "192.168.178.72": {"gwId": "dev_a", "version": "3.5"},
        "87.173.37.213": {"gwId": "dev_wan", "version": "3.5"},
    }
    with patch("custom_components.tuya_lamp_local.config_flow.tinytuya.scanner", fake_scanner, create=True):
        mapping = _sync_scan_lan(want_ids=["dev_a"], scantime=7)

    fake_scanner.devices.assert_called_once_with(
        verbose=False,
        scantime=7,
        color=False,
        poll=False,
        wantids=["dev_a"],
    )
    assert mapping == {"dev_a": {"ip": "192.168.178.72", "version": "3.5"}}




