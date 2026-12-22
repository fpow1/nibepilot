"""v1.9.47: Write governor fixes (simulation->active reload, _last_skip reset,
corrupted history rows skipped) and S-series register docs in modellmatris.md."""

from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import DEFAULT_CONFIG  # noqa: E402
from backend.engine.controller import ControlEngine  # noqa: E402
from backend.engine.write_governor import OffsetGovernor, resolve_rules  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
TZ = "Europe/Stockholm"
# 2026-12-14 00:00 Stockholm (23:00 UTC the day before)
DAY0 = 1_765_666_800.0
SIG = {"price": 0.0, "weather": 0.0, "indoor": 0.0, "away": 0.0, "peak": 0.0, "solar": False, "base": 1.0}


def _cfg(op_mode: str = "active") -> dict:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["operation_mode"] = op_mode
    cfg["pump_profile"].update({"model_id": "f1245", "pump_type": "ground", "pump_series": "f_series"})
    cfg["location"]["time_zone"] = TZ
    cfg["pump_settings"]["base_offset_s1"] = 1.0
    cfg["price"].update({"enabled": True, "max_boost_offset": 2.0, "max_cut_offset": 2.0})
    cfg["indoor"].update({"enabled": False})
    return cfg


def _cheap_slots(start: float = DAY0) -> list:
    prices = [0.40] * 5 + [1.0] * 19
    return [
        {"start_ts": start + h * 3600, "end_ts": start + (h + 1) * 3600, "price": p}
        for h, p in enumerate(prices)
    ]


def _valid_hist_row(ts: float, frm: float = 2.0, to: float = 3.0, d: int = 1, base: float = 2.0, **overrides) -> dict:
    row = {
        "ts": ts,
        "from": frm,
        "to": to,
        "dir": d,
        "reversal": False,
        "explained": True,
        "urgent": False,
        "reason": "price",
        "sig": {"price": 1.0, "weather": 0.0, "indoor": 0.0, "away": 0.0, "peak": 0.0, "solar": False, "base": base},
    }
    row.update(overrides)
    return row


