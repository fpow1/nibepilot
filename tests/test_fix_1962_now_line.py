"""v1.9.62: every time chart draws the "Now" line."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

CHARTS = Path(__file__).resolve().parents[1] / "nibepilot/frontend/js/charts.js"


class NowLineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.src = CHARTS.read_text(encoding="utf-8")

    def test_every_time_chart_passes_now(self) -> None:
        calls = re.findall(r"NP\.drawPanels\(canvas, \{(.*?)panels", self.src, re.S)
        self.assertEqual(len(calls), 6)
        for call in calls:
            self.assertRegex(call, r"\bnowTs\b")

    def test_now_at_right_edge_is_drawn(self) -> None:
        # The history charts end at now, so the edge itself must count as inside.
        self.assertIn("nowTs > t0 && nowTs <= t1", self.src)


if __name__ == "__main__":
    unittest.main()
