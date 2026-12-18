"""Regression tests for v1.9.25 safety, history rollup, telemetry, advisor, and Issue #35 fixes."""

from __future__ import annotations

import asyncio
import copy
import json
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import DEFAULT_CONFIG  # noqa: E402
from backend.engine.advisor import _curve_fit, _curve_fit_card  # noqa: E402
from backend.engine.safety_validator import SafetyValidator  # noqa: E402
from backend.entity_specs import (  # noqa: E402
    resolve_mapping_profile,
    validate_entity_candidate,
    validate_entity_for_profile,
)
from backend.ha_client import HomeAssistantClient  # noqa: E402
from backend.ha_common import _MODBUS_TCP_DISCOVERY_RULES  # noqa: E402
from backend.history_store import HistoryStore  # noqa: E402
from backend.main import NibePilotApp, route_request  # noqa: E402
from backend.tz_util import local_dt  # noqa: E402


def _make_ha_client(states_by_id: dict | None = None):
    ha = HomeAssistantClient()
    ha.token = "test-token"
    ha.base_url = "http://ha.invalid/api"
    by_id = dict(states_by_id or {})
    writes = []

    async def fake_http(method, path, payload=None):
        if method == "GET" and path.startswith("/states/"):
            eid = path[len("/states/"):]
            if eid in by_id:
                return dict(by_id[eid])
            raise RuntimeError("404")
        if method == "GET" and path == "/states":
            return [dict(v) for v in by_id.values()]
        if method == "POST" and path.startswith("/services/"):
            writes.append((path, dict(payload or {})))
            eid = (payload or {}).get("entity_id")
            if eid in by_id:
                if "value" in (payload or {}):
                    by_id[eid]["state"] = str(payload["value"])
                elif "option" in (payload or {}):
                    by_id[eid]["state"] = str(payload["option"])
                elif path.endswith("/turn_on"):
                    by_id[eid]["state"] = "on"
            return []
        return {}

    ha._http = fake_http  # type: ignore[method-assign]
    return ha, by_id, writes


class TestHistoryIntegrityFixes(unittest.TestCase):
    def test_pruning_preserves_fuller_past_daily_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            hs = HistoryStore(data_dir=tmp)
            now = time.time()
            # Build a completed past day 8 days ago with 20 samples
            old_ts = now - 8 * 86400.0
            old_day = local_dt(old_ts, "Europe/Stockholm").strftime("%Y-%m-%d")
            with hs._conn_ctx() as conn:
                for i in range(20):
                    conn.execute(
                        "INSERT INTO telemetry (ts, outdoor_temp, heater_power, price) VALUES (?, ?, ?, ?)",
                        (old_ts - 1200 + i * 60.0, -2.0, 3.0, 2.0),
                    )
            hs.rollup_daily_summaries(tz_name="Europe/Stockholm", days_back=12)
            with hs._conn_ctx() as conn:
                full_row = conn.execute(
                    "SELECT samples, heater_kwh, heater_cost_sek FROM daily_summary WHERE day = ?",
                    (old_day,),
                ).fetchone()
            self.assertEqual(full_row["samples"], 20)
            self.assertGreater(full_row["heater_kwh"], 0.9)

            # Simulate pruning having deleted 15 of the 20 samples for that past day
            with hs._conn_ctx() as conn:
                conn.execute("DELETE FROM telemetry WHERE ts < ?", (old_ts - 300,))
                rem = conn.execute("SELECT COUNT(*) AS c FROM telemetry").fetchone()["c"]
            self.assertLess(rem, 20)

            hs.rollup_daily_summaries(tz_name="Europe/Stockholm", days_back=12)
            with hs._conn_ctx() as conn:
                after = conn.execute(
                    "SELECT samples, heater_kwh, heater_cost_sek FROM daily_summary WHERE day = ?",
                    (old_day,),
                ).fetchone()
            self.assertEqual(after["samples"], 20)
            self.assertEqual(after["heater_kwh"], full_row["heater_kwh"])
            self.assertEqual(after["heater_cost_sek"], full_row["heater_cost_sek"])

    def test_zero_kwh_day_with_price_records_zero_cost_not_null(self):
        with tempfile.TemporaryDirectory() as tmp:
            hs = HistoryStore(data_dir=tmp)
            now = time.time()
            with hs._conn_ctx() as conn:
                for d_back in range(7):
                    ts0 = now - d_back * 86400.0 - 300
                    for i in range(3):
                        conn.execute(
                            "INSERT INTO telemetry (ts, heater_power, pump_power_kw, house_power_kw, price) "
                            "VALUES (?, ?, ?, ?, ?)",
                            (ts0 + i * 60.0, 0.0, 0.0, 0.0, 1.5),
                        )
            hs.rollup_daily_summaries(days_back=10)
            win = hs.get_kwh_windows("heater_kwh")["7d"]
            self.assertEqual(win["kwh"], 0.0)
            self.assertEqual(win["cost_sek"], 0.0)
            self.assertTrue(win["cost_complete"])


