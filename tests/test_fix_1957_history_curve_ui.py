"""v1.9.57 (Del E-K): 2-week VV-AI chart, daily history clarity, period runtime stats,
uniform curve grid, hidden settings, recommendation colors, and price/offset tones."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "nibepilot"))

from backend.config_store import DEFAULT_CONFIG, ConfigStore  # noqa: E402
from backend.engine.advisor import evaluate_advisor  # noqa: E402
from backend.engine.vv_ai import VvAiEngine, iso_week_info  # noqa: E402
from backend.history_store import HistoryStore  # noqa: E402
from backend.main import NibePilotApp, route_request  # noqa: E402

TZ = "Europe/Stockholm"


class TestDelEVvAiTwoWeeks(unittest.TestCase):
    def test_one_week_omits_other_week_and_keeps_weekly_chart(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            eng = VvAiEngine(data_dir=d, seed_demo=False)
            ts = datetime(2026, 12, 23, 15, 0, tzinfo=ZoneInfo(TZ)).timestamp()
            hw_cfg = {
                "enabled": True,
                "vv_ai_cycle_weeks": 1,
                "vv_ai_learning_enabled": True,
                "vv_ai_use_price": False,
            }
            res = eng.build_plan_and_evaluate(hw_cfg, {"hotwater_charging": 50.0, "priority_mode": "heating"}, [], ts)
            self.assertNotIn("other_week", res)
            self.assertEqual(len(res["weekly_chart"]), 168)
            self.assertEqual(len(res["observed_168"]), 168)

    def test_two_weeks_returns_other_week_and_handles_53_week_year_boundary(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            eng = VvAiEngine(data_dir=d, seed_demo=False)
            eng.store["profile_even"][10] = 4.5
            eng.store["observed_even"][10] = True
            eng.store["profile_odd"][20] = 6.0
            eng.store["observed_odd"][20] = True
            # The store is seeded with today's wall-clock date; clear it so the
            # fixed test date does not trigger a daily decay (failed from 28 Dec).
            eng.store.setdefault("meta", {})["seen_today_key"] = None

            # Normal week (2026-12-23 = W52 even; prev week = W51 odd -> is_prev_week True)
            ts_w52 = datetime(2026, 12, 23, 15, 0, tzinfo=ZoneInfo(TZ)).timestamp()
            hw_cfg = {
                "enabled": True,
                "vv_ai_cycle_weeks": 2,
                "vv_ai_learning_enabled": True,
                "vv_ai_use_price": False,
            }
            res52 = eng.build_plan_and_evaluate(hw_cfg, {"hotwater_charging": 50.0, "priority_mode": "heating"}, [], ts_w52)
            self.assertEqual(res52["active_week_parity"], "even")
            self.assertIn("other_week", res52)
            ow52 = res52["other_week"]
            self.assertEqual(ow52["parity"], "odd")
            self.assertTrue(ow52["is_prev_week"])
            self.assertEqual(ow52["iso_week"], 51)
            self.assertEqual(ow52["profile_drop_c"][20], 6.0)
            self.assertTrue(ow52["observed"][20])

            # Year boundary (2027-01-06 = W1 odd; prev week = W53 odd -> same parity!
            # So even weeks fallback to W52 with is_prev_week=False)
            ts_w1 = datetime(2027, 1, 6, 15, 0, tzinfo=ZoneInfo(TZ)).timestamp()
            self.assertEqual(iso_week_info(ts_w1, TZ), (1, "odd"))
            res1 = eng.build_plan_and_evaluate(hw_cfg, {"hotwater_charging": 50.0, "priority_mode": "heating"}, [], ts_w1)
            self.assertEqual(res1["active_week_parity"], "odd")
            ow1 = res1["other_week"]
            self.assertEqual(ow1["parity"], "even")
            self.assertFalse(ow1["is_prev_week"])
            self.assertEqual(ow1["iso_week"], 52)
            self.assertEqual(ow1["profile_drop_c"][10], 4.5)
            self.assertTrue(ow1["observed"][10])


class TestDelFGDailyHistory(unittest.TestCase):
    def test_30_vs_90_days_with_25_and_60_days_and_missing_meter_is_none(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            hs = HistoryStore(data_dir=d)
            now_dt = datetime.now(ZoneInfo(TZ))
            with hs._conn_ctx() as conn:
                for i in range(25):
                    day = datetime.fromtimestamp(now_dt.timestamp() - i * 86400, tz=ZoneInfo(TZ)).strftime("%Y-%m-%d")
                    conn.execute(
                        "INSERT INTO daily_summary (day, samples, heating_hours, hotwater_hours, heater_hours, compressor_starts, pump_kwh) "
                        "VALUES (?, 1440, 10.0, 2.0, 0.0, 5, NULL)",
                        (day,),
                    )
                conn.commit()
            d30 = hs.get_daily_history(30, TZ)
            d90 = hs.get_daily_history(90, TZ)
            self.assertEqual(d30["summary"]["total_days"], 25)
            self.assertEqual(d90["summary"]["total_days"], 25)
            self.assertEqual(d30["summary"]["total_heating_hours"], d90["summary"]["total_heating_hours"])
            self.assertIsNone(d30["summary"]["total_pump_kwh"])

            # Add 35 older days (total 60) -> 30d != 90d
            with hs._conn_ctx() as conn:
                for i in range(25, 60):
                    day = datetime.fromtimestamp(now_dt.timestamp() - i * 86400, tz=ZoneInfo(TZ)).strftime("%Y-%m-%d")
                    conn.execute(
                        "INSERT INTO daily_summary (day, samples, heating_hours, hotwater_hours, heater_hours, compressor_starts, pump_kwh) "
                        "VALUES (?, 1440, 10.0, 2.0, 0.0, 5, 12.0)",
                        (day,),
                    )
                conn.commit()
            d30b = hs.get_daily_history(30, TZ)
            d90b = hs.get_daily_history(90, TZ)
            self.assertEqual(d30b["summary"]["total_days"], 30)
            self.assertEqual(d90b["summary"]["total_days"], 60)
            self.assertGreater(d90b["summary"]["total_heating_hours"], d30b["summary"]["total_heating_hours"])
            self.assertEqual(d90b["summary"]["total_pump_kwh"], 420.0)


class TestDelHRuntimePeriodStats(unittest.TestCase):
    def test_get_runtime_stats_24_matches_legacy_24h_and_handles_periods_and_gaps(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            hs = HistoryStore(data_dir=d)
            now_ts = 1_798_050_000.0
            with hs._conn_ctx() as conn:
                # 12h ago .. now: heating every minute; 30h .. 36h ago: more heating; 100h .. 105h ago: gap check
                t = now_ts - 12 * 3600
                while t <= now_ts:
                    conn.execute(
                        "INSERT INTO telemetry (ts, compressor_freq, priority_mode, heater_power, cpr_start) VALUES (?, 50.0, 'HEAT', 0.0, ?)",
                        (t, 1 if t == now_ts - 12 * 3600 else 0),
                    )
                    t += 600.0  # 10-min step (<= 1800s -> covered)
                # Older block: 36h ago .. 30h ago (6h)
                t2 = now_ts - 36 * 3600
                while t2 <= now_ts - 30 * 3600:
                    conn.execute(
                        "INSERT INTO telemetry (ts, compressor_freq, priority_mode, heater_power, cpr_start) VALUES (?, 50.0, 'Hot Water', 0.0, ?)",
                        (t2, 1 if t2 == now_ts - 36 * 3600 else 0),
                    )
                    t2 += 600.0
                conn.commit()

            st12 = hs.get_runtime_stats(12, now_ts=now_ts)
            st48 = hs.get_runtime_stats(48, now_ts=now_ts)
            st168 = hs.get_runtime_stats(168, now_ts=now_ts)
            self.assertAlmostEqual(st12["covered_hours"], 12.02, delta=0.1)
            self.assertAlmostEqual(st12["heating_hours_24h"], 12.0, delta=0.2)
            self.assertEqual(st12["hotwater_hours_24h"], 0.0)
            # 18h gap between 30h ago and 12h ago must NOT inflate covered_hours!
            self.assertAlmostEqual(st48["covered_hours"], 18.03, delta=0.2)
            self.assertAlmostEqual(st168["covered_hours"], 18.03, delta=0.2)
            self.assertGreater(st48["hotwater_hours_24h"], 5.5)

            # Check legacy key set unchanged on get_runtime_stats_24h
            legacy = hs.get_runtime_stats_24h()
            self.assertNotIn("hours", legacy)
            self.assertNotIn("covered_hours", legacy)
            self.assertIn("compressor_starts_24h", legacy)
            self.assertIn("heating_hours_24h", legacy)

    def test_api_history_and_state_return_period_stats(self) -> None:
        import asyncio

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as d:
                app = NibePilotApp(data_dir=d)
                app.config_store.update({"operation_mode": "simulation"})
                raw_h = await route_request(app, "GET", "/api/history", {"hours": ["12"]}, b"")
                data_h = json.loads(raw_h.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                self.assertEqual(data_h["period_stats"]["hours"], 12)
                self.assertIn("covered_hours", data_h["period_stats"])
                self.assertIn("stats_24h", data_h)

                raw_s = await route_request(app, "GET", "/api/state", {"hours": ["48"]}, b"")
                data_s = json.loads(raw_s.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                self.assertEqual(data_s["period_stats"]["hours"], 48)
                self.assertIn("stats_24h", data_s)

        asyncio.run(_run())


class TestDelIJKUiAndRecommendations(unittest.TestCase):
    def test_heater_guard_off_recommended_and_no_on_recommendations_remain(self) -> None:
        self.assertFalse(DEFAULT_CONFIG["safety"]["heater_guard_enabled"])
        i18n = (ROOT / "nibepilot/frontend/i18n.js").read_text(encoding="utf-8")
        self.assertIn('heater_guard_state_off: "Av · rekommenderas"', i18n)
        self.assertIn('heater_guard_state_off: "Off · recommended"', i18n)
        self.assertNotIn("model_balance_tip", i18n)
        self.assertNotIn("Låt alltid denna vara PÅ", i18n)
        self.assertNotIn("Always keep this ON", i18n)

        # Advisor aux_heater card recommends checking 47376, NOT enabling guard
        cfg = json.loads(json.dumps(DEFAULT_CONFIG))
        adv = evaluate_advisor(
            cfg,
            {"outdoor_temp": 4.0},
            {},
            [],
            {"heater_hours_24h": 2.0, "aux_heater_kwh_24h": 6.0, "heating_hours_24h": 10.0, "hotwater_hours_24h": 1.0},
        )
        aux_cards = [c for c in adv["cards"] if c["id"] == "aux_heater"]
        self.assertTrue(aux_cards)
        self.assertIn("47376", aux_cards[0]["body_sv"])
        self.assertNotIn("Slå på Smart Elpatronvakt", aux_cards[0]["body_sv"])
        self.assertNotIn("Enable Smart Auxiliary Heater Guard", aux_cards[0]["body_en"])

    def test_hidden_fields_preserved_when_saving_other_setting(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            store = ConfigStore(data_dir=d)
            store.update({
                "quick_modes": {"away_mode_enabled": False, "away_return_at": "2026-12-28T18:00", "away_curve_drop_k": 3.5},
                "indoor": {"enabled": True, "away_drop_c": 2.5},
                "safety": {"heater_guard_enabled": False, "heater_margin_dm": 150.0},
                "hotwater": {"vv_ai_use_price": False, "vv_ai_price_window_hours": 11},
            })
            # Save unrelated field (mimics collectPatchFromDom omitting hidden fields)
            store.update({"indoor": {"target_s1": 21.5}})
            reloaded = ConfigStore(data_dir=d).get()
            self.assertEqual(reloaded["quick_modes"]["away_return_at"], "2026-12-28T18:00")
            self.assertEqual(reloaded["quick_modes"]["away_curve_drop_k"], 3.5)
            self.assertEqual(reloaded["indoor"]["away_drop_c"], 2.5)
            self.assertEqual(reloaded["safety"]["heater_margin_dm"], 150.0)
            self.assertEqual(reloaded["hotwater"]["vv_ai_price_window_hours"], 11)

    def test_frontend_helpers_and_contrast_tokens(self) -> None:
        utils_js = (ROOT / "nibepilot/frontend/js/utils.js").read_text(encoding="utf-8")
        css = (ROOT / "nibepilot/frontend/styles.css").read_text(encoding="utf-8")
        diag_js = (ROOT / "nibepilot/frontend/js/diagnostics_view.js").read_text(encoding="utf-8")
        forms_js = (ROOT / "nibepilot/frontend/js/forms.js").read_text(encoding="utf-8")

        for sym in ("NP.RECOMMENDATIONS", "NP.getRecommendation", "NP.getPriceTone", "NP.getOffsetDisplay"):
            self.assertIn(sym, utils_js)
        self.assertIn("--green-text: #116932;", css)
        self.assertIn("--amber-text: #9a4a00;", css)
        self.assertIn("--red-text: #b91c1c;", css)
        self.assertIn(".curve-cq", css)
        self.assertIn("@container (max-width: 1019px)", css)
        self.assertIn(".quick-mode-btn.is-op-addheat", css)
        self.assertIn("Elpatron (kWh)", diag_js)
        self.assertIn("Värme / VV / Elpatron", diag_js)
        self.assertIn("Energi & elpris", diag_js)
        self.assertIn("Drifttid (Värme / VV)", diag_js)
        self.assertIn("data-adv-id=\"away_plan\"", forms_js)
        self.assertIn("c.hotwater.vv_ai_use_price", forms_js)
        self.assertNotIn("model_balance_tip", forms_js)


class TestPr100ReviewFixes(unittest.TestCase):
    def test_smart_price_adaption_status_tri_state(self) -> None:
        from backend.ha_client import HomeAssistantClient

        ha = HomeAssistantClient()
        # Disconnected or empty cache -> None (unknown)
        ha.token = ""
        ha.base_url = ""
        ha._last_states_cache = {"switch.smart_price_adaption": {"state": "off", "attributes": {}}}
        self.assertIsNone(ha.smart_price_adaption_status())

        ha.token = "tok"
        ha.base_url = "http://ha.local/api"
        ha._last_states_cache = {}
        self.assertIsNone(ha.smart_price_adaption_status())

        # Numeric price sensor only -> None
        ha._last_states_cache = {
            "sensor.smart_price_now": {"state": "1.25", "attributes": {"friendly_name": "Smart price"}},
        }
        self.assertIsNone(ha.smart_price_adaption_status())

        # Unavailable -> None
        ha._last_states_cache = {
            "switch.nibe_smart_price_adaption": {"state": "unavailable", "attributes": {}},
        }
        self.assertIsNone(ha.smart_price_adaption_status())

        # Explicit off / av -> False
        for off_val in ("off", "false", "0", "inactive", "inaktiv", "av"):
            ha._last_states_cache = {
                "switch.nibe_smart_price_adaption": {"state": off_val, "attributes": {"friendly_name": "Smart Price Adaption"}},
            }
            self.assertIs(ha.smart_price_adaption_status(), False, off_val)

        # Explicit on / på / active -> True (even when another matching entity is off)
        for on_val in ("on", "true", "1", "active", "aktiv", "på"):
            ha._last_states_cache = {
                "switch.smart_price_a": {"state": "off", "attributes": {}},
                "binary_sensor.smart_pris_aktiv": {"state": on_val, "attributes": {"friendly_name": "Smart prisanpassning"}},
            }
            self.assertIs(ha.smart_price_adaption_status(), True, on_val)

    def test_write_safety_state_exposes_smart_price_adaption(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            app = NibePilotApp(data_dir=d)
            app.ha.token = "tok"
            app.ha.base_url = "http://ha.local/api"
            app.ha._last_states_cache = {
                "switch.smart_price_adaption": {"state": "on", "attributes": {}},
            }
            ws = app._write_safety_state()
            self.assertIs(ws["smart_price_adaption"], True)

            app.ha._last_states_cache = {
                "switch.smart_price_adaption": {"state": "off", "attributes": {}},
            }
            ws_off = app._write_safety_state()
            self.assertIs(ws_off["smart_price_adaption"], False)

            app.ha.token = ""
            app.ha.base_url = ""
            ws_unk = app._write_safety_state()
            self.assertIsNone(ws_unk["smart_price_adaption"])

    def test_pr100_frontend_wiring_for_all_four_fixes(self) -> None:
        app_js = (ROOT / "nibepilot/frontend/app.js").read_text(encoding="utf-8")
        forms_js = (ROOT / "nibepilot/frontend/js/forms.js").read_text(encoding="utf-8")
        i18n_js = (ROOT / "nibepilot/frontend/i18n.js").read_text(encoding="utf-8")
        css = (ROOT / "nibepilot/frontend/styles.css").read_text(encoding="utf-8")

        # 1. toggleQuickMode preserves unsaved quick_modes draft fields
        self.assertIn("state.config.quick_modes[key] =", app_js)
        self.assertIn("state.savedConfigSnapshot.quick_modes = NP.deepClone(res.config.quick_modes);", app_js)

        # 2. away_plan auto-collapses on ON -> OFF and avoids polluting openAdvSections when active
        self.assertIn("NP.isAwayModeActive = function isAwayModeActive()", forms_js)
        self.assertIn("NP.hasUnsavedAwayBoxEdits = function hasUnsavedAwayBoxEdits()", forms_js)
        self.assertIn('if (det.dataset.advId === "away_plan" && NP.isAwayModeActive()) return;', forms_js)
        self.assertIn("state.openAdvSections.away_plan = false;", forms_js)
        self.assertIn("wasAway && !awayNow", app_js)

        # 3. Missing Del J recommendation pills wired for heat_stop_alert_enabled & myuplink_smart_price
        self.assertIn('"heat_stop_alert_enabled"', forms_js)
        self.assertIn("NP.renderMyuplinkSmartPriceRec = function renderMyuplinkSmartPriceRec()", forms_js)
        self.assertIn('id="muSmartPriceRec"', forms_js)
        self.assertIn('NP.getRecommendation("myuplink_smart_price", spVal, state.lang)', forms_js)
        self.assertIn("if (NP.renderMyuplinkSmartPriceRec) NP.renderMyuplinkSmartPriceRec();", app_js)
        self.assertIn('lbl_myuplink_smart_price: "Smart prisanpassning (myUplink)"', i18n_js)
        self.assertIn('lbl_myuplink_smart_price: "Smart Price Adaption (myUplink)"', i18n_js)
        self.assertIn(".rec-pill-green", css)
        self.assertIn(".rec-pill-amber", css)
        self.assertIn(".rec-pill-red", css)
        self.assertIn(".rec-pill-neutral", css)

        # 4. Spread / Avg gated on hasCurPrice and non-null avg_price
        self.assertIn("hasCurPrice &&", app_js)
        self.assertIn("pRes.avg_price !== null &&", app_js)


if __name__ == "__main__":
    unittest.main()
