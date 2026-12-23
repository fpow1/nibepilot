"""v1.9.58 (Del L): accurate compressor starts, full-day report thresholds,
measured energy with optional separate heat pump meter, and expandable decision log."""

from __future__ import annotations

import asyncio
import csv
import io
import sqlite3
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "nibepilot"))

from backend import weekly_report  # noqa: E402
from backend.engine.explain import explain_cycle_split  # noqa: E402
from backend.ha_client import HomeAssistantClient  # noqa: E402
from backend.history_store import HistoryStore  # noqa: E402
from backend.main import NibePilotApp, route_request  # noqa: E402

TZ = "Europe/Stockholm"


def _ts(y: int, m: int, d: int, h: int = 0, mi: int = 0) -> float:
    return datetime(y, m, d, h, mi, tzinfo=ZoneInfo(TZ)).timestamp()


class TestL2StartsAndCoverage(unittest.TestCase):
    def test_single_sample_day_has_zero_starts_and_not_full_day(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            hs = HistoryStore(data_dir=d)
            t0 = _ts(2026, 12, 10, 12, 0)
            with hs._conn_ctx() as conn:
                conn.execute(
                    "INSERT INTO telemetry (ts, compressor_freq, priority_mode, cpr_start) VALUES (?, 50.0, 'HEAT', 1)",
                    (t0,),
                )
                conn.commit()
            hs.rollup_daily_summaries(tz_name=TZ, days_back=0)
            with hs._conn_ctx() as conn:
                row = dict(conn.execute("SELECT * FROM daily_summary WHERE day = '2026-12-10'").fetchone())
            self.assertEqual(row["compressor_starts"], 0)
            self.assertLess(row["covered_hours"], 1.0)
            self.assertFalse(weekly_report.is_full_day(row))

    def test_run_23_to_01_counts_exactly_one_start_including_dst_and_cutoff(self) -> None:
        # 2026-10-24 -> 2026-10-25 (DST fallback in Europe/Stockholm)
        with tempfile.TemporaryDirectory() as d:
            hs = HistoryStore(data_dir=d)
            t_start = _ts(2026, 10, 24, 22, 30)
            t_end = _ts(2026, 10, 25, 2, 0)
            rows = []
            t = t_start
            while t <= t_end:
                running = _ts(2026, 10, 24, 23, 0) <= t <= _ts(2026, 10, 25, 1, 0)
                cpr_start = 1 if abs(t - _ts(2026, 10, 24, 23, 0)) < 1 else 0
                rows.append((t, 50.0 if running else 0.0, "HEAT" if running else "standby", cpr_start))
                t += 600.0  # 10 min steps
            with hs._conn_ctx() as conn:
                conn.executemany(
                    "INSERT INTO telemetry (ts, compressor_freq, priority_mode, cpr_start) VALUES (?, ?, ?, ?)",
                    rows,
                )
                conn.commit()
            hs.rollup_daily_summaries(tz_name=TZ, days_back=0)
            with hs._conn_ctx() as conn:
                d1 = dict(conn.execute("SELECT * FROM daily_summary WHERE day = '2026-10-24'").fetchone())
                d2 = dict(conn.execute("SELECT * FROM daily_summary WHERE day = '2026-10-25'").fetchone())
            self.assertEqual(d1["compressor_starts"], 1)
            self.assertEqual(d2["compressor_starts"], 0)

        # Also test mid-day gap >30 min and rolling up only after midnight cutoff (days_back)
        with tempfile.TemporaryDirectory() as d:
            hs = HistoryStore(data_dir=d)
            now = time.time()
            # Build 2 full days ending right before now using 10-min intervals, with a running state crossing cutoff
            cutoff_ts = now - 1 * 86400.0
            pts = [
                (cutoff_ts - 600.0, 50.0, "HEAT", 0),   # just before cutoff, already running
                (cutoff_ts + 60.0, 50.0, "HEAT", 1),    # after cutoff, still running (must NOT count start even if cpr_start=1!)
                (cutoff_ts + 3600.0, 0.0, "standby", 0),  # gap > 30 min then off
                (cutoff_ts + 7200.0, 50.0, "HEAT", 1),  # gap > 30 min then on (must NOT count start!)
                (cutoff_ts + 7800.0, 0.0, "standby", 0),
                (cutoff_ts + 8400.0, 50.0, "HEAT", 0),  # 10 min gap after off -> real start = 1!
            ]
            with hs._conn_ctx() as conn:
                conn.executemany(
                    "INSERT INTO telemetry (ts, compressor_freq, priority_mode, cpr_start) VALUES (?, ?, ?, ?)",
                    pts,
                )
                conn.commit()
            hs.rollup_daily_summaries(tz_name=TZ, days_back=1)
            with hs._conn_ctx() as conn:
                total = conn.execute("SELECT SUM(compressor_starts) AS s FROM daily_summary").fetchone()["s"]
            self.assertEqual(total, 1)


class TestL3L4Report(unittest.TestCase):
    def test_month_with_2_full_days_skips_auto_send_and_marks_done(self) -> None:
        class FakeHA:
            is_connected_to_ha = True
            sent = []

            async def create_notification(self, title, message, notification_id):
                self.sent.append((title, notification_id))
                return True

        with tempfile.TemporaryDirectory() as d:
            app = NibePilotApp(data_dir=d)
            app.config_store.update({"location": {"time_zone": TZ}, "report_frequency": "monthly", "language": "sv"})
            with app.history_store._conn_ctx() as conn:
                conn.execute("DELETE FROM daily_summary")
                for day in (10, 11):
                    conn.execute(
                        "INSERT INTO daily_summary (day, samples, covered_hours, outdoor_avg) VALUES (?, 1440, 24.0, 1.0)",
                        (f"2026-11-{day:02d}",),
                    )
                conn.execute(
                    "INSERT INTO daily_summary (day, samples, covered_hours, outdoor_avg) VALUES ('2026-11-12', 1, 0.02, 1.0)"
                )
                conn.commit()
            fake = FakeHA()
            app.ha = fake
            now = _ts(2026, 12, 1, 9, 0)
            res = asyncio.run(app.maybe_send_weekly_report(now))
            self.assertIsNotNone(res)
            self.assertFalse(res["sent"])
            self.assertTrue(res["insufficient_data"])
            self.assertEqual(fake.sent, [])
            self.assertEqual(app.config_store.get()["weekly_report_last_week"], "2026-11")
            self.assertIn("För lite data för november 2026. Det finns 2 hela dygn, och det behövs minst 7.", res["message"])
            # Not retried next cycle
            self.assertIsNone(asyncio.run(app.maybe_send_weekly_report(now + 3600)))
            # Manual send route refuses with 409
            raw = asyncio.run(route_request(app, "POST", "/api/weekly_report/send", {}, b"{}"))
            self.assertIn(b"409", raw.split(b"\r\n", 1)[0])

    def test_prior_data_with_zero_rows_keeps_connection_warning(self) -> None:
        cfg = {"location": {"time_zone": TZ}, "report_frequency": "monthly", "language": "sv"}
        rep = weekly_report.build_report([], {}, cfg, _ts(2026, 12, 2, 9), freq="monthly", has_prior_data=True)
        self.assertFalse(rep["insufficient_data"])
        self.assertTrue(rep["can_send"])
        self.assertIn("Ingen mätdata", rep["message"])

    def test_weekly_4_vs_5_days_and_next_report_year_boundary(self) -> None:
        cfg_sv = {"location": {"time_zone": TZ}, "report_frequency": "weekly", "language": "sv"}
        rows_4 = [
            {"day": f"2026-12-0{d}", "samples": 1440, "covered_hours": 24.0, "outdoor_avg": 0.0}
            for d in range(1, 5)
        ] + [{"day": "2026-12-05", "samples": 600, "covered_hours": 10.0, "outdoor_avg": 0.0}]
        rep_4 = weekly_report.build_report(rows_4, {}, cfg_sv, _ts(2026, 12, 12, 10))
        self.assertTrue(rep_4["insufficient_data"])
        self.assertEqual(rep_4["full_days"], 4)

        rows_5 = rows_4 + [{"day": "2026-12-06", "samples": 1300, "covered_hours": 21.5, "outdoor_avg": 0.0}]
        rep_5 = weekly_report.build_report(rows_5, {}, cfg_sv, _ts(2026, 12, 12, 10))
        self.assertFalse(rep_5["insufficient_data"])
        self.assertEqual(rep_5["full_days"], 5)

        # Year boundary: weekly during ISO week 53 (2026-12-29)
        txt_w53 = weekly_report.next_report_text(
            [{"day": "2026-12-28", "covered_hours": 24.0}], cfg_sv, _ts(2026, 12, 29, 10), "weekly"
        )
        self.assertIn("vecka 53", txt_w53)
        self.assertIn("måndag 4 januari", txt_w53)
        self.assertIn("1 helt dygn", txt_w53)

        # Year boundary: monthly in December -> sent 1 January
        cfg_m = {**cfg_sv, "report_frequency": "monthly"}
        dec_rows = [{"day": f"2026-12-{d:02d}", "covered_hours": 24.0} for d in range(1, 24)]
        txt_dec = weekly_report.next_report_text(dec_rows, cfg_m, _ts(2026, 12, 23, 10), "monthly")
        self.assertEqual(txt_dec, "Nästa rapport: december, skickas 1 januari kl. 08. Hittills 23 hela dygn.")

        # Off -> empty
        self.assertEqual(weekly_report.next_report_text(dec_rows, {**cfg_m, "report_frequency": "off"}, _ts(2026, 12, 23, 10)), "")

    def test_energy_missing_partial_full_other_heat_and_price_near_zero(self) -> None:
        cfg = {"location": {"time_zone": TZ}, "report_frequency": "monthly", "language": "sv", "operation_mode": "active"}
        nov_rows = [
            {"day": f"2026-11-{d:02d}", "covered_hours": 24.0, "outdoor_avg": 2.4, "outdoor_min": -1.0,
             "pump_kwh": 11.9, "heating_hours": 8.0, "hotwater_hours": 1.0, "compressor_starts": 4}
            for d in range(1, 31)
        ]
        dec_base = [
            {"day": f"2026-12-{d:02d}", "covered_hours": 24.0, "outdoor_avg": -1.2, "outdoor_min": -9.8,
             "indoor_avg": 21.1, "heating_hours": 8.0, "hotwater_hours": 1.0, "compressor_starts": 5,
             "heater_hours": 0.0, "price_avg": 1.00, "price_run_avg": 0.996, "brine_in_min": 3.1,
             "house_kwh": 30.0, "house_cost_sek": 40.0}
            for d in range(1, 32)
        ]
        # 1. Missing pump meter
        r_miss = weekly_report.build_report(dec_base, {}, cfg, _ts(2027, 1, 1, 10), freq="monthly")
        self.assertIn("Pumpens el mäts inte.", r_miss["message"])
        self.assertIn("ungefär samma som snittpriset", r_miss["message"])
        self.assertNotIn("0\u00a0% lägre", r_miss["message"])
        self.assertNotIn("2026-12-01", r_miss["message"])
        self.assertIn("1–31 december", r_miss["message"])
        # House total must be the last bullet line
        self.assertTrue(r_miss["message"].splitlines()[-1].startswith("- Husets totala el:"))
        # Decision log missing -> no "0 beslut" or "0 gånger"
        self.assertNotIn("NibePilot ändrade", r_miss["message"])

        # 2. Partial pump meter (15 of 31 days) + other_heat only on 10 days -> NO "Tillsammans"
        dec_part = [
            {**r, "pump_kwh": 10.0 if i < 15 else None, "pump_cost_sek": 12.0 if i < 15 else None,
             "other_heat_kwh": 5.0 if i < 10 else None}
            for i, r in enumerate(dec_base)
        ]
        r_part = weekly_report.build_report(dec_part, {}, cfg, _ts(2027, 1, 1, 10), freq="monthly")
        self.assertIn("uppmätt 15 av 31 dygn", r_part["message"])
        self.assertIn("10,0\u00a0kWh per dygn", r_part["message"])
        self.assertIn("luftvärmepumpen", r_part["message"])
        self.assertNotIn("Tillsammans", r_part["message"])

        # 3. Full period with both meters on exact same days + valid previous month comparison + decision log coverage
        dec_full = [
            {**r, "pump_kwh": 13.3, "pump_cost_sek": 17.4, "other_heat_kwh": 6.7}
            for r in dec_base
        ]
        r_full = weekly_report.build_report(
            nov_rows + dec_full,
            {"control": 74},
            {**cfg, "other_heat_name": "LLVP i garaget"},
            _ts(2027, 1, 1, 10),
            freq="monthly",
            decision_log_earliest_ts=_ts(2026, 11, 30),
        )
        self.assertIn("Tillsammans:", r_full["message"])
        self.assertIn("LLVP i garaget", r_full["message"])
        self.assertIn("Förra månaden 11,9\u00a0kWh per dygn vid 2,4\u00a0°C ute.", r_full["message"])
        self.assertNotIn("sparat", r_full["message"].lower())
        self.assertIn("74 gånger", r_full["message"])


class TestL5SeparateMeter(unittest.TestCase):
    def test_nibe_pump_power_and_kwh_unchanged_with_other_heat_meter(self) -> None:
        ha = HomeAssistantClient()
        states = [
            {"entity_id": "sensor.nibe_power", "state": "2000", "attributes": {"unit_of_measurement": "W", "device_class": "power"}},
            {"entity_id": "sensor.llvp_power", "state": "1500", "attributes": {"unit_of_measurement": "W", "device_class": "power"}},
        ]
        ha._last_states_cache = {s["entity_id"]: s for s in states}
        cfg_base = {"pump_profile": {"model_id": "f1245", "connection_type": "nibegw", "pump_type": "ground"}, "entities": {"pump_power_sensor": "sensor.nibe_power"}}
        cfg_other = {**cfg_base, "entities": {**cfg_base["entities"], "other_heat_power_sensor": "sensor.llvp_power"}}

        async def fake_http(method, path, payload=None, timeout=8.0):
            eid = path.rsplit("/", 1)[-1]
            return ha._last_states_cache[eid]

        ha.token = "tok"
        ha.base_url = "http://mock/api"
        ha._http = fake_http  # type: ignore[method-assign]

        async def _run():
            tel1, _ = await ha.read_telemetry(cfg_base)
            tel2, _ = await ha.read_telemetry(cfg_other)
            return tel1, tel2

        tel1, tel2 = asyncio.run(_run())
        self.assertEqual(tel1["pump_power_kw"], 2.0)
        self.assertEqual(tel2["pump_power_kw"], 2.0)
        self.assertIsNone(tel1["other_heat_power_kw"])
        self.assertEqual(tel2["other_heat_power_kw"], 1.5)

        with tempfile.TemporaryDirectory() as d:
            hs = HistoryStore(data_dir=d)
            t0 = _ts(2026, 12, 20, 12, 0)
            with hs._conn_ctx() as conn:
                conn.executemany(
                    "INSERT INTO telemetry (ts, pump_power_kw, other_heat_power_kw, price, compressor_freq, priority_mode) VALUES (?, ?, ?, ?, ?, ?)",
                    [
                        (t0, 2.0, 1.5, 1.0, 50.0, "HEAT"),
                        (t0 + 1800.0, 2.0, 1.5, 1.0, 50.0, "HEAT"),
                    ],
                )
                conn.commit()
            hs.rollup_daily_summaries(tz_name=TZ, days_back=0)
            with hs._conn_ctx() as conn:
                row = dict(conn.execute("SELECT * FROM daily_summary WHERE day = '2026-12-20'").fetchone())
            self.assertAlmostEqual(row["pump_kwh"], 1.03, delta=0.05)
            self.assertAlmostEqual(row["other_heat_kwh"], 0.77, delta=0.05)
            self.assertAlmostEqual(row["other_heat_cost_sek"], 0.77, delta=0.05)


class TestL6DecisionLogAndMigration(unittest.TestCase):
    def test_always_log_duplicate_writes_csv_columns_and_no_codes(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            app = NibePilotApp(data_dir=d)
            app.history_store.clear_logs()
            app.history_store.log_decision(
                "active", "control", "Ändrade kurvan från 0 till +1.", "Changed the curve from 0 to +1.",
                details_sv="Ute 4,0 °C", details_en="Outdoor 4.0 °C", always_log=True,
            )
            app.history_store.log_decision(
                "active", "control", "Ändrade kurvan från 0 till +1.", "Changed the curve from 0 to +1.",
                details_sv="Ute 3,9 °C", details_en="Outdoor 3.9 °C", always_log=True,
            )
            logs = app.history_store.get_logs(limit=10)
            self.assertEqual(len(logs), 2)
            self.assertEqual(logs[0]["details_sv"], "Ute 3,9 °C")
            self.assertEqual(logs[1]["details_sv"], "Ute 4,0 °C")

            # CSV export carries 8 columns including details_sv and details_en
            raw = asyncio.run(route_request(app, "GET", "/api/export/decisions.csv", {"hours": ["24"]}, b""))
            body = raw.split(b"\r\n\r\n", 1)[1].decode("utf-8")
            parsed = list(csv.reader(io.StringIO(body.lstrip("\ufeff"))))
            self.assertEqual(parsed[0][-2:], ["details_sv", "details_en"])
            self.assertEqual(parsed[1][-2:], ["Ute 4,0 °C", "Outdoor 4.0 °C"])

            # Diagnostics JSON carries details
            diag_logs = app.build_diagnostics()["logs"]
            self.assertEqual(diag_logs[0]["details_en"], "Outdoor 3.9 °C")

            # explain_cycle_split puts hotwater in details when HW did not change, and no raw codes
            ev = {
                "timestamp": _ts(2026, 12, 23, 12, 0),
                "combined": {"offset_s1": 1.0, "base_offset_s1": 1.0, "effective_offset_step_s1": 1.0},
                "hotwater": {"enabled": True, "controllable": True, "demand_mode": "normal", "reason_key": "price", "reason_args": {"hw_level": "NORMAL", "mode": "normal"}},
                "price": {"current_price": 1.0, "heat_level": "NORMAL", "hw_level": "NORMAL"},
            }
            tel = {"outdoor_temp": 4.0, "supply_temp_s1": 34.0, "degree_minutes": -40, "hotwater_top": 52.0, "current_offset_s1": 0.0}
            msg_sv, msg_en, det_sv, det_en = explain_cycle_split("active", tel, ev, actions=[{"target": "number.offset_47011", "value": "1", "key": "curve_offset_s1"}])
            self.assertNotIn("NORMAL", msg_sv + msg_en + det_sv + det_en)
            self.assertNotIn("Varmvatten", msg_sv)
            self.assertIn("Varmvatten", det_sv)

            # Display cleanup for legacy rows in diagnostics_view.js
            diag_js = (ROOT / "nibepilot/frontend/js/diagnostics_view.js").read_text(encoding="utf-8")
            self.assertIn("VERY_CHEAP|CHEAP|NORMAL|EXPENSIVE|VERY_EXPENSIVE", diag_js)
            self.assertIn("data-log-id", diag_js)

    def test_upgrade_1955_database_preserves_all_rows(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            db_path = Path(d) / "nibepilot.db"
            conn = sqlite3.connect(str(db_path))
            conn.executescript(
                """
                CREATE TABLE telemetry (
                    ts REAL PRIMARY KEY, outdoor_temp REAL, indoor_temp_s1 REAL,
                    supply_temp_s1 REAL, calc_supply_s1 REAL, return_temp REAL,
                    brine_in REAL, brine_out REAL, brine_in_2 REAL, brine_out_2 REAL,
                    hotwater_top REAL, degree_minutes REAL, compressor_freq REAL,
                    heater_power REAL, pump_power_kw REAL, house_power_kw REAL,
                    priority_mode TEXT, offset_s1 REAL, price REAL, cpr_start INTEGER DEFAULT 0
                );
                CREATE TABLE daily_summary (
                    day TEXT PRIMARY KEY, samples INTEGER DEFAULT 0,
                    outdoor_avg REAL, outdoor_min REAL, outdoor_max REAL, indoor_avg REAL,
                    brine_in_avg REAL, brine_in_min REAL, brine_out_avg REAL, brine_out_min REAL,
                    brine_in_2_avg REAL, brine_in_2_min REAL, brine_out_2_avg REAL, brine_out_2_min REAL,
                    kb_dt_avg REAL, vb_dt_avg REAL, supply_avg REAL,
                    heating_hours REAL DEFAULT 0.0, hotwater_hours REAL DEFAULT 0.0,
                    heater_hours REAL DEFAULT 0.0, compressor_starts INTEGER DEFAULT 0,
                    price_avg REAL, price_run_avg REAL, pump_kwh REAL, pump_cost_sek REAL,
                    heater_kwh REAL, heater_cost_sek REAL, house_kwh REAL, house_cost_sek REAL,
                    has_gaps INTEGER DEFAULT 0, updated_ts REAL
                );
                CREATE TABLE decision_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL, mode TEXT NOT NULL, category TEXT NOT NULL,
                    msg_sv TEXT NOT NULL, msg_en TEXT NOT NULL
                );
                INSERT INTO daily_summary (day, samples, outdoor_avg, pump_kwh) VALUES ('2026-11-15', 1440, 2.5, 14.2);
                INSERT INTO decision_log (ts, mode, category, msg_sv, msg_en) VALUES (1794700000, 'active', 'price', 'Normal (NORMAL)', 'Normal (NORMAL)');
                """
            )
            conn.commit()
            conn.close()

            hs = HistoryStore(data_dir=d)
            with hs._conn_ctx() as conn2:
                d_row = dict(conn2.execute("SELECT * FROM daily_summary WHERE day = '2026-11-15'").fetchone())
                l_row = dict(conn2.execute("SELECT * FROM decision_log").fetchone())
                t_cols = {r["name"] for r in conn2.execute("PRAGMA table_info(telemetry)").fetchall()}
            self.assertEqual(d_row["pump_kwh"], 14.2)
            self.assertIn("covered_hours", d_row)
            self.assertIn("other_heat_kwh", d_row)
            self.assertEqual(l_row["msg_sv"], "Normal (NORMAL)")
            self.assertEqual(l_row["details_sv"], "")
            self.assertIn("other_heat_power_kw", t_cols)


class TestPr101ReviewFixes(unittest.TestCase):
    def test_per_day_averages_use_only_full_days_and_starts_ignore_partial(self) -> None:
        cfg = {"location": {"time_zone": TZ}, "report_frequency": "weekly", "language": "sv", "operation_mode": "active"}
        # Previous week (2026-11-23..29): 5 full days at 12.0 kWh, outdoor 2.0; 2 partial days (3h, 1.5 kWh, outdoor -10.0)
        prev_week = [
            {"day": f"2026-11-{d:02d}", "covered_hours": 24.0, "outdoor_avg": 2.0,
             "pump_kwh": 12.0, "other_heat_kwh": 6.0, "heating_hours": 8.0, "hotwater_hours": 1.0, "compressor_starts": 5}
            for d in range(23, 28)
        ] + [
            {"day": f"2026-11-{d:02d}", "covered_hours": 3.0, "outdoor_avg": -10.0,
             "pump_kwh": 1.5, "other_heat_kwh": 0.5, "heating_hours": 1.0, "hotwater_hours": 0.0, "compressor_starts": 20}
            for d in range(28, 30)
        ]
        # Current week (2026-11-30..12-06): 5 full days at 12.0 kWh, 2 partial days (3h, 1.5 kWh, 25 starts each)
        cur_week = [
            {"day": "2026-11-30", "covered_hours": 24.0, "outdoor_avg": 0.0,
             "pump_kwh": 12.0, "other_heat_kwh": 6.0, "heating_hours": 8.0, "hotwater_hours": 1.0, "compressor_starts": 5}
        ] + [
            {"day": f"2026-12-{d:02d}", "covered_hours": 24.0, "outdoor_avg": 0.0,
             "pump_kwh": 12.0, "other_heat_kwh": 6.0, "heating_hours": 8.0, "hotwater_hours": 1.0, "compressor_starts": 5}
            for d in range(1, 5)
        ] + [
            {"day": f"2026-12-{d:02d}", "covered_hours": 3.0, "outdoor_avg": -8.0,
             "pump_kwh": 1.5, "other_heat_kwh": 0.5, "heating_hours": 1.0, "hotwater_hours": 0.0, "compressor_starts": 25}
            for d in range(5, 7)
        ]
        rep = weekly_report.build_report(prev_week + cur_week, {}, cfg, _ts(2026, 12, 12, 10))
        msg = rep["message"]
        self.assertIn("63,0\u00a0kWh** (12,0\u00a0kWh per dygn)", msg)
        self.assertNotIn("9,0\u00a0kWh per dygn", msg)
        self.assertIn("31,0\u00a0kWh (6,0\u00a0kWh per dygn)", msg)
        self.assertIn("Förra veckan 12,0\u00a0kWh per dygn vid 2,0\u00a0°C ute.", msg)
        # Starts per day uses only full days: (5*5)/5 = 5, NOT (25+50)/5 = 15
        self.assertIn("5 starter per dygn", msg)
        self.assertNotIn("15 starter per dygn", msg)

        # Partial pump measurement on 3 of 5 full days (+ 2 incomplete days)
        part = [
            {**r, "pump_kwh": r["pump_kwh"] if i < 3 or r["covered_hours"] < 20 else None}
            for i, r in enumerate(cur_week)
        ]
        r_part = weekly_report.build_report(prev_week + part, {}, cfg, _ts(2026, 12, 12, 10))
        self.assertIn("uppmätt 3 av 5 dygn, 12,0\u00a0kWh per dygn", r_part["message"])

        # Only incomplete days have pump_kwh -> sum only, no per-day avg, no prev comparison
        only_partial = [
            {**r, "pump_kwh": None if r["covered_hours"] >= 20 else r["pump_kwh"]}
            for r in cur_week
        ]
        r_only = weekly_report.build_report(prev_week + only_partial, {}, cfg, _ts(2026, 12, 12, 10))
        self.assertIn("- **El till värmepumpen: 3,0\u00a0kWh**\n", r_only["message"])
        self.assertNotIn("Förra veckan", r_only["message"])

    def test_simulation_decision_count_and_zero_omitted(self) -> None:
        cfg = {"location": {"time_zone": TZ}, "report_frequency": "weekly", "language": "sv", "operation_mode": "simulation"}
        rows = [
            {"day": f"2026-12-0{d}", "covered_hours": 24.0, "outdoor_avg": 0.0, "heating_hours": 8.0, "hotwater_hours": 1.0, "compressor_starts": 5}
            for d in range(1, 6)
        ]
        r_90 = weekly_report.build_report(
            rows, {"simulation": 90, "control": 0, "manual": 0}, cfg, _ts(2026, 12, 12, 10),
            decision_log_earliest_ts=_ts(2026, 11, 29),
        )
        self.assertIn("90 simulerade beslut", r_90["message"])

        r_0 = weekly_report.build_report(
            rows, {"simulation": 0, "control": 5}, cfg, _ts(2026, 12, 12, 10),
            decision_log_earliest_ts=_ts(2026, 11, 29),
        )
        self.assertNotIn("simulerade beslut", r_0["message"])
        self.assertNotIn("0 simulerade", r_0["message"])

    def test_monthly_report_on_jan_31_loads_full_november(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            app = NibePilotApp(data_dir=d)
            app.config_store.update({"location": {"time_zone": TZ}, "report_frequency": "monthly", "language": "sv"})
            with app.history_store._conn_ctx() as conn:
                conn.execute("DELETE FROM daily_summary")
                for day in range(1, 31):
                    conn.execute(
                        "INSERT INTO daily_summary (day, samples, covered_hours, outdoor_avg, pump_kwh) VALUES (?, 1440, 24.0, 2.0, 16.3)",
                        (f"2026-11-{day:02d}",),
                    )
                for day in range(1, 32):
                    conn.execute(
                        "INSERT INTO daily_summary (day, samples, covered_hours, outdoor_avg, pump_kwh) VALUES (?, 1440, 24.0, -1.0, 18.0)",
                        (f"2026-12-{day:02d}",),
                    )
                conn.commit()
            # Monkeypatch time.time to 2027-01-31 so get_daily_history(days=...) cuts off from Jan 31!
            orig_time = time.time
            jan31 = _ts(2027, 1, 31, 12, 0)
            try:
                import backend.history_store as hs_mod
                hs_mod.time.time = lambda: jan31  # type: ignore[assignment]
                rep = app.build_weekly_report(now_ts=jan31, freq="monthly")
            finally:
                import backend.history_store as hs_mod
                hs_mod.time.time = orig_time  # type: ignore[assignment]
            self.assertIn("Förra månaden 16,3\u00a0kWh per dygn vid 2,0\u00a0°C ute.", rep["message"])

    def test_always_log_on_partial_write_lux_and_restore(self) -> None:
        main_src = (ROOT / "nibepilot/backend/main.py").read_text(encoding="utf-8")
        for needle in (
            '"Delvis skrivning — en eller flera skrivningar misslyckades, försöker igen nästa cykel."',
            '"Manuell Tillfällig Lyx (Extra varmvatten) aktiverad."',
            'f"Failsafe: återställde pumpen vid lägesbyte ({detail}){snap_note_sv}."',
            'f"Failsafe vid omstart/uppdatering: återställde pumpen ({detail})."',
            'app.history_store.log_decision(new_mode, "safety", msg_sv, msg_en, always_log=True)',
        ):
            idx = main_src.find(needle)
            self.assertNotEqual(idx, -1, f"Missing log site: {needle}")
            if "always_log=True" not in needle:
                snippet = main_src[idx:idx + 350]
                self.assertIn("always_log=True", snippet, f"Missing always_log=True near: {needle}")

    def test_singular_full_day_and_morning_next_report(self) -> None:
        cfg_sv = {"location": {"time_zone": TZ}, "report_frequency": "weekly", "language": "sv"}
        cfg_en = {**cfg_sv, "language": "en"}
        rep_sv = weekly_report.build_report([{"day": "2026-12-01", "covered_hours": 24.0}], {}, cfg_sv, _ts(2026, 12, 12, 10))
        rep_en = weekly_report.build_report([{"day": "2026-12-01", "covered_hours": 24.0}], {}, cfg_en, _ts(2026, 12, 12, 10))
        self.assertIn("Det finns 1 helt dygn,", rep_sv["message"])
        self.assertIn("There is 1 full day,", rep_en["message"])

        # Monday 07:00 before W50 has been sent -> shows W50 due today, Monday 14 Dec at 08:00
        w50_rows = [{"day": f"2026-12-{d:02d}", "covered_hours": 24.0} for d in range(7, 14)]
        txt_mon_before = weekly_report.next_report_text(w50_rows, {**cfg_sv, "weekly_report_last_week": "2026-W49"}, _ts(2026, 12, 14, 7, 0), "weekly")
        self.assertEqual(txt_mon_before, "Nästa rapport: vecka 50, skickas måndag 14 december kl. 08. Hittills 7 hela dygn.")
        # After W50 is marked sent -> advances to W51
        txt_mon_after = weekly_report.next_report_text(w50_rows, {**cfg_sv, "weekly_report_last_week": "2026-W50"}, _ts(2026, 12, 14, 9, 0), "weekly")
        self.assertEqual(txt_mon_after, "Nästa rapport: vecka 51, skickas måndag 21 december kl. 08. Hittills 0 hela dygn.")

        # 1st of month 07:00 before December has been sent -> shows December due today, 1 January
        cfg_m = {**cfg_sv, "report_frequency": "monthly", "weekly_report_last_week": "2026-11"}
        dec_rows = [{"day": f"2026-12-{d:02d}", "covered_hours": 24.0} for d in range(1, 32)]
        txt_1st_before = weekly_report.next_report_text(dec_rows, cfg_m, _ts(2027, 1, 1, 7, 0), "monthly")
        self.assertEqual(txt_1st_before, "Nästa rapport: december, skickas 1 januari kl. 08. Hittills 31 hela dygn.")
        # After December is marked sent -> advances to January
        txt_1st_after = weekly_report.next_report_text(dec_rows, {**cfg_m, "weekly_report_last_week": "2026-12"}, _ts(2027, 1, 1, 9, 0), "monthly")
        self.assertEqual(txt_1st_after, "Nästa rapport: januari, skickas 1 februari kl. 08. Hittills 0 hela dygn.")


if __name__ == "__main__":
    unittest.main()