class TestCompressorTelemetryFixes(unittest.TestCase):
    def test_read_telemetry_includes_compressor_health_and_hot_gas_over_110c(self):
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["pump_profile"].update({"model_id": "f1245", "pump_series": "f_series", "connection_type": "nibegw"})
        cfg["entities"].update({
            "compressor_starts_total": "sensor.starts_43416",
            "compressor_hours_total": "sensor.hours_43420",
            "compressor_hours_hw": "sensor.hw_hours_43424",
            "hot_gas_temp": "sensor.bt14_40018",
            "suction_gas_temp": "sensor.bt17_40022",
            "condenser_out_temp": "sensor.bt12_40017",
        })
        states = {
            "sensor.starts_43416": {"entity_id": "sensor.starts_43416", "state": "1234", "attributes": {}},
            "sensor.hours_43420": {"entity_id": "sensor.hours_43420", "state": "5678", "attributes": {"unit_of_measurement": "h"}},
            "sensor.hw_hours_43424": {"entity_id": "sensor.hw_hours_43424", "state": "900", "attributes": {"unit_of_measurement": "h"}},
            "sensor.bt14_40018": {"entity_id": "sensor.bt14_40018", "state": "122.0", "attributes": {"unit_of_measurement": "°C"}},
            "sensor.bt17_40022": {"entity_id": "sensor.bt17_40022", "state": "-2.5", "attributes": {"unit_of_measurement": "°C"}},
            "sensor.bt12_40017": {"entity_id": "sensor.bt12_40017", "state": "44.0", "attributes": {"unit_of_measurement": "°C"}},
        }
        ha, _, _ = _make_ha_client(states)
        tel, _ = asyncio.run(ha.read_telemetry(cfg))
        self.assertEqual(tel["compressor_starts_total"], 1234.0)
        self.assertEqual(tel["compressor_hours_total"], 5678.0)
        self.assertEqual(tel["compressor_hours_hw"], 900.0)
        self.assertEqual(tel["hot_gas_temp"], 122.0)
        self.assertEqual(tel["suction_gas_temp"], -2.5)
        self.assertEqual(tel["condenser_out_temp"], 44.0)

        with tempfile.TemporaryDirectory() as tmp:
            hs = HistoryStore(data_dir=tmp)
            hs._record_compressor(tel, time.time(), "Europe/Stockholm")
            days = hs.compressor_days(5)
            self.assertEqual(len(days), 1)
            self.assertEqual(days[0]["hot_gas_max"], 122.0)


