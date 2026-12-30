"""v1.9.65 (#115): a short indoor sensor gap (HA restart) keeps the last average."""

from __future__ import annotations

import copy
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import DEFAULT_CONFIG  # noqa: E402
from backend.engine.controller import ControlEngine  # noqa: E402

T0 = 1_798_000_000.0


def _cfg() -> dict:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["operation_mode"] = "active"
    cfg["indoor"].update({"enabled": True, "target_s1": 20.5})
    return cfg


class IndoorGapTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.eng = ControlEngine(data_dir=self._tmp.name, seed_demo=False)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _feed(self, ts: float, indoor) -> float:
        tel = {"indoor_temp_s1": indoor, "outdoor_temp": 2.0}
        return self.eng._smooth_indoor(1, tel["indoor_temp_s1"], ts)

    def test_short_gap_keeps_average(self) -> None:
        for i in range(10):
            self._feed(T0 + i * 60, 21.6)
        held = self._feed(T0 + 9 * 60 + 90, None)
        self.assertEqual(held, 21.6)
        self.assertEqual(self.eng._indoor_gap_held.get(1), 1.5)
        # Back again: normal averaging, gap marker cleared.
        self.assertEqual(self._feed(T0 + 11 * 60, 21.6), 21.6)
        self.assertNotIn(1, self.eng._indoor_gap_held)

    def test_long_gap_drops_term(self) -> None:
        self._feed(T0, 21.6)
        self.assertIsNone(self._feed(T0 + 601, None))

    def test_no_history_stays_none(self) -> None:
        self.assertIsNone(self._feed(T0, None))

    def test_indoor_term_survives_one_missing_cycle(self) -> None:
        cfg = _cfg()
        ts = T0
        for _ in range(10):
            res = self.eng.evaluate(cfg, {"indoor_temp_s1": 21.6, "outdoor_temp": 2.0, "current_offset_s1": -2.0}, [], [], now_ts=ts)
            ts += 60
        before = res["indoor"]["offset_s1"]
        self.assertLess(before, 0.0)
        gap = self.eng.evaluate(cfg, {"outdoor_temp": 2.0, "current_offset_s1": -2.0}, [], [], now_ts=ts + 30)
        self.assertEqual(gap["indoor"]["offset_s1"], before)
        self.assertTrue(any("Innegivaren saknas" in n for n in [gap["indoor"].get("reason_sv", "")] + list(gap["indoor"].get("notes_sv", []) or [])), gap["indoor"])


if __name__ == "__main__":
    unittest.main()
