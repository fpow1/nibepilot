"""Regression tests for v1.9.37:
1. Hardware step attribute on curve_offset_s1..s4 prevents 0.5 K ping-pong on integer-step pumps (S735)
   and applies proportional 0.55*step hysteresis for true 0.5 K entities in S1..S4 and 36h schedule.
2. Daily cap raised to 24 K default (shared by F-series & local S-series), timezone-aware midnight reset,
   and deduplicated Decision Log entry when daily cap or curve block triggers.
3. Smooth wind-chill ramp above wind_threshold_ms without abrupt step jump, plus wind speed in explain_cycle.
4. SafetyValidator & Decision Log distinguish missing/unavailable outdoor sensor from stale sensor.
"""

from __future__ import annotations

import asyncio
import copy
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import DEFAULT_CONFIG  # noqa: E402
from backend.engine.ctl_common import _round_step  # noqa: E402
from backend.engine.controller import ControlEngine  # noqa: E402
from backend.engine.explain import explain_cycle  # noqa: E402
from backend.engine.safety_validator import SafetyValidator  # noqa: E402
from backend.entity_specs import resolve_mapping_profile, validate_entity_for_profile  # noqa: E402
from backend.ha_client import HomeAssistantClient  # noqa: E402
from backend.ha_common import nibe_write_context  # noqa: E402
from backend.main import NibePilotApp, route_request  # noqa: E402


