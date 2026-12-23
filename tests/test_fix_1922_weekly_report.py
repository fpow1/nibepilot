"""v1.9.22: weekly Home Assistant report."""
import asyncio
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend import weekly_report  # noqa: E402
from backend.main import NibePilotApp, route_request  # noqa: E402

TZ = "Europe/Stockholm"


def ts(y, m, d, h=12):
    return datetime(y, m, d, h, tzinfo=ZoneInfo(TZ)).timestamp()


class TestWeeklyReport(unittest.TestCase):
    def test_previous_week_and_due(self):
        key, first, last, _s, _e = weekly_report.previous_week(ts(2026, 12, 12), TZ)  # Saturday
        self.assertEqual((key, first, last), ("2026-W49", "2026-11-30", "2026-12-06"))
        # Monday before 08:00: not yet; after: due; once sent: not again.
        self.assertIsNone(weekly_report.is_due(ts(2026, 12, 14, 7), TZ, "2026-W49"))
        self.assertIsNone(weekly_report.is_due(ts(2026, 12, 14, 7), TZ, ""))
        self.assertEqual(weekly_report.is_due(ts(2026, 12, 14, 9), TZ, "2026-W49"), "2026-W50")
        self.assertIsNone(weekly_report.is_due(ts(2026, 12, 15, 9), TZ, "2026-W50"))

    def test_report_text_sv_en_and_empty(self):
        rows = [
            {"day": f"2026-12-0{d}", "samples": 1440, "covered_hours": 24.0, "outdoor_avg": -2.0, "outdoor_min": -6.0, "heating_hours": 12.0,
             "hotwater_hours": 2.0, "compressor_starts": 10, "pump_kwh": 20.0, "pump_cost_sek": 30.0,
             "price_avg": 1.0, "price_run_avg": 0.8, "brine_in_min": 1.5, "heater_hours": 0.0}
            for d in range(1, 7)
        ] + [{"day": "2026-11-30", "samples": 1440, "covered_hours": 24.0, "outdoor_avg": -1.0}, {"day": "2026-12-07", "outdoor_avg": 9.0}]
        cfg = {"location": {"time_zone": TZ}, "operation_mode": "active", "language": "sv"}
        rep = weekly_report.build_report(
            rows, {"control": 5, "safety": 1}, cfg, ts(2026, 12, 12),
            decision_log_earliest_ts=ts(2026, 11, 29),
        )
        self.assertEqual(rep["days"], 7)  # 2026-12-07 belongs to next week
        self.assertEqual(rep["title"], "NibePilot vecka 49")
        self.assertIn("120\u00a0kWh", rep["message"])
        self.assertIn("20\u00a0% lägre", rep["message"])
        self.assertIn("5 gånger, 1 säkerhetshändelser", rep["message"])
        self.assertIn("Elpatronen: 0\u00a0h", rep["message"])
        en = weekly_report.build_report(rows, {"simulation": 3}, {**cfg, "language": "en", "operation_mode": "simulation"}, ts(2026, 12, 12), decision_log_earliest_ts=ts(2026, 11, 29))
        self.assertIn("Simulation mode: 3 simulated decisions", en["message"])
        self.assertIn("120\u00a0kWh", en["message"])
        empty = weekly_report.build_report([], {}, cfg, ts(2026, 12, 12), has_prior_data=True)
        self.assertEqual(empty["days"], 0)
        self.assertIn("Ingen mätdata", empty["message"])

    def test_send_once_per_week_and_routes(self):
        class FakeHA:
            is_connected_to_ha = True
            sent = []

            async def create_notification(self, title, message, notification_id):
                self.sent.append((title, notification_id))
                return True

        with tempfile.TemporaryDirectory() as d:
            app = NibePilotApp(data_dir=d)
            app.config_store.update({"location": {"time_zone": TZ}})
            # Seed 7 full days in ISO week 2026-W50 (Dec 7-13) so the report meets the L3 threshold.
            with app.history_store._conn_ctx() as conn:
                for day in range(7, 14):
                    conn.execute(
                        "INSERT OR REPLACE INTO daily_summary (day, samples, covered_hours, outdoor_avg, heating_hours, hotwater_hours, compressor_starts) "
                        "VALUES (?, 1440, 24.0, 1.0, 8.0, 1.0, 10)",
                        (f"2026-12-{day:02d}",),
                    )
                conn.commit()
            real_ha = app.ha
            fake = FakeHA()
            app.ha = fake
            now = ts(2026, 12, 14, 9)
            self.assertIsNotNone(asyncio.run(app.maybe_send_weekly_report(now)))
            self.assertIsNone(asyncio.run(app.maybe_send_weekly_report(now + 3600)))
            self.assertEqual(fake.sent, [("NibePilot vecka 50", weekly_report.NOTIFICATION_ID)])
            self.assertEqual(app.config_store.get()["weekly_report_last_week"], "2026-W50")
            app.config_store.update({"report_frequency": "off", "weekly_report_last_week": ""})
            self.assertIsNone(asyncio.run(app.maybe_send_weekly_report(now)))

            app.ha = real_ha  # demo: preview works, send is refused
            raw = asyncio.run(route_request(app, "GET", "/api/weekly_report", {}, b""))
            self.assertIn(b"200 OK", raw.split(b"\r\n\r\n", 1)[0])
            self.assertIn("title", json.loads(raw.split(b"\r\n\r\n", 1)[1]))
            raw = asyncio.run(route_request(app, "POST", "/api/weekly_report/send", {}, b"{}"))
            self.assertIn(b"409", raw.split(b"\r\n", 1)[0])