class TestGovernorSimulationToActive(unittest.TestCase):
    def test_simulation_to_active_reloads_disk_state_and_resyncs(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            state_path = Path(d) / OffsetGovernor.STATE_FILE
            eng = ControlEngine(data_dir=d, seed_demo=False)
            slots = _cheap_slots()

            # Step 1: Run active mode once so offset_governor.json exists on disk.
            res1 = eng.evaluate(_cfg("active"), {"outdoor_temp": 2.0, "current_offset_s1": 1.0}, [], slots, now_ts=DAY0 + 1800)
            self.assertEqual(res1["combined"]["offset_s1"], 3.0)
            self.assertTrue(state_path.is_file())
            disk_before = state_path.read_text(encoding="utf-8")
            disk_data = json.loads(disk_before)
            self.assertEqual(disk_data["systems"]["s1"]["target"], 3.0)
            self.assertEqual(disk_data["damping_until"], 0.0)

            # Step 2: Switch to simulation and mutate target, counters, damping, and freeze in memory.
            sim_cfg = _cfg("simulation")
            sim_cfg["pump_settings"]["base_offset_s1"] = 2.0
            starts_high = {"baseline": 10.0, "last_24h": 30.0, "days": 10}
            eng.evaluate(
                sim_cfg,
                {"outdoor_temp": 2.0, "current_offset_s1": 2.0, "_compressor_starts": starts_high},
                [],
                slots,
                now_ts=DAY0 + 2 * 3600,
            )
            eng.governor.counters["unexplained"] = 9
            eng.governor.systems["s1"]["frozen_until"] = DAY0 + 24 * 3600
            eng.governor.systems["s1"]["frozen_value"] = 0.0
            eng.governor.systems["s2"] = {"target": 4.0, "since": DAY0, "sig": {}, "history": [], "frozen_until": 0.0, "frozen_value": None}

            # Disk file must never be touched during simulation.
            self.assertEqual(state_path.read_text(encoding="utf-8"), disk_before)

            # Step 3: Switch back to active with a new real pump offset (1.0).
            # Simulation counters, damping, freeze, and s2 must NOT leak into active;
            # disk state is reloaded cleanly and resynced to the pump's real offset.
            res_back = eng.evaluate(
                _cfg("active"),
                {"outdoor_temp": 2.0, "current_offset_s1": 1.0},
                [],
                [],  # no price plan -> raw == base (1.0)
                now_ts=DAY0 + 2 * 3600 + 120,
            )
            self.assertEqual(eng.governor.counters["unexplained"], 0)
            self.assertEqual(eng.governor.damping_until, 0.0)
            self.assertNotIn("s2", eng.governor.systems)
            self.assertEqual(eng.governor.systems["s1"]["frozen_until"], 0.0)
            self.assertEqual(res_back["combined"]["offset_s1"], 1.0)
            self.assertNotEqual(res_back["governor"]["systems"]["s1"]["target"], 0.0)

    def test_simulation_without_file_clears_state_on_active(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            state_path = Path(d) / OffsetGovernor.STATE_FILE
            eng = ControlEngine(data_dir=d, seed_demo=False)
            slots = _cheap_slots()

            eng.evaluate(_cfg("simulation"), {"outdoor_temp": 2.0, "current_offset_s1": 1.0}, [], slots, now_ts=DAY0 + 1800)
            self.assertFalse(state_path.exists())
            self.assertIn("s1", eng.governor.systems)
            eng.governor.counters["reversals"] = 5

            # Switching to active with no state file must start clean (no simulation leakage).
            active_cfg = _cfg("active")
            active_cfg["pump_settings"]["base_offset_s1"] = 0.0
            eng.evaluate(active_cfg, {"outdoor_temp": 2.0, "current_offset_s1": 0.0}, [], [], now_ts=DAY0 + 3600)
            self.assertEqual(eng.governor.counters["reversals"], 0)
            self.assertEqual(eng.governor.counters["changes"], {})
            self.assertEqual(eng.governor.systems["s1"]["target"], 0.0)
            self.assertEqual(eng.governor.systems["s1"]["history"], [])

    def test_load_resets_existing_in_memory_state(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            state_path = Path(d) / OffsetGovernor.STATE_FILE
            saved = {
                "damping_until": 0.0,
                "systems": {"s1": {"target": 2.0, "since": DAY0, "sig": {}, "frozen_until": 0.0, "frozen_value": None, "history": []}},
                "counters": {"day": "2026-12-14", "changes": {"price": 1}, "kelvin": {}, "skipped": {}, "gate": {}, "reversals": 0, "unexplained": 0},
            }
            state_path.write_text(json.dumps(saved), encoding="utf-8")

            g = OffsetGovernor(d)
            g.systems["s2"] = {"target": 5.0, "since": DAY0, "sig": {}, "frozen_until": 0.0, "frozen_value": None, "history": []}
            g.damping_until = DAY0 + 9999
            g._last_skip["s1"] = ("hold", 3.0)
            g._last_gate = ("interval", 3.0)
            g.events.append({"system": 1})

            g.reload()

            self.assertEqual(set(g.systems.keys()), {"s1"})
            self.assertEqual(g.damping_until, 0.0)
            self.assertEqual(g._last_skip, {})
            self.assertIsNone(g._last_gate)
            self.assertEqual(g.events, [])
            self.assertEqual(g._synced, set())


class TestLastSkipReset(unittest.TestCase):
    def setUp(self) -> None:
        self.rules = resolve_rules(_cfg())

    def test_last_skip_reset_on_accept_day_sync_resync(self) -> None:
        g = OffsetGovernor()
        # Establish targets for S1 and S2.
        g.decide(1, 3.0, 2.0, 2.0, 1.0, DAY0, self.rules, SIG, False, TZ)
        g.decide(2, 3.0, 2.0, 2.0, 1.0, DAY0, self.rules, SIG, False, TZ)

        # Hold skip for S1 and S2 with target 2.0 -> counted once each.
        g.decide(1, 2.0, 2.0, 3.0, 1.0, DAY0 + 60, self.rules, SIG, False, TZ)
        g.decide(2, 2.0, 2.0, 3.0, 1.0, DAY0 + 60, self.rules, SIG, False, TZ)
        self.assertEqual(g.counters["skipped"].get("hold"), 2)
        self.assertEqual(g._last_skip.get("s1"), ("hold", 2.0))
        self.assertEqual(g._last_skip.get("s2"), ("hold", 2.0))

        # Repeated hold skip for S1 does not double count.
        g.decide(1, 2.0, 2.0, 3.0, 1.0, DAY0 + 120, self.rules, SIG, False, TZ)
        self.assertEqual(g.counters["skipped"].get("hold"), 2)

        # Accept a new target for S1 (after hold time) -> clears S1 only, S2 stays.
        res = g.decide(1, 1.0, 2.0, 3.0, 1.0, DAY0 + 60 * 60, self.rules, SIG, False, TZ)
        self.assertEqual(res["status"], "changed")
        self.assertNotIn("s1", g._last_skip)
        self.assertEqual(g._last_skip.get("s2"), ("hold", 2.0))

        # Next hold skip for S1 with the same (hold, 2.0) must be counted again!
        g.decide(1, 2.0, 2.0, 1.0, 1.0, DAY0 + 61 * 60, self.rules, SIG, False, TZ)
        self.assertEqual(g.counters["skipped"].get("hold"), 3)

        # sync() clears _last_skip for ALL systems.
        g._last_skip["s2"] = ("hold", 2.0)
        g.sync(1, 2.0, DAY0 + 62 * 60)
        self.assertEqual(g._last_skip, {})

        # Populate again, then resync() clears ALL.
        g._last_skip["s1"] = ("hold", 3.0)
        g._last_skip["s2"] = ("hold", 3.0)
        g.resync()
        self.assertEqual(g._last_skip, {})

        # Day rollover clears ALL.
        g._last_skip["s1"] = ("hold", 3.0)
        g._last_skip["s2"] = ("hold", 3.0)
        g._day(DAY0 + 25 * 3600, TZ)
        self.assertEqual(g._last_skip, {})


class TestCorruptedHistoryRow(unittest.TestCase):
    def test_corrupted_history_row_is_skipped_not_treated_as_explained(self) -> None:
        valid = _valid_hist_row(DAY0 + 1000, frm=2.0, to=3.0, d=1, base=2.0)
        bad_rows = [
            "not-a-dict",
            _valid_hist_row(DAY0 + 100, dir=0),  # dir must be -1 or 1
            _valid_hist_row(DAY0 + 200, reversal="no"),  # non-bool
            _valid_hist_row(DAY0 + 300, explained=1),  # non-bool
            _valid_hist_row(DAY0 + 400, urgent=None),  # non-bool
            {k: v for k, v in _valid_hist_row(DAY0 + 500).items() if k != "sig"},  # missing sig
            _valid_hist_row(DAY0 + 600, sig={}),  # empty sig
            _valid_hist_row(DAY0 + 700, sig={"price": 1.0, "away": 0.0, "peak": 0.0, "solar": False}),  # missing base
            _valid_hist_row(DAY0 + 800, sig={"price": 1.0, "away": 0.0, "peak": 0.0, "solar": False, "base": "bad"}),
            _valid_hist_row(DAY0 + 900, sig={"price": 1.0, "away": 0.0, "peak": 0.0, "solar": "no", "base": 2.0}),
            _valid_hist_row(DAY0 + 950, sig={"price": 1.0, "away": 0.0, "peak": 0.0, "solar": False, "base": 2.0, "weather": "nan"}),
            _valid_hist_row(DAY0 + 960, sig={"price": 1.0, "away": 0.0, "peak": 0.0, "solar": False, "base": 2.0, "indoor": [1]}),
            _valid_hist_row(DAY0 + 970, sig={"price": 1.0, "away": 0.0, "peak": 0.0, "solar": False, "base": 2.0, "guard": 1}),
            _valid_hist_row(DAY0 + 980, sig={"price": 1.0, "away": 0.0, "peak": 0.0, "solar": False, "base": 2.0, "reason": 5}),
        ]
        state = {
            "systems": {
                "s1": {
                    "target": 3.0,
                    "since": DAY0,
                    "sig": {},
                    "history": bad_rows + [valid],
                }
            }
        }
        with tempfile.TemporaryDirectory() as d:
            Path(d, OffsetGovernor.STATE_FILE).write_text(json.dumps(state), encoding="utf-8")
            g = OffsetGovernor(d)
            self.assertEqual(len(g.systems["s1"]["history"]), 1)
            self.assertEqual(g.systems["s1"]["history"][0]["ts"], DAY0 + 1000)

        # Specifically: if the ONLY saved row has missing base (sig: {}), it is skipped
        # instead of defaulting base to 0 and falsely explaining a reversal at base +2.
        only_bad = {
            "systems": {
                "s1": {
                    "target": 3.0,
                    "since": DAY0,
                    "base": 2.0,
                    "sig": {},
                    "history": [_valid_hist_row(DAY0, frm=2.0, to=3.0, d=1, sig={})],
                }
            }
        }
        with tempfile.TemporaryDirectory() as d:
            Path(d, OffsetGovernor.STATE_FILE).write_text(json.dumps(only_bad), encoding="utf-8")
            g = OffsetGovernor(d)
            self.assertEqual(g.systems["s1"]["history"], [])
            res = g.decide(1, 2.0, 2.0, 3.0, 1.0, DAY0 + 3600, resolve_rules(_cfg()), {**SIG, "base": 2.0}, False, TZ)
            self.assertEqual(res["status"], "changed")
            self.assertEqual(g.counters["reversals"], 0)
            self.assertEqual(g.counters["unexplained"], 0)


class TestModellmatrisSSeriesDocs(unittest.TestCase):
    def test_modellmatris_s_series_registers(self) -> None:
        text = (REPO_ROOT / "docs" / "modellmatris.md").read_text(encoding="utf-8")
        # Extract section 4A bullet for S-series.
        marker = "Dokumenterade/kartlagda S-serieregister"
        self.assertIn(marker, text)
        line = next(ln for ln in text.splitlines() if marker in ln)
        for reg in ("30002", "30006", "30008", "30009", "30010", "30011", "30012", "30020", "30021", "31029", "40027", "40031", "40057", "40698"):
            self.assertIn(f"`{reg}`", line, f"Missing verified S-series register {reg} in section 4A")
        for old_wrong in ("`30001`", "`30005`", "`40026`", "`40030`", "`40056`", "`40697`"):
            self.assertNotIn(old_wrong, line, f"Old off-by-one register {old_wrong} still present in section 4A")


if __name__ == "__main__":
    unittest.main()
