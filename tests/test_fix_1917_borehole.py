"""v1.9.17: borehole health check in the advisor (ground source only)."""
import os
import sys
import unittest
from datetime import date, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "nibepilot"))

from backend.engine.advisor import _borehole_health  # noqa: E402


def _rows(end: date, days: int, brine: float, brine_min: float, outdoor: float):
    return [
        {"day": (end - timedelta(days=i)).isoformat(), "brine_in_avg": brine,
         "brine_in_min": brine_min, "outdoor_avg": outdoor}
        for i in range(days)
    ]


GROUND = {"pump_profile": {"pump_type": "ground"}}
END = date(2026, 12, 12)


class BoreholeHealthTests(unittest.TestCase):
    def test_trend_warning_when_colder_than_last_year(self):
        rows = _rows(END, 14, 0.5, -1.0, -3.0) + _rows(END - timedelta(days=365), 14, 2.5, 1.0, -2.0)
        score, cards = _borehole_health(GROUND, rows)
        ids = [c["id"] for c in cards]
        self.assertIn("borehole_trend", ids)
        self.assertEqual(score, 6)
        card = cards[ids.index("borehole_trend")]
        self.assertIn("2.0", card["title_sv"])
        self.assertIn("-1.0", card["body_sv"])

    def test_no_trend_without_last_year_data(self):
        score, cards = _borehole_health(GROUND, _rows(END, 14, 0.5, -1.0, -3.0))
        self.assertEqual((score, cards), (0, []))

    def test_cold_brine_warning(self):
        score, cards = _borehole_health(GROUND, _rows(END, 14, -2.0, -6.0, -10.0))
        self.assertEqual([c["id"] for c in cards], ["brine_cold"])
        self.assertEqual(score, 6)

    def test_non_ground_pump_skipped(self):
        rows = _rows(END, 14, -2.0, -6.0, -10.0)
        self.assertEqual(_borehole_health({"pump_profile": {"pump_type": "exhaust"}}, rows), (0, []))

    def test_empty_rows(self):
        self.assertEqual(_borehole_health(GROUND, []), (0, []))


if __name__ == "__main__":
    unittest.main()
