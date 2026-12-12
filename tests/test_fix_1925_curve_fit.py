"""v1.9.25: heating-curve advice from measured data (NIBE's rule)."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import DEFAULT_CONFIG  # noqa: E402
from backend.engine.advisor import _curve_fit, evaluate_advisor  # noqa: E402

T0 = 1_796_000_000.0


def week(need, base=1.0, target=21.0, days=7, step_h=1.0):
    """Hourly rows; outdoor swings -15..+5 °C; need(outdoor) = extra K the
    house needs beyond the base offset. NibePilot gives half of it as
    offset, the rest shows as an indoor error (one step ~ 1 °C)."""
    rows = []
    n = int(days * 24 / step_h)
    for i in range(n):
        out = -5.0 + 10.0 * ((i % 48) / 24.0 - 1.0)
        extra = need(out)
        rows.append({
            "ts": T0 + i * step_h * 3600, "outdoor_temp": out, "priority_mode": "heating",
            "offset_s1": base + extra / 2, "indoor_temp_s1": target - extra / 2,
        })
    return rows


def cfg(base=1.0):
    c = copy.deepcopy(DEFAULT_CONFIG)
    c["pump_settings"]["base_offset_s1"] = base
    c["indoor"]["target_s1"] = 21.0
    return c


class TestCurveFit(unittest.TestCase):
    def test_fits(self):
        f = _curve_fit(week(lambda o: 0.2), cfg(), 8)
        self.assertEqual(f["status"], "ok")

    def test_freddie_case_curve_8_base_plus_1_is_ok(self):
        # Curve 8 with base +1 holding 21 °C: no advice to change.
        adv = evaluate_advisor(cfg(), {"heat_curve_s1": 8}, {}, week(lambda o: 0.0), {})
        card = next(c for c in adv["cards"] if c["id"] == "curve_fit")
        self.assertEqual(card["level"], "ok")
        self.assertIn("passar", card["title_sv"])
        self.assertNotIn("tumregel", card["title_sv"])

    def test_slope_too_flat(self):
        f = _curve_fit(week(lambda o: max(0.0, -o) * 0.3), cfg(), 7)
        self.assertEqual(f["status"], "raise_curve")

    def test_slope_too_steep(self):
        f = _curve_fit(week(lambda o: -max(0.0, -o) * 0.3), cfg(), 9)
        self.assertEqual(f["status"], "lower_curve")

    def test_parallel_offset(self):
        self.assertEqual(_curve_fit(week(lambda o: 1.6), cfg(), 7)["status"], "raise_offset")
        self.assertEqual(_curve_fit(week(lambda o: -1.6), cfg(), 7)["status"], "lower_offset")

    def test_not_enough_data_or_no_indoor(self):
        self.assertEqual(_curve_fit(week(lambda o: 0, days=3), cfg(), 7)["status"], "too_little")
        rows = week(lambda o: 0)
        for r in rows:
            r["indoor_temp_s1"] = None
        self.assertEqual(_curve_fit(rows, cfg(), 7)["status"], "no_indoor")
        self.assertEqual(_curve_fit([], cfg(), 7)["status"], "no_data")

    def test_hot_water_and_warm_hours_ignored(self):
        rows = week(lambda o: 0.0)
        for r in rows[::3]:
            r["priority_mode"] = "hotwater"
            r["offset_s1"] = 9.0
        self.assertEqual(_curve_fit(rows, cfg(), 8)["status"], "ok")


if __name__ == "__main__":
    unittest.main()
