"""Replay tests on one recorded week from a real F1245 (NibeGW).

tests/fixtures/f1245_week_hourly.csv holds hourly samples from the
developer's own F1245 (ground source, radiators, one climate system),
recorded by NibePilot 2026-12-05..12 with indoor and price control on.
Times are minutes from the first sample; no dates or location.

Each row is fed to the ControlEngine in order, with the week's hourly
prices as price slots. The test checks safety invariants on every
decision and compares the whole sequence with a golden file, so any
behaviour change (for example while splitting big files) shows up.
Set NIBEPILOT_UPDATE_GOLDEN=1 to rewrite the golden file on purpose.
"""
from __future__ import annotations

import copy
import csv
import json
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "nibepilot"))

from backend.config_store import DEFAULT_CONFIG  # noqa: E402
from backend.engine.controller import ControlEngine  # noqa: E402

FIXTURE = ROOT / "fixtures" / "f1245_week_hourly.csv"
GOLDEN = ROOT / "fixtures" / "f1245_week_golden.json"
T0 = 1_764_945_900.0  # first sample; only differences matter
PRIO = {"H": "heating", "W": "hot water", "O": "off"}


def _f(v):
    return float(v) if v not in ("", None) else None


def load_rows():
    with FIXTURE.open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def replay_config():
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["operation_mode"] = "active"
    cfg["location"]["time_zone"] = "Europe/Stockholm"
    cfg["pump_profile"].update({
        "model_id": "f1245", "pump_series": "f_series", "pump_type": "ground",
        "connection_type": "nibegw", "compressor_type": "on_off",
        "emitter_type": "radiators", "climate_systems": 1, "boreholes": 1,
    })
    cfg["indoor"].update({"enabled": True, "target_s1": 21.0, "gain_s1": 2.0, "deadband_c": 0.2,
                          "max_indoor_offset": 3.0, "dm_brake_enabled": True})
    cfg["price"].update({"enabled": True, "pricing_mode": "trading", "window_hours": 14,
                         "window_hours_hw": 7, "max_boost_offset": 2.0, "max_cut_offset": 2.0,
                         "min_indoor_guard_enabled": True, "min_indoor_offset_c": -0.5})
    cfg["hotwater"].update({"enabled": True, "strategy": "vv_ai", "vv_ai_learning_enabled": True})
    cfg["safety"].update({"min_total_offset": -3.0, "max_total_offset": 3.0, "offset_step": 1.0})
    return cfg


def price_slots(rows):
    slots, seen = [], set()
    for r in rows:
        start = T0 + math.floor(int(r["min"]) / 60) * 3600
        if start in seen or r["price"] == "":
            continue
        seen.add(start)
        slots.append({"start_ts": start, "end_ts": start + 3600, "price": float(r["price"])})
    return slots


def run_replay():
    rows = load_rows()
    cfg = replay_config()
    slots = price_slots(rows)
    out = []
    with tempfile.TemporaryDirectory() as d:
        engine = ControlEngine(data_dir=d, seed_demo=False)
        cur_off = _f(rows[0]["off"]) or 0.0
        for r in rows:
            now = T0 + int(r["min"]) * 60
            tel = {
                "outdoor_temp": _f(r["out"]), "indoor_temp_s1": _f(r["in"]),
                "supply_temp_s1": _f(r["sup"]), "calc_supply_s1": _f(r["calc"]),
                "return_temp": _f(r["ret"]), "brine_in": _f(r["bi"]), "brine_out": _f(r["bo"]),
                "hotwater_top": _f(r["hw"]), "degree_minutes": _f(r["dm"]),
                "priority_mode": PRIO.get(r["prio"], ""), "current_offset_s1": cur_off,
                "compressor_freq": 50.0 if r["prio"] in ("H", "W") else 0.0,
            }
            tel = {k: v for k, v in tel.items() if v is not None and v != ""}
            visible = [s for s in slots if s["start_ts"] < now + 36 * 3600]
            res = engine.evaluate(cfg, tel, [], visible, now_ts=now)
            comb = res["combined"]
            hw = res.get("hotwater") or {}
            out.append({
                "min": int(r["min"]),
                "offset_s1": comb.get("offset_s1"),
                "heating_stopped": bool(comb.get("heating_stopped")),
                "dm_override": comb.get("dm_override"),
                "hw_mode": hw.get("demand_mode"),
                "hw_block": bool(hw.get("block_hw")),
                "price_level": (res.get("price") or {}).get("level"),
            })
            if comb.get("offset_s1") is not None:
                cur_off = float(comb["offset_s1"])
    return out


class TestReplayF1245(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = run_replay()
        cls.cfg = replay_config()

    def test_every_decision_is_safe(self):
        saf = self.cfg["safety"]
        for step in self.result:
            off = step["offset_s1"]
            self.assertIsNotNone(off, step)
            self.assertTrue(math.isfinite(off), step)
            self.assertGreaterEqual(off, saf["min_total_offset"] - 1e-9, step)
            self.assertLessEqual(off, saf["max_total_offset"] + 1e-9, step)
            self.assertAlmostEqual(off, round(off), msg=f"offset not on a whole step: {step}")
            # Cold week (outdoor below 7 °C): heating must never be stopped.
            self.assertFalse(step["heating_stopped"], step)

    def test_price_moves_offset_the_right_way(self):
        def avg(level):
            vals = [s["offset_s1"] for s in self.result if s["price_level"] == level]
            self.assertTrue(vals, level)
            return sum(vals) / len(vals)

        # Cheap hours heat more, expensive hours less, on the real week.
        self.assertGreater(avg("cheap"), avg("normal"))
        self.assertGreater(avg("normal"), avg("expensive"))

    def test_matches_golden(self):
        if os.environ.get("NIBEPILOT_UPDATE_GOLDEN") == "1":
            GOLDEN.write_text(json.dumps(self.result, indent=0, ensure_ascii=False) + "\n", encoding="utf-8")
        golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
        self.assertEqual(len(golden), len(self.result))
        for want, got in zip(golden, self.result):
            self.assertEqual(want, got)

    def test_replay_is_deterministic(self):
        self.assertEqual(run_replay(), self.result)


if __name__ == "__main__":
    unittest.main()
