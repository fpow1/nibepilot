"""v1.9.64 (#112): pre-heat for return is latched, charges hot water and learns its rate."""

from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import DEFAULT_CONFIG  # noqa: E402
from backend.engine.controller import ControlEngine  # noqa: E402

TZ = "Europe/Stockholm"
RETURN_LOCAL = datetime(2026, 12, 27, 15, 0, tzinfo=ZoneInfo(TZ))
RETURN_TS = RETURN_LOCAL.timestamp()
H = 3600.0


def _cfg(*, pump_type: str = "exhaust", return_at: str = "2026-12-27T15:00", away: bool = True, preheat: bool = True) -> dict:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["operation_mode"] = "active"
    cfg["location"]["time_zone"] = TZ
    cfg["pump_profile"].update({"pump_type": pump_type, "emitter_type": "radiators"})
    cfg["house_profile"]["thermal_mass"] = "normal"
    cfg["indoor"].update({"enabled": True, "target_s1": 21.0, "away_drop_c": 2.0})
    cfg["quick_modes"].update(
        {
            "away_mode_enabled": away,
            "away_return_at": return_at,
            "away_preheat_enabled": preheat,
            "away_curve_drop_k": 2.0,
        }
    )
    cfg["hotwater"].update({"enabled": True, "strategy": "price_levels", "hw_mode_normal": "economy"})
    return cfg


def _tel(indoor: float, outdoor: float = 5.0) -> dict:
    return {"indoor_temp_s1": indoor, "outdoor_temp": outdoor}


class PreheatLatchTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.eng = ControlEngine(data_dir=self._tmp.name, seed_demo=False)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _away(self, cfg: dict, indoor: float, ts: float, outdoor: float = 5.0) -> dict:
        return self.eng._eval_away_state(cfg, _tel(indoor, outdoor), ts)

    def test_1_latched_preheat_does_not_toggle_when_indoor_rises(self) -> None:
        cfg = _cfg()
        # 19.4 °C -> deficit 1.6; exhaust radiators: 1.6 * 3.2 * 1.10 + 1 = 6.6 h.
        first = None
        ts = RETURN_TS - 8 * H
        flips = 0
        prev = None
        starts = 0
        while ts < RETURN_TS - 60:
            hours_left = (RETURN_TS - ts) / H
            # Indoor climbs once pre-heat has run a while (shrinks the fresh estimate).
            indoor = 19.4 if hours_left > 6.0 else 20.4
            st = self._away(cfg, indoor, ts)
            if first is None and st["preheat_heating"]:
                first = st
            starts += 1 if st["preheat_started_now"] else 0
            if prev is not None and prev != st["effective_away_heating"]:
                flips += 1
            prev = st["effective_away_heating"]
            ts += 600
        self.assertIsNotNone(first)
        self.assertEqual(first["required_preheat_hours"], 6.6)
        self.assertEqual(first["preheat_estimate_source"], "rule")
        self.assertEqual(starts, 1)
        self.assertEqual(flips, 1)  # away -> pre-heat once, never back

    def test_2_away_off_mid_preheat_drops_latch(self) -> None:
        cfg = _cfg()
        st = self._away(cfg, 19.4, RETURN_TS - 5 * H)
        self.assertTrue(st["preheat_heating"])
        off = self._away(_cfg(away=False), 20.0, RETURN_TS - 4 * H)
        self.assertFalse(off["active"])
        self.assertIsNone(self.eng._preheat_latch)
        again = self._away(cfg, 21.0, RETURN_TS - 1.5 * H)
        # Indoor already at target: fresh estimate 0.5 * 3.52 + 1 = 2.8 h > 1.5 h left -> new start.
        self.assertTrue(again["preheat_started_now"])

    def test_3_new_return_time_drops_latch(self) -> None:
        self._away(_cfg(), 19.4, RETURN_TS - 5 * H)
        st = self._away(_cfg(return_at="2026-12-28T15:00"), 20.8, RETURN_TS - 4 * H)
        self.assertFalse(st["preheat_heating"])
        self.assertEqual(st["phase"], "away")

    def test_4_latch_survives_restart(self) -> None:
        self._away(_cfg(), 19.4, RETURN_TS - 5 * H)
        eng2 = ControlEngine(data_dir=self._tmp.name, seed_demo=False)
        st = eng2._eval_away_state(_cfg(), _tel(20.8), RETURN_TS - 2.5 * H)
        self.assertTrue(st["preheat_heating"])
        self.assertFalse(st["preheat_started_now"])

    def test_5_learned_rate_drives_next_estimate(self) -> None:
        cfg = _cfg()
        start = RETURN_TS - 6 * H
        self._away(cfg, 19.4, RETURN_TS - 7 * H)  # not yet (6.6 h needed)
        st = self._away(cfg, 19.4, start)
        self.assertTrue(st["preheat_started_now"])
        done = self._away(cfg, 20.1, RETURN_TS + 60)
        self.assertTrue(done["auto_ended"])
        with open(os.path.join(self._tmp.name, "preheat_state.json"), encoding="utf-8") as fh:
            saved = json.load(fh)
        self.assertIsNone(saved["latch"])
        self.assertAlmostEqual(saved["rates"]["cool"][0], 0.7 / 6.0, places=3)
        nxt = self._away(_cfg(return_at="2026-12-29T15:00"), 19.4, RETURN_TS + 20 * H)
        self.assertEqual(nxt["preheat_estimate_source"], "learned")
        self.assertEqual(nxt["preheat_learned_count"], 1)
        self.assertAlmostEqual(nxt["required_preheat_hours"], round(1.6 / (0.7 / 6.0) + 1.0, 1), places=1)

    def test_6_no_learning_in_simulation_or_after_short_preheat(self) -> None:
        sim = _cfg()
        sim["operation_mode"] = "simulation"
        self._away(sim, 19.4, RETURN_TS - 6 * H)
        self._away(sim, 20.1, RETURN_TS + 60)
        self.assertEqual(self.eng._preheat_rates, {})
        cfg = _cfg()
        self._away(cfg, 20.6, RETURN_TS - 1.9 * H)  # short pre-heat (< 2 h)
        self._away(cfg, 21.0, RETURN_TS + 60)
        self.assertEqual(self.eng._preheat_rates, {})

    def test_7_exhaust_factor_only_for_exhaust(self) -> None:
        ex = self._away(_cfg(pump_type="exhaust"), 19.4, RETURN_TS - 20 * H)
        gr = self._away(_cfg(pump_type="ground"), 19.4, RETURN_TS - 20 * H)
        self.assertEqual(gr["required_preheat_hours"], 4.5)  # 1.6 * 2.0 * 1.10 + 1, as before
        self.assertEqual(ex["required_preheat_hours"], 6.6)


class PreheatHotwaterTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.eng = ControlEngine(data_dir=self._tmp.name, seed_demo=False)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_8_preheat_hw_lifts_economy_to_normal(self) -> None:
        cfg = _cfg()
        away = {"effective_away_hw": False, "preheat_hw": True}
        hw = self.eng._eval_hotwater(cfg, {"hotwater_top": 45.0}, {"hw_level": "NORMAL"}, {}, RETURN_TS - 2 * H, None, away_state=away)
        self.assertEqual(hw["demand_mode"], "normal")
        self.assertFalse(hw["block_hw"])
        self.assertEqual(hw["reason_key"], "away_preheat")

    def test_9_preheat_hw_keeps_luxury(self) -> None:
        cfg = _cfg()
        cfg["hotwater"]["hw_mode_very_cheap"] = "luxury"
        away = {"effective_away_hw": False, "preheat_hw": True}
        hw = self.eng._eval_hotwater(cfg, {"hotwater_top": 50.0}, {"hw_level": "VERY_CHEAP"}, {}, RETURN_TS - 2 * H, None, away_state=away)
        self.assertEqual(hw["demand_mode"], "luxury")

    def test_10_without_preheat_price_level_still_rules(self) -> None:
        cfg = _cfg()
        hw = self.eng._eval_hotwater(cfg, {"hotwater_top": 50.0}, {"hw_level": "NORMAL"}, {}, RETURN_TS - 2 * H, None, away_state={})
        self.assertEqual(hw["demand_mode"], "economy")


if __name__ == "__main__":
    unittest.main()
