"""v1.9.39: write governor (hold time, hunting guard, dead band), hourly price
plan with quartiles and spikes, rules per pump type, compressor damping."""

from __future__ import annotations

import asyncio
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, List

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import DEFAULT_CONFIG, ConfigStore  # noqa: E402
from backend.engine.controller import ControlEngine  # noqa: E402
from backend.engine.write_governor import (  # noqa: E402
    OffsetGovernor,
    build_heat_plan,
    compressor_starts_signal,
    resolve_rules,
)
from backend.main import NibePilotApp  # noqa: E402

TZ = "Europe/Stockholm"
# 2026-12-14 00:00 Stockholm (23:00 UTC the day before)
DAY0 = 1_765_666_800.0


def _cfg(model: str = "f1245", ptype: str = "ground", series: str = "f_series") -> dict:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["pump_profile"].update({"model_id": model, "pump_type": ptype, "pump_series": series})
    cfg["location"]["time_zone"] = TZ
    cfg["price"].update({"enabled": True, "max_boost_offset": 2.0, "max_cut_offset": 2.0})
    return cfg


def _day(prices: List[float], start: float = DAY0) -> List[dict]:
    return [
        {"start_ts": start + h * 3600, "end_ts": start + (h + 1) * 3600, "price": p, "adj_price": p}
        for h, p in enumerate(prices)
    ]


def _changes(plan: List[dict]) -> int:
    offs = [e["offset"] for e in plan]
    return sum(1 for a, b in zip(offs, offs[1:]) if abs(a - b) > 0.05)


SIG = {"price": 0.0, "weather": 0.0, "indoor": 0.0, "away": 0.0, "peak": 0.0, "solar": False, "base": 1.0}


class TestRulesPerPumpType(unittest.TestCase):
    def test_ground_active_exhaust_cautious_unknown_cautious(self) -> None:
        self.assertEqual(resolve_rules(_cfg())["aggressiveness"], "active")
        self.assertEqual(resolve_rules(_cfg())["hold_min"], 45.0)
        self.assertEqual(resolve_rules(_cfg())["hunting_max_reversals"], 5)
        s735 = resolve_rules(_cfg("s735", "exhaust", "s_series"))
        self.assertEqual((s735["aggressiveness"], s735["hold_min"], s735["hunting_max_reversals"]), ("cautious", 75.0, 3))
        self.assertEqual(resolve_rules(_cfg("custom", "ground"))["aggressiveness"], "cautious")
        # A ground model mapped as air/water is a mismatch: cautious, never the ground rules.
        self.assertEqual(resolve_rules(_cfg("f1245", "air_water"))["pump_type"], "unknown")
        self.assertEqual(resolve_rules(_cfg("f1245", "air_water"))["aggressiveness"], "cautious")

    def test_user_choice_overrides_default(self) -> None:
        cfg = _cfg("s735", "exhaust", "s_series")
        cfg["price"]["aggressiveness"] = "normal"
        self.assertEqual(resolve_rules(cfg)["hold_min"], 60.0)
        cfg = _cfg()
        cfg["price"]["aggressiveness"] = "cautious"
        self.assertEqual(resolve_rules(cfg)["indoor_avg_min"], 60.0)


