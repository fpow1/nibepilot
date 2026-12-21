"""v1.9.44: price boosts stop when the room is already above target + ceiling
(Freddie's F1245, 21 Dec 2026: 21.7 °C, target 21, cheap night gave +2 K)."""

from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import DEFAULT_CONFIG  # noqa: E402
from backend.engine.controller import ControlEngine  # noqa: E402

NOW = 1_797_890_000.0
BASE_HR = (int(NOW) // 3600) * 3600


def _slots():
    # cheap night now, dear day after: a clear valley of 6 h in a 24 h window
    prices = [0.6] * 6 + [2.2] * 18
    return [
        {"start_ts": float(BASE_HR + h * 3600), "end_ts": float(BASE_HR + (h + 1) * 3600), "price": p}
        for h, p in enumerate(prices)
    ]


def _cfg(ceiling=0.5, indoor=True):
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["location"]["time_zone"] = "Europe/Stockholm"
    cfg["pump_profile"].update({"model_id": "f1245", "pump_type": "ground", "pump_series": "f_series"})
    cfg["price"].update({"enabled": True, "max_boost_offset": 2.0, "max_cut_offset": 2.0,
                         "max_indoor_offset_c": ceiling})
    cfg["indoor"].update({"enabled": indoor, "target_s1": 21.0})
    return cfg


def _tel(indoor):
    return {"indoor_temp_s1": indoor, "supply_temp_s1": 34.0, "calc_supply_s1": 40.0, "return_temp": 30.0,
            "outdoor_temp": 4.0, "degree_minutes": -50.0, "curve_s1": 8.0, "offset_s1": 2.0}


class TestIndoorCeiling(unittest.TestCase):
    def run_once(self, cfg, indoor):
        return ControlEngine().evaluate(cfg, _tel(indoor), [], _slots(), now_ts=float(BASE_HR + 600))["price"]

    def test_warm_room_blocks_boost(self):
        p = self.run_once(_cfg(), 21.7)
        self.assertTrue(p["indoor_ceiling_blocked"])
        self.assertEqual(p["offset"], 0.0)
        self.assertIn("tak 21.5", p["reason_sv"])

    def test_room_at_target_keeps_boost(self):
        p = self.run_once(_cfg(), 21.1)
        self.assertFalse(p["indoor_ceiling_blocked"])
        self.assertGreater(p["offset"], 0.0)

    def test_switch_off_and_needs_indoor_control(self):
        cfg = _cfg()
        cfg["price"]["max_indoor_guard_enabled"] = False
        self.assertGreater(self.run_once(cfg, 21.9)["offset"], 0.0)
        self.assertGreater(self.run_once(_cfg(ceiling=0.0), 21.9)["offset"], 0.0)
        self.assertGreater(self.run_once(_cfg(indoor=False), 21.9)["offset"], 0.0)

    def test_hysteresis_holds_until_below_release(self):
        eng = ControlEngine()
        cfg = _cfg()

        def at(hours, indoor):
            ts = float(BASE_HR + 600 + hours * 3600)
            return eng.evaluate(cfg, _tel(indoor), [], _slots(), now_ts=ts)["price"]

        self.assertTrue(at(0, 21.6)["indoor_ceiling_blocked"])
        # 21.4 is under the 21.5 ceiling but inside the 0.3 K release band
        held = at(2, 21.4)
        self.assertTrue(held["indoor_ceiling_blocked"])
        self.assertIn("släpper under 21.2", held["reason_sv"])
        released = at(4, 21.1)
        self.assertFalse(released["indoor_ceiling_blocked"])
        self.assertGreater(released["offset"], 0.0)
        # an airing guard hold or averaging is respected: the ceiling reads the
        # indoor control's effective value, not the raw sensor
        eng2 = ControlEngine()
        res = eng2.evaluate(cfg, _tel(21.6), [], _slots(), now_ts=float(BASE_HR + 600))
        self.assertEqual(res["price"]["indoor_ceiling_blocked"], res["indoor"]["effective_indoor_temp_s1"] >= 21.5)
        # without a prior trip, 21.4 never blocks
        self.assertFalse(self.run_once(cfg, 21.4)["indoor_ceiling_blocked"])

    def test_ceiling_survives_price_off_save(self):
        from backend.config_store import enforce_parent_child_toggles
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["price"]["enabled"] = False
        enforce_parent_child_toggles(cfg)
        self.assertTrue(cfg["price"]["max_indoor_guard_enabled"])


if __name__ == "__main__":
    unittest.main()
