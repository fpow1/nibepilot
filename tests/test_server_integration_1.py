"""NibePilot server integration tests, part 1 of 4 (split from test_nibepilot.py in v1.9.22)."""

from __future__ import annotations

import asyncio
import copy
import json
import sys
import tempfile
import unittest
from typing import Any
from pathlib import Path

PROJECT_APP_DIR = Path(__file__).resolve().parent.parent / "nibepilot"
sys.path.insert(0, str(PROJECT_APP_DIR))

from backend.config_store import DEFAULT_CONFIG, ConfigStore  # noqa: E402
from backend.engine.controller import ControlEngine  # noqa: E402
from backend.engine.price_trading import classify_price_levels  # noqa: E402
from backend.engine.vv_ai import week_hour_index  # noqa: E402
from backend.ha_client import HomeAssistantClient, nibe_write_context  # noqa: E402
from backend.history_store import HistoryStore  # noqa: E402
from backend.engine.safety_validator import SafetyValidator  # noqa: E402
from backend.main import (  # noqa: E402
    HttpRequestError,
    NibePilotApp,
    _listen_host,
    _normalize_ingress_path,
    _read_http_request,
    route_request,
)



class NibePilotServerIntegrationTests1(unittest.TestCase):
    def test_api_routes_discovery_vvai_reset_and_ingress(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                await app.initialize()

                raw_boot = await route_request(app, "GET", "/api/bootstrap", {}, b"")
                body_boot = json.loads(raw_boot.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                self.assertEqual(len(body_boot["evaluation"]["vv_ai"]["weekly_chart"]), 168)
                self.assertFalse(body_boot["config"]["indoor"]["enabled"])
                self.assertFalse(body_boot["config"]["price"]["enabled"])
                self.assertIsNotNone(body_boot["telemetry"]["supply_pump_speed"])
                self.assertIsNotNone(body_boot["telemetry"]["brine_pump_speed"])
                self.assertTrue(body_boot["telemetry"]["compressor_running"])
                self.assertIsNone(body_boot["telemetry"]["compressor_freq"])

                raw_disc = await route_request(app, "POST", "/api/discover", {}, b"{}")
                body_disc = json.loads(raw_disc.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                matched = body_disc["matched_entities"]
                self.assertEqual(matched["supply_pump_speed"], "sensor.nibe_gp1_supply_pump_speed_43437")
                self.assertEqual(matched["brine_pump_speed"], "sensor.nibe_gp2_brine_pump_speed_43439")
                self.assertEqual(matched["compressor_state"], "sensor.nibe_compressor_state_43427")
                self.assertEqual(matched["heat_curve_write_s1"], "number.nibe_heat_curve_s1_47007")
                self.assertEqual(matched["stop_heating_write"], "number.nibe_stop_heating_47375")
                self.assertEqual(matched["stop_additive_write"], "number.nibe_stop_additive_47376")

                raw_boost = await route_request(app, "POST", "/api/boost_hotwater", {}, b"{}")
                body_boost = json.loads(raw_boost.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                self.assertTrue(body_boost["ok"])

                raw_reset = await route_request(app, "POST", "/api/vv_ai/reset", {}, b"{}")
                body_reset = json.loads(raw_reset.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                self.assertEqual(sum(body_reset["evaluation"]["vv_ai"]["profile_168"]), 0.0)

                raw_cfg_reset = await route_request(app, "POST", "/api/config/reset", {}, b"{}")
                body_cfg_reset = json.loads(raw_cfg_reset.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                self.assertFalse(body_cfg_reset["config"]["hotwater"]["enabled"])

                norm = _normalize_ingress_path(
                    "/api/hassio_ingress/xyz987/index.html",
                    {"x-ingress-path": "/api/hassio_ingress/xyz987"},
                )
                raw_html = await route_request(app, "GET", norm, {}, b"")
                self.assertIn(b"vvAiCanvas", raw_html)
                self.assertIn(b"./js/utils.js", raw_html)

                # Read-only /api/state endpoint for browser polling
                raw_state = await route_request(app, "GET", "/api/state", {"hours": ["24"]}, b"")
                body_state = json.loads(raw_state.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                self.assertIn("history", body_state)
                self.assertIn("evaluation", body_state)

                # Modular JS static file serving
                raw_js = await route_request(app, "GET", "/js/utils.js", {}, b"")
                self.assertIn(b"escapeHtml", raw_js)

                # Payload size guard (413 Payload Too Large on >1 MB Content-Length)
                reader = asyncio.StreamReader()
                reader.feed_data(b"POST /api/config HTTP/1.1\r\nContent-Length: 5000000\r\n\r\n")
                reader.feed_eof()
                with self.assertRaises(HttpRequestError) as ctx:
                    await _read_http_request(reader)
                self.assertEqual(ctx.exception.status, 413)

        asyncio.run(_run())

    def test_state_diff_guard_targeted_ha_reads_twoway_sync_and_timezone(self) -> None:
        # 1. Explicit ZoneInfo timezone verification (UTC vs Europe/Stockholm)
        winter_utc_ts = 1_736_920_800.0  # 2025-01-15 06:00:00 UTC == 07:00 Europe/Stockholm (Wed)
        idx_utc = week_hour_index(winter_utc_ts, "UTC")
        idx_sto = week_hour_index(winter_utc_ts, "Europe/Stockholm")
        self.assertEqual(idx_sto - idx_utc, 1)

        async def _run_ha_hardening() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                app.ha.base_url = "http://supervisor/core/api"
                app.ha.token = "fake_supervisor_token"
                app.ha.mode = "supervisor"

                fake_ha_db = {
                    "sensor.nibe_bt1_40004": {"entity_id": "sensor.nibe_bt1_40004", "state": "-3.5", "attributes": {}},
                    "number.nibe_offset_s1_47011": {"entity_id": "number.nibe_offset_s1_47011", "state": "3", "attributes": {}},
                    "number.nibe_heat_curve_s1_47007": {"entity_id": "number.nibe_heat_curve_s1_47007", "state": "8", "attributes": {}},
                }
                calls = []

                async def fake_http(method: str, path: str, payload=None):
                    calls.append((method, path, payload))
                    if method == "GET" and path.startswith("/states/"):
                        eid = path.split("/states/", 1)[1]
                        if eid in fake_ha_db:
                            return fake_ha_db[eid]
                        import urllib.error
                        raise urllib.error.HTTPError(path, 404, "Not Found", {}, None)
                    if method == "POST" and path.startswith("/services/number/set_value"):
                        fake_ha_db[payload["entity_id"]]["state"] = str(payload["value"])
                        return {}
                    if method == "POST" and path.startswith("/states/"):
                        return {}
                    raise AssertionError(f"Unexpected HTTP call: {method} {path}")

                app.ha._http = fake_http  # type: ignore[method-assign]

                app.config_store.update({
                    "operation_mode": "active",
                    "entities": {
                        "outdoor_temp": "sensor.nibe_bt1_40004",
                        "curve_offset_s1": "number.nibe_offset_s1_47011",
                        "heat_curve_write_s1": "number.nibe_heat_curve_s1_47007",
                        "return_temp": "sensor.deleted_entity_40012",
                    },
                })

                # A) With ALL heating modules OFF:
                # - Targeted reads ONLY call /states/<eid> (never full /states)
                # - Physical pump values (curve=8, offset=+3) sync INTO config.pump_settings
                # - 0 writes are sent to curve_offset_s1 in background cycle!
                eval_idle = await app.run_cycle(force_write=False)
                self.assertFalse(any(p == "/states" for _, p, _ in calls))
                write_calls_idle = [c for c in calls if c[1].startswith("/services/")]
                self.assertEqual(len(write_calls_idle), 0)
                synced_cfg = app.config_store.get()
                self.assertEqual(synced_cfg["pump_settings"]["heat_curve_s1"], 8.0)
                self.assertEqual(synced_cfg["pump_settings"]["base_offset_s1"], 3.0)
                # Missing entity surfaced in Diagnostics alerts
                self.assertTrue(
                    any("deleted_entity_40012" in a["sv"] for a in eval_idle["diagnostics"]["alerts"])
                )

                # B) Enable Indoor regulation with cold room -> writes once, then 2nd cycle writes 0 times (State-Diff Guard!)
                calls.clear()
                fake_ha_db["sensor.room_s1"] = {"entity_id": "sensor.room_s1", "state": "19.5", "attributes": {}}
                app.config_store.update({
                    "indoor": {"enabled": True, "target_s1": 21.0, "gain_s1": 2.0},
                    "entities": {"indoor_temp_s1": "sensor.room_s1"},
                    # v1.9.15 caps a write at 1 K by default; lift it so this
                    # test still checks the State-Diff guard in one step.
                    "safety": {"max_offset_change_per_write": 10.0},
                })
                await app.run_cycle(force_write=True)
                writes_first = [c for c in calls if c[1] == "/services/number/set_value"]
                self.assertEqual(len(writes_first), 1)

                calls.clear()
                await app.run_cycle(force_write=True)
                writes_second = [c for c in calls if c[1] == "/services/number/set_value"]
                self.assertEqual(len(writes_second), 0)

        asyncio.run(_run_ha_hardening())

    def test_auto_discover_outdoor_and_brine_no_swap(self) -> None:
        async def _run_disc() -> None:
            ha = HomeAssistantClient()
            fake_entities = [
                # Tricky entities that previously caused collisions / wrong matches:
                {"entity_id": "number.nibe_f1245_outdoor_temp_stop", "domain": "number", "friendly_name": "Stopptemperatur utomhus", "state": "17", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.nibe_f1245_bt1_average_40067", "domain": "sensor", "friendly_name": "Medelutetemperatur BT1 (40067)", "state": "2.1", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.nibe_f1245_bt12_condenser_out_40017", "domain": "sensor", "friendly_name": "Kondensor fram BT12 (40017)", "state": "38.4", "unit": "°C", "attributes": {}},
                # Real F1245 sensors (Swedish + underscore-separated BT1/BT10/BT11, no register IDs on some):
                {"entity_id": "sensor.nibe_f1245_utomhustemperatur_bt1", "domain": "sensor", "friendly_name": "Utomhustemperatur BT1", "state": "-3.2", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.nibe_f1245_bt10_koldbarare_in", "domain": "sensor", "friendly_name": "Köldbärare in BT10", "state": "3.8", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.nibe_f1245_bt11_koldbarare_ut", "domain": "sensor", "friendly_name": "Köldbärare ut BT11", "state": "0.5", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.borrhal_2_in", "domain": "sensor", "friendly_name": "Köldbärare in borrhål 2", "state": "3.1", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.borrhal_2_ut", "domain": "sensor", "friendly_name": "Köldbärare ut borrhål 2", "state": "0.2", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.eb101_ep14_alarm_condensor_out_level_41773", "domain": "sensor", "friendly_name": "EB101-EP14 Alarm condensor out level", "state": "65", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.alarm_45001", "domain": "sensor", "friendly_name": "Alarm", "state": "0", "unit": "", "attributes": {}},
            ]

            async def fake_list():
                return fake_entities

            ha.list_entities = fake_list  # type: ignore[method-assign]
            # v1.9.11: the scenario has 2 boreholes and 2 climate systems.
            res = await ha.auto_discover(climate_systems=2, gate_ctx={"boreholes": 2})
            m = res["matched_entities"]
            self.assertEqual(m.get("outdoor_temp"), "sensor.nibe_f1245_utomhustemperatur_bt1")
            self.assertEqual(m.get("brine_in"), "sensor.nibe_f1245_bt10_koldbarare_in")
            self.assertEqual(m.get("brine_out"), "sensor.nibe_f1245_bt11_koldbarare_ut")
            self.assertEqual(m.get("brine_in_2"), "sensor.borrhal_2_in")
            self.assertEqual(m.get("brine_out_2"), "sensor.borrhal_2_ut")
            self.assertEqual(m.get("alarm_number"), "sensor.alarm_45001")
            fake_entities.extend([
                {"entity_id": "sensor.nibe_bt50_room_temp_s1_40033", "domain": "sensor", "friendly_name": "BT50 Room temp S1", "state": "21.0", "unit": "°C", "attributes": {}},
                {"entity_id": "switch.use_room_sensor_s1_47394", "domain": "switch", "friendly_name": "Use room sensor S1", "state": "on", "unit": "", "attributes": {}},
                {"entity_id": "number.room_sensor_factor_s1_47402", "domain": "number", "friendly_name": "Room sensor factor S1", "state": "2.0", "unit": "", "attributes": {}},
                {"entity_id": "switch.use_room_sensor_s2_47393", "domain": "switch", "friendly_name": "Use room sensor S2", "state": "off", "unit": "", "attributes": {}},
            ])
            res_room = await ha.auto_discover(climate_systems=2, gate_ctx={"boreholes": 2})
            room = res_room["matched_entities"]
            self.assertEqual(room.get("room_sensor_use_s1"), "switch.use_room_sensor_s1_47394")
            self.assertEqual(room.get("room_sensor_factor_s1"), "number.room_sensor_factor_s1_47402")
            self.assertEqual(room.get("room_sensor_use_s2"), "switch.use_room_sensor_s2_47393")
            self.assertNotEqual(room.get("room_sensor_use_s1"), "sensor.nibe_bt50_room_temp_s1_40033")
            self.assertEqual(len({m["outdoor_temp"], m["brine_in"], m["brine_out"], m["alarm_number"]}), 4)

            # Verify diagnostics emits a danger alert with the actual alarm entity when alarm_active is True
            ev = ControlEngine(seed_demo=False).evaluate(
                copy.deepcopy(DEFAULT_CONFIG),
                {"alarm_entity": "sensor.alarm_45001", "alarm_active": True, "alarm_code": 45, "alarm_text": "Larmkod 45"},
                [],
                [],
            )
            self.assertTrue(
                any(
                    a.get("level") == "danger"
                    and "sensor.alarm_45001" in a.get("sv", "")
                    and "Larmkod 45" in a.get("sv", "")
                    for a in ev["diagnostics"]["alerts"]
                )
            )
            self.assertTrue(ev["combined"]["alarm_paused"])

        asyncio.run(_run_disc())

    def test_failsafe_watchdog_hysteresis_smoothing_and_expired_prices(self) -> None:
        eng = ControlEngine(seed_demo=False)
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["pump_settings"]["base_offset_s1"] = 0.0
        cfg["indoor"]["enabled"] = True
        cfg["indoor"]["target_s1"] = 21.0
        cfg["indoor"]["gain_s1"] = 2.0

        # 1. 15-minute indoor smoothing dampens a brief single-sample draft
        t0 = 1_760_000_000.0
        for i in range(4):
            eng.evaluate(cfg, {"indoor_temp_s1": 21.0}, [], [], now_ts=t0 + i * 60.0)
        # Brief 1-min door-open drop to 20.0 -> rolling mean is (4*21 + 20)/5 = 20.8 (within 0.2 deadband -> 0.0!)
        res_draft = eng.evaluate(cfg, {"indoor_temp_s1": 20.0}, [], [], now_ts=t0 + 240.0)
        self.assertEqual(res_draft["indoor"]["offset_s1"], 0.0)

        # 2. Improved hysteresis: when smart target returns to base_s1 (0.0), release immediately from +1.0!
        cfg_hyst = copy.deepcopy(DEFAULT_CONFIG)
        cfg_hyst["pump_settings"]["base_offset_s1"] = 0.0
        cfg_hyst["indoor"]["enabled"] = True
        cfg_hyst["indoor"]["target_s1"] = 21.0
        res_ret = ControlEngine(seed_demo=False).evaluate(
            cfg_hyst,
            {"indoor_temp_s1": 21.0, "current_offset_s1": 1.0},
            [],
            [],
            now_ts=t0,
        )
        self.assertEqual(res_ret["combined"]["offset_s1"], 0.0)

        # 3. Expired electricity price slots (>1h old) safely revert to 0.0
        cfg_pr = copy.deepcopy(DEFAULT_CONFIG)
        cfg_pr["price"]["enabled"] = True
        old_slots = [
            {"start_ts": t0 - 20000.0, "end_ts": t0 - 16400.0, "price": 0.20},
            {"start_ts": t0 - 16400.0, "end_ts": t0 - 12800.0, "price": 2.50},
        ]
        res_exp = ControlEngine(seed_demo=False).evaluate(cfg_pr, {}, [], old_slots, now_ts=t0)
        self.assertEqual(res_exp["price"]["offset"], 0.0)
        self.assertIn("Utgångna", res_exp["price"]["reason_sv"])

        # 4. Stale sensor watchdog + restore_safe_defaults via fake HA
        async def _run_failsafe() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://fake-ha/api"
            ha.token = "tok"
            ha.mode = "supervisor"
            writes: list[tuple[str, dict]] = []
            old_iso = "2020-01-01T00:00:00+00:00"
            fake_db = {
                "sensor.room_stale": {"entity_id": "sensor.room_stale", "state": "18.0", "last_updated": old_iso, "attributes": {}},
                "number.offset_s1": {"entity_id": "number.offset_s1", "state": "-3.0", "attributes": {}},
                "number.period_hw": {"entity_id": "number.period_hw", "state": "0.0", "attributes": {}},
                "select.hw_mode": {"entity_id": "select.hw_mode", "state": "economy", "attributes": {"options": ["economy", "normal", "luxury"]}},
                "switch.allow_heat": {"entity_id": "switch.allow_heat", "state": "off", "attributes": {}},
            }

            async def fake_http(method: str, path: str, payload=None):
                if method == "GET" and path.startswith("/states/"):
                    return fake_db[path[len("/states/"):]]
                writes.append((path, payload or {}))
                return {}

            ha._http = fake_http  # type: ignore[method-assign]
            cfg_fs = copy.deepcopy(DEFAULT_CONFIG)
            cfg_fs["pump_settings"]["base_offset_s1"] = 1.0
            cfg_fs["entities"].update({
                "indoor_temp_s1": "sensor.room_stale",
                "curve_offset_s1": "number.offset_s1",
                "hotwater_period": "number.period_hw",
                "hotwater_demand_mode": "select.hw_mode",
                "allow_heating_switch": "switch.allow_heat",
            })

            tel, _ = await ha.read_telemetry(cfg_fs)
            self.assertIsNone(tel["indoor_temp_s1"])
            self.assertTrue(len(tel.get("_stale_entities", [])) == 1)

            restored = await ha.restore_safe_defaults(cfg_fs)
            targets = {a["target"]: a["value"] for a in restored}
            self.assertEqual(targets.get("number.offset_s1"), "1.0")
            self.assertEqual(targets.get("number.period_hw"), "20.0")
            self.assertEqual(targets.get("select.hw_mode"), "normal")
            self.assertEqual(targets.get("switch.allow_heat"), "on")

        asyncio.run(_run_failsafe())

    def test_grid_tariff_and_peak_shaving_effektvakt(self) -> None:
        # Fixed Wednesday 2026-01-14 12:00 UTC (13:00 Europe/Stockholm -> weekday daytime)
        t_wed_13 = 1_768_392_000.0
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["location"]["time_zone"] = "Europe/Stockholm"
        cfg["price"]["enabled"] = True
        cfg["price"]["grid_tariff_enabled"] = True
        cfg["price"]["grid_high_fee_sek_kwh"] = 0.60
        cfg["price"]["grid_high_start_hour"] = 6
        cfg["price"]["grid_high_end_hour"] = 22
        cfg["price"]["grid_high_weekdays_only"] = True

        # Flat spot price 1.00 across 24h -> grid tariff makes daytime 1.60 and night 1.00!
        slots = [
            {"start_ts": t_wed_13 + (h - 13) * 3600.0, "end_ts": t_wed_13 + (h - 12) * 3600.0, "price": 1.00}
            for h in range(24)
        ]
        eng = ControlEngine(seed_demo=False)
        res_gt = eng.evaluate(cfg, {}, [], slots, now_ts=t_wed_13)
        self.assertAlmostEqual(res_gt["price"]["current_price"], 1.60, places=2)
        self.assertGreater(res_gt["price"]["spread"], 0.5)

        # Peak Shaving (Effektvakt): house load 7.4 kW >= cap 6.0 kW during daytime -> cuts curve & pauses HW!
        cfg["price"]["peak_shaving_enabled"] = True
        cfg["price"]["peak_limit_kw"] = 6.0
        cfg["price"]["peak_curve_drop_k"] = 2.0
        cfg["price"]["peak_start_hour"] = 7
        cfg["price"]["peak_end_hour"] = 21
        cfg["price"]["peak_pause_hw"] = True
        cfg["hotwater"]["enabled"] = True
        res_pk = eng.evaluate(
            cfg,
            {"house_power_kw": 7.4, "hotwater_top": 49.0},
            [],
            slots,
            now_ts=t_wed_13,
        )
        self.assertTrue(res_pk["combined"]["peak_shaving_active"])
        self.assertLessEqual(res_pk["combined"]["offset_s1"], -2.0)
        self.assertTrue(res_pk["hotwater"]["block_hw"])
        self.assertEqual(res_pk["hotwater"]["demand_mode"], "blocked")

    def test_advisor_house_profile_savings_and_temp_scale(self) -> None:
        from backend.engine.advisor import evaluate_advisor

        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["house_profile"] = {
            "energy_class": "B",
            "thermal_mass": "heavy",
            "floors": "2",
            "emitter_sizing": "older_rad",
            "heated_area_m2": 160,
            "compressor_kw": 1.8,
            "extra_room_1_label": "Övervåning",
            "extra_room_2_label": "Källare",
        }
        cfg["pump_settings"]["heat_curve_s1"] = 8.0
        tel = {
            "heat_curve_s1": 8.0,
            "outdoor_temp": 2.0,
            "indoor_temp_s1": 21.5,
            "extra_room_1": 19.2,  # 2.3 C spread -> triggers room_balance tip
            "supply_pump_speed": 40.0,  # v1.9.25: no GP1 standby card any more
            "compressor_running": False,
        }
        hist = [
            {"price": 0.90, "compressor_freq": 50.0, "priority_mode": "heating", "outdoor_temp": 2.0},
            {"price": 1.00, "compressor_freq": 50.0, "priority_mode": "heating", "outdoor_temp": 2.0},
            {"price": 1.10, "compressor_freq": 50.0, "priority_mode": "heating", "outdoor_temp": 2.0},
            {"price": 2.10, "compressor_freq": 0.0, "priority_mode": "off", "outdoor_temp": 2.0},
            {"price": 2.20, "compressor_freq": 0.0, "priority_mode": "off", "outdoor_temp": 2.0},
            {"price": 2.30, "compressor_freq": 0.0, "priority_mode": "off", "outdoor_temp": 2.0},
        ]
        stats = {
            "total_hours": 24.0,
            "heating_hours": 9.0,
            "hotwater_hours": 1.0,
            "compressor_starts": 14,
            "avg_vb_delta_t": 6.5,
            "avg_kb_delta_t": 3.2,
            "aux_heater_kwh": 0.0,
        }
        adv = evaluate_advisor(cfg, tel, {"price": {"avg_price": 1.60}}, hist, stats)
        self.assertEqual(adv["recommended_curve_min"], 7)
        self.assertEqual(adv["recommended_curve_max"], 8)
        self.assertGreater(adv["energy"]["saved_pct"], 25.0)
        self.assertEqual(len(adv["temp_scale"]["rows"]), 5)
        card_ids = {c["id"] for c in adv["cards"]}
        self.assertNotIn("gp1_standby", card_ids)
        self.assertIn("room_balance", card_ids)
        self.assertIn("curve_fit", card_ids)  # v1.9.25: measured, not a table

    def test_p0_safety_validator_single_writer_sentinel_and_intelligent_compressor_advisor(self) -> None:
        from backend.engine.advisor import evaluate_advisor
        from backend.ha_client import validate_temperature

        # 1. Data quality filter rejects -3276.8 sentinel & out-of-range temperatures
        self.assertIsNone(validate_temperature(-3276.8))
        self.assertIsNone(validate_temperature("-3276.8"))
        self.assertIsNone(validate_temperature("unavailable"))
        self.assertIsNone(validate_temperature(-99.0))
        self.assertIsNone(validate_temperature(150.0))
        self.assertEqual(validate_temperature("21.4"), 21.4)

        # 2. Central SafetyValidator: simulation never writes, single-writer blocks, alarm blocks, step clamp works
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["operation_mode"] = "simulation"
        ok_sim, _, _, _ = SafetyValidator.validate_cycle_writes(cfg, {}, {"combined": {"offset_s1": 2.0}}, 1000.0, 0.0)
        self.assertFalse(ok_sim)

        cfg["operation_mode"] = "active"
        cfg["safety"]["external_controller_active"] = True
        ok_sw, r_sw, _, _ = SafetyValidator.validate_cycle_writes(cfg, {}, {"combined": {"offset_s1": 2.0}}, 1000.0, 0.0)
        self.assertFalse(ok_sw)
        self.assertIn("Single-writer", r_sw)

        cfg["safety"]["external_controller_active"] = False
        ok_al, _, _, _ = SafetyValidator.validate_cycle_writes(
            cfg, {"alarm_active": True, "alarm_code": 45}, {"combined": {"offset_s1": 2.0}}, 1000.0, 0.0
        )
        self.assertFalse(ok_al)

        cfg["safety"]["max_offset_change_per_write"] = 1.0
        cfg["entities"]["curve_offset_s1"] = "number.offset_s1"
        ok_cl, _, _, ov = SafetyValidator.validate_cycle_writes(
            cfg,
            {"current_offset_s1": 0.0},
            {"combined": {"auto_heating_enabled": True, "offset_s1": 3.0}},
            1000.0,
            0.0,
            force_write=True,
        )
        self.assertTrue(ok_cl)
        self.assertEqual(ov.get("offset_s1"), 1.0)

        ok_missing, reason_missing, _, _ = SafetyValidator.validate_cycle_writes(
            cfg, {}, {"combined": {"auto_heating_enabled": True, "offset_s1": 3.0}}, 1000.0, 0.0, force_write=True
        )
        self.assertFalse(ok_missing)
        self.assertIn("kan inte läsa", reason_missing)
        ok_hw_only, _, _, _ = SafetyValidator.validate_cycle_writes(
            cfg, {}, {"combined": {"auto_heating_enabled": False, "offset_s1": 3.0}}, 1000.0, 0.0, force_write=True
        )
        self.assertTrue(ok_hw_only)
        ok_room, _, _, _ = SafetyValidator.validate_cycle_writes(
            cfg,
            {},
            {"combined": {"auto_heating_enabled": True, "offset_s1": 3.0, "curve_blocked_zones": [1]}},
            1000.0,
            0.0,
            force_write=True,
        )
        self.assertTrue(ok_room)

        ok_unknown, _, _, _ = SafetyValidator.validate_cycle_writes(
            cfg, {"alarm_unknown": True, "current_offset_s1": 0.0}, {"combined": {"offset_s1": 0.5}}, 1000.0, 0.0, force_write=True
        )
        self.assertFalse(ok_unknown)
        self.assertTrue(SafetyValidator.manual_write_block_reason(cfg, {"alarm_unknown": True}))
        self.assertEqual(_listen_host("external", None), "127.0.0.1")
        self.assertEqual(_listen_host("external", "0.0.0.0"), "0.0.0.0")
        self.assertEqual(_listen_host("demo_simulator", None), "127.0.0.1")
        self.assertEqual(_listen_host("demo_simulator", "0.0.0.0"), "127.0.0.1")
        self.assertEqual(_listen_host("demo_simulator", "localhost"), "localhost")
        self.assertEqual(_listen_host("supervisor", None), "0.0.0.0")

        smooth = ControlEngine(seed_demo=False)
        same_ts = 1_760_000_000.0
        smooth._smooth_indoor(1, 20.0, same_ts - 600)
        self.assertEqual(smooth._smooth_indoor(1, 21.0, same_ts), 20.5)
        self.assertEqual(smooth._smooth_indoor(1, 21.0, same_ts), 20.5)
        self.assertEqual(len(smooth._indoor_history[1]), 2)

        async def _partial_restore() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://ha/api"
            ha.token = "tok"
            live = copy.deepcopy(DEFAULT_CONFIG)
            live["entities"]["curve_offset_s1"] = "number.offset_s1"
            live["entities"]["hotwater_period"] = "number.period_hw"
            live["pump_backup_snapshot"] = {"base_offset_s1": 1.0, "hotwater_period": 14.0}

            async def flaky(method, path, payload=None):
                if payload and payload.get("entity_id") == "number.offset_s1":
                    raise RuntimeError("offset write failed")
                return {}

            ha._last_states_cache["number.offset_s1"] = {"entity_id": "number.offset_s1", "state": "0.0", "attributes": {}}
            ha._last_states_cache["number.period_hw"] = {"entity_id": "number.period_hw", "state": "0.0", "attributes": {}}
            ha._http = flaky  # type: ignore[method-assign]
            restored = await ha.restore_safe_defaults(live)
            targets = [item.get("target") for item in restored]
            self.assertNotIn("number.offset_s1", targets)
            self.assertIn("number.period_hw", targets)
            self.assertTrue(any(item.get("target") == "number.offset_s1" for item in ha.restore_failures))

        asyncio.run(_partial_restore())

        # 3. GM reset (+100) must NOT fire during hot water priority
        cfg_dm = copy.deepcopy(DEFAULT_CONFIG)
        cfg_dm["indoor"]["enabled"] = True
        cfg_dm["indoor"]["dm_reset_enabled"] = True
        cfg_dm["indoor"]["target_s1"] = 21.0
        res_hw_dm = ControlEngine(seed_demo=False).evaluate(
            cfg_dm, {"indoor_temp_s1": 23.0, "degree_minutes": -120.0, "priority_mode": "HOT WATER"}, [], []
        )
        self.assertIsNone(res_hw_dm["indoor"]["dm_override"])

        # 4. Intelligent compressor advisor: 20 starts with 28 min median & 0 short cycles -> GOOD (NOT warning!)
        adv_good = evaluate_advisor(
            copy.deepcopy(DEFAULT_CONFIG),
            {"dm_start_heating": -90.0},
            {"price": {"avg_price": 1.40}},
            [],
            {
                "total_hours_24h": 24.0,
                "heating_starts_24h": 20,
                "hotwater_starts_24h": 3,
                "heating_hours_24h": 9.3,
                "hotwater_hours_24h": 1.0,
                "median_heating_cycle_min": 28.0,
                "short_cycles_24h": 0,
            },
        )
        cpr_card = next(c for c in adv_good["cards"] if c["id"] == "compressor_starts")
        self.assertEqual(cpr_card["level"], "ok")
        self.assertIn("-90 GM", cpr_card["body_sv"])

        # 5. Missing Start-GM (47206) blocks GM-change recommendation even on short cycles
        adv_short = evaluate_advisor(
            copy.deepcopy(DEFAULT_CONFIG),
            {"dm_start_heating": None},
            {"price": {"avg_price": 1.40}},
            [],
            {
                "total_hours_24h": 24.0,
                "heating_starts_24h": 35,
                "hotwater_starts_24h": 2,
                "heating_hours_24h": 4.5,
                "hotwater_hours_24h": 0.5,
                "median_heating_cycle_min": 8.0,
                "short_cycles_24h": 12,
            },
        )
        cpr_warn = next(c for c in adv_short["cards"] if c["id"] == "compressor_starts")
        self.assertEqual(cpr_warn["level"], "warn")
        self.assertIn("inte kopplad", cpr_warn["body_sv"])

        # 6. HistoryStore separates heating vs HW cycles and excludes HW from heating-only ΔT
        import time as _t
        with tempfile.TemporaryDirectory() as tmpdir:
            hs = HistoryStore(data_dir=tmpdir)
            base_t = _t.time() - 3600
            with hs._connect() as conn:
                # 15-min heating cycle (ΔT = 6.0 K)
                for m in range(15):
                    conn.execute(
                        "INSERT INTO telemetry (ts, supply_temp_s1, return_temp, compressor_freq, priority_mode, cpr_start) VALUES (?,?,?,?,?,?)",
                        (base_t + m * 60, 38.0, 32.0, 50.0, "HEAT", 1 if m == 0 else 0),
                    )
                # 5-min idle
                for m in range(15, 20):
                    conn.execute(
                        "INSERT INTO telemetry (ts, supply_temp_s1, return_temp, compressor_freq, priority_mode, cpr_start) VALUES (?,?,?,?,?,?)",
                        (base_t + m * 60, 32.0, 31.0, 0.0, "OFF", 0),
                    )
                # 10-min hot water cycle (ΔT = 14.0 K -> MUST be excluded from heating ΔT!)
                for m in range(20, 30):
                    conn.execute(
                        "INSERT INTO telemetry (ts, supply_temp_s1, return_temp, compressor_freq, priority_mode, cpr_start) VALUES (?,?,?,?,?,?)",
                        (base_t + m * 60, 55.0, 41.0, 50.0, "HOT WATER", 1 if m == 20 else 0),
                    )
            st = hs.get_runtime_stats_24h()
            self.assertEqual(st["heating_starts_24h"], 1)
            self.assertEqual(st["hotwater_starts_24h"], 1)
            self.assertEqual(st["median_vb_dt"], 6.0)
            self.assertEqual(st["short_cycles_24h"], 0)

    def test_custom_fixed_and_hybrid_price_thresholds(self) -> None:
        t0 = 1_768_392_000.0
        # Flat 3.10 SEK/kWh all day -> Trading sees 0 spread, but Fixed mode MUST classify VERY_EXPENSIVE!
        flat_high = [{"start_ts": t0 + h * 3600.0, "end_ts": t0 + (h + 1) * 3600.0, "price": 3.10} for h in range(12)]
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["price"]["enabled"] = True
        cfg["price"]["pricing_mode"] = "fixed"
        cfg["price"]["fixed_very_expensive_sek"] = 2.80
        res_hi = ControlEngine(seed_demo=False).evaluate(cfg, {}, [], flat_high, now_ts=t0 + 600.0)
        self.assertEqual(res_hi["price"]["heat_level"], "VERY_EXPENSIVE")
        self.assertLess(res_hi["price"]["offset"], -1.5)

        # Flat 0.20 SEK/kWh -> Fixed mode classifies VERY_CHEAP!
        flat_low = [{"start_ts": t0 + h * 3600.0, "end_ts": t0 + (h + 1) * 3600.0, "price": 0.20} for h in range(12)]
        cfg["price"]["fixed_very_cheap_sek"] = 0.30
        res_lo = ControlEngine(seed_demo=False).evaluate(cfg, {}, [], flat_low, now_ts=t0 + 600.0)
        self.assertEqual(res_lo["price"]["heat_level"], "VERY_CHEAP")
        self.assertGreater(res_lo["price"]["offset"], 1.5)

    def test_code_review_fixes_early_peak_smoothed_dm_s2_bounds_token_mask_and_reset_failsafe(self) -> None:
        from backend.main import TOKEN_MASK, _sanitize_config_for_client

        t0 = 1_768_392_000.0
        # 1. Early peak BEFORE a cheaper valley MUST be classified as EXPENSIVE / VERY_EXPENSIVE
        early_peak_slots = [
            {"start_ts": t0, "end_ts": t0 + 3600, "price": 2.60},
            {"start_ts": t0 + 3600, "end_ts": t0 + 7200, "price": 2.40},
            {"start_ts": t0 + 7200, "end_ts": t0 + 10800, "price": 0.40},
            {"start_ts": t0 + 10800, "end_ts": t0 + 14400, "price": 0.35},
        ]
        lvls = classify_price_levels(early_peak_slots, window_hours=6.0, min_spread_sek=0.25)
        self.assertIn(lvls[0], ("EXPENSIVE", "VERY_EXPENSIVE"))
        self.assertIn(lvls[3], ("CHEAP", "VERY_CHEAP"))

        # 2. GM brake/reset uses 15-min smoothed indoor temp AND respects min_write_interval_min
        eng = ControlEngine(seed_demo=False)
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["indoor"]["enabled"] = True
        cfg["indoor"]["dm_reset_enabled"] = True
        cfg["indoor"]["target_s1"] = 21.0
        for i in range(4):
            eng.evaluate(cfg, {"indoor_temp_s1": 21.0, "degree_minutes": -150.0}, [], [], now_ts=t0 + i * 60.0)
        # Single brief spike to 22.0 -> smoothed mean = 21.2 (< 21.8 stop threshold -> NO dm_reset!)
        res_sp = eng.evaluate(cfg, {"indoor_temp_s1": 22.0, "degree_minutes": -150.0}, [], [], now_ts=t0 + 240.0)
        self.assertIsNone(res_sp["indoor"]["dm_override"])

        cfg_act = copy.deepcopy(DEFAULT_CONFIG)
        cfg_act["operation_mode"] = "active"
        cfg_act["safety"]["min_write_interval_min"] = 10
        ok_dm_rate, _, _, _ = SafetyValidator.validate_cycle_writes(
            cfg_act, {}, {"combined": {"dm_override": 100.0}}, now_ts=t0 + 120.0, last_write_ts=t0, force_write=False
        )
        self.assertFalse(ok_dm_rate)

        # 3. S2-S4 respect min/max_total_offset, peak shaving & max_offset_change_per_write
        cfg_s2 = copy.deepcopy(DEFAULT_CONFIG)
        cfg_s2["pump_profile"]["climate_systems"] = 2
        cfg_s2["safety"]["min_total_offset"] = -3.0
        cfg_s2["safety"]["max_total_offset"] = 3.0
        cfg_s2["safety"]["max_offset_change_per_write"] = 1.0
        cfg_s2["price"]["enabled"] = True
        cfg_s2["price"]["peak_shaving_enabled"] = True
        cfg_s2["price"]["peak_limit_kw"] = 6.0
        cfg_s2["price"]["peak_curve_drop_k"] = 2.0
        cfg_s2["price"]["peak_start_hour"] = 0
        cfg_s2["price"]["peak_end_hour"] = 24
        res_s2 = ControlEngine(seed_demo=False).evaluate(
            cfg_s2, {"house_power_kw": 8.0, "current_offset_s2": 0.0}, [], [], now_ts=t0
        )
        self.assertLessEqual(res_s2["combined"]["offset_s2"], -2.0)
        cfg_s2["operation_mode"] = "active"
        cfg_s2["entities"]["curve_offset_s2"] = "number.offset_s2"
        ok_s2, _, _, ov_s2 = SafetyValidator.validate_cycle_writes(
            cfg_s2, {"current_offset_s1": 0.0, "current_offset_s2": 0.0}, res_s2, now_ts=t0, last_write_ts=0.0, force_write=True
        )
        self.assertTrue(ok_s2)
        self.assertEqual(ov_s2.get("offset_s2"), -1.0)

        # 4. Tibber token is masked in API config responses
        cfg_tok = copy.deepcopy(DEFAULT_CONFIG)
        cfg_tok["price"]["tibber_api_token"] = "secret-tibber-token-123"
        sanitized = _sanitize_config_for_client(cfg_tok)
        self.assertEqual(sanitized["price"]["tibber_api_token"], TOKEN_MASK)
        self.assertEqual(cfg_tok["price"]["tibber_api_token"], "secret-tibber-token-123")

    def test_connection_type_nibegw_vs_myuplink_discovery_and_cloud_rate_limit(self) -> None:
        from backend.ha_client import HomeAssistantClient

        ha = HomeAssistantClient()
        mixed_entities = [
            {"entity_id": "sensor.nibe_bt1_outdoor_40004", "friendly_name": "Nibe BT1 Outdoor 40004"},
            {"entity_id": "number.nibe_offset_s1_47011", "friendly_name": "Nibe Offset S1 47011"},
            {"entity_id": "number.nibe_rmu_s1_10060", "friendly_name": "Nibe RMU S1 10060"},
            {"entity_id": "sensor.myuplink_f1245_outdoor_temperature_bt1", "friendly_name": "myUplink Outdoor temperature BT1"},
            {"entity_id": "number.myuplink_f1245_offset_climate_system_1", "friendly_name": "myUplink Offset climate system 1"},
            {"entity_id": "select.myuplink_f1245_hot_water_demand", "friendly_name": "myUplink Hot water demand"},
        ]

        async def _fake_list():
            return mixed_entities

        ha.list_entities = _fake_list  # type: ignore[method-assign]

        # v1.9.11: RMU-40 discovery needs the RMU-40 function enabled.
        disc_gw = asyncio.run(
            ha.auto_discover(connection_type="nibegw", gate_ctx={"rmu_enabled": True})
        )
        self.assertEqual(disc_gw["detected_connection"], "nibegw")
        self.assertEqual(disc_gw["matched_entities"].get("outdoor_temp"), "sensor.nibe_bt1_outdoor_40004")
        self.assertEqual(disc_gw["matched_entities"].get("curve_offset_s1"), "number.nibe_offset_s1_47011")
        self.assertEqual(disc_gw["matched_entities"].get("rmu40_sensor_s1"), "number.nibe_rmu_s1_10060")

        disc_up = asyncio.run(ha.auto_discover(connection_type="myuplink"))
        self.assertEqual(disc_up["detected_connection"], "myuplink")
        self.assertEqual(disc_up["matched_entities"].get("outdoor_temp"), "sensor.myuplink_f1245_outdoor_temperature_bt1")
        self.assertEqual(disc_up["matched_entities"].get("curve_offset_s1"), "number.myuplink_f1245_offset_climate_system_1")
        self.assertEqual(disc_up["matched_entities"].get("hotwater_demand_mode"), "select.myuplink_f1245_hot_water_demand")
        self.assertNotIn("rmu40_sensor_s1", disc_up["matched_entities"])

        # myUplink cloud mode enforces >= 15 min write interval even when user configured 10 min
        t0 = 1_768_400_000.0
        cfg_up = copy.deepcopy(DEFAULT_CONFIG)
        cfg_up["operation_mode"] = "active"
        cfg_up["pump_profile"]["connection_type"] = "myuplink"
        cfg_up["safety"]["min_write_interval_min"] = 10
        ok_12m, r_sv, r_en, _ = SafetyValidator.validate_cycle_writes(
            cfg_up, {}, {"combined": {}}, now_ts=t0 + 12 * 60.0, last_write_ts=t0, force_write=False
        )
        self.assertFalse(ok_12m)
        self.assertIn("myUplink", r_sv)
        self.assertIn("myUplink", r_en)

        ok_16m, _, _, _ = SafetyValidator.validate_cycle_writes(
            cfg_up, {}, {"combined": {}}, now_ts=t0 + 16 * 60.0, last_write_ts=t0, force_write=False
        )
        self.assertTrue(ok_16m)

    def test_myuplink_real_parameter_names_skip_cooling_and_find_dm_write(self) -> None:
        from backend.ha_client import HomeAssistantClient

        ha = HomeAssistantClient()
        # Names as myUplink publishes them. Device id does not contain "myuplink".
        # Sorted the way Home Assistant lists entities.
        entities = [
            {"entity_id": "number.nibe_f1245_current_value", "friendly_name": "current value", "unit": "DM"},
            {"entity_id": "number.nibe_f1245_heating_curve", "friendly_name": "heating curve", "unit": ""},
            {"entity_id": "number.nibe_f1245_heating_offset_climate_system_1", "friendly_name": "Heating offset climate system 1", "unit": ""},
            {"entity_id": "number.nibe_f1245_start_compressor", "friendly_name": "start compressor", "unit": "DM"},
            {"entity_id": "number.nibe_f1245_stop_heating", "friendly_name": "stop heating", "unit": "°C"},
            {"entity_id": "select.nibe_f1245_comfort_mode", "friendly_name": "comfort mode", "unit": ""},
            {"entity_id": "sensor.nibe_f1245_calculated_cooling_supply_climate_system_1", "friendly_name": "Calculated cooling supply climate system 1", "unit": "°C"},
            {"entity_id": "sensor.nibe_f1245_calculated_supply_climate_system_1", "friendly_name": "Calculated supply climate system 1", "unit": "°C"},
            {"entity_id": "sensor.nibe_f1245_current_outd_temp_bt1", "friendly_name": "Current outd temp (BT1)", "unit": "°C"},
            {"entity_id": "sensor.nibe_f1245_degree_minutes", "friendly_name": "Degree minutes", "unit": "DM"},
            {"entity_id": "sensor.nibe_f1245_heating_including_int_add_heat", "friendly_name": "Heating, including int. add. heat", "unit": "kWh"},
            {"entity_id": "sensor.nibe_f1245_status_compressor_eb101", "friendly_name": "Status compressor (EB101)", "unit": ""},
            {"entity_id": "sensor.nibe_f1245_supply_line_bt2", "friendly_name": "Supply line (BT2)", "unit": "°C"},
            {"entity_id": "sensor.nibe_f1245_supply_line_bt61", "friendly_name": "Supply line (BT61)", "unit": "°C"},
            {"entity_id": "switch.nibe_f1245_allow_heating", "friendly_name": "Allow heating", "unit": ""},
        ]

        async def _fake_list():
            return entities

        ha.list_entities = _fake_list  # type: ignore[method-assign]
        matched = asyncio.run(ha.auto_discover(connection_type="myuplink"))["matched_entities"]
        self.assertEqual(matched.get("calc_supply_s1"), "sensor.nibe_f1245_calculated_supply_climate_system_1")
        self.assertEqual(matched.get("supply_temp_s1"), "sensor.nibe_f1245_supply_line_bt2")
        self.assertEqual(matched.get("degree_minutes_write"), "number.nibe_f1245_current_value")
        self.assertEqual(matched.get("degree_minutes"), "sensor.nibe_f1245_degree_minutes")
        self.assertEqual(matched.get("compressor_state"), "sensor.nibe_f1245_status_compressor_eb101")
        self.assertEqual(matched.get("curve_offset_s1"), "number.nibe_f1245_heating_offset_climate_system_1")
        self.assertEqual(matched.get("heat_curve_write_s1"), "number.nibe_f1245_heating_curve")
        self.assertEqual(matched.get("allow_heating_switch"), "switch.nibe_f1245_allow_heating")
        self.assertNotEqual(matched.get("heater_power"), "sensor.nibe_f1245_heating_including_int_add_heat")
        self.assertNotIn("rmu40_sensor_s1", matched)

    def test_automatic_pump_backup_snapshot_and_exact_restore(self) -> None:
        from backend.ha_client import HomeAssistantClient
        from backend.main import NibePilotApp, route_request

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                fake_states = {
                    "number.offset_s1": {"entity_id": "number.offset_s1", "state": "2.0"},
                    "number.curve_s1": {"entity_id": "number.curve_s1", "state": "8.0"},
                    "select.hw_mode": {"entity_id": "select.hw_mode", "state": "economy", "attributes": {"options": ["economy", "normal", "lux"]}},
                    "number.period_hw": {"entity_id": "number.period_hw", "state": "14.0"},
                    "switch.allow_heat": {"entity_id": "switch.allow_heat", "state": "on"},
                }
                writes = []

                async def _fake_fetch(eid: str):
                    return eid, fake_states.get(eid), None if eid in fake_states else "not_found"

                async def _fake_set_num(eid: str, val: float):
                    writes.append((eid, float(val)))
                    return True

                async def _fake_sel_opt(eid: str, opt: str):
                    writes.append((eid, str(opt)))
                    return True

                async def _fake_trig(eid: str, on_val: bool):
                    writes.append((eid, "on" if on_val else "off"))
                    return True

                app.ha._fetch_single_entity = _fake_fetch  # type: ignore[method-assign]
                app.ha._set_number_if_changed = _fake_set_num  # type: ignore[method-assign]
                app.ha._select_option_fuzzy_if_changed = _fake_sel_opt  # type: ignore[method-assign]
                app.ha._trigger_entity_if_changed = _fake_trig  # type: ignore[method-assign]
                orig_prop = HomeAssistantClient.is_connected_to_ha
                type(app.ha).is_connected_to_ha = property(lambda self: True)

                try:
                    app.config_store.update({
                        "entities": {
                            "curve_offset_s1": "number.offset_s1",
                            "heat_curve_write_s1": "number.curve_s1",
                            "hotwater_demand_mode": "select.hw_mode",
                            "hotwater_period": "number.period_hw",
                            "allow_heating_switch": "switch.allow_heat",
                        }
                    })

                    # 1. Switching to Active Control automatically captures original pump backup snapshot
                    raw_resp = await route_request(app, "POST", "/api/mode", {}, json.dumps({"operation_mode": "active"}).encode("utf-8"))
                    body = json.loads(raw_resp.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                    snap = body["config"]["pump_backup_snapshot"]
                    self.assertTrue(snap.get("captured_at"))
                    self.assertEqual(snap.get("base_offset_s1"), 2.0)
                    self.assertEqual(snap.get("heat_curve_s1"), 8.0)
                    self.assertEqual(snap.get("hotwater_demand_mode"), "economy")
                    self.assertEqual(snap.get("hotwater_period"), 14.0)

                    # 2. Restoring via POST /api/backup/restore writes back EXACT original values (economy & 14.0, NOT normal/20.0)
                    writes.clear()
                    raw_rest = await route_request(app, "POST", "/api/backup/restore", {}, b"{}")
                    rest_body = json.loads(raw_rest.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                    self.assertTrue(rest_body["ok"])
                    self.assertEqual(rest_body["config"]["operation_mode"], "simulation")
                    write_dict = dict(writes)
                    self.assertEqual(write_dict.get("number.offset_s1"), 2.0)
                    # v1.9.15: the heating curve slope is never written, not even on restore.
                    self.assertNotIn("number.curve_s1", write_dict)
                    self.assertEqual(write_dict.get("select.hw_mode"), "economy")
                    self.assertEqual(write_dict.get("number.period_hw"), 14.0)
                    self.assertEqual(write_dict.get("switch.allow_heat"), "on")
                finally:
                    type(app.ha).is_connected_to_ha = orig_prop

        asyncio.run(_run())

    def test_backup_skips_failed_reads_and_matches_swedish_options(self) -> None:
        from backend.ha_client import HomeAssistantClient
        from backend.main import NibePilotApp, route_request

        async def _partial_restore() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://fake-ha/api"
            ha.token = "tok"
            ha.mode = "supervisor"
            fake_db = {
                "number.offset_s1": {"entity_id": "number.offset_s1", "state": "4.0", "attributes": {}},
                "select.hw_mode": {
                    "entity_id": "select.hw_mode",
                    "state": "Lyx",
                    "attributes": {"options": ["Ekonomi", "Normal", "Lyx"]},
                },
            }

            async def fake_http(method: str, path: str, payload=None):
                if method == "GET" and path.startswith("/states/"):
                    return fake_db[path[len("/states/"):]]
                return {}

            ha._http = fake_http  # type: ignore[method-assign]
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["entities"].update({
                "curve_offset_s1": "number.offset_s1",
                "hotwater_demand_mode": "select.hw_mode",
                "hotwater_period": "number.period_hw",
            })
            cfg["pump_backup_snapshot"] = {
                "captured_at": "2026-01-01T00:00:00+00:00",
                "source": "home_assistant",
                "base_offset_s1": 2.0,
                "hotwater_demand_mode": "Ekonomi",
            }
            restored = await ha.restore_safe_defaults(cfg)
            targets = {a["target"]: a["value"] for a in restored}
            self.assertEqual(targets.get("number.offset_s1"), "2.0")
            self.assertEqual(targets.get("select.hw_mode"), "Ekonomi")
            self.assertNotIn("number.period_hw", targets)

        async def _hollow_then_fill() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                ready = {"ok": False}
                states = {
                    "number.offset_s1": {"entity_id": "number.offset_s1", "state": "2.0"},
                    "select.hw_mode": {
                        "entity_id": "select.hw_mode",
                        "state": "Ekonomi",
                        "attributes": {"options": ["Ekonomi", "Normal", "Lyx"]},
                    },
                }

                async def _fake_fetch(eid: str):
                    if not ready["ok"]:
                        return eid, {"entity_id": eid, "state": "unavailable"}, None
                    return eid, states.get(eid), None

                async def _noop(*_a, **_k):
                    return False

                app.ha._fetch_single_entity = _fake_fetch  # type: ignore[method-assign]
                app.ha._set_number_if_changed = _noop  # type: ignore[method-assign]
                app.ha._select_option_fuzzy_if_changed = _noop  # type: ignore[method-assign]
                app.ha._trigger_entity_if_changed = _noop  # type: ignore[method-assign]
                orig_prop = HomeAssistantClient.is_connected_to_ha
                type(app.ha).is_connected_to_ha = property(lambda self: True)
                try:
                    app.config_store.update({
                        "entities": {
                            "curve_offset_s1": "number.offset_s1",
                            "hotwater_demand_mode": "select.hw_mode",
                        }
                    })
                    raw = await route_request(app, "POST", "/api/mode", {}, json.dumps({"operation_mode": "active"}).encode())
                    body = json.loads(raw.split(b"\r\n\r\n", 1)[1].decode())
                    self.assertFalse(body["config"]["pump_backup_snapshot"].get("captured_at"))

                    await route_request(app, "POST", "/api/mode", {}, json.dumps({"operation_mode": "simulation"}).encode())
                    ready["ok"] = True
                    raw2 = await route_request(app, "POST", "/api/mode", {}, json.dumps({"operation_mode": "active"}).encode())
                    body2 = json.loads(raw2.split(b"\r\n\r\n", 1)[1].decode())
                    snap = body2["config"]["pump_backup_snapshot"]
                    self.assertEqual(snap.get("base_offset_s1"), 2.0)
                    self.assertEqual(snap.get("hotwater_demand_mode"), "Ekonomi")
                finally:
                    type(app.ha).is_connected_to_ha = orig_prop

        asyncio.run(_partial_restore())
        asyncio.run(_hollow_then_fill())

    def test_long_term_daily_history_rollup_boreholes_and_csv_export(self) -> None:
        import time
        from backend.main import NibePilotApp, route_request

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                hs: HistoryStore = app.history_store
                # Verify fresh demo instance seeded 30+ days of daily history automatically
                self.assertGreaterEqual(len(hs.get_daily_history(days=365)["days"]), 30)

                # Reset tables for deterministic multi-day rollup + 7d retention verification
                with hs._conn_ctx() as conn:
                    conn.execute("DELETE FROM telemetry")
                    conn.execute("DELETE FROM daily_summary")

                now = time.time()
                # Midday, so the two samples 30 min apart never straddle
                # midnight (the test failed when run between 23:30 and 00:00).
                import datetime as _dt
                day_9_ago = _dt.datetime.fromtimestamp(now - 9 * 86400.0).replace(hour=12, minute=0, second=0, microsecond=0).timestamp()
                today_ts = now - 600.0

                # Insert raw telemetry across 2 days: 9 days ago (beyond 7d retention) & today
                with hs._conn_ctx() as conn:
                    conn.executemany(
                        """
                        INSERT OR REPLACE INTO telemetry (
                            ts, outdoor_temp, indoor_temp_s1, supply_temp_s1, calc_supply_s1, return_temp,
                            brine_in, brine_out, brine_in_2, brine_out_2, hotwater_top, degree_minutes, compressor_freq,
                            heater_power, priority_mode, offset_s1, price, cpr_start
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            (day_9_ago, -6.0, 21.0, 38.0, 37.5, 32.0, 3.4, 0.2, 2.8, -0.3, 50.0, -180.0, 50.0, 0.0, "heating", 0.0, 0.45, 1),
                            (day_9_ago + 1800.0, -6.2, 21.1, 39.0, 38.0, 33.0, 3.0, -0.2, 2.4, -0.7, 50.2, -140.0, 50.0, 1.5, "heating", 0.0, 0.55, 0),
                            (today_ts, 1.0, 21.2, 34.0, 34.0, 28.5, 4.1, 0.9, 3.6, 0.5, 51.0, -110.0, 50.0, 0.0, "heating", 0.0, 0.80, 1),
                            (today_ts + 300.0, 1.2, 21.2, 33.5, 33.8, 28.5, 4.3, 1.1, 3.8, 0.7, 51.2, -90.0, 0.0, 0.0, "standby", 0.0, 2.10, 0),
                        ],
                    )

                # Roll up all days, then trigger 7-day prune via record_sample
                hs.rollup_daily_summaries(days_back=0)
                hs._last_sample_ts = 0.0
                hs.record_sample(
                    {
                        "outdoor_temp": 1.3,
                        "indoor_temp_s1": 21.2,
                        "supply_temp_s1": 34.0,
                        "return_temp": 28.5,
                        "brine_in": 4.2,
                        "brine_out": 1.0,
                        "brine_in_2": 3.7,
                        "brine_out_2": 0.6,
                        "compressor_freq": 50.0,
                        "compressor_running": True,
                        "priority_mode": "heating",
                    },
                    {"combined": {"offset_s1": 0.0}, "price": {"current_price": 0.75}},
                    min_interval_sec=0.0,
                )

                # Verify 9-day-old raw telemetry was pruned, while daily_summary preserved BOTH days
                raw_recent = hs.get_history(hours=168)
                self.assertTrue(all(r["ts"] >= now - 7 * 86400.0 for r in raw_recent))

                daily = hs.get_daily_history(days=365)
                days_list = daily["days"]
                self.assertGreaterEqual(len(days_list), 2)
                old_day = days_list[0]
                self.assertEqual(old_day["brine_in_min"], 3.0)
                self.assertEqual(old_day["brine_in_2_min"], 2.4)
                self.assertEqual(old_day["kb_dt_avg"], 3.2)
                self.assertEqual(old_day["vb_dt_avg"], 6.0)
                self.assertGreater(old_day["heating_hours"], 0.4)
                self.assertEqual(old_day["compressor_starts"], 1)
                self.assertEqual(old_day["price_run_avg"], 0.5)

                # Verify HTTP routes for daily JSON + daily CSV + telemetry CSV
                raw_json = await route_request(app, "GET", "/api/history/daily", {"days": ["365"]}, b"")
                hdr_j, body_j = raw_json.split(b"\r\n\r\n", 1)
                self.assertIn(b"200 OK", hdr_j)
                parsed = json.loads(body_j.decode("utf-8"))
                self.assertGreaterEqual(parsed["summary"]["total_days"], 2)
                self.assertEqual(parsed["summary"]["min_brine_in"], 3.0)

                raw_dcsv = await route_request(app, "GET", "/api/export/daily.csv", {"days": ["365"]}, b"")
                hdr_d, body_d = raw_dcsv.split(b"\r\n\r\n", 1)
                self.assertIn(b"200 OK", hdr_d)
                self.assertIn(b"Content-Disposition: attachment; filename=\"nibepilot_daily_history.csv\"", hdr_d)
                text_d = body_d.decode("utf-8")
                self.assertTrue(text_d.startswith("\ufeffday,samples,"))
                self.assertIn("brine_in_2_min", text_d)

                raw_tcsv = await route_request(app, "GET", "/api/export/telemetry.csv", {"hours": ["168"]}, b"")
                hdr_t, body_t = raw_tcsv.split(b"\r\n\r\n", 1)
                self.assertIn(b"200 OK", hdr_t)
                self.assertIn(b"Content-Disposition: attachment; filename=\"nibepilot_telemetry_7d.csv\"", hdr_t)
                self.assertTrue(body_t.decode("utf-8").startswith("\ufefftime_iso,outdoor_temp,"))

        asyncio.run(_run())

    def test_s_series_and_myuplink_alarm_and_sensor_discovery(self) -> None:
        from backend.ha_client import HomeAssistantClient

        async def _run() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://mock-ha"
            ha.token = "mock-token"

            # 1. S1256 with unrelated HA alarm sensors (state 688), S-series registers, and cooling degree minutes
            s1256_entities = [
                {"entity_id": "sensor.home_alarm_code", "domain": "sensor", "friendly_name": "Home Alarm Code", "state": "688", "unit": "", "attributes": {}},
                {"entity_id": "sensor.smoke_alarm", "domain": "sensor", "friendly_name": "Smoke Alarm", "state": "688", "unit": "", "attributes": {}},
                {"entity_id": "sensor.nibe_s1256_alarm_action_lower_room_temp", "domain": "sensor", "friendly_name": "Nibe S1256 Alarm action, lower room temp", "state": "0", "unit": "", "attributes": {}},
                {"entity_id": "sensor.nibe_s1256_alarm_delay", "domain": "sensor", "friendly_name": "Nibe S1256 Alarm delay", "state": "688", "unit": "s", "attributes": {}},
                {"entity_id": "sensor.nibe_s1256_high_brine_in_alarm_temp", "domain": "sensor", "friendly_name": "Nibe S1256 High brine in alarm", "state": "30", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.nibe_s1256_outdoor_30002", "domain": "sensor", "friendly_name": "S1256 Outdoor (30002)", "state": "-2.0", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.nibe_s1256_supply_30006", "domain": "sensor", "friendly_name": "S1256 Supply (30006)", "state": "35.0", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.nibe_s1256_return_30008", "domain": "sensor", "friendly_name": "S1256 Return (30008)", "state": "29.0", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.nibe_s1256_hw_top_30009", "domain": "sensor", "friendly_name": "S1256 HW Top (30009)", "state": "52.0", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.nibe_s1256_hw_charge_30010", "domain": "sensor", "friendly_name": "S1256 HW Charging (30010)", "state": "49.0", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.nibe_s1256_brine_in_30011", "domain": "sensor", "friendly_name": "S1256 Brine in (30011)", "state": "3.5", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.nibe_s1256_brine_out_30012", "domain": "sensor", "friendly_name": "S1256 Brine out (30012)", "state": "0.4", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.nibe_s1256_priority_31029", "domain": "sensor", "friendly_name": "S1256 Priority (31029)", "state": "heating", "unit": "", "attributes": {}},
                {"entity_id": "sensor.nibe_s1256_degree_minutes_cooling", "domain": "sensor", "friendly_name": "Nibe S1256 Degree minutes cooling", "state": "0", "unit": "DM", "attributes": {}},
                {"entity_id": "sensor.nibe_s1256_degree_minutes", "domain": "sensor", "friendly_name": "Nibe S1256 Degree minutes", "state": "-120", "unit": "DM", "attributes": {}},
            ]

            async def fake_list_1():
                return s1256_entities

            ha.list_entities = fake_list_1  # type: ignore[method-assign]
            res1 = await ha.auto_discover()
            m1 = res1["matched_entities"]
            self.assertNotIn("alarm_number", m1)
            self.assertEqual(m1.get("outdoor_temp"), "sensor.nibe_s1256_outdoor_30002")
            self.assertEqual(m1.get("supply_temp_s1"), "sensor.nibe_s1256_supply_30006")
            self.assertEqual(m1.get("return_temp"), "sensor.nibe_s1256_return_30008")
            self.assertEqual(m1.get("hotwater_top"), "sensor.nibe_s1256_hw_top_30009")
            self.assertEqual(m1.get("hotwater_charging"), "sensor.nibe_s1256_hw_charge_30010")
            self.assertEqual(m1.get("brine_in"), "sensor.nibe_s1256_brine_in_30011")
            self.assertEqual(m1.get("brine_out"), "sensor.nibe_s1256_brine_out_30012")
            self.assertEqual(m1.get("priority_mode"), "sensor.nibe_s1256_priority_31029")
            self.assertEqual(m1.get("degree_minutes"), "sensor.nibe_s1256_degree_minutes")

            # 2. S1256 Modbus with register 31976
            s1256_entities.append(
                {"entity_id": "sensor.nibe_s1256_alarm_number_31976", "domain": "sensor", "friendly_name": "Nibe S1256 Alarm number (31976)", "state": "0", "unit": "", "attributes": {}}
            )
            res2 = await ha.auto_discover()
            self.assertEqual(res2["matched_entities"].get("alarm_number"), "sensor.nibe_s1256_alarm_number_31976")

            # 3. S1256 myUplink with binary_sensor.*_alarm
            myuplink_entities = [
                {"entity_id": "sensor.home_alarm_code", "domain": "sensor", "friendly_name": "Home Alarm Code", "state": "688", "unit": "", "attributes": {}},
                {"entity_id": "binary_sensor.s1256_alarm", "domain": "binary_sensor", "friendly_name": "Nibe S1256 Alarm", "state": "off", "unit": "", "attributes": {}},
            ]

            async def fake_list_3():
                return myuplink_entities

            ha.list_entities = fake_list_3  # type: ignore[method-assign]
            res3 = await ha.auto_discover(connection_type="myuplink")
            self.assertEqual(res3["matched_entities"].get("alarm_number"), "binary_sensor.s1256_alarm")

            # 4. read_telemetry() handles binary_sensor off & on correctly (on -> "Aktivt larm", not "Larmkod 1")
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["pump_profile"].update({"model_id": "s1256", "pump_series": "s_series", "connection_type": "myuplink"})
            cfg["entities"]["alarm_number"] = "binary_sensor.s1256_alarm"

            alarm_state = "off"

            async def fake_fetch(eid: str):
                return eid, {"entity_id": eid, "state": alarm_state, "attributes": {}}, None

            ha._fetch_single_entity = fake_fetch  # type: ignore[method-assign]
            tel_off, _ = await ha.read_telemetry(cfg)
            self.assertFalse(tel_off["alarm_active"])
            self.assertEqual(tel_off["alarm_entity"], "binary_sensor.s1256_alarm")

            alarm_state = "on"
            tel_on, _ = await ha.read_telemetry(cfg)
            self.assertTrue(tel_on["alarm_active"])
            self.assertEqual(tel_on["alarm_entity"], "binary_sensor.s1256_alarm")
            self.assertEqual(tel_on["alarm_text"], "Aktivt larm")

            # 5. ControlEngine.evaluate() reports actual alarm_entity and does not hardcode 45001
            ev = ControlEngine(seed_demo=False).evaluate(copy.deepcopy(DEFAULT_CONFIG), tel_on, [], [])
            danger_alerts = [a for a in ev["diagnostics"]["alerts"] if a.get("level") == "danger"]
            self.assertEqual(len(danger_alerts), 1)
            self.assertIn("binary_sensor.s1256_alarm", danger_alerts[0]["sv"])
            self.assertNotIn("45001", danger_alerts[0]["sv"])
            self.assertIn("binary_sensor.s1256_alarm", ev["combined"]["reason_sv"])

        asyncio.run(_run())

    def test_pump_model_catalog_config_migration_and_series_isolation(self) -> None:
        from backend.ha_client import HomeAssistantClient
        from backend.main import NibePilotApp, route_request
        from backend.pump_models import (
            PUMP_MODELS,
            export_catalog_for_client,
            get_model_spec,
            infer_model_id,
            infer_pump_series,
        )

        # 1. Catalog completeness and helper accuracy
        ids = {m["id"] for m in PUMP_MODELS}
        for expected in (
            "f1245", "f1145", "f1255", "f1155", "f1345", "f1355",
            "s1255", "s1155", "s1256", "s1156",
            "f370", "f470", "f730", "f750", "s735",
            "f2040_vvm", "f2050_vvm", "f2120_vvm", "f_smo", "f2050_vvm_s", "s2125_vvm_s", "smo_s40", "custom",
        ):
            self.assertIn(expected, ids)

        self.assertEqual(infer_model_id("Nibe S1256-8"), "s1256")
        self.assertEqual(infer_model_id("Nibe SMO S40"), "smo_s40")
        self.assertEqual(infer_model_id("Nibe F2050 + SMO S40"), "smo_s40")
        self.assertEqual(infer_model_id("Nibe F2050 + VVM S325"), "f2050_vvm_s")
        self.assertEqual(infer_model_id("Nibe F2050 + VVM S320"), "f2050_vvm_s")
        self.assertEqual(infer_model_id("Nibe F2050 + S325"), "f2050_vvm_s")
        self.assertEqual(infer_pump_series("f2050_vvm_s"), "s_series")
        self.assertEqual(infer_model_id("Nibe F2050 + VVM 320"), "f2050_vvm")
        self.assertEqual(infer_pump_series("f2050_vvm"), "f_series")
        self.assertEqual(infer_pump_series(model_name="Nibe F2050 + VVM 320"), "f_series")
        self.assertEqual(infer_model_id("Nibe F2050 + SMO 40"), "f_smo")
        self.assertEqual(infer_model_id("Nibe F2050"), "custom")
        self.assertEqual(infer_pump_series(model_name="Nibe F2050"), "auto")
        self.assertEqual(infer_model_id("Nibe VVM S320"), "s2125_vvm_s")
        self.assertEqual(infer_model_id("Nibe SMO 40"), "f_smo")
        self.assertEqual(infer_model_id("Nibe F750"), "f750")
        self.assertEqual(infer_model_id("Okänd maskin"), "custom")
        self.assertEqual(infer_pump_series("s735"), "s_series")
        self.assertEqual(infer_pump_series("f1245"), "f_series")
        self.assertEqual(get_model_spec("f1355")["dual_compressor"], True)

        cat = export_catalog_for_client()
        self.assertIn("f_series", cat["registers"])
        self.assertIn("s_series", cat["registers"])
        self.assertEqual(cat["registers"]["s_series"]["curve_offset_s1"], "40030 / 40031")
        self.assertEqual(cat["registers"]["f_series"]["curve_offset_s1"], "47011")

        # 2. Legacy config migration infers model_id and pump_series cleanly
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "config.json"
            cfg_path.write_text(
                json.dumps({
                    "pump_profile": {
                        "model_name": "Nibe S1256",
                        "pump_type": "ground",
                        "compressor_type": "inverter",
                    }
                }),
                encoding="utf-8",
            )
            cs = ConfigStore(data_dir=tmpdir)
            prof = cs.get()["pump_profile"]
            self.assertEqual(prof["model_id"], "s1256")
            self.assertEqual(prof["pump_series"], "s_series")

        # 3. Series-isolated discovery prevents F/S register collisions (40018, 40026, 40030, 40056, 30020/30021)
        async def _run() -> None:
            ha = HomeAssistantClient()
            mixed_fs_entities = [
                {"entity_id": "sensor.nibe_40004", "friendly_name": "Nibe BT1 40004", "unit": "°C"},
                {"entity_id": "sensor.nibe_30002", "friendly_name": "Nibe S BT1 30002", "unit": "°C"},
                {"entity_id": "sensor.nibe_40018", "friendly_name": "Nibe BT14 Hot gas 40018", "unit": "°C"},
                {"entity_id": "sensor.nibe_s_40012", "friendly_name": "Nibe S Degree minutes 40012", "unit": "DM"},
                {"entity_id": "number.nibe_40012", "friendly_name": "Nibe S Degree minutes write 40012", "unit": "DM"},
                {"entity_id": "sensor.nibe_40026", "friendly_name": "Nibe F Extract air 40026", "unit": "°C"},
                {"entity_id": "number.nibe_40027", "friendly_name": "Nibe S Heating curve 40027", "unit": ""},
                {"entity_id": "sensor.nibe_30020", "friendly_name": "Nibe S735 Exhaust BT20 30020", "unit": "°C"},
                {"entity_id": "sensor.nibe_30021", "friendly_name": "Nibe S735 Extract BT21 30021", "unit": "°C"},
                {"entity_id": "number.nibe_47011", "friendly_name": "Nibe F Curve offset 47011", "unit": ""},
                {"entity_id": "number.nibe_40031", "friendly_name": "Nibe S Curve offset 40031", "unit": ""},
                {"entity_id": "select.nibe_47041", "friendly_name": "Nibe F Hot water demand 47041", "unit": ""},
                {"entity_id": "select.nibe_40057", "friendly_name": "Nibe S Hot water demand 40057", "unit": ""},
                {"entity_id": "select.nibe_32134", "friendly_name": "Nibe S735 Fan GQ2 32134", "unit": ""},
                {"entity_id": "number.nibe_rmu_10060", "friendly_name": "Nibe RMU40 S1 10060", "unit": "°C"},
                {"entity_id": "sensor.nibe_43005", "friendly_name": "Nibe F Degree minutes 43005", "unit": "DM"},
                {"entity_id": "sensor.nibe_45001", "friendly_name": "Nibe F Alarm 45001", "unit": ""},
                {"entity_id": "sensor.nibe_31976", "friendly_name": "Nibe S Alarm 31976", "unit": ""},
            ]

            async def _fake_list():
                return mixed_fs_entities

            ha.list_entities = _fake_list  # type: ignore[method-assign]

            # v1.9.11: extract-air needs ventilation (FLM) and RMU-40
            # discovery needs the RMU-40 function enabled.
            disc_f = await ha.auto_discover(
                connection_type="nibegw", pump_series="f_series", model_id="f1245",
                gate_ctx={"has_flm": True, "rmu_enabled": True},
            )
            mf = disc_f["matched_entities"]
            self.assertEqual(disc_f["detected_series"], "f_series")
            self.assertEqual(mf.get("outdoor_temp"), "sensor.nibe_40004")
            self.assertEqual(mf.get("curve_offset_s1"), "number.nibe_47011")
            self.assertEqual(mf.get("degree_minutes"), "sensor.nibe_43005")
            self.assertEqual(mf.get("alarm_number"), "sensor.nibe_45001")
            self.assertEqual(mf.get("extract_temp"), "sensor.nibe_40026")
            self.assertEqual(mf.get("rmu40_sensor_s1"), "number.nibe_rmu_10060")

            disc_s = await ha.auto_discover(connection_type="modbus_tcp", pump_series="s_series", model_id="s1256")
            ms = disc_s["matched_entities"]
            self.assertEqual(disc_s["detected_series"], "s_series")
            self.assertEqual(disc_s["detected_connection"], "modbus_tcp")
            self.assertTrue(disc_s["profile_verified"])
            self.assertEqual(ms.get("outdoor_temp"), "sensor.nibe_30002")
            self.assertEqual(ms.get("curve_offset_s1"), "number.nibe_40031")
            self.assertEqual(ms.get("heat_curve_write_s1"), "number.nibe_40027")
            self.assertEqual(ms.get("hotwater_demand_mode"), "select.nibe_40057")
            self.assertEqual(ms.get("alarm_number"), "sensor.nibe_31976")
            self.assertNotIn("rmu40_sensor_s1", ms)

            disc_s735 = await ha.auto_discover(connection_type="modbus_tcp", pump_series="s_series", model_id="s735")
            ms7 = disc_s735["matched_entities"]
            self.assertEqual(ms7.get("exhaust_temp"), "sensor.nibe_30020")
            self.assertEqual(ms7.get("extract_temp"), "sensor.nibe_30021")
            # 1.9.22: 32134 is the GQ2 fan speed in %, a reading, not the
            # ventilation mode (40105); it must not be mapped as the mode.
            self.assertNotEqual(ms7.get("fan_speed_mode"), "select.nibe_32134")

            # 4. Swedish S-series hot-water select synonyms (Liten / Medel / Stor / 3 timmar)
            ha.base_url = "http://mock-ha"
            ha.token = "mock-token"
            chosen_opts = []
            ha._last_states_cache["select.s1256_hw_mode"] = {
                "entity_id": "select.s1256_hw_mode",
                "state": "Medel",
                "attributes": {"options": ["Liten", "Medel", "Stor"]},
            }
            ha._last_states_cache["select.s1256_more_hw"] = {
                "entity_id": "select.s1256_more_hw",
                "state": "Av",
                "attributes": {"options": ["Av", "3 timmar", "6 timmar"]},
            }

            async def fake_http(method: str, path: str, payload: Any = None):
                if path == "/services/select/select_option":
                    chosen_opts.append((payload["entity_id"], payload["option"]))
                    ha._last_states_cache[payload["entity_id"]]["state"] = payload["option"]
                return {}

            ha._http = fake_http  # type: ignore[method-assign]
            cfg_s1256_hw = copy.deepcopy(DEFAULT_CONFIG)
            cfg_s1256_hw["pump_profile"].update({"model_id": "s1256", "pump_series": "s_series", "connection_type": "myuplink"})
            # v1.9.15: S-series via myUplink is monitor-only, so no option is ever chosen
            with nibe_write_context("hotwater_demand_mode", cfg_s1256_hw):
                self.assertFalse(await ha._select_option_fuzzy_if_changed("select.s1256_hw_mode", "luxury"))
                self.assertFalse(await ha._select_option_fuzzy_if_changed("select.s1256_hw_mode", "economy"))
            with nibe_write_context("hotwater_temp_lux", cfg_s1256_hw):
                self.assertFalse(await ha._select_option_fuzzy_if_changed("select.s1256_more_hw", "one_time"))
            self.assertEqual(chosen_opts, [])

            # 5. HTTP routes: /api/bootstrap exposes pump_models & /api/discover respects model_id/pump_series
            with tempfile.TemporaryDirectory() as tmp2:
                app = NibePilotApp(data_dir=tmp2)
                app.ha = ha
                await app.initialize()
                raw_boot = await route_request(app, "GET", "/api/bootstrap", {}, b"")
                _, body_b = raw_boot.split(b"\r\n\r\n", 1)
                boot_json = json.loads(body_b.decode("utf-8"))
                self.assertIn("pump_models", boot_json)
                self.assertGreaterEqual(len(boot_json["pump_models"]["models"]), 20)

                raw_disc = await route_request(
                    app,
                    "POST",
                    "/api/discover",
                    {},
                    json.dumps({"connection_type": "modbus_tcp", "model_id": "s1256", "pump_series": "s_series"}).encode("utf-8"),
                )
                _, body_d = raw_disc.split(b"\r\n\r\n", 1)
                disc_json = json.loads(body_d.decode("utf-8"))
                self.assertEqual(disc_json["detected_series"], "s_series")
                self.assertEqual(disc_json["matched_entities"].get("curve_offset_s1"), "number.nibe_40031")

        asyncio.run(_run())

    def test_erik_s1256_myuplink_alarm_calc_supply_and_acknowledgement(self) -> None:
        from backend.ha_client import HomeAssistantClient
        from backend.main import NibePilotApp, route_request

        async def _run() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://mock-ha"
            ha.token = "mock-token"

            erik_entities = [
                {
                    "entity_id": "sensor.123456_nibe_s1256_18_cu_em_3x400v_alarm_number",
                    "domain": "sensor",
                    "friendly_name": "NIBE S1256-18 CU EM 3x400V Alarm number",
                    "state": "688",
                    "unit": "",
                    "attributes": {},
                },
                {
                    "entity_id": "binary_sensor.123456_nibe_s1256_18_cu_em_3x400v_alarm",
                    "domain": "binary_sensor",
                    "friendly_name": "NIBE S1256-18 CU EM 3x400V Alarm",
                    "state": "off",
                    "unit": "",
                    "attributes": {},
                },
                {
                    "entity_id": "sensor.123456_nibe_s1256_18_cu_em_3x400v_maximum_allowable_calculated_supply",
                    "domain": "sensor",
                    "friendly_name": "NIBE S1256-18 CU EM 3x400V Maximum allowable calculated supply",
                    "state": "60",
                    "unit": "°C",
                    "attributes": {},
                },
                {
                    "entity_id": "sensor.123456_nibe_s1256_18_cu_em_3x400v_calculated_supply_climate_system_1",
                    "domain": "sensor",
                    "friendly_name": "NIBE S1256-18 CU EM 3x400V Calculated supply climate system 1",
                    "state": "34.5",
                    "unit": "°C",
                    "attributes": {},
                },
            ]

            async def _fake_list():
                return erik_entities

            ha.list_entities = _fake_list  # type: ignore[method-assign]

            # Both auto and myuplink modes must pick binary_sensor.*_alarm & calculated_supply_climate_system_1
            for conn in ("auto", "myuplink"):
                disc = await ha.auto_discover(connection_type=conn, pump_series="s_series", model_id="s1256")
                matched = disc["matched_entities"]
                self.assertEqual(matched.get("alarm_number"), "binary_sensor.123456_nibe_s1256_18_cu_em_3x400v_alarm")
                self.assertEqual(
                    matched.get("calc_supply_s1"),
                    "sensor.123456_nibe_s1256_18_cu_em_3x400v_calculated_supply_climate_system_1",
                )

            # End-to-end per-code alarm acknowledgement test
            alarm_val = "688"

            async def _fake_fetch(eid: str):
                if eid == "sensor.123456_nibe_s1256_18_cu_em_3x400v_alarm_number":
                    return eid, {"entity_id": eid, "state": alarm_val, "attributes": {}}, None
                return eid, None, "not_found"

            ha._fetch_single_entity = _fake_fetch  # type: ignore[method-assign]

            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                app.ha = ha
                app.config_store.update({
                    "operation_mode": "active",
                    "entities": {"alarm_number": "sensor.123456_nibe_s1256_18_cu_em_3x400v_alarm_number"},
                })
                await app.run_cycle(force_write=False)

                # Initially 688 triggers safety stop and can be acknowledged
                self.assertTrue(app.latest_telemetry["alarm_active"])
                self.assertTrue(app.latest_telemetry["alarm_can_acknowledge"])
                self.assertFalse(app.latest_telemetry["alarm_acknowledged"])
                ok0, _, _, _ = SafetyValidator.validate_cycle_writes(
                    app.config_store.get(), app.latest_telemetry, app.latest_evaluation, now_ts=1000.0, last_write_ts=0.0
                )
                self.assertFalse(ok0)

                # Generic binary "on" alarm cannot be acknowledged via API or config
                raw_bin_ack = await route_request(
                    app, "POST", "/api/alarm/acknowledge", {}, json.dumps({"code": "on"}).encode("utf-8")
                )
                self.assertIn(b"400 Bad Request", raw_bin_ack.split(b"\r\n\r\n", 1)[0])

                # Mismatched code ("51" while "688" is active) must be rejected and NOT stored!
                raw_wrong_ack = await route_request(
                    app, "POST", "/api/alarm/acknowledge", {}, json.dumps({"code": "51"}).encode("utf-8")
                )
                self.assertIn(b"400 Bad Request", raw_wrong_ack.split(b"\r\n\r\n", 1)[0])
                self.assertEqual(app.config_store.get()["safety"]["acknowledged_alarm_codes"], [])

                # Acknowledge code 688 -> unblocked and emits info alert
                raw_ack = await route_request(
                    app, "POST", "/api/alarm/acknowledge", {}, json.dumps({"code": "688"}).encode("utf-8")
                )
                _, body_ack = raw_ack.split(b"\r\n\r\n", 1)
                ack_json = json.loads(body_ack.decode("utf-8"))
                self.assertTrue(ack_json["ok"])
                self.assertFalse(ack_json["telemetry"]["alarm_active"])
                self.assertTrue(ack_json["telemetry"]["alarm_acknowledged"])
                self.assertTrue(
                    any(a.get("level") == "info" and "688" in a.get("sv", "") for a in ack_json["evaluation"]["diagnostics"]["alerts"])
                )
                ok1, _, _, _ = SafetyValidator.validate_cycle_writes(
                    app.config_store.get(), ack_json["telemetry"], ack_json["evaluation"], now_ts=1000.0, last_write_ts=0.0
                )
                self.assertTrue(ok1)

                # Different alarm code ("51") immediately blocks again!
                alarm_val = "51"
                await app.run_cycle(force_write=False)
                self.assertTrue(app.latest_telemetry["alarm_active"])
                self.assertFalse(app.latest_telemetry["alarm_acknowledged"])
                ok2, _, _, _ = SafetyValidator.validate_cycle_writes(
                    app.config_store.get(), app.latest_telemetry, app.latest_evaluation, now_ts=1000.0, last_write_ts=0.0
                )
                self.assertFalse(ok2)

                # When alarm returns to OK ("0"), acknowledgement auto-clears & acknowledging inactive alarm is rejected
                alarm_val = "0"
                await app.run_cycle(force_write=False)
                self.assertFalse(app.latest_telemetry["alarm_active"])
                self.assertEqual(app.config_store.get()["safety"]["acknowledged_alarm_codes"], [])
                raw_inactive_ack = await route_request(
                    app, "POST", "/api/alarm/acknowledge", {}, json.dumps({"code": "688"}).encode("utf-8")
                )
                self.assertIn(b"400 Bad Request", raw_inactive_ack.split(b"\r\n\r\n", 1)[0])

                alarm_val = "688"
                await app.run_cycle(force_write=False)
                self.assertTrue(app.latest_telemetry["alarm_active"])
                self.assertFalse(app.latest_telemetry["alarm_acknowledged"])

                # Binary sensor alarm cannot be acknowledged even if acknowledged_alarm_codes contains "on"
                app_bin_cfg = app.config_store.update({
                    "pump_profile": {"model_id": "s1256", "pump_series": "s_series", "connection_type": "myuplink"},
                    "entities": {"alarm_number": "binary_sensor.123456_nibe_s1256_18_cu_em_3x400v_alarm"},
                    "safety": {"acknowledged_alarm_codes": ["on", "Aktivt larm"]},
                })

                async def _fake_fetch_bin(eid: str):
                    if eid == "binary_sensor.123456_nibe_s1256_18_cu_em_3x400v_alarm":
                        return eid, {"entity_id": eid, "state": "on", "attributes": {}}, None
                    return eid, None, "not_found"

                ha._fetch_single_entity = _fake_fetch_bin  # type: ignore[method-assign]
                tel_bin, _ = await ha.read_telemetry(app_bin_cfg)
                self.assertTrue(tel_bin["alarm_active"])
                self.assertFalse(tel_bin["alarm_acknowledged"])
                self.assertFalse(tel_bin["alarm_can_acknowledge"])
                raw_bin_ent = await route_request(
                    app, "POST", "/api/alarm/acknowledge", {}, json.dumps({"code": "688"}).encode("utf-8")
                )
                self.assertIn(b"400 Bad Request", raw_bin_ent.split(b"\r\n\r\n", 1)[0])

        asyncio.run(_run())

    def test_dual_power_meters_shelly_pump_and_house_pulse(self) -> None:
        import time
        from backend.engine.advisor import evaluate_advisor
        from backend.ha_client import HomeAssistantClient
        from backend.history_store import HistoryStore

        async def _run() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://mock-ha"
            ha.token = "mock-token"

            entities = [
                {"entity_id": "sensor.tibber_pulse_power", "domain": "sensor", "friendly_name": "Tibber Pulse Power", "state": "-1500", "unit": "W", "attributes": {"unit_of_measurement": "W"}},
                {"entity_id": "sensor.shelly_3em_nibe_total_active_energy", "domain": "sensor", "friendly_name": "Shelly Nibe Total Energy", "state": "1234", "unit": "kWh", "attributes": {"unit_of_measurement": "kWh"}},
                {"entity_id": "sensor.shelly_3em_nibe_total_active_power", "domain": "sensor", "friendly_name": "Shelly Nibe Active Power", "state": "1850", "unit": "W", "attributes": {"unit_of_measurement": "W"}},
                {"entity_id": "sensor.nibe_heater_power_43084", "domain": "sensor", "friendly_name": "Int el add Power 43084", "state": "0", "unit": "kW", "attributes": {"unit_of_measurement": "kW"}},
            ]

            async def _fake_list():
                return entities

            ha.list_entities = _fake_list  # type: ignore[method-assign]
            disc = await ha.auto_discover()
            m = disc["matched_entities"]
            self.assertEqual(m.get("house_power_sensor"), "sensor.tibber_pulse_power")
            self.assertEqual(m.get("pump_power_sensor"), "sensor.shelly_3em_nibe_total_active_power")
            self.assertEqual(m.get("heater_power"), "sensor.nibe_heater_power_43084")

            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["entities"]["house_power_sensor"] = "sensor.tibber_pulse_power"
            cfg["entities"]["pump_power_sensor"] = "sensor.shelly_3em_nibe_total_active_power"

            async def _fake_fetch(eid: str):
                if eid == "sensor.tibber_pulse_power":
                    return eid, {"entity_id": eid, "state": "-1500", "attributes": {"unit_of_measurement": "W"}}, None
                if eid == "sensor.shelly_3em_nibe_total_active_power":
                    return eid, {"entity_id": eid, "state": "1850", "attributes": {"unit_of_measurement": "W"}}, None
                return eid, None, "not_found"

            ha._fetch_single_entity = _fake_fetch  # type: ignore[method-assign]
            tel, _ = await ha.read_telemetry(cfg)
            self.assertEqual(tel["house_power_kw"], -1.5)
            self.assertEqual(tel["pump_power_kw"], 1.85)

            # Solar surplus anti-ping-pong latch with dual meters
            eng = ControlEngine(seed_demo=False)
            cfg_sol = copy.deepcopy(DEFAULT_CONFIG)
            cfg_sol["solar"]["enabled"] = True
            cfg_sol["solar"]["start_w"] = 1000
            cfg_sol["solar"]["release_w"] = 300
            cfg_sol["solar"]["hold_on_min"] = 10
            cfg_sol["solar"]["hold_off_min"] = 10

            t0 = 1_768_500_000.0
            ev0 = eng.evaluate(cfg_sol, {"outdoor_temp": 8.0, "house_power_kw": -1.5, "pump_power_kw": 0.06}, [], [], now_ts=t0)
            self.assertFalse(ev0["solar"]["active"])
            ev1 = eng.evaluate(cfg_sol, {"outdoor_temp": 8.0, "house_power_kw": -1.5, "pump_power_kw": 0.06}, [], [], now_ts=t0 + 600.0)
            self.assertTrue(ev1["solar"]["active"])

            # Pump starts drawing 1.8 kW -> net export drops to -0.1 kW (import +0.1 kW <= 300 W, solar_covered 1700 W >= 1000 W)
            ev2 = eng.evaluate(cfg_sol, {"outdoor_temp": 8.0, "house_power_kw": 0.1, "pump_power_kw": 1.8}, [], [], now_ts=t0 + 1800.0)
            self.assertTrue(ev2["solar"]["active"])
            self.assertEqual(ev2["solar"]["phase"], "active")

            # Clouds pass -> grid import jumps to +1.4 kW -> releases after hold_off_min
            ev3 = eng.evaluate(cfg_sol, {"outdoor_temp": 8.0, "house_power_kw": 1.4, "pump_power_kw": 1.8}, [], [], now_ts=t0 + 1900.0)
            self.assertTrue(ev3["solar"]["active"])
            ev4 = eng.evaluate(cfg_sol, {"outdoor_temp": 8.0, "house_power_kw": 1.4, "pump_power_kw": 1.8}, [], [], now_ts=t0 + 2505.0)
            self.assertFalse(ev4["solar"]["active"])

            # Peak shaving message breaks down house kW and pump kW
            cfg_pk = copy.deepcopy(DEFAULT_CONFIG)
            cfg_pk["price"]["peak_shaving_enabled"] = True
            cfg_pk["price"]["peak_limit_kw"] = 5.0
            cfg_pk["price"]["peak_start_hour"] = 0
            cfg_pk["price"]["peak_end_hour"] = 24
            ev_pk = eng.evaluate(cfg_pk, {"outdoor_temp": 0.0, "house_power_kw": 6.2, "pump_power_kw": 0.06}, [], [], now_ts=t0)
            self.assertTrue(ev_pk["combined"]["peak_shaving_active"])
            self.assertIn("Hus 6.2 kW", ev_pk["combined"]["reason_sv"])
            self.assertIn("Pump 0.1 kW", ev_pk["combined"]["reason_sv"])
            self.assertIn("hindrar pumpstart", ev_pk["combined"]["reason_sv"])

            # HistoryStore records pump_power_kw, rolls up pump_kwh & pump_cost_sek, and Advisor uses measured energy
            with tempfile.TemporaryDirectory() as tmpdir:
                hs = HistoryStore(data_dir=tmpdir)
                now = time.time()
                with hs._conn_ctx() as conn:
                    conn.execute("DELETE FROM telemetry")
                    conn.execute("DELETE FROM daily_summary")
                    rows = []
                    for i in range(14):  # ~6.5h at 30-min intervals -> qualifies for "extrapolated" (6-18h)
                        rows.append((now - (13 - i) * 1800.0, 2.0, 21.0, 35.0, 35.0, 29.0, 4.0, 1.0, None, None, 50.0, -100.0, 50.0, 0.0, 2.0, "heating", 0.0, 1.20, 0))
                    conn.executemany(
                        """
                        INSERT INTO telemetry (
                            ts, outdoor_temp, indoor_temp_s1, supply_temp_s1, calc_supply_s1, return_temp,
                            brine_in, brine_out, brine_in_2, brine_out_2, hotwater_top, degree_minutes,
                            compressor_freq, heater_power, pump_power_kw, priority_mode, offset_s1, price, cpr_start
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        rows,
                    )

                stats = hs.get_runtime_stats_24h()
                self.assertIsNotNone(stats["measured_pump_kwh_24h"])
                self.assertGreater(stats["measured_pump_kwh_24h"], 4.5)
                self.assertEqual(stats["avg_pump_kw_running"], 2.0)

                daily = hs.get_daily_history(days=30)
                self.assertGreater(daily["summary"]["total_pump_kwh"], 4.5)
                self.assertGreater(daily["summary"]["total_pump_cost_sek"], 5.0)
                self.assertIn("pump_kwh", hs.export_daily_csv(days=30))
                self.assertIn("pump_power_kw", hs.export_telemetry_csv(hours=24))

                # ~6.5h span (6-18h) must be labeled "extrapolated", not "measured"
                adv_short = evaluate_advisor(
                    copy.deepcopy(DEFAULT_CONFIG),
                    {"outdoor_temp": 2.0, "pump_power_kw": 2.0},
                    {"price": {"current_price": 1.2, "avg_price": 1.2}},
                    hs.get_history(hours=24),
                    stats,
                )
                self.assertEqual(adv_short["energy"]["energy_source"], "extrapolated")

                # >= 18h actual pump meter coverage earns full "measured" label
                with hs._conn_ctx() as conn:
                    conn.execute("DELETE FROM telemetry")
                    conn.execute("DELETE FROM daily_summary")
                    rows_20h = [
                        (now - (40 - i) * 1800.0, 2.0, 21.0, 35.0, 35.0, 29.0, 4.0, 1.0, None, None, 50.0, -100.0, 50.0, 0.0, 2.0, "heating", 0.0, 1.20, 0)
                        for i in range(41)
                    ]
                    conn.executemany(
                        """
                        INSERT INTO telemetry (
                            ts, outdoor_temp, indoor_temp_s1, supply_temp_s1, calc_supply_s1, return_temp,
                            brine_in, brine_out, brine_in_2, brine_out_2, hotwater_top, degree_minutes,
                            compressor_freq, heater_power, pump_power_kw, priority_mode, offset_s1, price, cpr_start
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        rows_20h,
                    )
                stats_20h = hs.get_runtime_stats_24h()
                adv_long = evaluate_advisor(
                    copy.deepcopy(DEFAULT_CONFIG),
                    {"outdoor_temp": 2.0, "pump_power_kw": 2.0},
                    {"price": {"current_price": 1.2, "avg_price": 1.2}},
                    hs.get_history(hours=24),
                    stats_20h,
                )
                self.assertEqual(adv_long["energy"]["energy_source"], "measured")

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