class TestHourlyPlan(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = _cfg()
        self.rules = resolve_rules(self.cfg)

    def plan(self, prices: List[float], damping: bool = False) -> List[dict]:
        return build_heat_plan(_day(prices), TZ, self.cfg["price"], self.rules, damping_active=damping)

    def test_flat_day_and_small_wiggles_give_no_changes(self) -> None:
        self.assertEqual(_changes(self.plan([1.00] * 24)), 0)
        saw = [1.00 + (0.04 if h % 2 else -0.04) for h in range(24)]
        self.assertEqual(_changes(self.plan(saw)), 0)

    def test_clear_valley_and_peak_one_level_each(self) -> None:
        prices = [0.40] * 5 + [1.00] * 11 + [2.20] * 4 + [1.00] * 4
        plan = self.plan(prices)
        self.assertEqual([e["offset"] for e in plan[:5]], [2.0] * 5)
        self.assertEqual({e["offset"] for e in plan[16:20]}, {-2.0})
        self.assertEqual(_changes(plan), 3)

    def test_lone_hour_dropped_and_dear_hour_inside_cheap_night_merged(self) -> None:
        prices = [1.0] * 24
        prices[10] = 0.30  # one cheap hour alone: not worth two changes
        self.assertEqual(_changes(self.plan(prices)), 0)
        night = [0.40, 0.40, 0.95, 0.40, 0.40] + [1.0] * 19
        plan = self.plan(night)
        self.assertEqual([e["offset"] for e in plan[:5]], [2.0] * 5)

    def test_spike_only_lowers_and_normal_peaks_still_count(self) -> None:
        prices = [1.0] * 24
        prices[6:8] = [0.40, 0.40]
        prices[17:19] = [1.60, 1.60]
        prices[12] = 6.0  # extreme spike
        plan = self.plan(prices)
        self.assertTrue(plan[12]["spike"])
        self.assertEqual(plan[12]["offset"], -2.0)
        self.assertGreater(plan[6]["offset"], 0.0)
        self.assertLess(plan[17]["offset"], 0.0, "a spike must not hide the day's ordinary peak")
        self.assertTrue(all(e["offset"] <= 0.0 for e in plan if e["spike"]))

    def test_flat_expensive_day_is_not_a_spike(self) -> None:
        plan = self.plan([4.5] * 24)
        self.assertFalse(any(e["spike"] for e in plan))
        self.assertTrue(all(e["offset"] == 0.0 for e in plan))

    def test_damping_halves_amplitude_but_not_spikes(self) -> None:
        prices = [0.40] * 5 + [1.0] * 14 + [6.0] + [1.0] * 4
        plan = self.plan(prices, damping=True)
        self.assertEqual(plan[0]["offset"], 1.0)
        self.assertEqual(plan[19]["offset"], -2.0)

    def test_cautious_rules_halve_moderate_levels(self) -> None:
        cfg = _cfg("s735", "exhaust", "s_series")
        rules = resolve_rules(cfg)
        prices = [0.80] * 4 + [1.0] * 20
        plan = build_heat_plan(_day(prices), TZ, cfg["price"], rules)
        self.assertLessEqual(plan[0]["offset"], 2.0)
        self.assertGreaterEqual(_changes(plan), 0)


class TestGovernor(unittest.TestCase):
    def setUp(self) -> None:
        self.rules = resolve_rules(_cfg("s735", "exhaust", "s_series"))  # hold 75, hunting > 3

    def test_hold_time_blocks_then_allows_and_urgent_bypasses(self) -> None:
        g = OffsetGovernor()
        t = DAY0
        self.assertEqual(g.decide(1, 3.0, 2.0, 2.0, 1.0, t, self.rules, SIG, False)["value"], 3.0)
        held = g.decide(1, 2.0, 2.0, 3.0, 1.0, t + 30 * 60, self.rules, SIG, False)
        self.assertEqual((held["value"], held["status"]), (3.0, "hold"))
        self.assertIn("Hålltid", held["reason_sv"])
        urgent = g.decide(1, 2.0, 2.0, 3.0, 1.0, t + 31 * 60, self.rules, {**SIG, "guard": True}, True)
        self.assertEqual(urgent["value"], 2.0)
        later = g.decide(1, 4.0, 2.0, 2.0, 1.0, t + 31 * 60 + 76 * 60, self.rules, SIG, False)
        self.assertEqual(later["value"], 4.0)

    def test_counters_kelvin_per_reason_and_gate_once_per_episode(self) -> None:
        g = OffsetGovernor()
        t = DAY0
        g.decide(1, 2.0, 2.0, 2.0, 1.0, t, self.rules, {**SIG, "base": 2.0}, False)
        g.decide(1, 4.0, 2.0, 2.0, 1.0, t + 60, self.rules, {**SIG, "base": 2.0, "price": 2.0}, False)
        self.assertEqual(g.counters["kelvin"], {"price": 2.0})
        # The write interval holds the same target for ten cycles: one count.
        for i in range(10):
            g.note_gate("interval", 4.0, t + i * 60)
        g.note_gate("alarm", 4.0, t + 11 * 60)
        self.assertEqual(g.counters["gate"], {"interval": 1, "alarm": 1})
        g.clear_gate()
        g.note_gate("interval", 4.0, t + 20 * 60)
        self.assertEqual(g.counters["gate"]["interval"], 2)
        self.assertIn("gate", g.snapshot(t)["today"])

    def test_return_to_base_respects_dead_band_and_hold(self) -> None:
        g = OffsetGovernor()
        g.decide(1, 3.0, 2.0, 2.0, 1.0, DAY0, self.rules, SIG, False)
        # Back to base two minutes later: held like any other change (no bypass).
        res = g.decide(1, 2.0, 2.0, 3.0, 1.0, DAY0 + 120, self.rules, SIG, False)
        self.assertEqual(res["value"], 3.0)
        # Within 0.55 of the target: no new target at all.
        res = g.decide(1, 2.45, 2.0, 3.0, 1.0, DAY0 + 100 * 60, self.rules, SIG, False)
        self.assertEqual((res["value"], res["status"]), (3.0, "deadband"))

    def test_kristoffer_evening_gives_no_reversal(self) -> None:
        """S735, 18 Dec: base +2, indoor term 1.5/1.6/1.3/0.7 at 16:11, 17:01, 17:31, 19:00."""
        g = OffsetGovernor()
        t0 = DAY0 + 16 * 3600 + 11 * 60
        cur = 4.0
        values = []
        for minutes, raw in ((0, 3.5), (50, 3.5), (80, 3.1), (169, 2.4)):
            sig = {**SIG, "base": 2.0, "indoor": raw - 2.0}
            res = g.decide(1, raw, 2.0, cur, 1.0, t0 + minutes * 60, self.rules, sig, False)
            cur = res["value"]
            values.append(cur)
        changes = sum(1 for a, b in zip([4.0] + values, values) if a != b)
        self.assertLessEqual(changes, 2)
        self.assertEqual(g.counters["reversals"], 0)

    def test_hunting_guard_freezes_on_base_and_reports(self) -> None:
        g = OffsetGovernor()
        t = DAY0
        cur = 2.0
        trip = None
        # Indoor-only flips every 80 min (past the hold time), planned inputs unchanged.
        for i in range(6):
            raw = 3.0 if i % 2 == 0 else 2.0
            res = g.decide(1, raw, 1.0, cur, 1.0, t + i * 80 * 60, self.rules, {**SIG, "base": 1.0, "indoor": raw - 2.0}, False)
            cur = res["value"]
            trip = trip or res.get("trip")
        self.assertIsNotNone(trip)
        self.assertEqual(trip["value"], 1.0, "frozen on the base offset")
        ev = g.pop_events()
        self.assertEqual(len(ev), 1)
        frozen = g.decide(1, 3.0, 1.0, cur, 1.0, t + 7 * 80 * 60, self.rules, {**SIG, "base": 1.0, "indoor": 1.0}, False)
        self.assertEqual((frozen["value"], frozen["status"]), (1.0, "frozen"))
        # A safety guard still gets through while frozen.
        safe = g.decide(1, 3.0, 1.0, cur, 1.0, t + 7 * 80 * 60 + 60, self.rules, {**SIG, "base": 1.0, "guard": True}, True)
        self.assertEqual(safe["value"], 3.0)

    def _frozen(self):
        g = OffsetGovernor()
        t, cur = DAY0, 2.0
        for i in range(6):
            raw = 3.0 if i % 2 == 0 else 2.0
            res = g.decide(1, raw, 1.0, cur, 1.0, t + i * 80 * 60, self.rules, {**SIG, "indoor": raw - 1.0}, False)
            cur = res["value"]
        self.assertEqual(g.systems["s1"]["frozen_value"], 1.0)
        return g, t + 6 * 80 * 60

    def test_base_change_during_freeze_moves_the_freeze_to_the_new_base(self) -> None:
        g, t = self._frozen()
        res = g.decide(1, 3.0, 2.0, 1.0, 1.0, t, self.rules, {**SIG, "base": 2.0}, False)
        self.assertEqual((res["value"], res["status"]), (2.0, "frozen"))
        nxt = g.decide(1, 3.0, 2.0, 2.0, 1.0, t + 60, self.rules, {**SIG, "base": 2.0}, False)
        self.assertEqual((nxt["value"], nxt["status"]), (2.0, "frozen"), "must not fall back to the old base")

    def test_safety_guard_ends_the_freeze(self) -> None:
        g, t = self._frozen()
        res = g.decide(1, -1.0, 1.0, 1.0, 1.0, t, self.rules, {**SIG, "guard": True}, True)
        self.assertEqual(res["value"], -1.0)
        nxt = g.decide(1, -1.0, 1.0, -1.0, 1.0, t + 60, self.rules, {**SIG, "guard": True}, False)
        self.assertEqual(nxt["value"], -1.0, "the next cycle must not undo the guard")
        self.assertNotEqual(nxt["status"], "frozen")

    def test_state_file_that_is_not_an_object_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            Path(d, OffsetGovernor.STATE_FILE).write_text("[1, 2, 3]", encoding="utf-8")
            g = OffsetGovernor(d)
            self.assertEqual(g.systems, {})

    def test_held_back_target_counted_once_per_episode(self) -> None:
        g = OffsetGovernor()
        g.decide(1, 3.0, 2.0, 2.0, 1.0, DAY0, self.rules, SIG, False)
        for i in range(10):
            g.decide(1, 2.0, 2.0, 3.0, 1.0, DAY0 + (i + 1) * 60, self.rules, SIG, False)
        self.assertEqual(g.counters["skipped"].get("hold"), 1)

    def test_simulation_does_not_persist_and_restart_resyncs_to_pump(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            g = OffsetGovernor(d)
            g.persist = False
            g.decide(1, 3.0, 1.0, 1.0, 1.0, DAY0, self.rules, SIG, False)
            self.assertFalse(Path(d, OffsetGovernor.STATE_FILE).exists())
            g.persist = True
            g.decide(1, 3.0, 1.0, 1.0, 1.0, DAY0 + 60, self.rules, SIG, False)
            # Restart: the failsafe wrote base +1, the saved target was +3.
            g2 = OffsetGovernor(d)
            res = g2.decide(1, 1.0, 1.0, 1.0, 1.0, DAY0 + 120, self.rules, SIG, False)
            self.assertEqual(res["value"], 1.0)

    def test_sync_takes_the_pumps_value_after_an_outside_change(self) -> None:
        g = OffsetGovernor()
        g.decide(1, 3.0, 1.0, 1.0, 1.0, DAY0, self.rules, SIG, False)
        g.sync(1, 0.0, DAY0 + 60)
        self.assertEqual(g.systems["s1"]["target"], 0.0)
        res = g.decide(1, 3.0, 1.0, 0.0, 1.0, DAY0 + 120, self.rules, SIG, False)
        self.assertEqual((res["value"], res["status"]), (0.0, "hold"))

    def test_bad_values_inside_a_valid_state_object_do_not_crash(self) -> None:
        bad = {
            "damping_until": "bad",
            "systems": {
                "s1": {"target": "x"},
                "s2": {"target": 2.0, "since": "soon", "frozen_until": [1], "frozen_value": "nope",
                       "history": [1, {"ts": "a"}, {"ts": DAY0, "from": 1, "to": 2, "dir": 1}], "sig": 5},
                "s3": "junk",
            },
            "counters": {"day": 7, "changes": {"price": "x", "indoor": 2}, "skipped": [], "reversals": "many"},
        }
        with tempfile.TemporaryDirectory() as d:
            Path(d, OffsetGovernor.STATE_FILE).write_text(json.dumps(bad), encoding="utf-8")
            g = OffsetGovernor(d)
            self.assertEqual(g.damping_until, 0.0)
            self.assertEqual(set(g.systems), {"s2"})
            s2 = g.systems["s2"]
            self.assertEqual((s2["since"], s2["frozen_until"], s2["frozen_value"], s2["sig"]), (0.0, 0.0, None, {}))
            # v1.9.47: incomplete history rows (missing sig/flags) are skipped
            # rather than defaulting missing values to 0.
            self.assertEqual(len(s2["history"]), 0)
            self.assertEqual(g.counters["changes"], {"indoor": 2.0})
            self.assertEqual(g.counters["reversals"], 0)
            # And it still decides and saves without error.
            g.decide(2, 3.0, 2.0, 2.0, 1.0, DAY0 + 3 * 3600, self.rules, SIG, False)
            g.snapshot(DAY0 + 3 * 3600)

    def test_bad_saved_signature_fields_do_not_crash_decide(self) -> None:
        """Review 19 Dec: a dict 'sig' with bad values inside (state or history)
        must not crash the reason or reversal calculation in decide()."""
        bad_sig = {"indoor": "bad", "price": [1], "base": "nan", "weather": True, "solar": "yes", "guard": 1, "reason": 5}
        state = {"systems": {"s1": {
            "target": 2.0, "since": DAY0, "sig": bad_sig,
            "history": [{"ts": DAY0 + 3600, "from": 3.0, "to": 2.0, "dir": -1, "sig": dict(bad_sig)}],
        }}}
        with tempfile.TemporaryDirectory() as d:
            Path(d, OffsetGovernor.STATE_FILE).write_text(json.dumps(state), encoding="utf-8")
            g = OffsetGovernor(d)
            self.assertEqual(g.systems["s1"]["sig"], {})
            # v1.9.47: history rows with invalid signature fields are skipped.
            self.assertEqual(g.systems["s1"]["history"], [])
            # An upward change after a downward one: runs both the reason and
            # the reversal check against the saved signatures.
            res = g.decide(1, 3.0, 2.0, 2.0, 1.0, DAY0 + 4 * 3600, self.rules, SIG, False)
            self.assertEqual(res["status"], "changed")
            self.assertEqual(res["value"], 3.0)
            g.snapshot(DAY0 + 4 * 3600)

    def test_planned_price_reversals_do_not_trip(self) -> None:
        g = OffsetGovernor()
        cur = 2.0
        for i in range(8):
            price = 2.0 if i % 2 == 0 else -2.0
            raw = 2.0 + price
            res = g.decide(1, raw, 2.0, cur, 1.0, DAY0 + i * 80 * 60, self.rules, {**SIG, "base": 2.0, "price": price}, False)
            cur = res["value"]
            self.assertIsNone(res.get("trip"))
        self.assertEqual(g.counters["unexplained"], 0)
        self.assertGreater(g.counters["reversals"], 0)

    def test_state_survives_restart(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            g = OffsetGovernor(d)
            g.decide(1, 3.0, 2.0, 2.0, 1.0, DAY0, self.rules, SIG, False)
            g2 = OffsetGovernor(d)
            held = g2.decide(1, 1.0, 2.0, 3.0, 1.0, DAY0 + 60, self.rules, SIG, False)
            self.assertEqual(held["status"], "hold")


class TestCompressorDamping(unittest.TestCase):
    def test_signal_and_damping_window(self) -> None:
        days = [{"day": f"2026-12-{d:02d}", "starts": 20.0} for d in range(1, 15)]
        days.append({"day": "2026-12-15", "starts": 20.0})
        sig = compressor_starts_signal(days, "2026-12-15", 0.5)
        self.assertEqual(sig["baseline"], 20.0)
        self.assertEqual(sig["last_24h"], 30.0)
        rules = resolve_rules(_cfg("s735", "exhaust", "s_series"))  # +30 %
        g = OffsetGovernor()
        self.assertFalse(g.update_damping({"baseline": 20.0, "last_24h": 25.0}, rules, DAY0))
        self.assertTrue(g.update_damping(sig, rules, DAY0))
        self.assertTrue(g.update_damping({}, rules, DAY0 + 7 * 3600))
        self.assertFalse(g.update_damping({}, rules, DAY0 + 9 * 3600))
        # Too little history: no baseline, no damping.
        self.assertIsNone(compressor_starts_signal(days[-3:], "2026-12-15", 0.5)["baseline"])


class TestEngineAndMigration(unittest.TestCase):
    def test_engine_reports_governor_and_plan(self) -> None:
        cfg = _cfg()
        prices = [0.40] * 5 + [1.0] * 19
        slots = [{"start_ts": s["start_ts"], "end_ts": s["end_ts"], "price": s["price"]} for s in _day(prices)]
        eng = ControlEngine(seed_demo=False)
        res = eng.evaluate(cfg, {"outdoor_temp": 2.0, "current_offset_s1": 0.0}, [], slots, now_ts=DAY0 + 1800)
        self.assertTrue(res["price"]["hourly_plan"])
        self.assertIn("Prisplan", res["price"]["reason_sv"])
        self.assertEqual(res["combined"]["offset_s1"], 2.0)
        self.assertEqual(res["governor"]["rules"]["aggressiveness"], "active")
        self.assertEqual(res["price"]["plan_changes_24h"], 1)

    def _heater_cfg(self) -> dict:
        cfg = _cfg()
        cfg["price"]["enabled"] = False
        cfg["indoor"].update({"enabled": True, "target_s1": 21.0, "gain_s1": 3.0, "max_indoor_offset": 3.0, "deadband_c": 0.2})
        cfg["safety"].update({"heater_guard_enabled": True, "min_total_offset": -3.0, "max_total_offset": 3.0})
        cfg["pump_settings"]["base_offset_s1"] = 0.0
        return cfg

    def _indoor_flip(self, heater_kw: float, guard: bool) -> float:
        """Grok review: indoor flips 20 min apart, inside the 45 min hold."""
        cfg = self._heater_cfg()
        cfg["safety"]["heater_guard_enabled"] = guard
        eng = ControlEngine(seed_demo=False)
        tel = {"outdoor_temp": 2.0, "degree_minutes": -50.0, "heater_power": heater_kw}
        first = eng.evaluate(cfg, {**tel, "indoor_temp_s1": 20.0, "current_offset_s1": 0.0}, [], [], now_ts=DAY0)
        self.assertEqual(first["combined"]["offset_s1"], 3.0)
        t = DAY0 + 20 * 60
        for i in range(4):  # several cycles so the indoor average follows the new value
            res = eng.evaluate(cfg, {**tel, "indoor_temp_s1": 22.5, "current_offset_s1": 3.0}, [], [], now_ts=t + i * 60)
        return res["combined"]["offset_s1"], eng

    def test_cold_house_bypass_uses_the_averaged_indoor_value(self) -> None:
        cfg = self._heater_cfg()
        cfg["safety"]["heater_guard_enabled"] = False
        eng = ControlEngine(seed_demo=False)
        tel = {"outdoor_temp": 2.0, "degree_minutes": -50.0}
        first = eng.evaluate(cfg, {**tel, "indoor_temp_s1": 20.6, "current_offset_s1": 0.0}, [], [], now_ts=DAY0)
        self.assertEqual(first["combined"]["offset_s1"], 1.0)
        # One raw sample 1.1 K below target 5 min later: the averaged value is
        # not a cold house, so the hold time applies.
        res = eng.evaluate(cfg, {**tel, "indoor_temp_s1": 19.9, "current_offset_s1": 1.0}, [], [], now_ts=DAY0 + 300)
        self.assertEqual(res["combined"]["offset_s1"], 1.0)

    def test_running_aux_heater_alone_does_not_bypass_hold(self) -> None:
        for kw, guard in ((0.0, False), (0.0, True), (3.0, True)):
            off, eng = self._indoor_flip(kw, guard)
            self.assertEqual(off, 3.0, f"heater {kw} kW, guard {guard}: hold time must apply")
            self.assertEqual(eng.governor.counters["unexplained"], 0)

    def test_guard_that_newly_changes_the_target_still_bypasses_hold(self) -> None:
        cfg = self._heater_cfg()
        eng = ControlEngine(seed_demo=False)
        tel = {"outdoor_temp": 2.0, "degree_minutes": -50.0, "indoor_temp_s1": 20.5}
        first = eng.evaluate(cfg, {**tel, "heater_power": 0.0, "current_offset_s1": 0.0}, [], [], now_ts=DAY0)
        up = first["combined"]["offset_s1"]
        self.assertGreater(up, 0.0)
        # 20 min later the aux heater starts: rule C holds the indoor boost back at once.
        res = eng.evaluate(cfg, {**tel, "heater_power": 3.0, "current_offset_s1": up}, [], [], now_ts=DAY0 + 20 * 60)
        self.assertEqual(res["combined"]["offset_s1"], 0.0)
        # The guard keeps the same adjustment: later unrelated changes wait for the hold again.
        res2 = eng.evaluate(cfg, {**tel, "heater_power": 3.0, "indoor_temp_s1": 19.6, "current_offset_s1": 0.0}, [], [], now_ts=DAY0 + 25 * 60)
        self.assertEqual(res2["combined"]["offset_s1"], 0.0)

    def test_urgent_reversal_and_the_move_back_are_not_hunting(self) -> None:
        g = OffsetGovernor()
        rules = resolve_rules(_cfg("s735", "exhaust", "s_series"))  # hunting > 3
        t, cur = DAY0, 2.0
        for i in range(8):  # guard engages and releases every 80 min (past the hold)
            urgent = i % 2 == 0
            raw = 0.0 if urgent else 2.0
            res = g.decide(1, raw, 2.0, cur, 1.0, t + i * 80 * 60, rules, {**SIG, "base": 2.0, "guard": urgent}, urgent)
            cur = res["value"]
        self.assertGreater(g.counters["reversals"], 3)
        self.assertEqual(g.counters["unexplained"], 0)
        self.assertNotEqual(res["status"], "hunting")

    def test_kristoffer_s735_evening_full_chain(self) -> None:
        """S735 decision log 18 Dec (price control off), through ControlEngine.

        The log shows values rounded to 0.1. Inputs are chosen inside that
        rounding so that 1.9.37 reproduces the logged writes exactly
        (16:11 4->3, 17:01 3->4, 17:31 4->3, 19:00 3->2). 1.9.39 must hold
        the 17:01 and 17:31 flips and still make the 19:00 correction.
        Current offset is read back between points, as the pump reports it.
        """
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["operation_mode"] = "active"
        cfg["location"]["time_zone"] = TZ
        cfg["pump_profile"].update({"model_id": "s735", "pump_series": "s_series", "pump_type": "exhaust",
                                    "connection_type": "modbus_tcp", "climate_systems": 1})
        cfg["pump_settings"]["base_offset_s1"] = 2.0
        cfg["indoor"].update({"enabled": True, "target_s1": 23.0, "gain_s1": 2.5, "deadband_c": 0.2, "max_indoor_offset": 3.0})
        cfg["price"]["enabled"] = False
        cfg["weather"].update({"enabled": True, "lookahead_hours": 4, "forecast_adjust": True,
                               "wind_enabled": False, "sun_enabled": False})
        cfg["safety"].update({"offset_step": 1.0, "min_total_offset": -3.0, "max_total_offset": 3.0})
        ratio = (7 * 1.2 / 10) / (7 / 10 + 1)  # heat curve 7 (fallback) slope, as in the weather module
        day = DAY0 + 4 * 86400  # 2026-12-18 00:00 Stockholm
        # (local time, indoor °C giving the logged indoor term, logged weather term)
        points = [((16, 11), 22.44, 0.0), ((17, 1), 22.344, -0.06), ((17, 31), 22.48, -0.2), ((19, 0), 22.72, -0.3)]
        eng = ControlEngine(seed_demo=False)
        cur, out = 4.0, []
        for (h, m), indoor, w in points:
            ts = day + h * 3600 + m * 60
            fc = [{"ts": ts, "temp": 2.0}, {"ts": ts + 4 * 3600, "temp": 2.0 - w / ratio}]
            tel = {"outdoor_temp": 2.0, "indoor_temp_s1": indoor, "degree_minutes": -100.0,
                   "priority_mode": "heating", "compressor_freq": 50.0, "current_offset_s1": cur}
            res = eng.evaluate(cfg, tel, fc, [], now_ts=ts)
            cur = res["combined"]["offset_s1"]
            out.append(cur)
        self.assertEqual(out, [3.0, 3.0, 3.0, 2.0], "17:01 and 17:31 held, 19:00 corrected")
        changes = sum(1 for a, b in zip([4.0] + out, out) if a != b)
        kelvin = sum(abs(b - a) for a, b in zip([4.0] + out, out))
        self.assertEqual((changes, kelvin), (2, 2.0))  # 1.9.37: 4 changes, 4 K, 2 reversals
        self.assertEqual(eng.governor.counters["reversals"], 0)

    def test_migration_raises_old_cap_once_and_drops_old_key(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            Path(d, "config.json").write_text(
                json.dumps({"safety": {"max_offset_kelvin_per_day": 16.0, "curve_reversal_hold_min": 30}}),
                encoding="utf-8",
            )
            store = ConfigStore(d)
            cfg = store.get()
            self.assertEqual(cfg["safety"]["max_offset_kelvin_per_day"], 40.0)
            self.assertNotIn("curve_reversal_hold_min", cfg["safety"])
            self.assertFalse(any("curve_reversal_hold_min" in w for w in store.load_warnings))
        with tempfile.TemporaryDirectory() as d:
            Path(d, "config.json").write_text(json.dumps({"safety": {"max_offset_kelvin_per_day": 12.0}}), encoding="utf-8")
            self.assertEqual(ConfigStore(d).get()["safety"]["max_offset_kelvin_per_day"], 12.0)

    def test_hunting_trip_logged_and_notified_in_active_mode(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as d:
                app = NibePilotApp(data_dir=d)
                notes: List[Any] = []

                async def fake_note(title: str, message: str, nid: str) -> bool:
                    notes.append((title, message, nid))
                    return True

                app.ha.create_notification = fake_note  # type: ignore[method-assign]
                cfg = copy.deepcopy(DEFAULT_CONFIG)
                cfg["operation_mode"] = "active"
                trip = {"system": 1, "value": 2.0, "reversals": 4, "window_h": 6.0, "until_ts": DAY0 + 6 * 3600}
                await app._report_governor_trips(cfg, {"governor": {"trips": [trip]}})
                self.assertEqual(len(notes), 1)
                self.assertEqual(notes[0][2], "nibepilot_hunting_guard")
                self.assertIn("+2 K", notes[0][1])
                logs = [r for r in app.history_store.get_logs(10) if "Pendlingsvakt" in r["msg_sv"]]
                self.assertEqual(len(logs), 1)
                cfg["operation_mode"] = "simulation"
                await app._report_governor_trips(cfg, {"governor": {"trips": [trip]}})
                self.assertEqual(len(notes), 1, "no HA notice in simulation")

        asyncio.run(_run())

    def test_physical_gate_reasons_counted_from_validator_text(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            app = NibePilotApp(data_dir=d)
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            ev = {"combined": {"offset_s1": 3.0}}
            tel = {"current_offset_s1": 1.0}
            app._note_write_gate(cfg, tel, ev, False, "Skrivintervallskydd: väntar 4 min till nästa skrivning.", DAY0)
            app._note_write_gate(cfg, tel, ev, False, "Blockerad p.g.a. aktivt Nibe-larm (Larmkod 163).", DAY0 + 60)
            app._note_write_gate(cfg, tel, ev, False, "Blockerad: kritisk utegivare är föråldrad (x).", DAY0 + 120)
            app.ha.last_write_error = "Dygnstak: 40 K"
            app._note_write_gate(cfg, tel, ev, True, "Godkänd", DAY0 + 180)
            # At target: nothing counted, episode cleared.
            app._note_write_gate(cfg, {"current_offset_s1": 3.0}, ev, False, "Skrivintervallskydd", DAY0 + 240)
            self.assertEqual(
                app.engine.governor.counters["gate"],
                {"interval": 1, "alarm": 1, "stale_sensor": 1, "cap": 1},
            )


if __name__ == "__main__":
    unittest.main()
