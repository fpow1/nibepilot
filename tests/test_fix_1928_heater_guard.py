"""Regression tests for v1.9.28 smart heater guard, explain output, foreign-change clear, and app version."""

from __future__ import annotations

import asyncio
import copy
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import DEFAULT_CONFIG, ConfigStore  # noqa: E402
from backend.engine.controller import ControlEngine  # noqa: E402
from backend.engine.explain import explain_cycle  # noqa: E402
from backend.ha_client import HomeAssistantClient  # noqa: E402
from backend.main import APP_VERSION, NibePilotApp, route_request  # noqa: E402


def _cheap_slots(now: float) -> list:
    # v1.9.39: three cheap hours, since the hourly plan ignores a lone cheap hour.
    return [
        {"start_ts": now + h * 3600, "end_ts": now + (h + 1) * 3600, "price": 0.40 if h < 3 else 1.80}
        for h in range(12)
    ]


class TestSmartHeaterGuardV1928(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = ControlEngine(seed_demo=False)
        self.now = 1_797_100_000.0

    def _base_cfg(self) -> dict:
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["safety"]["heater_guard_enabled"] = True
        cfg["safety"]["heater_start_dm"] = -1080.0
        cfg["safety"]["heater_margin_dm"] = 200.0
        cfg["safety"]["heater_guard_no_drop_below_c"] = -5.0
        cfg["safety"]["heater_guard_indoor_drop_c"] = 1.0
        cfg["indoor"]["enabled"] = True
        cfg["indoor"]["target_s1"] = 21.0
        cfg["price"]["enabled"] = True
        return cfg

    def test_price_and_weather_boost_always_blocked_near_heater_even_in_deep_cold(self) -> None:
        cfg = self._base_cfg()
        cfg["weather"]["enabled"] = True
        slots = _cheap_slots(self.now)
        forecast = [
            {"ts": self.now, "temp": -12.0, "wind_ms": 2.0, "solar_wm2": 0.0},
            {"ts": self.now + 6 * 3600, "temp": -18.0, "wind_ms": 2.0, "solar_wm2": 0.0},
        ]
        for out_c in (-12.0, -25.0):
            tel = {
                "outdoor_temp": out_c,
                "indoor_temp_s1": 21.0,
                "degree_minutes": -950.0,  # <= -880 dm_floor
                "heater_power": 0.0,
            }
            res = self.engine.evaluate(cfg, tel, forecast, slots, now_ts=self.now + 60)
            self.assertGreater(res["price"]["offset"], 0.0)
            self.assertGreater(res["weather"]["offset"], 0.0)
            self.assertTrue(res["combined"]["heater_guard_active"])
            self.assertEqual(res["combined"]["offset_s1"], 0.0)

    def test_cold_weather_price_boost_damping_before_near_heater(self) -> None:
        cfg = self._base_cfg()
        slots = _cheap_slots(self.now)

        # At -10.3 C with healthy DM (-393 vs floor -880): boost should be damped (< raw price offset)
        tel_103 = {"outdoor_temp": -10.3, "indoor_temp_s1": 21.0, "degree_minutes": -393.0, "heater_power": 0.0}
        res_103 = self.engine.evaluate(cfg, tel_103, [], slots, now_ts=self.now + 60)
        self.assertGreater(res_103["price"]["offset"], 1.0)
        self.assertTrue(res_103["combined"]["heater_guard_active"])
        self.assertLess(res_103["combined"]["raw_s1"], res_103["price"]["offset"])
        self.assertGreater(res_103["combined"]["raw_s1"], 0.0)

        # At -11.6 C with DM near floor (-1030 <= -880): price boost must be 0
        tel_116 = {"outdoor_temp": -11.6, "indoor_temp_s1": 21.0, "degree_minutes": -1030.0, "heater_power": 0.0}
        res_116 = self.engine.evaluate(cfg, tel_116, [], slots, now_ts=self.now + 60)
        self.assertTrue(res_116["combined"]["heater_guard_active"])
        self.assertEqual(res_116["combined"]["offset_s1"], 0.0)

    def test_indoor_drop_guard_holds_small_dip_and_allows_real_drop(self) -> None:
        cfg = self._base_cfg()
        cfg["pump_settings"]["base_offset_s1"] = 1.0
        slots = _cheap_slots(self.now)

        # 0.4 C drop (< 1.0 C limit): indoor boost held back AND price boost blocked
        tel_small = {
            "outdoor_temp": -11.6,
            "indoor_temp_s1": 20.6,
            "degree_minutes": -1030.0,
            "heater_power": 0.0,
        }
        res_small = self.engine.evaluate(cfg, tel_small, [], slots, now_ts=self.now + 60)
        self.assertTrue(res_small["combined"]["heater_guard_active"])
        self.assertTrue(res_small["combined"]["heater_guard_indoor_blocked"])
        self.assertGreater(res_small["indoor"]["offset_s1"], 0.0)
        self.assertEqual(res_small["combined"]["offset_s1"], 1.0)

        # 1.2 C drop (>= 1.0 C limit): indoor boost passes through, price boost remains blocked
        tel_real = {
            "outdoor_temp": -11.6,
            "indoor_temp_s1": 19.8,
            "degree_minutes": -1030.0,
            "heater_power": 0.0,
        }
        res_real = self.engine.evaluate(cfg, tel_real, [], slots, now_ts=self.now + 60)
        self.assertTrue(res_real["combined"]["heater_guard_active"])
        self.assertFalse(res_real["combined"]["heater_guard_indoor_blocked"])
        self.assertGreater(res_real["combined"]["offset_s1"], 1.0)
        # Raw should equal base (1.0) + indoor offset without any price boost
        expected_raw = round(1.0 + float(res_real["indoor"]["offset_s1"]), 2)
        self.assertAlmostEqual(res_real["combined"]["raw_s1"], expected_raw, places=2)

    def test_fallback_allow_heater_below_outdoor_when_no_indoor_sensor(self) -> None:
        self.assertEqual(DEFAULT_CONFIG["safety"]["allow_heater_below_outdoor_c"], -20.0)
        cfg = self._base_cfg()
        cfg["indoor"]["enabled"] = False
        slots = _cheap_slots(self.now)

        tel = {"outdoor_temp": -22.0, "degree_minutes": -950.0, "heater_power": 0.0}
        res = self.engine.evaluate(cfg, tel, [], slots, now_ts=self.now + 60)
        self.assertTrue(res["combined"]["heater_guard_active"])
        self.assertFalse(res["combined"]["heater_guard_indoor_blocked"])
        self.assertEqual(res["combined"]["offset_s1"], 0.0)

    def test_active_heater_power_with_neutral_price_still_activates_guard(self) -> None:
        cfg = self._base_cfg()
        cfg["price"]["enabled"] = False
        cfg["pump_settings"]["base_offset_s1"] = 1.0
        tel = {
            "outdoor_temp": -9.1,
            "indoor_temp_s1": 20.8,  # 0.2 C dip (< 1.0 C limit)
            "degree_minutes": -1097.6,
            "heater_power": 6.0,
        }
        res = self.engine.evaluate(cfg, tel, [], [], now_ts=self.now + 60)
        self.assertTrue(res["combined"]["heater_guard_active"])
        self.assertEqual(res["combined"]["offset_s1"], 1.0)
        self.assertIn("Elpatronvakt aktiv", res["combined"]["reason_sv"])
        self.assertIn("Heater guard active", res["combined"]["reason_en"])

    def test_explain_cycle_includes_heater_guard_reason_sv_and_en(self) -> None:
        cfg = self._base_cfg()
        cfg["pump_settings"]["base_offset_s1"] = 1.0
        tel = {
            "current_offset_s1": 1.0,
            "outdoor_temp": -11.6,
            "supply_temp_s1": 52.0,
            "indoor_temp_s1": 20.6,
            "degree_minutes": -1030.0,
            "heater_power": 0.0,
        }
        ev = self.engine.evaluate(cfg, tel, [], _cheap_slots(self.now), now_ts=self.now + 60)
        sv, en = explain_cycle("active", tel, ev, [])
        self.assertIn("Elpatronen är nära att starta", sv)
        self.assertIn("electric heater is close to starting", en)

    def test_clear_write_backoff_clears_foreign_changes(self) -> None:
        ha = HomeAssistantClient()
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["operation_mode"] = "active"
        cfg["entities"]["curve_offset_s1"] = "number.heat_offset_s1_47011"
        cfg["safety"]["foreign_change_pause_hours"] = 6.0

        ha.detect_foreign_changes(cfg, {"number.heat_offset_s1_47011": {"state": "1.0"}})
        found = ha.detect_foreign_changes(cfg, {"number.heat_offset_s1_47011": {"state": "2.0"}})
        self.assertEqual(len(found), 1)
        self.assertEqual(len(ha.foreign_changes), 1)
        self.assertIn("number.heat_offset_s1_47011", ha._write_fail_backoff)

        ha.clear_write_backoff()
        self.assertEqual(ha.foreign_changes, [])
        self.assertEqual(ha._write_fail_backoff, {})

    def test_app_version_and_indoor_drop_config_validation(self) -> None:
        import re

        cfg_yaml = (Path(__file__).resolve().parent.parent / "nibepilot" / "config.yaml").read_text(encoding="utf-8")
        m = re.search(r'^\s*version\s*:\s*["\']?([^"\'\s#]+)', cfg_yaml, re.MULTILINE)
        self.assertIsNotNone(m)
        expected_version = m.group(1)
        self.assertEqual(APP_VERSION, expected_version)

        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(data_dir=tmp)
            updated = store.update({"safety": {"heater_guard_indoor_drop_c": 1.5}})
            self.assertAlmostEqual(updated["safety"]["heater_guard_indoor_drop_c"], 1.5)
            with self.assertRaises(ValueError):
                store.update({"safety": {"heater_guard_indoor_drop_c": 0.05}})
            with self.assertRaises(ValueError):
                store.update({"safety": {"heater_guard_indoor_drop_c": 5.0}})

            async def _check_api():
                app = NibePilotApp(data_dir=tmp)
                raw_health = await route_request(app, "GET", "/api/health", {}, b"")
                health_json = json.loads(raw_health.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                self.assertEqual(health_json["version"], expected_version)
                self.assertEqual(health_json["app_version"], expected_version)

                # Populate telemetry/evaluation without network
                app.latest_telemetry = {"outdoor_temp": -5.0, "updated_ts": time.time()}
                app.latest_evaluation = app.engine.evaluate(app.config_store.get(), app.latest_telemetry, [], [])
                boot = await app.get_bootstrap()
                state = await app.get_live_state_readonly()
                diag = app.build_diagnostics()
                self.assertEqual(boot["app_version"], expected_version)
                self.assertEqual(state["app_version"], expected_version)
                self.assertEqual(diag["app_version"], expected_version)

            asyncio.run(_check_api())


if __name__ == "__main__":
    unittest.main()
