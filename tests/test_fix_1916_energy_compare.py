"""v1.9.16: house and pump kWh windows are counted from the same day."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "nibepilot"))

from backend.history_store import HistoryStore  # noqa: E402


class EnergyCompareSinceTest(unittest.TestCase):
    def test_since_day_excludes_earlier_days(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            hs = HistoryStore(td)
            hs._last_rollup_ts = 10**12  # skip rollup
            from datetime import date, timedelta
            today = date.today()
            days = [(today - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(5)]
            with hs._conn_ctx() as conn:
                cols = [r[1] for r in conn.execute("PRAGMA table_info(daily_summary)")]
                self.assertIn("pump_kwh", cols)
                for i, d in enumerate(days):
                    conn.execute("INSERT OR REPLACE INTO daily_summary (day, pump_kwh) VALUES (?, ?)", (d, 10.0))
                    if i < 2:
                        conn.execute("UPDATE daily_summary SET house_kwh = 20.0 WHERE day = ?", (d,))
            first_house = hs.first_measured_day("house_kwh")
            self.assertEqual(first_house, days[1])
            all_pump = hs.get_kwh_windows("pump_kwh")["7d"]
            self.assertEqual(all_pump["days_measured"], 5)
            same = hs.get_kwh_windows("pump_kwh", since_day=first_house)["7d"]
            self.assertEqual(same["days_measured"], 2)
            self.assertAlmostEqual(same["kwh"], 20.0)


if __name__ == "__main__":
    unittest.main()
