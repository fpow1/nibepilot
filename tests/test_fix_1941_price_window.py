"""v1.9.41: the hourly price plan compares each hour with the known prices
24 h on each side, not with its calendar day (Freddie's F1245, 19-20 Dec 2026)."""

from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import DEFAULT_CONFIG  # noqa: E402
from backend.engine.explain import explain_cycle  # noqa: E402
from backend.engine.write_governor import build_heat_plan, resolve_rules  # noqa: E402

TZ = "Europe/Stockholm"
# 2026-12-19 00:00 Stockholm = 2026-12-18 23:00 UTC
DAY19 = 1797634800.0

# SE3 spot, hourly means incl. 25 % VAT (elprisetjustnu), 19 Dec 00 .. 20 Dec 23 local
PRICES = [
    0.90, 0.95, 0.90, 0.87, 0.91, 0.89, 0.87, 0.94, 1.01, 1.15, 1.19, 1.19,
    1.30, 1.37, 1.46, 1.56, 1.70, 1.74, 1.70, 1.66, 1.63, 1.62, 1.62, 1.50,
    1.77, 1.75, 1.79, 1.76, 1.73, 1.76, 1.85, 1.91, 1.94, 1.97, 1.99, 2.02,
    2.05, 2.10, 2.22, 2.31, 2.38, 2.39, 2.35, 2.32, 2.21, 2.16, 2.09, 1.98,
]


def _slots():
    return [
        {"start_ts": DAY19 + h * 3600, "end_ts": DAY19 + (h + 1) * 3600, "price": p, "adj_price": p}
        for h, p in enumerate(PRICES)
    ]


class TestRollingWindow(unittest.TestCase):
    def setUp(self) -> None:
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["pump_profile"].update({"model_id": "f1245", "pump_type": "ground", "pump_series": "f_series"})
        cfg["price"].update({"max_boost_offset": 2.0, "max_cut_offset": 2.0})
        self.plan = build_heat_plan(_slots(), TZ, cfg["price"], resolve_rules(cfg))

    def test_no_cut_saturday_evening_and_no_boost_sunday_night(self) -> None:
        # Saturday 16-23 was cheaper than Sunday 00-06: cutting first and
        # boosting after midnight is heating in the wrong hours.
        self.assertTrue(all(e["offset"] >= 0 for e in self.plan[16:24]), [e["offset"] for e in self.plan[16:24]])
        self.assertTrue(all(e["offset"] <= 0 for e in self.plan[24:30]), [e["offset"] for e in self.plan[24:30]])

    def test_real_valley_and_real_peak_still_found(self) -> None:
        self.assertTrue(any(e["offset"] > 0 for e in self.plan[0:8]), "Saturday's cheap night is a valley")
        self.assertTrue(any(e["offset"] < 0 for e in self.plan[38:44]), "Sunday 14-20 is a peak")

    def test_median_is_the_window_not_the_day(self) -> None:
        # 20 Dec 00:00 window = all of 19 Dec and 20 Dec here; 20 Dec day median would be 2.00
        self.assertAlmostEqual(self.plan[24]["median"], 1.735, places=2)

    def test_too_few_hours_gives_no_change(self) -> None:
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        few = [{"start_ts": DAY19 + h * 3600, "adj_price": p} for h, p in enumerate([0.2] * 3 + [2.0] * 5)]
        plan = build_heat_plan(few, TZ, cfg["price"], resolve_rules(cfg))
        self.assertTrue(all(e["offset"] == 0 for e in plan))


class TestLogText(unittest.TestCase):
    def test_log_shows_plan_price_and_median_not_48h_mean(self) -> None:
        ev = {"price": {"offset": 2.0, "level": "cheap", "current_price": 1.75, "avg_price": 1.65,
                        "plan_hour_price": 1.77, "plan_median": 1.745}}
        sv, en = explain_cycle("simulation", {}, ev)
        self.assertIn("elpris 1,75 kr/kWh (median 1,75)", sv)
        self.assertNotIn("snitt", sv)
        self.assertIn("price 1.75 kr/kWh (median 1.75)", en)

    def test_old_text_without_plan(self) -> None:
        ev = {"price": {"offset": -1.0, "level": "expensive", "current_price": 3.2, "avg_price": 1.4}}
        sv, en = explain_cycle("simulation", {}, ev)
        self.assertIn("elpris 3,20 kr/kWh", sv)
        self.assertNotIn("median", sv)
        self.assertIn("price 3.20 kr/kWh", en)


if __name__ == "__main__":
    unittest.main()