class TestMonthlyReport(unittest.TestCase):
    def test_frequency_and_migration(self):
        self.assertEqual(weekly_report.report_frequency({}), "weekly")
        self.assertEqual(weekly_report.report_frequency({"weekly_report_enabled": False}), "off")
        self.assertEqual(weekly_report.report_frequency({"report_frequency": "monthly"}), "monthly")
        self.assertEqual(weekly_report.report_frequency({"report_frequency": "bogus"}), "weekly")
        with tempfile.TemporaryDirectory() as d:
            Path(d, "config.json").write_text(json.dumps({"weekly_report_enabled": False}))
            app = NibePilotApp(data_dir=d)
            cfg = app.config_store.get()
            self.assertEqual(cfg["report_frequency"], "off")
            self.assertNotIn("weekly_report_enabled", cfg)

    def test_previous_month_and_due(self):
        key, first, last, _s, _e = weekly_report.previous_month(ts(2026, 12, 12), TZ)
        self.assertEqual((key, first, last), ("2026-11", "2026-11-01", "2026-11-30"))
        key, first, last, _s, _e = weekly_report.previous_month(ts(2026, 1, 5), TZ)
        self.assertEqual((key, first, last), ("2025-12", "2025-12-01", "2025-12-31"))
        self.assertIsNone(weekly_report.is_due_period(ts(2027, 1, 1, 7), TZ, "", "monthly"))
        self.assertEqual(weekly_report.is_due_period(ts(2027, 1, 1, 9), TZ, "2026-11", "monthly"), "2026-12")
        self.assertIsNone(weekly_report.is_due_period(ts(2027, 1, 2, 9), TZ, "2026-12", "monthly"))
        self.assertIsNone(weekly_report.is_due_period(ts(2027, 1, 1, 9), TZ, "", "off"))
        self.assertEqual(weekly_report.is_due_period(ts(2026, 12, 14, 9), TZ, "2026-W49", "weekly"), "2026-W50")

    def test_monthly_title(self):
        rows = [{"day": f"2026-11-{d:02d}", "outdoor_avg": 1.0, "pump_kwh": 10.0} for d in range(1, 31)]
        cfg = {"location": {"time_zone": TZ}, "operation_mode": "active", "language": "sv"}
        rep = weekly_report.build_report(rows, {}, cfg, ts(2026, 12, 12), freq="monthly")
        self.assertEqual(rep["title"], "NibePilot november 2026")
        self.assertEqual(rep["days"], 30)
        en = weekly_report.build_report(rows, {}, {**cfg, "language": "en"}, ts(2026, 12, 12), freq="monthly")
        self.assertEqual(en["title"], "NibePilot November 2026")


if __name__ == "__main__":
    unittest.main()
