"""Independent review regression tests for NibePilot v1.9.13.

Written by the review agent (2026-12-11). These pin gaps the v1.9.13
test file does not cover:

- The P2-8 myUplink allowlist rejects Oscar Sandstedt's own
  hot-water demand entity (``select.nibe_s325_comfort_mode``) although
  the same name is accepted by the backend discovery regexes
  (entity_specs.py) and the frontend write semantics
  (entity_picker.js). That test FAILS on the current tree on purpose:
  it pins a P1 found in review. Everything else here passes.
- The P1-2 ``last_apply_any_failed`` flag is only exercised through a
  mocked ``apply_controls`` in test_fix_1913_backend.py; here it is
  driven through the real ``apply_controls`` with a backoff-skipped
  write.
- The frontend/backend contract from the 1.9.13 review: every field
  the frontend reads (stats_24h windows, daily rows, schedule slots)
  actually exists in the backend answer with the right shape.
- The P2-9 single-strong-hit myUplink detection, end to end at
  config-load level (Oscar case with a single mapped entity).

S-series/myUplink is mock-tested only throughout.
"""

from __future__ import annotations

import asyncio
import copy
import json
import sys
import tempfile
import time
import unittest
from datetime import timedelta
from pathlib import Path

PROJECT_APP_DIR = Path(__file__).resolve().parent.parent / "nibepilot"
sys.path.insert(0, str(PROJECT_APP_DIR))

from backend.config_store import ConfigStore, DEFAULT_CONFIG  # noqa: E402
from backend.engine.controller import ControlEngine  # noqa: E402
from backend.entity_specs import resolve_mapping_profile, validate_write_target  # noqa: E402
from backend.ha_client import HomeAssistantClient  # noqa: E402
from backend.history_store import HistoryStore  # noqa: E402
from backend.main import NibePilotApp  # noqa: E402
from backend.tz_util import local_dt  # noqa: E402


def _myuplink_cfg():
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["pump_profile"].update(
        {"model_id": "s325", "pump_series": "s_series", "connection_type": "myuplink"}
    )
    return cfg


class TestReviewP1ComfortMode(unittest.TestCase):
    def test_p2_8_comfort_mode_hotwater_demand_allowed(self):
        """P1 (review): Oscar's hot-water demand entity must validate.

        ``select.nibe_s325_comfort_mode`` is the entity id in the
        repo's own 1.9.9 Oscar regression fixture (test_fix_199). The
        backend discovery regexes accept ``comfort.*mode`` for
        hotwater_demand_mode (entity_specs.py, three profiles) and the
        frontend write semantics accept it too (entity_picker.js) —
        only the new v1.9.13 ``_MYUPLINK_WRITE_PARAM_SLUGS`` allowlist
        omits it, so ``apply_controls`` silently skips every VV-mode
        write for such a config. FAILS until the slug is added.
        """
        prof = resolve_mapping_profile(_myuplink_cfg())
        self.assertEqual(prof["id"], "myuplink")
        ok, reason = validate_write_target(
            "hotwater_demand_mode",
            {
                "entity_id": "select.nibe_s325_comfort_mode",
                "state": "Normal",
                "attributes": {
                    "friendly_name": "Comfort mode",
                    "options": ["Economy", "Normal", "Luxury"],
                },
            },
            prof,
        )
        self.assertTrue(ok, reason)


