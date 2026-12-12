"""v1.9.17: house watchdog never lowers the curve on a cold house."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.main import NibePilotApp  # noqa: E402


class _Log:
    def __init__(self):
        self.rows = []

    def log_decision(self, mode, cat, sv, en):
        self.rows.append((mode, cat, sv, en))


def _fake():
    return SimpleNamespace(history_store=_Log())


def _ev(off=-2.0, enabled=True, away=False):
    return {
        "combined": {"offset_s1": off, "base_offset_s1": 0.0, "away_mode_active": away},
        "indoor": {"enabled": enabled, "target_s1": 21.0},
        "summary_sv": "Elpris dyrt.",
        "summary_en": "Price expensive.",
    }


CFG = {"operation_mode": "active", "safety": {}}


class TestWatchdog(unittest.TestCase):
    def test_cold_house_blocks_lowering_and_logs_once(self):
        app = _fake()
        ev = _ev()
        NibePilotApp._apply_house_watchdog(app, CFG, {"indoor_temp_s1": 19.0}, ev)
        self.assertEqual(ev["combined"]["offset_s1"], 0.0)
        self.assertIn("Vakthund", ev["summary_sv"])
        ev2 = _ev()
        NibePilotApp._apply_house_watchdog(app, CFG, {"indoor_temp_s1": 19.0}, ev2)
        self.assertEqual(len(app.history_store.rows), 1)
        NibePilotApp._apply_house_watchdog(app, CFG, {"indoor_temp_s1": 20.8}, _ev())
        self.assertEqual(len(app.history_store.rows), 2)
        self.assertIn("tillbaka", app.history_store.rows[-1][2])

    def test_warm_house_untouched(self):
        app = _fake()
        ev = _ev()
        NibePilotApp._apply_house_watchdog(app, CFG, {"indoor_temp_s1": 20.0}, ev)
        self.assertEqual(ev["combined"]["offset_s1"], -2.0)

    def test_raising_is_never_blocked(self):
        app = _fake()
        ev = _ev(off=1.0)
        NibePilotApp._apply_house_watchdog(app, CFG, {"indoor_temp_s1": 18.0}, ev)
        self.assertEqual(ev["combined"]["offset_s1"], 1.0)

    def test_away_mode_and_disabled_indoor_untouched(self):
        for ev in (_ev(away=True), _ev(enabled=False)):
            NibePilotApp._apply_house_watchdog(_fake(), CFG, {"indoor_temp_s1": 17.0}, ev)
            self.assertEqual(ev["combined"]["offset_s1"], -2.0)

    def test_can_be_switched_off(self):
        ev = _ev()
        NibePilotApp._apply_house_watchdog(_fake(), {"safety": {"watchdog_enabled": False}}, {"indoor_temp_s1": 17.0}, ev)
        self.assertEqual(ev["combined"]["offset_s1"], -2.0)


if __name__ == "__main__":
    unittest.main()