class TestStepCapWindV1937(unittest.TestCase):
    @staticmethod
    def _ha_with_states(states_by_id: Dict[str, Dict[str, Any]]) -> HomeAssistantClient:
        ha = HomeAssistantClient()
        ha.base_url = "http://fake-ha/api"
        ha.token = "tok"
        ha.mode = "supervisor"

        async def fake_http(method: str, path: str, payload: Any = None) -> Any:
            if path == "/states":
                return list(states_by_id.values())
            if path.startswith("/states/"):
                eid = path[len("/states/"):]
                return states_by_id.get(eid)
            return {}

        ha._http = fake_http  # type: ignore[method-assign]
        return ha

    def test_hardware_integer_step_prevents_half_degree_ping_pong(self) -> None:
        now = datetime.now(timezone.utc)
        fresh_iso = (now - timedelta(minutes=1)).isoformat()
        db = {
            "sensor.s735_outdoor": {
                "entity_id": "sensor.s735_outdoor",
                "state": "2.1",
                "last_updated": fresh_iso,
                "last_reported": fresh_iso,
                "attributes": {"unit_of_measurement": "°C"},
            },
            "number.s735_heating_offset_40031": {
                "entity_id": "number.s735_heating_offset_40031",
                "state": "3",
                "last_updated": fresh_iso,
                "last_reported": fresh_iso,
                "attributes": {"min": -10, "max": 10, "step": 1},
            },
        }
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["pump_profile"] = {
            "model_id": "s735",
            "pump_series": "s_series",
            "connection_type": "modbus_tcp",
            "climate_systems": 1,
            "s_control_beta": True,
        }
        cfg["entities"] = {
            "outdoor_temp": "sensor.s735_outdoor",
            "curve_offset_s1": "number.s735_heating_offset_40031",
        }
        ha = self._ha_with_states(db)
        tel, _ = asyncio.run(ha.read_telemetry(cfg))
        self.assertEqual(tel["curve_offset_step_s1"], 1.0)

        # User chose 0.5 K in UI, but S735 entity only accepts step=1 -> effective step must be 1.0 K
        cfg["safety"]["offset_step"] = 0.5
        cfg["pump_profile"]["climate_systems"] = 2
        cfg["pump_settings"]["base_offset_s1"] = 1.0
        cfg["indoor"]["enabled"] = True
        cfg["indoor"]["target_s1"] = 23.0
        cfg["indoor"]["gain_s1"] = 2.0
        cfg["indoor"]["target_s2"] = 23.0
        cfg["indoor"]["gain_s2"] = 2.0

        eng = ControlEngine()
        ts0 = now.timestamp()
        # diff = 23.0 - 22.15 = 0.85 -> indoor offset +1.7 -> raw_s1 = 2.7; cur_s1 = 3.0 -> hysteresis keeps +3.0
        tel_osc = {
            **tel,
            "indoor_temp_s1": 22.15,
            "current_offset_s1": 3.0,
            "indoor_temp_s2": 22.15,
            "current_offset_s2": 2.0,
            "curve_offset_step_s2": 1.0,
        }
        fc = [{"ts": ts0, "temp": 2.1, "wind_ms": 2.0, "solar_wm2": 0.0}]
        prices = [{"start_ts": ts0, "end_ts": ts0 + 3600, "price": 0.5}]
        res = eng.evaluate(cfg, tel_osc, fc, prices, now_ts=ts0)
        self.assertEqual(res["combined"]["effective_offset_step_s1"], 1.0)
        self.assertEqual(res["combined"]["offset_s1"], 3.0)
        # Verify S2 uses hardware step=1 too (diff 0.85 -> +1.7 -> raw_s2 = 1.7, cur=2.0 -> 2.0; never 1.5)
        self.assertEqual(res["combined"]["offset_s2"], 2.0)
        # 36h schedule also honors hardware step=1.0 (rounds 2.7 -> 3.0, not 2.5)
        self.assertEqual(res["schedule"][0]["planned_offset_s1"], 3.0)

    def test_true_half_degree_entity_gets_proportional_hysteresis(self) -> None:
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["safety"]["offset_step"] = 0.5
        cfg["pump_settings"]["base_offset_s1"] = 1.0
        cfg["indoor"]["enabled"] = True
        cfg["indoor"]["target_s1"] = 21.0
        cfg["indoor"]["gain_s1"] = 2.0
        cfg["indoor"]["deadband_c"] = 0.2

        eng = ControlEngine()
        ts0 = 1_765_840_000.0
        # raw_s1 = 1.0 + (21.0 - 20.13) * 2 = 2.74. With cur = 2.5, delta = 0.24 <= 0.275 (0.55 * 0.5) -> hold 2.5
        res_hold = eng.evaluate(
            cfg,
            {"indoor_temp_s1": 20.13, "current_offset_s1": 2.5, "curve_offset_step_s1": 0.5},
            [],
            [],
            now_ts=ts0,
        )
        self.assertEqual(res_hold["combined"]["effective_offset_step_s1"], 0.5)
        self.assertEqual(res_hold["combined"]["offset_s1"], 2.5)

        # Fresh engine (no 15-min smoothing lag): raw_s1 = 1.0 + (21.0 - 20.07) * 2 = 2.86.
        # delta = 0.36 > 0.275 -> moves to 3.0
        eng_move = ControlEngine()
        res_move = eng_move.evaluate(
            cfg,
            {"indoor_temp_s1": 20.07, "current_offset_s1": 2.5, "curve_offset_step_s1": 0.5},
            [],
            [],
            now_ts=ts0,
        )
        self.assertEqual(res_move["combined"]["offset_s1"], 3.0)

        # Return to base releases immediately
        eng_ret = ControlEngine()
        res_ret = eng_ret.evaluate(
            cfg,
            {"indoor_temp_s1": 21.0, "current_offset_s1": 1.25, "curve_offset_step_s1": 0.5},
            [],
            [],
            now_ts=ts0,
        )
        self.assertEqual(res_ret["combined"]["offset_s1"], 1.0)

    def test_daily_cap_24k_f_series_hard_12k_s_beta_and_midnight(self) -> None:
        self.assertEqual(DEFAULT_CONFIG["safety"]["max_offset_kelvin_per_day"], 24.0)

        ha = HomeAssistantClient()
        eid = "number.f1245_offset_47011"
        ha._last_states_cache[eid] = {"entity_id": eid, "state": "0", "attributes": {"min": -10, "max": 10, "step": 1}}

        # F-series via NibeGW uses 24 K default and respects higher setting (e.g. 32 K)
        cfg_f = copy.deepcopy(DEFAULT_CONFIG)
        cfg_f["pump_profile"] = {"model_id": "f1245", "pump_series": "f_series", "connection_type": "nibegw", "climate_systems": 1}
        for i in range(20):
            ha._record_daily_write(eid, "curve_offset_s1", float(i), float(i + 1))
        self.assertIsNone(ha.daily_cap_block_reason(eid, "curve_offset_s1", 1.0, cfg_f))
        for i in range(20, 24):
            ha._record_daily_write(eid, "curve_offset_s1", float(i), float(i + 1))
        self.assertIsNotNone(ha.daily_cap_block_reason(eid, "curve_offset_s1", 1.0, cfg_f))
        cfg_f["safety"]["max_offset_kelvin_per_day"] = 32.0
        self.assertIsNone(ha.daily_cap_block_reason(eid, "curve_offset_s1", 1.0, cfg_f))

        # S-series Modbus TCP beta stays hard-capped at 12 K / 36 writes even if setting is 32 K
        ha_s = HomeAssistantClient()
        eid_s = "number.s735_offset_40031"
        ha_s._last_states_cache[eid_s] = {"entity_id": eid_s, "state": "0", "attributes": {"min": -10, "max": 10, "step": 1}}
        cfg_s = copy.deepcopy(DEFAULT_CONFIG)
        cfg_s["safety"]["max_offset_kelvin_per_day"] = 32.0
        cfg_s["pump_profile"] = {
            "model_id": "s735",
            "pump_series": "s_series",
            "connection_type": "modbus_tcp",
            "climate_systems": 1,
            "s_control_beta": True,
        }
        for i in range(12):
            ha_s._record_daily_write(eid_s, "curve_offset_s1", float(i), float(i + 1))
        self.assertIsNotNone(ha_s.daily_cap_block_reason(eid_s, "curve_offset_s1", 1.0, cfg_s))

        # Cloud myUplink beta remains clamped to 6 K / 12 writes
        cfg_mu = copy.deepcopy(DEFAULT_CONFIG)
        cfg_mu["pump_profile"] = {
            "model_id": "f730",
            "pump_series": "f_series",
            "connection_type": "myuplink",
            "climate_systems": 1,
            "myuplink_control_beta": True,
        }
        self.assertIsNotNone(ha_s.daily_cap_block_reason(eid_s, "curve_offset_s1", 1.0, cfg_mu))

        # Midnight reset follows local_dt (configured timezone).
        # v1.9.38: pin the recorded day so the test does not depend on today's date.
        ha._daily_caps["day"] = "2026-12-16"
        day1 = datetime(2026, 12, 16, 23, 55, tzinfo=timezone.utc)
        day2 = datetime(2026, 12, 17, 0, 5, tzinfo=timezone.utc)
        with patch("backend.ha_client.local_dt", return_value=day1):
            caps_before = ha._caps_today("Europe/Stockholm")
            self.assertEqual(caps_before["day"], "2026-12-16")
            self.assertEqual(caps_before["kelvin"], 24.0)
        with patch("backend.ha_client.local_dt", return_value=day2):
            caps_after = ha._caps_today("Europe/Stockholm")
            self.assertEqual(caps_after["day"], "2026-12-17")
            self.assertEqual(caps_after["kelvin"], 0.0)

    def test_daily_cap_block_logged_once_in_decision_log(self) -> None:
        async def _run() -> None:
            now = datetime.now(timezone.utc)
            fresh_iso = (now - timedelta(minutes=1)).isoformat()
            with tempfile.TemporaryDirectory() as d:
                Path(d, "config.json").write_text(
                    json.dumps({
                        "operation_mode": "active",
                        "location": {"time_zone": "Europe/Stockholm"},
                        "pump_profile": {
                            "model_id": "s735",
                            "pump_series": "s_series",
                            "connection_type": "modbus_tcp",
                            "climate_systems": 1,
                            "s_control_beta": True,
                        },
                        "indoor": {"enabled": True, "target_s1": 23.0, "gain_s1": 2.0},
                        "safety": {"max_offset_kelvin_per_day": 12.0, "max_writes_per_entity_per_day": 48},
                        "entities": {
                            "outdoor_temp": "sensor.s735_outdoor",
                            "indoor_temp_s1": "sensor.s735_indoor",
                            "curve_offset_s1": "number.s735_heating_offset_40031",
                            "alarm_number": "sensor.s735_alarm",
                        },
                    }),
                    encoding="utf-8",
                )
                app = NibePilotApp(data_dir=d)
                app.ha.base_url = "http://fake-ha/api"
                app.ha.token = "tok"
                app.ha.mode = "supervisor"
                db = {
                    "sensor.s735_outdoor": {
                        "entity_id": "sensor.s735_outdoor",
                        "state": "2.0",
                        "last_updated": fresh_iso,
                        "last_reported": fresh_iso,
                        "attributes": {"unit_of_measurement": "°C"},
                    },
                    "sensor.s735_indoor": {
                        "entity_id": "sensor.s735_indoor",
                        "state": "21.5",
                        "last_updated": fresh_iso,
                        "last_reported": fresh_iso,
                        "attributes": {"unit_of_measurement": "°C"},
                    },
                    "number.s735_heating_offset_40031": {
                        "entity_id": "number.s735_heating_offset_40031",
                        "state": "2",
                        "last_updated": fresh_iso,
                        "last_reported": fresh_iso,
                        "attributes": {"min": -10, "max": 10, "step": 1},
                    },
                    "sensor.s735_alarm": {
                        "entity_id": "sensor.s735_alarm",
                        "state": "0",
                        "last_updated": fresh_iso,
                        "last_reported": fresh_iso,
                        "attributes": {},
                    },
                }

                posts = []

                async def fake_http(method: str, path: str, payload: Any = None) -> Any:
                    if method == "GET" and path.startswith("/states/"):
                        return db[path[len("/states/"):]]
                    posts.append((path, dict(payload or {})))
                    return {}

                app.ha._http = fake_http  # type: ignore[method-assign]
                # Pre-fill today's kelvin budget at 12.0 K so next write (+1 K) hits the cap
                for i in range(12):
                    app.ha._record_daily_write("number.s735_heating_offset_40031", "curve_offset_s1", float(i), float(i + 1))

                await app.run_cycle()
                self.assertTrue(app.latest_evaluation["write_blocked"])
                self.assertIn("Dygnstak nått", app.latest_evaluation["write_block_reason_sv"])
                # v1.9.38: one write back to the base offset (0) past the cap.
                sets = [p for p in posts if p[0] == "/services/number/set_value"]
                self.assertEqual(sets, [("/services/number/set_value", {"entity_id": "number.s735_heating_offset_40031", "value": 0.0})])
                db["number.s735_heating_offset_40031"]["state"] = "0.0"
                app._last_write_ts = 0.0  # past the write interval
                await app.run_cycle()

                self.assertTrue(app.latest_evaluation["write_blocked"])
                self.assertIn("Dygnstak nått", app.latest_evaluation["write_block_reason_sv"])
                self.assertEqual(len([p for p in posts if p[0] == "/services/number/set_value"]), 1)
                cap_logs = [r for r in app.history_store.get_logs(20) if "Dygnstak nått" in r["msg_sv"]]
                self.assertEqual(len(cap_logs), 1, cap_logs)

        asyncio.run(_run())

    def test_smooth_wind_ramp_and_explain_wind_detail(self) -> None:
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["weather"] = {
            "enabled": True,
            "lookahead_hours": 6,
            "wind_enabled": True,
            "wind_threshold_ms": 5.0,
            "wind_factor": 1.0,
            "wind_max_outdoor_c": 10.0,
            "sun_enabled": False,
            "forecast_adjust": False,
            "max_weather_offset": 3.0,
        }
        eng = ControlEngine()
        ts0 = 1_765_840_000.0
        tel = {"outdoor_temp": 2.0, "heat_curve_s1": 7.0}

        def eval_wind(wind_ms: float) -> Dict[str, Any]:
            fc = [{"ts": ts0 + 6 * 3600, "temp": 2.0, "wind_ms": wind_ms, "solar_wm2": 0.0}]
            return eng.evaluate(cfg, tel, fc, [], now_ts=ts0)

        at_thresh = eval_wind(5.0)
        just_above = eval_wind(5.1)
        mid_ramp = eval_wind(7.0)
        full_ramp = eval_wind(9.0)

        self.assertEqual(at_thresh["weather"]["wind_component"], 0.0)
        self.assertGreater(just_above["weather"]["wind_component"], 0.0)
        self.assertLess(just_above["weather"]["wind_component"], 0.15)
        self.assertGreater(mid_ramp["weather"]["wind_component"], just_above["weather"]["wind_component"])
        self.assertGreater(full_ramp["weather"]["wind_component"], mid_ramp["weather"]["wind_component"])

        sv, en = explain_cycle("simulation", tel, full_ramp)
        self.assertIn("vind 9,0 m/s", sv)
        self.assertIn("wind 9.0 m/s", en)

    def test_unavailable_vs_stale_outdoor_sensor_messages(self) -> None:
        now = datetime.now(timezone.utc)
        fresh_iso = (now - timedelta(minutes=1)).isoformat()
        old_iso = (now - timedelta(minutes=295)).isoformat()

        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["operation_mode"] = "active"
        cfg["pump_profile"] = {"model_id": "s735", "pump_series": "s_series", "connection_type": "modbus_tcp", "s_control_beta": True}
        cfg["entities"] = {
            "outdoor_temp": "sensor.s735_outdoor",
            "curve_offset_s1": "number.s735_offset_40031",
            "alarm_number": "sensor.s735_alarm",
        }
        eng = ControlEngine()

        # Case 1: unavailable outdoor sensor -> clear "saknas eller är otillgänglig" message
        ha_unavail = self._ha_with_states({
            "sensor.s735_outdoor": {
                "entity_id": "sensor.s735_outdoor",
                "state": "unavailable",
                "last_updated": fresh_iso,
                "last_reported": fresh_iso,
                "attributes": {"unit_of_measurement": "°C"},
            },
            "number.s735_offset_40031": {
                "entity_id": "number.s735_offset_40031",
                "state": "0",
                "last_updated": fresh_iso,
                "last_reported": fresh_iso,
                "attributes": {"min": -10, "max": 10, "step": 1},
            },
            "sensor.s735_alarm": {
                "entity_id": "sensor.s735_alarm",
                "state": "0",
                "last_updated": fresh_iso,
                "last_reported": fresh_iso,
                "attributes": {},
            },
        })
        tel_u, _ = asyncio.run(ha_unavail.read_telemetry(cfg))
        ev_u = eng.evaluate(cfg, tel_u, [], [], now_ts=now.timestamp())
        ok_u, sv_u, en_u, _ = SafetyValidator.validate_cycle_writes(cfg, tel_u, ev_u, now_ts=now.timestamp(), last_write_ts=0.0)
        self.assertFalse(ok_u)
        self.assertIn("saknas eller är otillgänglig", sv_u)
        self.assertIn("unavailable", sv_u)
        self.assertIn("missing or unavailable", en_u)

        # Case 2: truly stale outdoor sensor (no fresh heartbeat) -> "är föråldrad" with minutes
        ha_stale = self._ha_with_states({
            "sensor.s735_outdoor": {
                "entity_id": "sensor.s735_outdoor",
                "state": "-2.0",
                "last_updated": old_iso,
                "last_reported": old_iso,
                "attributes": {"unit_of_measurement": "°C"},
            },
            "number.s735_offset_40031": {
                "entity_id": "number.s735_offset_40031",
                "state": "0",
                "last_updated": old_iso,
                "last_reported": old_iso,
                "attributes": {"min": -10, "max": 10, "step": 1},
            },
            "sensor.s735_alarm": {
                "entity_id": "sensor.s735_alarm",
                "state": "0",
                "last_updated": old_iso,
                "last_reported": old_iso,
                "attributes": {},
            },
        })
        tel_s, _ = asyncio.run(ha_stale.read_telemetry(cfg))
        ev_s = eng.evaluate(cfg, tel_s, [], [], now_ts=now.timestamp())
        ok_s, sv_s, en_s, _ = SafetyValidator.validate_cycle_writes(cfg, tel_s, ev_s, now_ts=now.timestamp(), last_write_ts=0.0)
        self.assertFalse(ok_s)
        self.assertIn("är föråldrad", sv_s)
        self.assertIn("min)", sv_s)
        self.assertIn("is stale", en_s)

    def test_half_up_rounding_never_truncates_half_step(self) -> None:
        self.assertEqual(_round_step(2.5, 1.0), 3.0)
        self.assertEqual(_round_step(-2.5, 1.0), -3.0)
        self.assertEqual(_round_step(1.5, 1.0), 2.0)
        self.assertEqual(_round_step(0.0, 1.0), 0.0)

        posted = []
        ha = HomeAssistantClient()
        ha.base_url = "http://fake-ha/api"
        ha.token = "tok"
        ha.mode = "supervisor"
        eid = "number.s735_offset_40031"
        ha._last_states_cache[eid] = {
            "entity_id": eid,
            "state": "0",
            "attributes": {"min": -10, "max": 10, "step": 1},
        }

        async def fake_http(method: str, path: str, payload: Any = None) -> Any:
            if method == "POST":
                posted.append(payload)
            return {}

        ha._http = fake_http  # type: ignore[method-assign]
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["pump_profile"] = {
            "model_id": "s735",
            "pump_series": "s_series",
            "connection_type": "modbus_tcp",
            "climate_systems": 1,
            "s_control_beta": True,
        }
        with nibe_write_context("curve_offset_s1", cfg):
            changed = asyncio.run(ha._set_number_if_changed(eid, 2.5))
        self.assertTrue(changed)
        self.assertEqual(posted[-1]["value"], 3.0)

    def test_055_step_deadband_holds_noise(self) -> None:
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["pump_settings"]["base_offset_s1"] = 1.0
        cfg["indoor"]["enabled"] = True
        cfg["indoor"]["target_s1"] = 23.0
        cfg["indoor"]["gain_s1"] = 2.0

        ts0 = 1_765_840_000.0
        # step=1.0 -> deadband 0.55 K: raw_s1 = 1.0 + (23.0 - 22.73)*2 = 1.54 (delta 0.54 <= 0.55 from cur=1.0)
        eng1 = ControlEngine()
        res1 = eng1.evaluate(cfg, {"indoor_temp_s1": 22.73, "current_offset_s1": 1.0, "curve_offset_step_s1": 1.0}, [], [], now_ts=ts0)
        self.assertEqual(res1["combined"]["offset_s1"], 1.0)

        # step=0.5 -> deadband 0.275 K: raw_s1 = 1.0 + (23.0 - 22.12)*2 = 2.76 (delta 0.26 <= 0.275 from cur=2.5)
        cfg["safety"]["offset_step"] = 0.5
        eng2 = ControlEngine()
        res2 = eng2.evaluate(cfg, {"indoor_temp_s1": 22.12, "current_offset_s1": 2.5, "curve_offset_step_s1": 0.5}, [], [], now_ts=ts0)
        self.assertEqual(res2["combined"]["offset_s1"], 2.5)

    def test_reversal_hold_30_min_and_overrides(self) -> None:
        self.assertEqual(DEFAULT_CONFIG["safety"]["curve_reversal_hold_min"], 30)

        ha = HomeAssistantClient()
        eid = "number.s735_offset_40031"
        ts_write = 1_765_840_000.0
        with patch("backend.ha_client.time.time", return_value=ts_write):
            ha._record_daily_write(eid, "curve_offset_s1", 3.0, 2.0)  # dir = -1, written to +2.0
        self.assertIn(1, ha._last_curve_write)
        self.assertEqual(ha._last_curve_write[1][1], -1)

        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["pump_settings"]["base_offset_s1"] = 0.0
        cfg["indoor"]["enabled"] = True
        cfg["indoor"]["target_s1"] = 23.0
        cfg["indoor"]["gain_s1"] = 2.0

        # 20 min after a -1 write (+3 -> +2), raw = +2.7 -> would reverse to +3 (+0.7 > 0.60, < 1.5),
        # so 30-min anti-reversal hold keeps +2.0!
        eng = ControlEngine()
        res_hold = eng.evaluate(
            cfg,
            {
                "indoor_temp_s1": 21.65,  # raw = +2.70
                "current_offset_s1": 2.0,
                "curve_offset_step_s1": 1.0,
                "_last_curve_write": dict(ha._last_curve_write),
            },
            [],
            [],
            now_ts=ts_write + 20 * 60,
        )
        self.assertEqual(res_hold["combined"]["offset_s1"], 2.0)

        # Same direction continues freely within 20 min: raw = +1.2 -> moves down to +1.0
        eng_same = ControlEngine()
        res_same = eng_same.evaluate(
            cfg,
            {
                "indoor_temp_s1": 22.40,  # raw = +1.20, delta 0.80 > 0.60, dir = -1 (same as last write)
                "current_offset_s1": 2.0,
                "curve_offset_step_s1": 1.0,
                "_last_curve_write": dict(ha._last_curve_write),
            },
            [],
            [],
            now_ts=ts_write + 20 * 60,
        )
        self.assertEqual(res_same["combined"]["offset_s1"], 1.0)

        # Urgent override (peak shaving or heater guard) releases hold immediately
        cfg_peak = copy.deepcopy(cfg)
        cfg_peak["price"]["peak_shaving_enabled"] = True
        cfg_peak["price"]["peak_limit_kw"] = 5.0
        cfg_peak["price"]["peak_start_hour"] = 0
        cfg_peak["price"]["peak_end_hour"] = 24
        cfg_peak["pump_settings"]["base_offset_s1"] = 2.0
        ha_up = HomeAssistantClient()
        with patch("backend.ha_client.time.time", return_value=ts_write):
            ha_up._record_daily_write(eid, "curve_offset_s1", 1.0, 2.0)  # dir = +1
        eng_urg = ControlEngine()
        res_urg = eng_urg.evaluate(
            cfg_peak,
            {
                "indoor_temp_s1": 23.0,
                "current_offset_s1": 2.0,
                "house_power_kw": 7.0,
                "curve_offset_step_s1": 1.0,
                "_last_curve_write": dict(ha_up._last_curve_write),
            },
            [],
            [],
            now_ts=ts_write + 5 * 60,
        )
        self.assertLess(res_urg["combined"]["offset_s1"], 2.0)

        # Large >= 1.5*step reversal (raw = +3.6 -> +4.0, delta 1.6 >= 1.5) bypasses hold
        cfg_big = copy.deepcopy(cfg)
        cfg_big["indoor"]["max_indoor_offset"] = 4.0
        eng_big = ControlEngine()
        res_big = eng_big.evaluate(
            cfg_big,
            {
                "indoor_temp_s1": 21.20,  # raw = +3.60 -> +4.0
                "current_offset_s1": 2.0,
                "curve_offset_step_s1": 1.0,
                "_last_curve_write": dict(ha._last_curve_write),
            },
            [],
            [],
            now_ts=ts_write + 20 * 60,
        )
        self.assertEqual(res_big["combined"]["offset_s1"], 4.0)

        # After 31 min (> 30 min hold), normal reversal to +3.0 is allowed
        eng_rel = ControlEngine()
        res_rel = eng_rel.evaluate(
            cfg,
            {
                "indoor_temp_s1": 21.65,
                "current_offset_s1": 2.0,
                "curve_offset_step_s1": 1.0,
                "_last_curve_write": dict(ha._last_curve_write),
            },
            [],
            [],
            now_ts=ts_write + 31 * 60,
        )
        self.assertEqual(res_rel["combined"]["offset_s1"], 3.0)

        # clear_write_backoff() clears recorded curve writes too
        ha.clear_write_backoff()
        self.assertEqual(ha._last_curve_write, {})

    def test_save_settings_never_directly_writes_base_offset_or_forces_write(self) -> None:
        async def _run() -> None:
            now = datetime.now(timezone.utc)
            fresh_iso = (now - timedelta(minutes=1)).isoformat()
            with tempfile.TemporaryDirectory() as d:
                Path(d, "config.json").write_text(
                    json.dumps({
                        "operation_mode": "active",
                        "pump_profile": {
                            "model_id": "f1245",
                            "pump_series": "f_series",
                            "connection_type": "nibegw",
                            "climate_systems": 1,
                        },
                        "pump_settings": {"base_offset_s1": 2.0},
                        "indoor": {"enabled": True, "target_s1": 21.0, "gain_s1": 2.0},
                        "safety": {"min_write_interval_min": 10},
                        "entities": {
                            "outdoor_temp": "sensor.bt1",
                            "indoor_temp_s1": "sensor.bt50",
                            "curve_offset_s1": "number.offset_47011",
                            "alarm_number": "sensor.alarm",
                        },
                    }),
                    encoding="utf-8",
                )
                app = NibePilotApp(data_dir=d)
                app.ha.base_url = "http://fake-ha/api"
                app.ha.token = "tok"
                app.ha.mode = "supervisor"
                # House slightly warm so base+indoor evaluates to +3.0 == pump current +3.0,
                # while pump_settings.base_offset_s1 is 2.0.
                db = {
                    "sensor.bt1": {"entity_id": "sensor.bt1", "state": "2.0", "last_updated": fresh_iso, "last_reported": fresh_iso, "attributes": {"unit_of_measurement": "°C"}},
                    "sensor.bt50": {"entity_id": "sensor.bt50", "state": "20.5", "last_updated": fresh_iso, "last_reported": fresh_iso, "attributes": {"unit_of_measurement": "°C"}},
                    "number.offset_47011": {"entity_id": "number.offset_47011", "state": "3", "last_updated": fresh_iso, "last_reported": fresh_iso, "attributes": {"min": -10, "max": 10, "step": 1}},
                    "sensor.alarm": {"entity_id": "sensor.alarm", "state": "0", "last_updated": fresh_iso, "last_reported": fresh_iso, "attributes": {}},
                }
                writes = []

                async def fake_http(method: str, path: str, payload: Any = None) -> Any:
                    if method == "GET" and path.startswith("/states/"):
                        return db[path[len("/states/"):]]
                    if method == "POST" and "/services/number/" in path:
                        writes.append(payload)
                        db["number.offset_47011"]["state"] = str(payload["value"])
                    return {}

                app.ha._http = fake_http  # type: ignore[method-assign]
                await app.run_cycle()
                writes.clear()

                # Saving settings with full pump_settings payload (unchanged base_offset_s1=2.0) must NOT write 2->3 race!
                raw_resp = await route_request(
                    app,
                    "POST",
                    "/api/config",
                    {},
                    json.dumps({"pump_settings": {"base_offset_s1": 2.0}}).encode("utf-8"),
                )
                self.assertTrue(raw_resp.startswith(b"HTTP/1.1 200"))
                self.assertEqual(writes, [], f"Expected zero writes on Save, got {writes}")

                # Changing base_offset_s1 to 1.0 within min_write_interval_min respects rate limit (force_write=False)
                import time as _t
                app._last_write_ts = _t.time()
                raw_resp2 = await route_request(
                    app,
                    "POST",
                    "/api/config",
                    {},
                    json.dumps({"pump_settings": {"base_offset_s1": 1.0}}).encode("utf-8"),
                )
                self.assertTrue(raw_resp2.startswith(b"HTTP/1.1 200"))
                self.assertEqual(writes, [])

        asyncio.run(_run())

    def test_foreign_change_grace_period_ignores_lagged_readback_within_5_min(self) -> None:
        import time as _t
        ha = HomeAssistantClient()
        ha.base_url = "http://fake-ha/api"
        ha.token = "tok"
        ha.mode = "supervisor"
        eid = "number.offset_47011"
        cfg = {
            "operation_mode": "active",
            "pump_profile": {"model_id": "f1245", "pump_series": "f_series", "connection_type": "nibegw", "climate_systems": 1},
            "entities": {"curve_offset_s1": eid},
            "safety": {"foreign_change_pause_hours": 6.0},
        }
        ha._last_states_cache[eid] = {"entity_id": eid, "state": "2", "attributes": {"min": -10, "max": 10, "step": 1}}
        ha.detect_foreign_changes(cfg, {eid: {"entity_id": eid, "state": "2"}})

        async def fake_http(method: str, path: str, payload: Any = None) -> Any:
            return {}

        ha._http = fake_http  # type: ignore[method-assign]
        with nibe_write_context("curve_offset_s1", cfg):
            self.assertTrue(asyncio.run(ha._set_number_if_changed(eid, 3.0)))
        self.assertEqual(ha._known_values[eid], "3.0")

        # 10 seconds later HA/NibeGW still reads stale "2" -> within 5 min grace, must NOT pause 6h!
        found_soon = ha.detect_foreign_changes(cfg, {eid: {"entity_id": eid, "state": "2"}})
        self.assertEqual(found_soon, [])
        self.assertNotIn(eid, ha._write_fail_backoff)
        self.assertEqual(ha._known_values[eid], "3.0")

        # After > 5 min (301s), an outside change DOES trigger foreign_change & 6h pause
        ha._own_write_at[eid] = _t.monotonic() - 301.0
        found_later = ha.detect_foreign_changes(cfg, {eid: {"entity_id": eid, "state": "2"}})
        self.assertEqual(len(found_later), 1)
        self.assertIn(eid, ha._write_fail_backoff)

    def test_apply_controls_quantizes_half_up_and_logs_actual_written_value(self) -> None:
        ha = HomeAssistantClient()
        ha.base_url = "http://fake-ha/api"
        ha.token = "tok"
        ha.mode = "supervisor"
        eid = "number.s735_offset_40031"
        ha._last_states_cache[eid] = {"entity_id": eid, "state": "2", "attributes": {"min": -10, "max": 10, "step": 1}}
        posted = []

        async def fake_http(method: str, path: str, payload: Any = None) -> Any:
            if method == "POST":
                posted.append(payload)
            return {}

        ha._http = fake_http  # type: ignore[method-assign]
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["operation_mode"] = "active"
        cfg["pump_profile"] = {
            "model_id": "s735",
            "pump_series": "s_series",
            "connection_type": "modbus_tcp",
            "climate_systems": 1,
            "s_control_beta": True,
        }
        cfg["entities"]["curve_offset_s1"] = eid
        ev = {
            "combined": {"auto_heating_enabled": True, "offset_s1": 2.5},
            "hotwater": {},
            "fan": {},
            "rmu40": {},
        }
        actions = asyncio.run(ha.apply_controls(cfg, ev))
        self.assertEqual(len(posted), 1)
        self.assertEqual(posted[0]["value"], 3.0)
        self.assertEqual(actions, [{"target": eid, "value": "3.0"}])
        self.assertEqual(ev["combined"]["offset_s1"], 3.0)
        sv, en = explain_cycle("active", {"current_offset_s1": 2.0}, ev, actions)
        self.assertIn("+3,0 K", sv)
        self.assertIn("+3.0 K", en)

    def test_daily_caps_persist_across_restart_and_failsafe_uses_base_offset(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            cfg_obj = {
                "operation_mode": "active",
                "location": {"time_zone": "Europe/Stockholm"},
                "pump_profile": {"model_id": "f1245", "pump_series": "f_series", "connection_type": "nibegw", "climate_systems": 1},
                "pump_settings": {"base_offset_s1": 2.0},
                "pump_backup_snapshot": {"base_offset_s1": 0.0, "heat_curve_s1": 6.0},
                "entities": {"curve_offset_s1": "number.offset_47011"},
            }
            Path(d, "config.json").write_text(json.dumps(cfg_obj), encoding="utf-8")

            app1 = NibePilotApp(data_dir=d)
            app1.ha._record_daily_write("number.offset_47011", "curve_offset_s1", 1.0, 2.0)
            self.assertTrue((Path(d) / "daily_caps.json").is_file())

            # Restart into new NibePilotApp instance -> today's write/kelvin counter restored
            app2 = NibePilotApp(data_dir=d)
            summary = app2.ha.daily_caps_summary()
            self.assertEqual(summary["writes"].get("number.offset_47011"), 1)
            self.assertEqual(summary["kelvin"], 1.0)

            # Restart failsafe (prefer_base_offset=True) restores base_offset_s1=2.0, NOT snapshot 0.0
            app2.ha.base_url = "http://fake-ha/api"
            app2.ha.token = "tok"
            app2.ha.mode = "supervisor"
            app2.ha._last_states_cache["number.offset_47011"] = {
                "entity_id": "number.offset_47011",
                "state": "4",
                "attributes": {"min": -10, "max": 10, "step": 1},
            }

            async def fake_http(method: str, path: str, payload: Any = None) -> Any:
                return {}

            app2.ha._http = fake_http  # type: ignore[method-assign]
            cfg_loaded = app2.config_store.get()
            acts_restart = asyncio.run(app2.ha.restore_safe_defaults(cfg_loaded, prefer_base_offset=True))
            self.assertEqual(acts_restart, [{"target": "number.offset_47011", "value": "2.0"}])

            # Mode exit / backup restore (prefer_base_offset=False) still uses backup snapshot 0.0
            acts_backup = asyncio.run(app2.ha.restore_safe_defaults(cfg_loaded, prefer_base_offset=False))
            self.assertEqual(acts_backup, [{"target": "number.offset_47011", "value": "0.0"}])

    def test_s_series_31691_supply_temp_validated_and_discovered(self) -> None:
        s_prof = resolve_mapping_profile({
            "pump_profile": {"model_id": "s735", "pump_series": "s_series", "connection_type": "modbus_tcp", "climate_systems": 1}
        })
        f_prof = resolve_mapping_profile({
            "pump_profile": {"model_id": "f1245", "pump_series": "f_series", "connection_type": "nibegw", "climate_systems": 1}
        })
        ent_31691 = {
            "entity_id": "sensor.nibe_s_eb100_bt2_31691",
            "friendly_name": "EB100-BT2 Supply line (31691)",
            "unit": "°C",
            "attributes": {"unit_of_measurement": "°C", "device_class": "temperature"},
        }
        self.assertTrue(validate_entity_for_profile("supply_temp_s1", ent_31691, s_prof)[0])
        self.assertFalse(validate_entity_for_profile("supply_temp_s1", ent_31691, f_prof)[0])

        ha = HomeAssistantClient()
        ha.base_url = "http://fake-ha/api"
        ha.token = "tok"
        ha.mode = "supervisor"

        async def list_only_31691():
            return [ent_31691]

        ha.list_entities = list_only_31691  # type: ignore[method-assign]
        res_only = asyncio.run(ha.auto_discover(connection_type="modbus_tcp", pump_series="s_series", model_id="s735"))
        self.assertEqual(res_only["matched_entities"].get("supply_temp_s1"), "sensor.nibe_s_eb100_bt2_31691")

        ent_30006 = {
            "entity_id": "sensor.nibe_s735_supply_line_bt2_30006",
            "friendly_name": "Supply line (BT2) 30006",
            "unit": "°C",
            "attributes": {"unit_of_measurement": "°C", "device_class": "temperature"},
        }

        async def list_both():
            return [ent_31691, ent_30006]

        ha.list_entities = list_both  # type: ignore[method-assign]
        res_both = asyncio.run(ha.auto_discover(connection_type="modbus_tcp", pump_series="s_series", model_id="s735"))
        self.assertEqual(res_both["matched_entities"].get("supply_temp_s1"), "sensor.nibe_s735_supply_line_bt2_30006")

    def test_f750_40047_40048_bt61_bt62_validated_and_preferred(self) -> None:
        f_prof = resolve_mapping_profile({
            "pump_profile": {"model_id": "f750", "pump_series": "f_series", "connection_type": "nibegw", "climate_systems": 1}
        })
        s_prof = resolve_mapping_profile({
            "pump_profile": {"model_id": "s735", "pump_series": "s_series", "connection_type": "modbus_tcp", "climate_systems": 1}
        })
        bt2_40008 = {
            "entity_id": "sensor.nibe_f750_bt2_40008",
            "friendly_name": "Supply line (BT2) 40008",
            "unit": "°C",
            "attributes": {"unit_of_measurement": "°C", "device_class": "temperature"},
        }
        bt61_40047 = {
            "entity_id": "sensor.nibe_f750_bt61_40047",
            "friendly_name": "Supply line (BT61) 40047",
            "unit": "°C",
            "attributes": {"unit_of_measurement": "°C", "device_class": "temperature"},
        }
        bt3_40012 = {
            "entity_id": "sensor.nibe_f750_bt3_40012",
            "friendly_name": "Return line (BT3) 40012",
            "unit": "°C",
            "attributes": {"unit_of_measurement": "°C", "device_class": "temperature"},
        }
        bt62_40048 = {
            "entity_id": "sensor.nibe_f750_bt62_40048",
            "friendly_name": "Return line (BT62) 40048",
            "unit": "°C",
            "attributes": {"unit_of_measurement": "°C", "device_class": "temperature"},
        }
        self.assertTrue(validate_entity_for_profile("supply_temp_s1", bt61_40047, f_prof)[0])
        self.assertTrue(validate_entity_for_profile("return_temp", bt62_40048, f_prof)[0])
        self.assertFalse(validate_entity_for_profile("supply_temp_s1", bt61_40047, s_prof)[0])
        self.assertFalse(validate_entity_for_profile("return_temp", bt62_40048, s_prof)[0])

        ha = HomeAssistantClient()
        ha.base_url = "http://fake-ha/api"
        ha.token = "tok"
        ha.mode = "supervisor"

        async def list_f750_nibegw():
            return [bt2_40008, bt61_40047, bt3_40012, bt62_40048]

        ha.list_entities = list_f750_nibegw  # type: ignore[method-assign]
        res_f750 = asyncio.run(ha.auto_discover(connection_type="nibegw", pump_series="f_series", model_id="f750"))
        self.assertEqual(res_f750["matched_entities"].get("supply_temp_s1"), "sensor.nibe_f750_bt61_40047")
        self.assertEqual(res_f750["matched_entities"].get("return_temp"), "sensor.nibe_f750_bt62_40048")

        # Other F-series models (e.g. F1245) keep BT2 (40008) & BT3 (40012)
        res_f1245 = asyncio.run(ha.auto_discover(connection_type="nibegw", pump_series="f_series", model_id="f1245"))
        self.assertEqual(res_f1245["matched_entities"].get("supply_temp_s1"), "sensor.nibe_f750_bt2_40008")
        self.assertEqual(res_f1245["matched_entities"].get("return_temp"), "sensor.nibe_f750_bt3_40012")

        # F750 via myUplink (no register suffix) also prefers BT61/BT62 over BT2/BT3
        mu_bt2 = {"entity_id": "sensor.f750_supply_bt2", "friendly_name": "Supply line (BT2)", "unit": "°C", "attributes": {"unit_of_measurement": "°C"}}
        mu_bt61 = {"entity_id": "sensor.f750_supply_bt61", "friendly_name": "Supply line (BT61)", "unit": "°C", "attributes": {"unit_of_measurement": "°C"}}
        mu_bt3 = {"entity_id": "sensor.f750_return_bt3", "friendly_name": "Return line (BT3)", "unit": "°C", "attributes": {"unit_of_measurement": "°C"}}
        mu_bt62 = {"entity_id": "sensor.f750_return_bt62", "friendly_name": "Return line (BT62)", "unit": "°C", "attributes": {"unit_of_measurement": "°C"}}

        async def list_f750_myuplink():
            return [mu_bt2, mu_bt61, mu_bt3, mu_bt62]

        ha.list_entities = list_f750_myuplink  # type: ignore[method-assign]
        res_mu_f750 = asyncio.run(ha.auto_discover(connection_type="myuplink", pump_series="f_series", model_id="f750"))
        self.assertEqual(res_mu_f750["matched_entities"].get("supply_temp_s1"), "sensor.f750_supply_bt61")
        self.assertEqual(res_mu_f750["matched_entities"].get("return_temp"), "sensor.f750_return_bt62")


if __name__ == "__main__":
    unittest.main()