class TestReviewMyuplinkAllowlistAudit(unittest.TestCase):
    """P1-1/P2-3 audit: every allowlisted key accepts its canonical
    myUplink parameter name, and a mapping the allowlist blocks is
    surfaced as a load warning instead of silently unplayable."""

    def test_canonical_myuplink_write_entities_validate(self):
        prof = resolve_mapping_profile(_myuplink_cfg())
        cases = {
            "curve_offset_s1": "number.nibe_s325_heating_offset_climate_system_1",
            "curve_offset_s2": "number.nibe_s325_heating_offset_climate_system_2",
            "heat_curve_write_s1": "number.nibe_s325_heating_curve_climate_system_1",
            "degree_minutes_write": "number.nibe_s325_degree_minutes",
            "hotwater_demand_mode": "select.nibe_s325_hot_water_demand",
        }
        for key, eid in cases.items():
            ok, reason = validate_write_target(
                key, {"entity_id": eid, "state": "0", "attributes": {}}, prof
            )
            self.assertTrue(ok, f"{key} {eid}: {reason}")

    def test_degree_minutes_current_value_variants_validate(self):
        prof = resolve_mapping_profile(_myuplink_cfg())
        for eid in (
            "number.nibe_s325_current_value",
            "number.nibe_s325_aktuellt_varde",
        ):
            ok, reason = validate_write_target(
                "degree_minutes_write",
                {"entity_id": eid, "state": "0", "attributes": {"unit_of_measurement": "DM"}},
                prof,
            )
            self.assertTrue(ok, f"{eid}: {reason}")

    def test_comfort_mode_variants_validate(self):
        prof = resolve_mapping_profile(_myuplink_cfg())
        for eid in (
            "select.nibe_s325_comfort_mode",
            "select.nibe_s325_komfortlage",
        ):
            ok, reason = validate_write_target(
                "hotwater_demand_mode",
                {"entity_id": eid, "state": "Normal", "attributes": {}},
                prof,
            )
            self.assertTrue(ok, f"{eid}: {reason}")

    def test_bare_offset_mapping_blocked_but_warned_at_load(self):
        """P2-3: a bare 'offset' curve entity is blocked by the
        allowlist (no myUplink parameter evidence) but must not go
        silently unplayable: load reports it as a config warning and
        keeps the mapping so the user can re-map it."""
        with tempfile.TemporaryDirectory() as tmpdir:
            Path(tmpdir, "config.json").write_text(
                json.dumps({
                    "pump_profile": {"model_id": "s325", "pump_series": "s_series", "connection_type": "myuplink"},
                    "entities": {"curve_offset_s1": "number.nibe_s325_offset"},
                }),
                encoding="utf-8",
            )
            store = ConfigStore(data_dir=tmpdir)
            loaded = store.get()
            self.assertEqual(loaded["entities"]["curve_offset_s1"], "number.nibe_s325_offset")
            blocked = [w for w in store.load_warnings if "Blockerad skrivmappning" in w]
            self.assertEqual(len(blocked), 1, store.load_warnings)
            self.assertIn("curve_offset_s1", blocked[0])
            # A blocked mapping is a visibility problem, not a safety
            # fault: it must not force simulation on its own.
            self.assertEqual(loaded["operation_mode"], DEFAULT_CONFIG["operation_mode"])

    def test_comfort_mode_mapping_has_no_blocked_warning_at_load(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            Path(tmpdir, "config.json").write_text(
                json.dumps({
                    "pump_profile": {"model_id": "s325", "pump_series": "s_series", "connection_type": "myuplink"},
                    "entities": {"hotwater_demand_mode": "select.nibe_s325_comfort_mode"},
                }),
                encoding="utf-8",
            )
            store = ConfigStore(data_dir=tmpdir)
            store.get()
            self.assertFalse(
                [w for w in store.load_warnings if "Blockerad skrivmappning" in w],
                store.load_warnings,
            )


class TestReviewP12Wiring(unittest.TestCase):
    def test_backoff_skipped_write_sets_last_apply_any_failed(self):
        """P1-2 wiring: a real backoff-skipped write must flag the cycle.

        test_fix_1913_backend.py only drives this through a mocked
        ``apply_controls``. Here the real ``apply_controls`` is used:
        the fan write is skipped by an active backoff, so no HTTP
        write is attempted and ``last_apply_any_failed`` must be True
        (main.py withholds ``_last_write_ts`` and retries next cycle).
        """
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
            ha._write_fail_backoff = {
                fan_eid: (time.monotonic() + 900.0, 2, "earlier write failure")
            }
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["operation_mode"] = "active"
            cfg["pump_profile"].update(
                {"model_id": "f1245", "pump_series": "f_series", "connection_type": "nibegw"}
            )
            cfg["entities"]["fan_speed_mode"] = fan_eid
            evaluation = {
                "combined": {"auto_heating_enabled": True, "offset_s1": 0.0},
                "hotwater": {}, "rmu40": {},
                "fan": {"applicable": True, "enabled": True, "target_speed": "normal"},
            }
            actions = await ha.apply_controls(cfg, evaluation)
            self.assertEqual(actions, [])
            self.assertEqual(writes, [])
            self.assertTrue(ha.last_apply_any_failed)

        asyncio.run(_run())


class TestReviewFrontendBackendContract(unittest.TestCase):
    def test_stats_24h_has_all_frontend_fields(self):
        """Contract: every field the frontend reads exists in stats_24h.

        Frontend reads (app.js renderEnergyWindows/renderKpis):
        aux_heater_kwh_24h, aux_heater_kwh_estimated, heater_power_mapped,
        heater_kwh_windows, house_kwh_windows, pump_kwh_windows,
        house_power_mapped, pump_power_mapped, pump_energy_self_measured,
        pump_self_measures_consumption, cop_available, cop_24h, cop_windows.
        Each window object must carry kwh, days_measured, days_total,
        complete, cost_sek, cost_complete, prev_kwh, prev_cost_sek,
        prev_complete, diff_kwh, diff_cost_sek, diff_pct.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            app = NibePilotApp(data_dir=tmpdir)
            stats = app._stats_24h()
            for key in (
                "aux_heater_kwh_24h", "aux_heater_kwh_estimated",
                "aux_heater_kwh_24h_estimated",
                "heater_power_mapped", "heater_kwh_windows",
                "house_kwh_windows", "pump_kwh_windows",
                "house_power_mapped", "pump_power_mapped",
                "pump_energy_self_measured", "pump_self_measures_consumption",
                "cop_available", "cop_24h", "cop_windows",
            ):
                self.assertIn(key, stats, key)
            window_keys = {
                "kwh", "days_measured", "days_total", "complete",
                "cost_sek", "cost_complete", "prev_kwh", "prev_cost_sek",
                "prev_days_measured", "prev_complete", "diff_kwh", "diff_cost_sek", "diff_pct",
            }
            for win_name in ("heater_kwh_windows", "house_kwh_windows", "pump_kwh_windows"):
                for label in ("7d", "30d", "180d", "365d"):
                    self.assertEqual(set(stats[win_name][label].keys()), window_keys, f"{win_name}[{label}]")
            # Demo/F1245 contract: COP is hidden (false/None), never fabricated.
            self.assertFalse(stats["cop_available"])
            self.assertIsNone(stats["cop_24h"])
            self.assertIsNone(stats["cop_windows"])

    def test_daily_rows_carry_heater_kwh_and_estimated_flag(self):
        """Contract: daily rows carry heater_kwh + heater_kwh_estimated."""
        with tempfile.TemporaryDirectory() as tmpdir:
            hs = HistoryStore(tmpdir)
            day = (local_dt(time.time(), None).date() - timedelta(days=1)).strftime("%Y-%m-%d")
            with hs._conn_ctx() as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO daily_summary (day, heater_kwh, heater_cost_sek, house_kwh)"
                    " VALUES (?, ?, ?, ?)",
                    (day, 5.0, 4.5, 10.0),
                )
            hs._last_rollup_ts = time.time()
            rows = {r["day"]: r for r in hs.get_daily_history(days=2)["days"]}
            self.assertIn(day, rows)
            self.assertEqual(rows[day]["heater_kwh"], 5.0)
            self.assertIs(rows[day]["heater_kwh_estimated"], False)
            self.assertEqual(rows[day]["house_kwh"], 10.0)

    def test_schedule_real_prices_are_not_price_unknown(self):
        """Contract: schedule slots with real prices carry price_unknown=False.

        (test_fix_1913_backend.py only covers the fabricated-price side.)
        """
        eng = ControlEngine(seed_demo=False)
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["hotwater"]["enabled"] = True
        cfg["hotwater"]["demand_mode"] = "normal"
        now = 1_760_000_000.0
        forecast = [{"ts": now + i * 3600.0, "temp": -2.0} for i in range(37)]
        slots = [
            {
                "start_ts": now + i * 3600.0, "end_ts": now + (i + 1) * 3600.0,
                "adj_price": 1.0, "price": 1.0,
                "heat_level": "NORMAL", "hw_level": "NORMAL",
            }
            for i in range(37)
        ]
        ev = eng.evaluate(cfg, {"hotwater_top": 50.0}, forecast, slots, now_ts=now)
        self.assertTrue(ev["schedule"])
        for slot in ev["schedule"]:
            self.assertIs(slot.get("price_unknown"), False)
            # P3-1 contract: a non-blocked hour carries a target temp,
            # a blocked hour (code 0) carries None — never 0.0.
            if slot.get("hw_mode_code", 0) > 0:
                self.assertIsNotNone(slot.get("hw_target_temp"))
            else:
                self.assertIsNone(slot.get("hw_target_temp"))


class TestReviewSingleEntityMigration(unittest.TestCase):
    def test_single_heating_offset_entity_migrates_to_myuplink_at_load(self):
        """P2-9 end to end: one mapped myUplink entity migrates 'auto'.

        Oscar-style config with ONLY the curve offset mapped (the case
        the old '>= 2 name hits' rule missed). Load-time migration must
        land on myuplink, verified.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            Path(tmpdir, "config.json").write_text(
                json.dumps({
                    "pump_profile": {"model_id": "f2050_vvm_s", "connection_type": "auto"},
                    "entities": {"curve_offset_s1": "number.nibe_s325_heating_offset_climate_system_1"},
                }),
                encoding="utf-8",
            )
            loaded = ConfigStore(data_dir=tmpdir).get()
            self.assertEqual(loaded["pump_profile"]["connection_type"], "myuplink")
            self.assertTrue(resolve_mapping_profile(loaded)["verified"])


class TestReviewEvalLockPy39(unittest.TestCase):
    def test_construct_without_running_loop_then_run_cycle(self):
        """Regression (PR #23 CI, Python 3.9): NibePilotApp.__init__ must
        not create asyncio.Lock() — on 3.9 that binds the running event
        loop at creation and raises RuntimeError when constructed
        synchronously (no loop in MainThread). The lock is created lazily
        by _get_eval_lock() inside run_cycle instead.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            app = NibePilotApp(data_dir=tmpdir)
            self.assertIsNone(app._eval_lock)
            result = asyncio.run(app.run_cycle(force_write=False))
            self.assertIsNotNone(app._eval_lock)
            self.assertIsInstance(result, dict)


if __name__ == "__main__":
    unittest.main()
