"""v1.9.59 (Del M): heater guard outdoor limit applies with an indoor sensor too
(Rule C only, 1 °C hysteresis, indoor_allowed status rule)."""

from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "nibepilot"))

from backend.config_store import DEFAULT_CONFIG  # noqa: E402
from backend.engine.controller import ControlEngine  # noqa: E402
from backend.engine.status_text import build_status  # noqa: E402


def _cheap_slots(now: float) -> list:
    return [
        {"start_ts": now + h * 3600, "end_ts": now + (h + 1) * 3600, "price": 0.40 if h < 3 else 1.80}
        for h in range(12)
    ]


class TestGuardOutdoorLimitV1959(unittest.TestCase):
    def setUp(self) -> None:
        self.now = 1_797_100_000.0

    def _cfg(self, *, guard_on: bool = True, indoor_on: bool = True, systems: int = 1) -> dict:
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["pump_profile"]["climate_systems"] = systems
        cfg["pump_settings"]["base_offset_s1"] = 1.0
        cfg["safety"]["heater_guard_enabled"] = guard_on
        cfg["safety"]["heater_start_dm"] = -1080.0
        cfg["safety"]["heater_margin_dm"] = 200.0  # floor = -880
        cfg["safety"]["heater_guard_indoor_drop_c"] = 1.0
        cfg["safety"]["allow_heater_below_outdoor_c"] = -20.0
        cfg["safety"]["heater_guard_no_drop_below_c"] = -5.0
        cfg["indoor"]["enabled"] = indoor_on
        cfg["indoor"]["target_s1"] = 21.0
        cfg["price"]["enabled"] = False
        cfg["weather"]["enabled"] = False
        return cfg

    def test_1_indoor_05_below_target_minus21_allows_minus15_holds_and_status_text(self) -> None:
        # -21 C lets positive indoor raise through even with only 0.5 C drop (< 1.0 C limit)
        eng_cold = ControlEngine(seed_demo=False)
        cfg = self._cfg()
        tel_cold = {
            "outdoor_temp": -21.0,
            "indoor_temp_s1": 20.5,
            "degree_minutes": -950.0,
            "heater_power": 0.0,
            "current_offset_s1": 1.0,
        }
        ev_cold = eng_cold.evaluate(cfg, tel_cold, [], [], now_ts=self.now + 60)
        self.assertGreater(ev_cold["indoor"]["offset_s1"], 0.0)
        self.assertFalse(ev_cold["combined"]["heater_guard_indoor_blocked"])
        self.assertTrue(ev_cold["combined"]["heater_guard"]["outdoor_allows_heater"])
        self.assertIn("indoor_allowed", ev_cold["combined"]["guard_rules"])
        self.assertGreater(ev_cold["combined"]["offset_s1"], 1.0)

        st_cold = build_status("active", tel_cold, ev_cold, {"can_write": True})
        self.assertIn("Elpatronen är nära att starta, men huset behöver värmen, så kurvan får höjas.", st_cold["sv"]["why"])
        self.assertIn("The electric heater is close to starting, but the house needs the heat, so the curve may be raised.", st_cold["en"]["why"])

        # When aux heater IS running (> 0.1 kW) and indoor raise is allowed, indoor_allowed wins over watching!
        tel_run = {**tel_cold, "heater_power": 6.0}
        ev_run = eng_cold.evaluate(cfg, tel_run, [], [], now_ts=self.now + 120)
        self.assertIn("indoor_allowed", ev_run["combined"]["guard_rules"])
        st_run = build_status("active", tel_run, ev_run, {"can_write": True})
        self.assertIn("huset behöver värmen, så kurvan får höjas.", st_run["sv"]["why"])
        self.assertNotIn("kurvan höjs inte extra", st_run["sv"]["why"])

        # -15 C holds back the indoor raise
        eng_mild = ControlEngine(seed_demo=False)
        tel_mild = {**tel_cold, "outdoor_temp": -15.0}
        ev_mild = eng_mild.evaluate(cfg, tel_mild, [], [], now_ts=self.now + 60)
        self.assertTrue(ev_mild["combined"]["heater_guard_indoor_blocked"])
        self.assertFalse(ev_mild["combined"]["heater_guard"]["outdoor_allows_heater"])
        self.assertIn("indoor_held", ev_mild["combined"]["guard_rules"])
        self.assertEqual(ev_mild["combined"]["offset_s1"], 1.0)

    def test_2_indoor_10_below_target_allowed_at_all_outdoor_temps(self) -> None:
        cfg = self._cfg()
        for out_c in (-21.0, -5.0, 5.0):
            eng = ControlEngine(seed_demo=False)
            tel = {
                "outdoor_temp": out_c,
                "indoor_temp_s1": 20.0,  # exactly 1.0 C below target
                "degree_minutes": -950.0,
                "heater_power": 0.0,
            }
            ev = eng.evaluate(cfg, tel, [], [], now_ts=self.now + 60)
            self.assertFalse(ev["combined"]["heater_guard_indoor_blocked"], f"Failed at {out_c} C")
            self.assertIn("indoor_allowed", ev["combined"]["guard_rules"])
            self.assertGreater(ev["combined"]["offset_s1"], 1.0)

    def test_3_hysteresis_and_reset_on_disable_or_missing_outdoor(self) -> None:
        eng = ControlEngine(seed_demo=False)
        cfg = self._cfg()

        def step(out_c, guard_on=True, dt=60):
            c = copy.deepcopy(cfg)
            c["safety"]["heater_guard_enabled"] = guard_on
            tel = {"outdoor_temp": out_c, "indoor_temp_s1": 20.5, "degree_minutes": -950.0, "heater_power": 0.0}
            return eng.evaluate(c, tel, [], [], now_ts=self.now + dt)

        # -20.0 -> allowed, -19.5 -> still allowed (hysteresis), -18.9 -> blocked
        e1 = step(-20.0, dt=60)
        self.assertFalse(e1["combined"]["heater_guard_indoor_blocked"])
        self.assertTrue(e1["combined"]["heater_guard"]["outdoor_allows_heater"])

        e2 = step(-19.5, dt=120)
        self.assertFalse(e2["combined"]["heater_guard_indoor_blocked"])
        self.assertTrue(e2["combined"]["heater_guard"]["outdoor_allows_heater"])

        e3 = step(-18.9, dt=180)
        self.assertTrue(e3["combined"]["heater_guard_indoor_blocked"])
        self.assertFalse(e3["combined"]["heater_guard"]["outdoor_allows_heater"])

        # Oscillating between -20.4 and -19.6 once latched must NOT toggle
        states = []
        for i, out_c in enumerate((-20.4, -19.6, -20.2, -19.7, -20.1, -19.6)):
            ev = step(out_c, dt=240 + i * 60)
            states.append(ev["combined"]["heater_guard"]["outdoor_allows_heater"])
        self.assertEqual(states, [True] * 6)

        # Reset when outdoor_temp is None
        e_none = step(None, dt=700)
        self.assertFalse(e_none["combined"]["heater_guard"]["outdoor_allows_heater"])
        # Back at -19.5 must now be blocked because latch reset!
        e_after_none = step(-19.5, dt=760)
        self.assertFalse(e_after_none["combined"]["heater_guard"]["outdoor_allows_heater"])

        # Re-latch at -21.0, then reset when guard is disabled
        self.assertTrue(step(-21.0, dt=820)["combined"]["heater_guard"]["outdoor_allows_heater"])
        step(-21.0, guard_on=False, dt=880)
        self.assertFalse(eng._heater_guard_outdoor_allow_latched)
        e_after_off = step(-19.5, guard_on=True, dt=940)
        self.assertFalse(e_after_off["combined"]["heater_guard"]["outdoor_allows_heater"])

    def test_4_minus21_blocks_price_and_weather_boosts_but_allows_indoor(self) -> None:
        eng = ControlEngine(seed_demo=False)
        cfg = self._cfg()
        cfg["price"]["enabled"] = True
        cfg["weather"]["enabled"] = True
        slots = _cheap_slots(self.now)
        forecast = [
            {"ts": self.now, "temp": -21.0, "wind_ms": 2.0, "solar_wm2": 0.0},
            {"ts": self.now + 6 * 3600, "temp": -28.0, "wind_ms": 2.0, "solar_wm2": 0.0},
        ]
        tel = {"outdoor_temp": -21.0, "indoor_temp_s1": 20.5, "degree_minutes": -950.0, "heater_power": 0.0}
        ev = eng.evaluate(cfg, tel, forecast, slots, now_ts=self.now + 60)
        comb = ev["combined"]
        self.assertGreater(ev["price"]["offset"], 0.0)
        self.assertGreater(ev["weather"]["offset"], 0.0)
        self.assertGreater(ev["indoor"]["offset_s1"], 0.0)
        self.assertEqual(comb["price_applied"], 0.0)
        self.assertEqual(comb["weather_applied"], 0.0)
        self.assertGreater(comb["indoor_applied_s1"], 0.0)
        self.assertFalse(comb["heater_guard_indoor_blocked"])
        self.assertIn("boost_blocked", comb["guard_rules"])
        self.assertIn("indoor_allowed", comb["guard_rules"])
        self.assertAlmostEqual(comb["raw_s1"], round(1.0 + comb["indoor_applied_s1"], 2), places=2)

    def test_5_missing_outdoor_no_indoor_and_multizone_s2_s4(self) -> None:
        # Missing outdoor_temp -> falls back strictly to indoor drop
        eng = ControlEngine(seed_demo=False)
        cfg = self._cfg()
        ev_small = eng.evaluate(cfg, {"outdoor_temp": None, "indoor_temp_s1": 20.5, "degree_minutes": -950.0, "heater_power": 0.0}, [], [], now_ts=self.now + 60)
        self.assertTrue(ev_small["combined"]["heater_guard_indoor_blocked"])
        eng_big = ControlEngine(seed_demo=False)
        ev_big = eng_big.evaluate(cfg, {"outdoor_temp": None, "indoor_temp_s1": 19.9, "degree_minutes": -950.0, "heater_power": 0.0}, [], [], now_ts=self.now + 120)
        self.assertFalse(ev_big["combined"]["heater_guard_indoor_blocked"])

        # No indoor sensor -> hysteresis still applies to outdoor_allows_heater
        eng_no_in = ControlEngine(seed_demo=False)
        cfg_no_in = self._cfg(indoor_on=False)
        self.assertTrue(eng_no_in.evaluate(cfg_no_in, {"outdoor_temp": -20.5, "degree_minutes": -950.0}, [], [], now_ts=self.now + 60)["combined"]["heater_guard"]["outdoor_allows_heater"])
        self.assertTrue(eng_no_in.evaluate(cfg_no_in, {"outdoor_temp": -19.4, "degree_minutes": -950.0}, [], [], now_ts=self.now + 120)["combined"]["heater_guard"]["outdoor_allows_heater"])
        self.assertFalse(eng_no_in.evaluate(cfg_no_in, {"outdoor_temp": -18.8, "degree_minutes": -950.0}, [], [], now_ts=self.now + 180)["combined"]["heater_guard"]["outdoor_allows_heater"])

        # Multi-zone S2-S4 follow the same Rule C gate
        eng_mz = ControlEngine(seed_demo=False)
        cfg_mz = self._cfg(systems=4)
        for z in (2, 3, 4):
            cfg_mz["indoor"][f"target_s{z}"] = 21.0
            cfg_mz["pump_settings"][f"base_offset_s{z}"] = 0.0
        base_tel = {
            "indoor_temp_s1": 20.5,
            "indoor_temp_s2": 20.5,
            "indoor_temp_s3": 20.5,
            "indoor_temp_s4": 20.5,
            "degree_minutes": -950.0,
            "heater_power": 0.0,
        }
        ev_mz_hold = eng_mz.evaluate(cfg_mz, {**base_tel, "outdoor_temp": -15.0}, [], [], now_ts=self.now + 60)
        for z in (2, 3, 4):
            self.assertEqual(ev_mz_hold["combined"][f"offset_s{z}"], 0.0)
        ev_mz_allow = eng_mz.evaluate(cfg_mz, {**base_tel, "outdoor_temp": -21.0}, [], [], now_ts=self.now + 120)
        for z in (2, 3, 4):
            self.assertGreater(ev_mz_allow["combined"][f"offset_s{z}"], 0.0)

    def test_6_guard_off_matrix_never_activates_outdoor_limit(self) -> None:
        eng = ControlEngine(seed_demo=False)
        cfg = self._cfg(guard_on=False)
        cfg["price"]["enabled"] = True
        cfg["weather"]["enabled"] = True
        slots = _cheap_slots(self.now)
        forecast = [{"ts": self.now, "temp": -25.0}, {"ts": self.now + 6 * 3600, "temp": -30.0}]
        for out_c in (-25.0, -20.0, -19.0, -10.0, 5.0, None):
            tel = {"outdoor_temp": out_c, "indoor_temp_s1": 20.5, "degree_minutes": -950.0, "heater_power": 6.0}
            ev = eng.evaluate(cfg, tel, forecast, slots, now_ts=self.now + 60)
            self.assertFalse(ev["combined"]["heater_guard_active"])
            self.assertFalse(ev["combined"]["heater_guard_indoor_blocked"])
            self.assertEqual(ev["combined"]["guard_rules"], [])
            self.assertFalse(eng._heater_guard_outdoor_allow_latched)
            self.assertEqual(ev["combined"]["price_applied"], ev["price"]["offset"])
            self.assertEqual(ev["combined"]["weather_applied"], ev["weather"]["offset"])


if __name__ == "__main__":
    unittest.main()