class TestWriteSafetyFixes(unittest.TestCase):
    def test_queue_verify_preserves_original_timer_on_repeat_writes(self):
        ha = HomeAssistantClient()
        eid = "number.offset_s1_47011"
        ha._last_states_cache[eid] = {"entity_id": eid, "state": "2.0"}
        ha._queue_verify(eid, "curve_offset_s1", 600.0)
        t0 = ha._pending_verify[eid]["at"] - 500.0
        ha._pending_verify[eid]["at"] = t0
        ha._pending_verify[eid]["checks"] = 1

        ha._last_states_cache[eid] = {"entity_id": eid, "state": "3.0"}
        ha._queue_verify(eid, "curve_offset_s1", 600.0)
        self.assertEqual(ha._pending_verify[eid]["at"], t0)
        self.assertEqual(ha._pending_verify[eid]["checks"], 1)
        self.assertEqual(ha._pending_verify[eid]["expected"], "3.0")

        ha._pending_verify[eid]["at"] -= 200.0
        failures = ha.verify_pending_writes({eid: {"entity_id": eid, "state": "0.0"}})
        self.assertEqual(len(failures), 1)

    def test_foreign_change_pause_does_not_flag_last_apply_any_failed(self):
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["operation_mode"] = "active"
        cfg["pump_profile"].update({"model_id": "f1245", "pump_series": "f_series", "connection_type": "nibegw"})
        eid = "number.heat_offset_s1_47011"
        cfg["entities"]["curve_offset_s1"] = eid
        states = {
            eid: {"entity_id": eid, "state": "0.0", "attributes": {"min": -10, "max": 10, "step": 1}},
        }
        ha, _, writes = _make_ha_client(states)
        ha.detect_foreign_changes(cfg, states)
        states[eid]["state"] = "2.0"
        found = ha.detect_foreign_changes(cfg, states)
        self.assertEqual(len(found), 1)

        ha._last_states_cache[eid] = dict(states[eid])
        actions = asyncio.run(
            ha.apply_controls(
                cfg,
                {"combined": {"auto_heating_enabled": True, "offset_s1": -1.0}, "hotwater": {}, "fan": {}, "rmu40": {}},
            )
        )
        self.assertEqual(actions, [])
        self.assertEqual(writes, [])
        self.assertFalse(ha.last_apply_any_failed)

    def test_spa_and_daily_cap_preserve_last_write_error(self):
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["operation_mode"] = "active"
        cfg["pump_profile"].update({
            "model_id": "f2120",
            "pump_series": "f_series",
            "connection_type": "myuplink",
            "myuplink_control_beta": True,
        })
        eid = "number.nibe_f2120_heating_offset_climate_system_1"
        cfg["entities"]["curve_offset_s1"] = eid
        states = {
            eid: {"entity_id": eid, "state": "0.0", "attributes": {"min": -10, "max": 10, "step": 1}},
            "switch.f2120_smart_price_adaption": {"entity_id": "switch.f2120_smart_price_adaption", "state": "on", "attributes": {}},
        }
        ha, _, writes = _make_ha_client(states)
        ha._last_states_cache = dict(states)
        asyncio.run(
            ha.apply_controls(
                cfg,
                {"combined": {"auto_heating_enabled": True, "offset_s1": 1.0}, "hotwater": {}, "fan": {}, "rmu40": {}},
            )
        )
        self.assertEqual(writes, [])
        self.assertIsNotNone(ha.last_write_error)
        self.assertIn("Smart prisanpassning", ha.last_write_error or "")

        # Now disable SPA and exhaust daily cap -> Dygnstak remains in last_write_error
        states["switch.f2120_smart_price_adaption"]["state"] = "off"
        ha._last_states_cache = dict(states)
        for _ in range(12):
            ha._record_daily_write(eid, "curve_offset_s1", 0.0, 0.0)
        asyncio.run(
            ha.apply_controls(
                cfg,
                {"combined": {"auto_heating_enabled": True, "offset_s1": 1.0}, "hotwater": {}, "fan": {}, "rmu40": {}},
            )
        )
        # v1.9.38: already at base 0, so no pump write; only the HA notice.
        self.assertEqual([w for w in writes if "persistent_notification" not in w[0]], [])
        self.assertEqual(len([w for w in writes if "persistent_notification" in w[0]]), 1)
        self.assertIn("Dygnstak", ha.last_write_error or "")

    def test_beta_profiles_clamp_max_offset_step_to_1k(self):
        for beta_cfg in (
            {"model_id": "s1255", "pump_series": "s_series", "connection_type": "modbus_tcp", "s_control_beta": True},
            {"model_id": "f2120", "pump_series": "f_series", "connection_type": "myuplink", "myuplink_control_beta": True},
        ):
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["operation_mode"] = "active"
            cfg["pump_profile"].update(beta_cfg)
            cfg["safety"]["max_offset_change_per_write"] = 3.0
            cfg["entities"]["curve_offset_s1"] = (
                "number.s1255_40031" if beta_cfg.get("s_control_beta") else "number.nibe_offset_climate_system_1"
            )
            cfg["entities"]["outdoor_temp"] = "sensor.bt1_30002"
            prof = resolve_mapping_profile(cfg)
            self.assertTrue(prof["verified"])
            ok, _sv, _en, overrides = SafetyValidator.validate_cycle_writes(
                cfg,
                {"outdoor_temp": 0.0, "current_offset_s1": 0.0, "alarm_active": False, "alarm_unknown": False},
                {"combined": {"auto_heating_enabled": True, "offset_s1": 3.0}, "hotwater": {}},
                now_ts=1000.0,
                last_write_ts=0.0,
            )
            self.assertTrue(ok)
            self.assertEqual(overrides.get("offset_s1"), 1.0)

    def test_apply_direct_pump_settings_enforces_step_and_caps_and_verify(self):
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["operation_mode"] = "active"
        cfg["pump_profile"].update({"model_id": "f1245", "pump_series": "f_series", "connection_type": "nibegw"})
        cfg["safety"]["max_offset_change_per_write"] = 1.0
        eid = "number.offset_s1_47011"
        cfg["entities"]["curve_offset_s1"] = eid
        cfg["pump_settings"]["base_offset_s1"] = -8.0
        states = {
            eid: {"entity_id": eid, "state": "0.0", "attributes": {"min": -10, "max": 10, "step": 1}},
        }
        ha, _, writes = _make_ha_client(states)
        ha._last_states_cache = dict(states)
        written = asyncio.run(ha.apply_direct_pump_settings(cfg, {"base_offset_s1": -8.0}, {}))
        self.assertEqual(written, ["base_offset_s1=-1.0"])
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0][1]["value"], -1.0)
        self.assertIn(eid, ha._pending_verify)
        self.assertEqual(ha.daily_caps_summary()["writes"].get(eid), 1)

    def test_external_away_entity_prevents_base_offset_sync_ratchet(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = NibePilotApp(data_dir=tmp)
            app.ha.token = "test"
            app.ha.base_url = "http://ha.invalid/api"
            cfg = copy.deepcopy(app.config_store.get())
            cfg["pump_settings"]["base_offset_s1"] = 0.0
            with patch.object(app.config_store, "update", wraps=app.config_store.update) as upd_spy:
                app._sync_pump_readbacks_into_config(
                    cfg,
                    {"current_offset_s1": -2.0, "away_mode": True},
                )
                for call in upd_spy.call_args_list:
                    ps = (call.args[0] or {}).get("pump_settings") or {}
                    self.assertNotIn("base_offset_s1", ps)

    def test_allow_heating_restore_not_cleared_when_entity_unavailable(self):
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["operation_mode"] = "active"
        cfg["allow_heating_restore_pending"] = True
        cfg["pump_profile"].update({"model_id": "f1245", "pump_series": "f_series", "connection_type": "nibegw"})
        eid = "switch.allow_heating_47371"
        cfg["entities"]["allow_heating_switch"] = eid
        states = {
            eid: {"entity_id": eid, "state": "unavailable", "attributes": {}},
        }
        ha, _, writes = _make_ha_client(states)
        ha._last_states_cache = dict(states)
        asyncio.run(
            ha.apply_controls(
                cfg,
                {"combined": {"auto_heating_enabled": False}, "hotwater": {}, "fan": {}, "rmu40": {}},
            )
        )
        self.assertEqual(writes, [])
        self.assertFalse(ha.allow_heating_restored)


class TestAdvisorAndIssue35DiscoveryFixes(unittest.TestCase):
    def test_curve_fit_filters_real_ha_hotwater_modes_and_flat_weather_wording(self):
        t0 = 1_796_000_000.0
        rows = []
        for i in range(7 * 24):
            rows.append({
                "ts": t0 + i * 3600.0,
                "outdoor_temp": 1.0 + (i % 3) * 0.5,  # flat weather (< 5 C spread)
                "priority_mode": "heating",
                "offset_s1": 1.0,
                "indoor_temp_s1": 21.0,
            })
        for idx, mode in enumerate(("Hot water", "Varmvatten", "20", "cooling")):
            rows[idx * 10]["priority_mode"] = mode
            rows[idx * 10]["offset_s1"] = 9.0
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["pump_settings"]["base_offset_s1"] = 1.0
        cfg["indoor"]["target_s1"] = 21.0

        fit = _curve_fit(rows, cfg, 8.0)
        self.assertEqual(fit["status"], "ok")
        card = _curve_fit_card(fit, 8.0, "f_series")
        assert card is not None
        self.assertEqual(card["level"], "ok")
        self.assertNotIn("kallt och milt", card["body_sv"])
        self.assertNotIn("cold and mild weather alike", card["body_en"])

    def test_issue_35_rejects_manual_defrost_schedule_select_and_s_40940(self):
        prof_mu = resolve_mapping_profile({
            "pump_profile": {"model_id": "f750", "pump_series": "f_series", "connection_type": "myuplink", "climate_systems": 1}
        })
        manual_defrost = {"entity_id": "sensor.tvattstuga_f750_cu_starta_manuell_avfrostning_49740", "state": "0.0", "attributes": {}}
        friday_sched = {"entity_id": "select.tvattstuga_f750_cu_scheduling_komfortlage_fredag_47655", "state": "normal", "attributes": {}}
        self.assertFalse(validate_entity_candidate("defrosting", manual_defrost)[0])
        self.assertFalse(validate_entity_for_profile("defrosting", manual_defrost, prof_mu)[0])
        self.assertFalse(validate_entity_candidate("hotwater_demand_mode", friday_sched)[0])
        self.assertFalse(validate_entity_for_profile("hotwater_demand_mode", friday_sched, prof_mu)[0])

        prof_s = resolve_mapping_profile({
            "pump_profile": {"model_id": "s1256", "pump_series": "s_series", "connection_type": "modbus_tcp", "climate_systems": 1}
        })
        for pat in _MODBUS_TCP_DISCOVERY_RULES["degree_minutes_write"]:
            self.assertIsNone(re.search(pat, "number.s1256_eb103_40940"))
        valid_hw = {"entity_id": "select.f750_hot_water_demand_mode_47041", "state": "normal", "attributes": {}}
        prof_gw = resolve_mapping_profile({
            "pump_profile": {"model_id": "f750", "pump_series": "f_series", "connection_type": "nibegw", "climate_systems": 1}
        })
        self.assertTrue(validate_entity_candidate("hotwater_demand_mode", valid_hw)[0])
        self.assertTrue(validate_entity_for_profile("hotwater_demand_mode", valid_hw, prof_gw)[0])
        self.assertEqual(prof_s["id"], "modbus_tcp")

    def test_eval_lock_routes_do_not_deadlock_and_serialize_with_cycle(self):
        async def _run():
            with tempfile.TemporaryDirectory() as tmp:
                app = NibePilotApp(data_dir=tmp)
                await app.initialize()
                for method, path, payload in (
                    ("POST", "/api/config", {"location": {"price_area": "SE3"}}),
                    ("POST", "/api/mode", {"operation_mode": "simulation"}),
                    ("POST", "/api/quick_modes", {"away_mode_enabled": False}),
                    ("POST", "/api/boost_hotwater", {}),
                    ("POST", "/api/config/reset", {}),
                ):
                    raw = await asyncio.wait_for(
                        route_request(app, method, path, {}, json.dumps(payload).encode("utf-8")),
                        timeout=5.0,
                    )
                    self.assertTrue(raw.startswith(b"HTTP/1.1 200 OK"), f"{path}: {raw[:120]!r}")

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
