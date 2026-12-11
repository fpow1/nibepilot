"""Regression tests for NibePilot v1.9.13 backend findings (P1/P2/P3/E2/E3/E4).

Every P1/P2 regression test here is written to FAIL on the v1.9.12 code
and PASS with the 1.9.13 fix (verified by running against the pre-fix
behaviour where noted). Tests for cost windows, previous-period
comparison and COP follow the 2026-12-11 additions from Freddie.
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
import stat
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

PROJECT_APP_DIR = Path(__file__).resolve().parent.parent / "nibepilot"
sys.path.insert(0, str(PROJECT_APP_DIR))

from backend.config_store import (  # noqa: E402
    DEFAULT_CONFIG,
    ConfigStore,
    _RANGE_RULES,
    _clear_stale_entity_mappings,
    _sanitize_loaded_config,
)
from backend.engine.advisor import evaluate_advisor  # noqa: E402
from backend.engine.controller import ControlEngine  # noqa: E402
from backend.entity_specs import (  # noqa: E402
    detect_myuplink_config_entities,
    resolve_mapping_profile,
    validate_write_target,
)
from backend.ha_client import HomeAssistantClient  # noqa: E402
from backend.history_store import HistoryStore  # noqa: E402
from backend.main import (  # noqa: E402
    HttpRequestError,
    NibePilotApp,
    _authorize_http_request,
    route_request,
)
from backend.providers.price_provider import PriceProvider  # noqa: E402
from backend.providers.weather_provider import WeatherProvider  # noqa: E402
from backend.tz_util import local_dt  # noqa: E402
import backend.pump_models as pump_models  # noqa: E402
from backend.pump_models import cop_available, pump_self_measures_consumption  # noqa: E402


def _today():
    return local_dt(time.time(), None).date()


def _day_str(back_days: int) -> str:
    return (_today() - timedelta(days=back_days)).strftime("%Y-%m-%d")


def _noon_ts() -> float:
    """Timestamp for local noon today (same local day for rollup tests)."""
    return datetime.now().astimezone().replace(hour=12, minute=0, second=0, microsecond=0).timestamp()


class _HistoryHelpers(unittest.TestCase):
    def _insert_daily(self, hs, back, **cols):
        day = _day_str(back)
        keys = ["day"] + list(cols.keys())
        vals = [day] + [cols[k] for k in cols]
        with hs._conn_ctx() as conn:
            conn.execute(
                f"INSERT OR REPLACE INTO daily_summary ({', '.join(keys)}) VALUES ({', '.join('?' * len(keys))})",
                vals,
            )
        hs._last_rollup_ts = time.time()

    def _insert_telemetry(self, hs, ts, **cols):
        base = {
            "outdoor_temp": 0.0, "indoor_temp_s1": 21.0, "supply_temp_s1": 35.0,
            "calc_supply_s1": 35.0, "return_temp": 30.0, "brine_in": 4.0,
            "brine_out": 1.0, "brine_in_2": None, "brine_out_2": None,
            "hotwater_top": 50.0, "degree_minutes": -100.0, "compressor_freq": 50.0,
            "heater_power": None, "pump_power_kw": None, "house_power_kw": None,
            "priority_mode": "heating", "offset_s1": 0.0, "price": None, "cpr_start": 0,
        }
        base.update(cols)
        keys = ["ts"] + list(base.keys())
        vals = [ts] + [base[k] for k in base]
        with hs._conn_ctx() as conn:
            conn.execute(
                f"INSERT INTO telemetry ({', '.join(keys)}) VALUES ({', '.join('?' * len(keys))})",
                vals,
            )


class TestKwhWindows(_HistoryHelpers):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.hs = HistoryStore(self.tmpdir.name)

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_heater_windows_exclude_missing_days(self):
        # 7d window: 5 days with data, 2 NULL -> sum of 5, never 0-counted.
        for back, val in ((0, 2.0), (1, 3.0), (2, None), (3, 1.5), (4, 0.5), (5, None), (6, 4.0)):
            self._insert_daily(self.hs, back, heater_kwh=val, heater_cost_sek=(val * 2.0 if val is not None else None))
        w = self.hs.get_kwh_windows("heater_kwh")
        self.assertEqual(w["7d"]["kwh"], 11.0)
        self.assertEqual(w["7d"]["days_measured"], 5)
        self.assertEqual(w["7d"]["days_total"], 7)
        self.assertFalse(w["7d"]["complete"])
        # The 365d window also covers those same 7 days.
        self.assertEqual(w["365d"]["kwh"], 11.0)
        self.assertEqual(w["365d"]["days_measured"], 5)
        # A store with no data at all -> kwh is None, not 0.
        hs_empty = HistoryStore(tempfile.mkdtemp())
        w_empty = hs_empty.get_kwh_windows("heater_kwh")
        self.assertIsNone(w_empty["7d"]["kwh"])
        self.assertEqual(w_empty["7d"]["days_measured"], 0)
        self.assertFalse(w_empty["7d"]["complete"])

    def test_windows_cost_full_price_data(self):
        for back in range(7):
            self._insert_daily(self.hs, back, heater_kwh=2.0, heater_cost_sek=5.0)
        w = self.hs.get_kwh_windows("heater_kwh")
        self.assertEqual(w["7d"]["cost_sek"], 35.0)
        self.assertTrue(w["7d"]["cost_complete"])

    def test_windows_cost_missing_price_data(self):
        # One measured day without a cost -> partial cost (sum of the
        # priced days), cost_complete False, but the kWh sum itself is
        # still reported (kWh without full kr, never invented).
        # P3-1 (review): all-or-nothing cost was replaced by partial
        # cost so the frontend's "kostnad delvis beräknad" branch is
        # reachable.
        for back in range(7):
            cost = 5.0 if back != 3 else None
            self._insert_daily(self.hs, back, heater_kwh=2.0, heater_cost_sek=cost)
        w = self.hs.get_kwh_windows("heater_kwh")
        self.assertEqual(w["7d"]["kwh"], 14.0)
        self.assertEqual(w["7d"]["cost_sek"], 30.0)
        self.assertFalse(w["7d"]["cost_complete"])

    def test_windows_cost_none_when_no_priced_days(self):
        # No measured day has a cost at all -> cost_sek None (never
        # a made-up price), cost_complete False.
        for back in range(7):
            self._insert_daily(self.hs, back, heater_kwh=2.0, heater_cost_sek=None)
        w = self.hs.get_kwh_windows("heater_kwh")
        self.assertEqual(w["7d"]["kwh"], 14.0)
        self.assertIsNone(w["7d"]["cost_sek"])
        self.assertFalse(w["7d"]["cost_complete"])

    def test_windows_prev_comparison_full_data(self):
        # Current 7d: 10 kWh/day, 20 kr/day. Previous 7d: 5 kWh/day, 8 kr/day.
        for back in range(7):
            self._insert_daily(self.hs, back, heater_kwh=10.0, heater_cost_sek=20.0)
        for back in range(7, 14):
            self._insert_daily(self.hs, back, heater_kwh=5.0, heater_cost_sek=8.0)
        w = self.hs.get_kwh_windows("heater_kwh")["7d"]
        self.assertEqual(w["prev_kwh"], 35.0)
        self.assertEqual(w["prev_cost_sek"], 56.0)
        self.assertTrue(w["prev_complete"])
        self.assertEqual(w["diff_kwh"], 35.0)
        self.assertEqual(w["diff_cost_sek"], 84.0)
        self.assertEqual(w["diff_pct"], 100.0)

    def test_windows_prev_missing_gives_no_comparison(self):
        for back in range(7):
            self._insert_daily(self.hs, back, heater_kwh=10.0, heater_cost_sek=20.0)
        w = self.hs.get_kwh_windows("heater_kwh")["7d"]
        self.assertIsNone(w["prev_kwh"])
        self.assertIsNone(w["prev_cost_sek"])
        self.assertFalse(w["prev_complete"])
        self.assertIsNone(w["diff_kwh"])
        self.assertIsNone(w["diff_cost_sek"])
        self.assertIsNone(w["diff_pct"])

    def test_windows_diff_pct_null_when_prev_zero(self):
        # Previous period measured but 0 kWh -> diff_pct is None, diff_kwh still computed.
        for back in range(7):
            self._insert_daily(self.hs, back, heater_kwh=10.0, heater_cost_sek=20.0)
        for back in range(7, 14):
            self._insert_daily(self.hs, back, heater_kwh=0.0, heater_cost_sek=0.0)
        w = self.hs.get_kwh_windows("heater_kwh")["7d"]
        self.assertEqual(w["prev_kwh"], 0.0)
        self.assertEqual(w["diff_kwh"], 70.0)
        self.assertIsNone(w["diff_pct"])

    def test_windows_prev_cost_partial_when_prev_price_missing(self):
        # P3-1 (review): a previous period with one priceless day
        # gives a partial prev cost (sum of priced days), not None —
        # and the cost comparison uses the partial sums.
        for back in range(7):
            self._insert_daily(self.hs, back, heater_kwh=10.0, heater_cost_sek=20.0)
        for back in range(7, 14):
            cost = 8.0 if back != 10 else None
            self._insert_daily(self.hs, back, heater_kwh=5.0, heater_cost_sek=cost)
        w = self.hs.get_kwh_windows("heater_kwh")["7d"]
        self.assertEqual(w["prev_kwh"], 35.0)
        self.assertEqual(w["prev_cost_sek"], 48.0)
        self.assertEqual(w["prev_days_measured"], 7)
        # prev_complete tracks measured kWh days (all 7 here); the cost
        # itself is partial, which the frontend marks via cost_complete.
        self.assertTrue(w["prev_complete"])
        self.assertEqual(w["diff_cost_sek"], 92.0)
        # kWh comparison still works even when the cost comparison is partial.
        self.assertEqual(w["diff_kwh"], 35.0)


class TestRollupCost(_HistoryHelpers):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.hs = HistoryStore(self.tmpdir.name)

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_rollup_integrates_heater_house_cost_from_price(self):
        # 61 samples at a realistic 60 s cadence over 1 h (dt is capped
        # at 1800 s, so wide-apart samples would under-count — by design):
        # energy = power x 3660/3600 h; cost = energy x 2.0 kr/kWh.
        t0 = _noon_ts()
        for i in range(61):
            self._insert_telemetry(self.hs, t0 + i * 60.0, heater_power=3.0, house_power_kw=2.0, pump_power_kw=1.0, price=2.0)
        self.assertEqual(self.hs.rollup_daily_summaries(days_back=0), 1)
        with self.hs._conn_ctx() as conn:
            row = conn.execute("SELECT * FROM daily_summary").fetchone()
        self.assertAlmostEqual(row["heater_kwh"], 3.05, places=2)
        self.assertAlmostEqual(row["heater_cost_sek"], 6.1, places=1)
        self.assertAlmostEqual(row["house_kwh"], 2.03, places=2)
        self.assertAlmostEqual(row["house_cost_sek"], 4.1, places=1)
        self.assertAlmostEqual(row["pump_cost_sek"], 2.0, places=1)

    def test_rollup_cost_null_without_price(self):
        t0 = _noon_ts()
        for i in range(61):
            self._insert_telemetry(self.hs, t0 + i * 60.0, heater_power=3.0, house_power_kw=2.0, pump_power_kw=1.0, price=None)
        self.hs.rollup_daily_summaries(days_back=0)
        with self.hs._conn_ctx() as conn:
            row = conn.execute("SELECT * FROM daily_summary").fetchone()
        self.assertAlmostEqual(row["heater_kwh"], 3.05, places=2)
        self.assertIsNone(row["heater_cost_sek"])
        self.assertIsNone(row["house_cost_sek"])
        self.assertIsNone(row["pump_cost_sek"])


class TestStatsContract(_HistoryHelpers):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.app = NibePilotApp(data_dir=self.tmpdir.name)
        self.hs = self.app.history_store

    def tearDown(self):
        self.tmpdir.cleanup()

    def _seed_7d(self, **cols):
        for back in range(7):
            self._insert_daily(self.hs, back, **cols)

    def test_stats_unmapped_gives_null_windows_and_no_warning_flags(self):
        # F1245, nothing mapped: all windows null, all mapped flags False,
        # pump_self_measures_consumption False (no warning may be shown).
        stats = self.app._stats_24h()
        self.assertFalse(stats["heater_power_mapped"])
        self.assertFalse(stats["house_power_mapped"])
        self.assertFalse(stats["pump_power_mapped"])
        self.assertFalse(stats["pump_energy_self_measured"])
        self.assertFalse(stats["pump_self_measures_consumption"])
        for key in ("heater_kwh_windows", "house_kwh_windows", "pump_kwh_windows"):
            for label in ("7d", "30d", "180d", "365d"):
                self.assertIsNone(stats[key][label]["kwh"])
                self.assertFalse(stats[key][label]["complete"])
                self.assertIsNone(stats[key][label]["cost_sek"])
                self.assertFalse(stats[key][label]["cost_complete"])
        # COP: no verified produced-heat entity -> hidden silently.
        self.assertFalse(stats["cop_available"])
        self.assertIsNone(stats["cop_24h"])
        self.assertIsNone(stats["cop_windows"])

    def test_stats_f1245_with_mapped_meter_activates_windows(self):
        # Design principle: with mapped values the function activates;
        # F1245 still never warns (it has no built-in consumption measurement).
        self.app.config_store.update({
            "pump_profile": {"model_id": "f1245", "pump_series": "f_series", "connection_type": "nibegw"},
            "entities": {
                "heater_power": "sensor.heater_power",
                "house_power_sensor": "sensor.house_power",
                "pump_power_sensor": "sensor.pump_power",
            },
        })
        self._seed_7d(heater_kwh=2.0, heater_cost_sek=4.0, house_kwh=10.0, house_cost_sek=20.0, pump_kwh=5.0, pump_cost_sek=10.0)
        stats = self.app._stats_24h()
        self.assertTrue(stats["heater_power_mapped"])
        self.assertTrue(stats["house_power_mapped"])
        self.assertTrue(stats["pump_power_mapped"])
        self.assertFalse(stats["pump_self_measures_consumption"])
        self.assertEqual(stats["heater_kwh_windows"]["7d"]["kwh"], 14.0)
        self.assertEqual(stats["heater_kwh_windows"]["7d"]["cost_sek"], 28.0)
        self.assertTrue(stats["heater_kwh_windows"]["7d"]["cost_complete"])
        self.assertEqual(stats["house_kwh_windows"]["7d"]["kwh"], 70.0)
        self.assertEqual(stats["pump_kwh_windows"]["7d"]["kwh"], 35.0)
        # COP still unavailable for F1245 (no verified heat entity).
        self.assertFalse(stats["cop_available"])
        self.assertIsNone(stats["cop_windows"])

    def test_stats_self_measuring_pump_is_the_warning_case(self):
        # A pump model with built-in consumption measurement (monkeypatched
        # set: no model is verified yet in production) AND an unmapped
        # pump value is the ONLY case where the frontend may warn.
        with mock.patch.object(pump_models, "SELF_MEASURING_CONSUMPTION_MODELS", frozenset({"s1256"})):
            self.app.config_store.update({
                "pump_profile": {"model_id": "s1256", "pump_series": "s_series", "connection_type": "myuplink"},
            })
            stats = self.app._stats_24h()
            self.assertTrue(stats["pump_self_measures_consumption"])
            self.assertFalse(stats["pump_power_mapped"])
            self.assertIsNone(stats["pump_kwh_windows"]["7d"]["kwh"])

    def test_cop_available_false_for_all_known_models(self):
        for model_id in ("f1245", "f1255", "s1256", "s735", "f750"):
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["pump_profile"]["model_id"] = model_id
            self.assertFalse(cop_available(cfg), model_id)
        # Even with a pump power sensor mapped, COP stays off: the heat
        # side (produced heat) is unverified for every model in 1.9.13.
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["pump_profile"]["model_id"] = "f1245"
        cfg["entities"]["pump_power_sensor"] = "sensor.pump_power"
        self.assertFalse(cop_available(cfg))

    def test_cop_gate_logic_works_when_a_model_is_verified(self):
        # Proves the gate itself works, so a future verified model only
        # needs adding to COP_HEAT_MODELS: heat model + mapped pump power
        # -> available; same model without pump power -> not available.
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["pump_profile"]["model_id"] = "s1256"
        with mock.patch.object(pump_models, "COP_HEAT_MODELS", frozenset({"s1256"})):
            self.assertFalse(cop_available(cfg))
            cfg["entities"]["pump_power_sensor"] = "sensor.pump_power"
            self.assertTrue(cop_available(cfg))

    def test_pump_self_measures_consumption_f1245_false(self):
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["pump_profile"]["model_id"] = "f1245"
        self.assertFalse(pump_self_measures_consumption(cfg))


class TestRuntimeStats24h(_HistoryHelpers):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.hs = HistoryStore(self.tmpdir.name)

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_aux_heater_kwh_24h_integrated_from_heater_power(self):
        # 61 samples at 60 s cadence over 1 h: 3 kW x 3660/3600 h = 3.05 kWh.
        now = time.time()
        t0 = now - 3600.0
        for i in range(61):
            self._insert_telemetry(self.hs, t0 + i * 60.0, heater_power=3.0, pump_power_kw=1.0, house_power_kw=2.0)
        stats = self.hs.get_runtime_stats_24h()
        self.assertAlmostEqual(stats["aux_heater_kwh_24h"], 3.05, delta=0.05)
        self.assertAlmostEqual(stats["measured_pump_kwh_24h"], 1.02, delta=0.05)
        self.assertAlmostEqual(stats["measured_house_kwh_24h"], 2.03, delta=0.05)

    def test_aux_heater_kwh_24h_none_without_heater_power(self):
        now = time.time()
        for ts in (now - 7200.0, now - 3600.0, now):
            self._insert_telemetry(self.hs, ts, pump_power_kw=1.0)
        stats = self.hs.get_runtime_stats_24h()
        self.assertIsNone(stats["aux_heater_kwh_24h"])
        self.assertIsNotNone(stats["measured_pump_kwh_24h"])


class TestAdvisorMeasuredAux(_HistoryHelpers):
    def _advisor(self, stats):
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["house_profile"]["living_area_m2"] = 150.0
        tel = {"outdoor_temp": 0.0, "indoor_temp_s1": 21.0}
        ev = {"price": {"current_price": 1.5, "avg_price": 1.2}, "combined": {"offset_s1": 0.0}}
        return evaluate_advisor(cfg, tel, ev, [], stats)

    def test_advisor_uses_measured_aux_kwh(self):
        res = self._advisor({"heater_hours_24h": 2.0, "aux_heater_kwh_24h": 6.0, "total_hours_24h": 24.0})
        self.assertFalse(res["aux_heater_kwh_estimated"])
        self.assertEqual(res["aux_heater_kwh_24h"], 6.0)

    def test_advisor_falls_back_to_estimate_when_unmapped(self):
        # No measured value -> *3.0 fallback, flagged as estimated (P1-4/P3-22).
        res = self._advisor({"heater_hours_24h": 2.0, "total_hours_24h": 24.0})
        self.assertTrue(res["aux_heater_kwh_estimated"])
        self.assertEqual(res["aux_heater_kwh_24h"], 6.0)
        self.assertTrue(res["savings_estimated"])
        for card in res["cards"]:
            if "saving_kr_yr" in card:
                self.assertTrue(card.get("saving_estimated"))


class TestHeaterEvents(_HistoryHelpers):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.hs = HistoryStore(self.tmpdir.name)

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_heater_start_stop_logged_to_decision_log(self):
        self.hs._last_sample_ts = 0.0
        self.hs.record_sample({"heater_power": 0.0}, {"mode": "simulation"})
        self.hs._last_sample_ts = 0.0
        self.hs.record_sample({"heater_power": 6.0}, {"mode": "simulation"})
        self.hs._last_sample_ts = 0.0
        self.hs.record_sample({"heater_power": 6.0}, {"mode": "simulation"})
        self.hs._last_sample_ts = 0.0
        self.hs.record_sample({"heater_power": 0.0}, {"mode": "simulation"})
        logs = self.hs.get_logs(10)
        starts = [l for l in logs if l["category"] == "heater" and "startade" in l["msg_sv"]]
        stops = [l for l in logs if l["category"] == "heater" and "stannade" in l["msg_sv"]]
        self.assertEqual(len(starts), 1)
        self.assertIn("6.0 kW", starts[0]["msg_sv"])
        self.assertEqual(len(stops), 1)

    def test_heater_transition_not_logged_when_unmapped(self):
        self.hs._last_sample_ts = 0.0
        self.hs.record_sample({}, {"mode": "simulation"})
        self.hs._last_sample_ts = 0.0
        self.hs.record_sample({}, {"mode": "simulation"})
        logs = self.hs.get_logs(10)
        self.assertEqual([l for l in logs if l["category"] == "heater"], [])


class TestP1Regressions(unittest.TestCase):
    def test_p1_1_hotwater_period_kept_when_snapshot_holds_value(self):
        # Gate off (Modbus TCP, no NibeGW): without the fix the mapping
        # would be cleared at load and the failsafe could never restore it.
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["pump_profile"].update({"model_id": "s1256", "pump_series": "s_series", "connection_type": "modbus_tcp"})
        cfg["entities"]["hotwater_period"] = "number.hw_period"
        cfg["pump_backup_snapshot"] = {"hotwater_period": 20.0}
        warnings = _clear_stale_entity_mappings(cfg)
        # The failsafe restore needs this mapping: it must survive the load cleanup.
        self.assertEqual(cfg["entities"]["hotwater_period"], "number.hw_period")
        self.assertFalse(any("hotwater_period" in w for w in warnings))

    def test_p1_1_hotwater_period_still_cleared_without_snapshot(self):
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["pump_profile"].update({"model_id": "s1256", "pump_series": "s_series", "connection_type": "modbus_tcp"})
        cfg["entities"]["hotwater_period"] = "number.hw_period"
        _clear_stale_entity_mappings(cfg)
        self.assertEqual(cfg["entities"]["hotwater_period"], "")

    def test_p1_2_partial_write_withholds_last_write_ts_and_retries(self):
        async def _run():
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                app.config_store.update({"operation_mode": "active"})
                fail = [True]

                async def fake_apply(cfg, evaluation):
                    app.ha.last_apply_any_failed = fail[0]
                    return [{"target": "number.offset_s1", "value": "1.0"}]

                app.ha.apply_controls = fake_apply  # type: ignore[method-assign]
                with mock.patch(
                    "backend.main.SafetyValidator.validate_cycle_writes",
                    return_value=(True, "", "", {}),
                ):
                    await app.run_cycle(force_write=True)
                    self.assertEqual(app._last_write_ts, 0.0)
                    self.assertTrue(app._write_retry_pending)
                    fail[0] = False
                    await app.run_cycle(force_write=True)
                    self.assertGreater(app._last_write_ts, 0.0)
                    self.assertFalse(app._write_retry_pending)

        asyncio.run(_run())

    def test_p3_10_total_write_failure_is_logged_as_decision(self):
        # P3-10 (review): when EVERY write fails, actions is empty and
        # no decision-log row was written at all (only the HA warning
        # log). The total failure must be visible in Diagnostik & Logg.
        async def _run():
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                app.config_store.update({"operation_mode": "active"})

                async def fake_apply(cfg, evaluation):
                    app.ha.last_apply_any_failed = True
                    return []

                app.ha.apply_controls = fake_apply  # type: ignore[method-assign]
                with mock.patch(
                    "backend.main.SafetyValidator.validate_cycle_writes",
                    return_value=(True, "", "", {}),
                ):
                    await app.run_cycle(force_write=True)
                    self.assertEqual(app._last_write_ts, 0.0)
                    self.assertTrue(app._write_retry_pending)
                    with app.history_store._conn_ctx() as conn:
                        rows = conn.execute(
                            "SELECT msg_sv FROM decision_log ORDER BY id DESC LIMIT 5"
                        ).fetchall()
                    msgs = [r["msg_sv"] for r in rows]
                    self.assertTrue(
                        any("misslyckades helt" in m for m in msgs), msgs
                    )

        asyncio.run(_run())

    def test_p1_5_cold_damping_reduces_price_cut_below_minus_5(self):
        eng = ControlEngine(seed_demo=False)
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["price"]["enabled"] = True
        now = 1_760_000_000.0
        # Two slots: a spread is needed, otherwise trading mode neutralises
        # the offset to 0.0 (low spread) before any damping can apply.
        slots = [
            {"start_ts": now - 1800.0, "end_ts": now + 1800.0,
             "adj_price": 4.0, "heat_level": "VERY_EXPENSIVE", "hw_level": "NORMAL"},
            {"start_ts": now + 1800.0, "end_ts": now + 5400.0,
             "adj_price": 1.0, "heat_level": "NORMAL", "hw_level": "NORMAL"},
        ]
        cold = eng._eval_price(cfg, {"outdoor_temp": -10.0}, slots, now)
        self.assertAlmostEqual(cold["cold_damp_factor"], 0.6)
        self.assertAlmostEqual(cold["offset"], -1.5)
        mild = eng._eval_price(cfg, {"outdoor_temp": 0.0}, slots, now)
        self.assertAlmostEqual(mild["cold_damp_factor"], 1.0)
        self.assertAlmostEqual(mild["offset"], -2.5)
        # Boosts are never damped, only cuts.
        boost_slots = [
            {"start_ts": now - 1800.0, "end_ts": now + 1800.0,
             "adj_price": 0.5, "heat_level": "VERY_CHEAP", "hw_level": "NORMAL"},
            {"start_ts": now + 1800.0, "end_ts": now + 5400.0,
             "adj_price": 2.0, "heat_level": "NORMAL", "hw_level": "NORMAL"},
        ]
        boost = eng._eval_price(cfg, {"outdoor_temp": -10.0}, boost_slots, now)
        self.assertAlmostEqual(boost["offset"], 2.0)

    def test_p3_8_no_cold_damping_note_at_exactly_minus_5(self):
        # P3-8 (review): at exactly -5.0 °C the damping factor is 1.0
        # (no damping), so no cold-damping note may appear.
        eng = ControlEngine(seed_demo=False)
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["price"]["enabled"] = True
        now = 1_760_000_000.0
        slots = [
            {"start_ts": now - 1800.0, "end_ts": now + 1800.0,
             "adj_price": 4.0, "heat_level": "VERY_EXPENSIVE", "hw_level": "NORMAL"},
            {"start_ts": now + 1800.0, "end_ts": now + 5400.0,
             "adj_price": 1.0, "heat_level": "NORMAL", "hw_level": "NORMAL"},
        ]
        res = eng._eval_price(cfg, {"outdoor_temp": -5.0}, slots, now)
        self.assertAlmostEqual(res["cold_damp_factor"], 1.0)
        self.assertAlmostEqual(res["offset"], -2.5)
        self.assertNotIn("kalldämpning", res["reason_sv"])
        self.assertNotIn("cold damping", res["reason_en"])


class TestP2Regressions(_HistoryHelpers):
    def test_p2_1_post_config_never_500_after_save(self):
        async def _run():
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)

                async def boom(force_write=False):
                    raise RuntimeError("simulated cycle crash")

                app.run_cycle = boom  # type: ignore[method-assign]
                raw = await route_request(
                    app, "POST", "/api/config", {},
                    json.dumps({"operation_mode": "simulation"}).encode("utf-8"),
                )
                head, body = raw.split(b"\r\n\r\n", 1)
                self.assertIn(b"200 OK", head)
                data = json.loads(body.decode("utf-8"))
                self.assertIn("cycle_error", data)
                # The config was still saved before the cycle ran.
                self.assertEqual(app.config_store.get()["operation_mode"], "simulation")

        asyncio.run(_run())

    def test_p2_2_backoff_cleared_when_ha_recovers(self):
        async def _run():
            ha = HomeAssistantClient()
            ha.base_url = "http://mock-ha"
            ha.token = "mock-token"
            ha._write_fail_backoff = {
                "sensor.outdoor": (time.monotonic() + 900.0, 3, "boom"),
                "sensor.missing": (time.monotonic() + 900.0, 1, "boom"),
            }
            # P3-7 (review): only a backoff from a CONNECTION failure
            # is cleared by read recovery — sensor.outdoor's was.
            ha._write_backoff_conn_error = {"sensor.outdoor"}
            ha._last_read_had_conn_errors = True

            async def fake_fetch(eid):
                if eid == "sensor.outdoor":
                    return eid, {"entity_id": eid, "state": "2.5", "attributes": {}}, None
                return eid, None, "not_found"

            ha._fetch_single_entity = fake_fetch  # type: ignore[method-assign]
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["entities"]["outdoor_temp"] = "sensor.outdoor"
            cfg["entities"]["indoor_temp_s1"] = "sensor.missing"
            await ha.read_telemetry(cfg)
            # Healthy again -> backoff cleared; still missing -> backoff kept.
            self.assertNotIn("sensor.outdoor", ha._write_fail_backoff)
            self.assertIn("sensor.missing", ha._write_fail_backoff)
            self.assertFalse(ha._last_read_had_conn_errors)

        asyncio.run(_run())

    def test_p3_7_entity_specific_backoff_survives_read_recovery(self):
        # P3-7 (review): a backoff from an entity-specific write
        # failure (bad value, not a connection problem) must NOT be
        # cleared by a merely successful read — the write would just
        # fail again at once. Only the connection-caused backoff clears.
        import urllib.error

        async def _run():
            ha = HomeAssistantClient()
            ha.base_url = "http://mock-ha"
            ha.token = "mock-token"
            ha._write_fail_backoff = {
                "sensor.conn": (time.monotonic() + 900.0, 2, "Connection refused"),
                "sensor.entity": (time.monotonic() + 900.0, 2, "400 Bad Request"),
            }
            ha._write_backoff_conn_error = {"sensor.conn"}
            ha._last_read_had_conn_errors = True

            async def fake_fetch(eid):
                return eid, {"entity_id": eid, "state": "2.5", "attributes": {}}, None

            ha._fetch_single_entity = fake_fetch  # type: ignore[method-assign]
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["entities"]["outdoor_temp"] = "sensor.conn"
            cfg["entities"]["indoor_temp_s1"] = "sensor.entity"
            await ha.read_telemetry(cfg)
            self.assertNotIn("sensor.conn", ha._write_fail_backoff)
            self.assertIn("sensor.entity", ha._write_fail_backoff)

        asyncio.run(_run())

    def test_p3_7_connection_error_classification(self):
        import io
        import urllib.error

        from backend.ha_client import _is_connection_write_error

        self.assertTrue(_is_connection_write_error(urllib.error.URLError("Connection refused")))
        self.assertTrue(
            _is_connection_write_error(
                urllib.error.HTTPError("http://x/", 503, "Service Unavailable", {}, io.BytesIO(b""))
            )
        )
        self.assertTrue(_is_connection_write_error(TimeoutError("timed out")))
        self.assertTrue(_is_connection_write_error(ConnectionError("reset by peer")))
        # HA itself answering 400/500 is entity/service-specific, not a
        # connection problem — its backoff must survive read recovery.
        self.assertFalse(
            _is_connection_write_error(
                urllib.error.HTTPError("http://x/", 500, "Internal Server Error", {}, io.BytesIO(b""))
            )
        )
        self.assertFalse(
            _is_connection_write_error(
                urllib.error.HTTPError("http://x/", 400, "Bad Request", {}, io.BytesIO(b""))
            )
        )
        self.assertFalse(_is_connection_write_error(ValueError("out of range")))

    def test_p2_3_demo_post_blocked_for_non_loopback(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            app = NibePilotApp(data_dir=tmpdir)
            self.assertEqual(app.ha.mode, "demo_simulator")
            with self.assertRaises(HttpRequestError) as ctx:
                _authorize_http_request(app, "POST", "/api/mode", {}, "192.168.1.5")
            self.assertEqual(ctx.exception.status, 403)
            # Loopback demo use is unaffected, and GETs stay open.
            _authorize_http_request(app, "POST", "/api/mode", {}, "127.0.0.1")
            _authorize_http_request(app, "GET", "/api/bootstrap", {}, "192.168.1.5")

    def test_p2_4_invalid_numbers_do_not_crash_price_weather_parsing(self):
        wp = WeatherProvider()
        bad_fc = {
            "attributes": {
                "forecast": [
                    {"datetime": "2026-12-11T10:00:00+01:00", "temperature": "abc", "wind_speed": 3.0},
                    {"datetime": "2026-12-11T11:00:00+01:00", "temperature": 5.0, "wind_speed": 3.0},
                ]
            }
        }
        parsed = wp._parse_ha_weather(bad_fc)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["temp"], 5.0)

        pp = PriceProvider()
        bad_prices = {
            "attributes": {
                "raw_today": [
                    {"start": "2026-12-11T00:00:00+01:00", "value": "nonsense"},
                    {"start": "2026-12-11T01:00:00+01:00", "value": 1.5},
                ]
            }
        }
        slots = pp._parse_ha_price_sensor(bad_prices)
        self.assertEqual(len(slots), 1)
        self.assertAlmostEqual(slots[0]["price"], 1.5)

    def test_p2_5_sanitized_values_persisted_without_cleanup_warning(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            raw = copy.deepcopy(DEFAULT_CONFIG)
            raw["pump_settings"]["base_offset_s1"] = "not-a-number"
            Path(tmpdir, "config.json").write_text(json.dumps(raw), encoding="utf-8")
            store = ConfigStore(data_dir=tmpdir)
            self.assertTrue(store.load_warnings)
            on_disk = json.loads(Path(tmpdir, "config.json").read_text(encoding="utf-8"))
            # Without the fix the invalid string stayed on disk forever.
            self.assertEqual(on_disk["pump_settings"]["base_offset_s1"], 0.0)

    def test_p2_5_unknown_keys_persisted_as_stripped(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            raw = copy.deepcopy(DEFAULT_CONFIG)
            raw["bogus_section"] = {"x": 1}
            Path(tmpdir, "config.json").write_text(json.dumps(raw), encoding="utf-8")
            store = ConfigStore(data_dir=tmpdir)
            self.assertTrue(any("bogus_section" in w for w in store.load_warnings))
            on_disk = json.loads(Path(tmpdir, "config.json").read_text(encoding="utf-8"))
            self.assertNotIn("bogus_section", on_disk)

    def test_p2_6_tibber_token_migrated_to_separate_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            raw = copy.deepcopy(DEFAULT_CONFIG)
            raw["price"]["tibber_api_token"] = "sekret-token-123"
            Path(tmpdir, "config.json").write_text(json.dumps(raw), encoding="utf-8")
            store = ConfigStore(data_dir=tmpdir)
            token_path = Path(tmpdir, "tibber_token.json")
            self.assertTrue(token_path.exists())
            self.assertEqual(stat.S_IMODE(token_path.stat().st_mode), 0o600)
            self.assertEqual(json.loads(token_path.read_text(encoding="utf-8"))["tibber_api_token"], "sekret-token-123")
            on_disk = Path(tmpdir, "config.json").read_text(encoding="utf-8")
            self.assertNotIn("sekret-token-123", on_disk)
            # In-memory config still carries the token for the price provider.
            self.assertEqual(store.get()["price"]["tibber_api_token"], "sekret-token-123")

    def test_p3_6_factory_reset_preserves_tibber_token(self):
        # P3-6 (review): reset() used to delete tibber_token.json, so
        # price control silently fell back to the spot API. The token
        # is a credential, not a control setting — reset keeps it.
        with tempfile.TemporaryDirectory() as tmpdir:
            raw = copy.deepcopy(DEFAULT_CONFIG)
            raw["price"]["tibber_api_token"] = "sekret-token-123"
            raw["operation_mode"] = "active"
            Path(tmpdir, "config.json").write_text(json.dumps(raw), encoding="utf-8")
            store = ConfigStore(data_dir=tmpdir)
            token_path = Path(tmpdir, "tibber_token.json")
            self.assertTrue(token_path.exists())
            reset_cfg = store.reset()
            # Settings are reset, but the token survives — on disk (0600)
            # and in memory for the price provider.
            self.assertEqual(reset_cfg["operation_mode"], DEFAULT_CONFIG["operation_mode"])
            self.assertTrue(token_path.exists())
            self.assertEqual(stat.S_IMODE(token_path.stat().st_mode), 0o600)
            self.assertEqual(json.loads(token_path.read_text(encoding="utf-8"))["tibber_api_token"], "sekret-token-123")
            self.assertEqual(store.get()["price"]["tibber_api_token"], "sekret-token-123")
            self.assertNotIn("sekret-token-123", Path(tmpdir, "config.json").read_text(encoding="utf-8"))

    def test_p2_7_stale_sensor_max_min_in_schema(self):
        self.assertEqual(DEFAULT_CONFIG["safety"]["stale_sensor_max_min"], 150.0)
        self.assertIn(("safety", "stale_sensor_max_min"), _RANGE_RULES)
        lo, hi = _RANGE_RULES[("safety", "stale_sensor_max_min")]
        self.assertEqual((lo, hi), (1, 1440))

    def test_p2_8_myuplink_write_needs_parameter_name_or_marker(self):
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["pump_profile"].update({"model_id": "s1256", "pump_series": "s_series", "connection_type": "myuplink"})
        prof = resolve_mapping_profile(cfg)
        self.assertEqual(prof["id"], "myuplink")
        ok, _ = validate_write_target(
            "curve_offset_s1",
            {"entity_id": "number.nibe_s1256_offset_climate_system_1", "state": "0",
             "attributes": {"friendly_name": "Offset climate system 1", "min": -10, "max": 10, "step": 1}},
            prof,
        )
        self.assertTrue(ok)
        ok, reason = validate_write_target(
            "curve_offset_s1",
            {"entity_id": "number.myuplink_unrelated_parameter", "state": "0",
             "attributes": {"friendly_name": "Unrelated parameter", "min": -10, "max": 10, "step": 1}},
            prof,
        )
        self.assertFalse(ok)
        self.assertTrue(bool(reason))

    def test_p2_9_myuplink_detection_single_strong_name_hit(self):
        ok, _ = detect_myuplink_config_entities({"curve_offset_s1": "number.nibe_s735_heating_offset"})
        self.assertTrue(ok)
        # Bare register ids stay undecidable (fail-closed for Modbus TCP users).
        ok, _ = detect_myuplink_config_entities({"curve_offset_s1": "sensor.degree_minutes_40012"})
        self.assertFalse(ok)
        ok, reason = detect_myuplink_config_entities({})
        self.assertFalse(ok)
        self.assertTrue(bool(reason))

    def test_p2_10_fan_normal_clamped_value_is_logged(self):
        async def _run():
            ha = HomeAssistantClient()
            ha.base_url = "http://mock-ha"
            ha.token = "mock-token"
            writes = []

            async def fake_http(method, path, payload=None):
                if method == "POST":
                    writes.append((path, payload))
                return {}

            ha._http = fake_http  # type: ignore[method-assign]
            fan_eid = "number.fan_speed"
            ha._last_states_cache[fan_eid] = {
                "entity_id": fan_eid, "state": "0",
                "attributes": {"min": 1, "max": 4, "step": 1},
            }
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["operation_mode"] = "active"
            cfg["pump_profile"].update({"model_id": "f1245", "pump_series": "f_series", "connection_type": "nibegw"})
            cfg["entities"]["fan_speed_mode"] = fan_eid
            evaluation = {
                "combined": {"auto_heating_enabled": True, "offset_s1": 0.0},
                "hotwater": {}, "rmu40": {},
                "fan": {"applicable": True, "enabled": True, "target_speed": "normal"},
            }
            actions = await ha.apply_controls(cfg, evaluation)
            fan_actions = [a for a in actions if a.get("target") == fan_eid]
            self.assertEqual(len(fan_actions), 1)
            # "normal" (0.0) on a 1..4 entity: the logged value must be the
            # actually written step (1.0), not the requested 0.0.
            self.assertEqual(str(fan_actions[0]["value"]), "1.0")
            self.assertTrue(any(p[1].get("value") == 1.0 for p in writes))

        asyncio.run(_run())

    def test_p2_11_gm_brake_uses_single_intended_threshold(self):
        eng = ControlEngine(seed_demo=False)
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["indoor"]["enabled"] = True
        cfg["indoor"]["dm_brake_enabled"] = True
        cfg["indoor"]["target_s1"] = 21.0
        t0 = 1_760_000_000.0
        for i in range(4):
            eng.evaluate(cfg, {"indoor_temp_s1": 22.0, "degree_minutes": -80.0}, [], [], now_ts=t0 + i * 60.0)
        braking = eng.evaluate(cfg, {"indoor_temp_s1": 22.0, "degree_minutes": -80.0}, [], [], now_ts=t0 + 240.0)
        self.assertEqual(braking["combined"]["dm_override"], -60.0)
        calm = eng.evaluate(cfg, {"indoor_temp_s1": 22.0, "degree_minutes": -70.0}, [], [], now_ts=t0 + 300.0)
        self.assertIsNone(calm["combined"]["dm_override"])

    def test_p2_12_hysteresis_applies_to_s2(self):
        eng = ControlEngine(seed_demo=False)
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["pump_profile"]["climate_systems"] = 2
        cfg["pump_settings"]["base_offset_s2"] = 1.0
        tel = {"current_offset_s1": 0.0, "current_offset_s2": 1.0, "outdoor_temp": 0.0}
        away = {"effective_away_heating": False, "active": False, "preheat_heating": False,
                "hours_until_return": 0.0, "required_preheat_hours": 4.0}
        indoor = {"enabled": False, "offset_s1": 0.0, "offset_s2": 0.0}
        weather = {"enabled": False, "offset": 0.0}
        # Raw S2 = 1.0 + 0.52 = 1.52, within 0.55 of current 1.0 -> held at 1.0.
        price = {"enabled": True, "offset": 0.52, "heat_level": "CHEAP", "hw_level": "NORMAL", "dm_override": None}
        held = eng._combine_and_guard(cfg, tel, indoor, weather, price, 1_760_000_000.0, {}, away)
        self.assertEqual(held["offset_s2"], 1.0)
        # Raw S2 = 1.0 + 0.60 = 1.60, more than 0.55 from current -> follows to 2.0.
        price2 = {"enabled": True, "offset": 0.60, "heat_level": "CHEAP", "hw_level": "NORMAL", "dm_override": None}
        followed = eng._combine_and_guard(cfg, tel, indoor, weather, price2, 1_760_000_000.0, {}, away)
        self.assertEqual(followed["offset_s2"], 2.0)


class TestP3Regressions(unittest.TestCase):
    def test_p3_12_engines_without_data_dir_do_not_share_vv_ai_store(self):
        # P3-12 (review): ControlEngine used to share the VV-AI store
        # /tmp/nibepilot_demo/vv_ai_profile.json across processes/runs
        # when no data_dir was given, so schema results could flip
        # between runs. Each such engine now gets its own temp dir.
        eng_a = ControlEngine(seed_demo=False)
        eng_b = ControlEngine(seed_demo=False)
        self.assertNotEqual(eng_a.vv_ai.store_path, eng_b.vv_ai.store_path)
        self.assertNotEqual(
            str(eng_a.vv_ai.store_path), "/tmp/nibepilot_demo/vv_ai_profile.json"
        )
        self.assertNotEqual(
            str(eng_b.vv_ai.store_path), "/tmp/nibepilot_demo/vv_ai_profile.json"
        )
        # An explicit data_dir still pins the store (production path).
        with tempfile.TemporaryDirectory() as tmpdir:
            eng_c = ControlEngine(data_dir=tmpdir, seed_demo=False)
            self.assertEqual(str(eng_c.vv_ai.store_path), str(Path(tmpdir) / "vv_ai_profile.json"))

    def test_p3_1_and_p3_12_blocked_hw_is_null_and_price_flagged(self):
        eng = ControlEngine(seed_demo=False)
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["hotwater"]["enabled"] = True
        cfg["hotwater"]["demand_mode"] = "blocked"
        now = 1_760_000_000.0
        forecast = [{"ts": now + i * 3600.0, "temp": -2.0} for i in range(37)]
        ev = eng.evaluate(cfg, {"hotwater_top": 50.0}, forecast, [], now_ts=now)
        self.assertTrue(ev["schedule"])
        for slot in ev["schedule"]:
            self.assertTrue(slot.get("price_unknown"))
            self.assertIsNone(slot.get("hw_target_t"))

    def test_p3_3_unknown_keys_warned_not_silent(self):
        raw = copy.deepcopy(DEFAULT_CONFIG)
        raw["bogus_key"] = 123
        sanitized, warnings = _sanitize_loaded_config(raw)
        self.assertTrue(any("bogus_key" in w for w in warnings))
        self.assertNotIn("bogus_key", sanitized)

    def test_p3_4_invalid_time_zone_rejected_and_warned(self):
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["location"]["time_zone"] = "Mars/Olympus"
        from backend.config_store import validate_config_patch
        with self.assertRaises(ValueError):
            validate_config_patch({"location": {"time_zone": "Mars/Olympus"}}, cfg, reject_unknown=False)
        sanitized, warnings = _sanitize_loaded_config(cfg)
        self.assertEqual(sanitized["location"]["time_zone"], "Europe/Stockholm")
        self.assertTrue(any("time_zone" in w for w in warnings))

    def test_p3_18_heater_power_w_to_kw(self):
        async def _run():
            ha = HomeAssistantClient()
            ha.base_url = "http://mock-ha"
            ha.token = "mock-token"

            async def fake_fetch(eid):
                if eid == "sensor.heater_w":
                    return eid, {"entity_id": eid, "state": "3000",
                                 "attributes": {"unit_of_measurement": "W", "device_class": "power"}}, None
                return eid, None, "not_found"

            ha._fetch_single_entity = fake_fetch  # type: ignore[method-assign]
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["entities"]["heater_power"] = "sensor.heater_w"
            tel, _ = await ha.read_telemetry(cfg)
            self.assertAlmostEqual(tel["heater_power"], 3.0)

        asyncio.run(_run())

    def test_p3_9_evaluate_failure_gives_safe_answer(self):
        async def _run():
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                cfg = app.config_store.get()
                with mock.patch.object(app.engine, "evaluate", side_effect=RuntimeError("boom")):
                    ev = app._safe_evaluate(cfg, {}, [], [])
                self.assertTrue(ev.get("evaluation_failed"))
                self.assertEqual(ev["combined"]["offset_s1"], 0.0)
                self.assertEqual(ev["schedule"], [])
                self.assertFalse(ev["combined"]["auto_heating_enabled"])

        asyncio.run(_run())

    def test_p3_6_status_sensors_not_published_for_unverified_profile(self):
        async def _run():
            ha = HomeAssistantClient()
            ha.base_url = "http://mock-ha"
            ha.token = "mock-token"
            calls = []

            async def fake_http(method, path, payload=None):
                calls.append((method, path))
                return {}

            ha._http = fake_http  # type: ignore[method-assign]
            # Default config (F1245 + NibeGW) is a verified profile, so
            # use an "auto" connection for the unverified case.
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["pump_profile"]["connection_type"] = "auto"
            await ha.publish_status_sensors(cfg, {"combined": {}, "price": {}, "hotwater": {}})
            self.assertEqual(calls, [])

            cfg_ok = copy.deepcopy(DEFAULT_CONFIG)
            await ha.publish_status_sensors(cfg_ok, {"combined": {}, "price": {}, "hotwater": {}})
            self.assertTrue(calls)

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
