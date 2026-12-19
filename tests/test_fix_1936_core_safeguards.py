"""Regression tests for v1.9.36 core safeguards:
1. Wired pump BT1 / BT50 steady readings do not block writes when pump telemetry is alive.
2. Stale wireless battery room sensor & truly dead pump telemetry STILL trigger stale protection.
3. Blocked writes report honest pump offset in explain_cycle, evaluation, and SQLite history_store.
4. VV-AI warmup fallback & Price Levels never push LUXURY into an already-warm tank (Alarm 163 guard).
5. Legacy config keys for disabled GM writes still load cleanly while UI forms omit them (#51).
"""

from __future__ import annotations

import asyncio
import copy
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import ConfigStore, DEFAULT_CONFIG  # noqa: E402
from backend.engine.controller import ControlEngine  # noqa: E402
from backend.engine.explain import explain_cycle  # noqa: E402
from backend.engine.safety_validator import SafetyValidator  # noqa: E402
from backend.ha_client import HomeAssistantClient  # noqa: E402
from backend.main import NibePilotApp  # noqa: E402


class TestCoreSafeguardsV1936(unittest.TestCase):
    @staticmethod
    def _ha_with_states(states_by_id: Dict[str, Dict[str, Any]]) -> HomeAssistantClient:
        ha = HomeAssistantClient()
        ha.base_url = "http://fake-ha/api"
        ha.token = "tok"
        ha.mode = "supervisor"

        async def fake_http(method: str, path: str, payload: Any = None) -> Any:
            if path == "/states":
                return list(states_by_id.values())
            if path.startswith("/states/"):
                eid = path[len("/states/"):]
                return states_by_id.get(eid)
            return {}

        ha._http = fake_http  # type: ignore[method-assign]
        return ha

    def test_steady_wired_outdoor_and_bt50_not_stale_when_pump_heartbeat_is_fresh(self) -> None:
        now = datetime.now(timezone.utc)
        old_iso = (now - timedelta(minutes=571)).isoformat()
        fresh_iso = (now - timedelta(minutes=1)).isoformat()

        db = {
            "sensor.s735_7_cu_em_3x400v_outdoor_temperature": {
                "entity_id": "sensor.s735_7_cu_em_3x400v_outdoor_temperature",
                "state": "-1.4",
                "last_changed": old_iso,
                "last_updated": old_iso,
                "last_reported": old_iso,
                "attributes": {"unit_of_measurement": "°C"},
            },
            "sensor.f370_bt50": {
                "entity_id": "sensor.f370_bt50",
                "state": "21.0",
                "last_changed": old_iso,
                "last_updated": old_iso,
                "last_reported": old_iso,
                "attributes": {"unit_of_measurement": "°C"},
            },
            "sensor.s735_7_cu_em_3x400v_supply_line": {
                "entity_id": "sensor.s735_7_cu_em_3x400v_supply_line",
                "state": "44.5",
                "last_changed": fresh_iso,
                "last_updated": fresh_iso,
                "last_reported": fresh_iso,
                "attributes": {"unit_of_measurement": "°C"},
            },
            "sensor.s735_7_cu_em_3x400v_degree_minutes": {
                "entity_id": "sensor.s735_7_cu_em_3x400v_degree_minutes",
                "state": "-189",
                "last_changed": fresh_iso,
                "last_updated": fresh_iso,
                "last_reported": fresh_iso,
                "attributes": {},
            },
        }
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["operation_mode"] = "active"
        cfg["pump_profile"] = {"model_id": "f1245", "pump_series": "f_series", "connection_type": "nibegw"}
        cfg["entities"].update(
            {
                "outdoor_temp": "sensor.s735_7_cu_em_3x400v_outdoor_temperature",
                "indoor_temp_s1": "sensor.f370_bt50",
                "supply_temp_s1": "sensor.s735_7_cu_em_3x400v_supply_line",
                "degree_minutes": "sensor.s735_7_cu_em_3x400v_degree_minutes",
            }
        )

        ha = self._ha_with_states(db)
        # v1.9.38: the outdoor sensor is exempt only via a verifiable link; here
        # HA's entity registry puts it on the same device as the pump sensors.
        ha._entity_device_ids = {
            "sensor.s735_7_cu_em_3x400v_outdoor_temperature": "dev_s735",
            "sensor.s735_7_cu_em_3x400v_supply_line": "dev_s735",
            "sensor.s735_7_cu_em_3x400v_degree_minutes": "dev_s735",
        }
        ha._entity_device_next_at = float("inf")
        tel, _ = asyncio.run(ha.read_telemetry(cfg))
        self.assertEqual(tel["outdoor_temp"], -1.4)
        self.assertEqual(tel["indoor_temp_s1"], 21.0)
        self.assertFalse(tel.get("_stale_entities"))

        approved, _, _, _ = SafetyValidator.validate_cycle_writes(
            cfg, tel, {"combined": {"offset_s1": 3.0}, "hotwater": {}}, now_ts=now.timestamp(), last_write_ts=0.0
        )
        self.assertTrue(approved)

    def test_dead_pump_or_unavailable_outdoor_or_dead_wireless_room_sensor_still_flags_stale(self) -> None:
        now = datetime.now(timezone.utc)
        old_iso = (now - timedelta(minutes=300)).isoformat()
        fresh_iso = (now - timedelta(minutes=1)).isoformat()

        # Case A: All pump sensors AND outdoor are old -> dead connection -> outdoor IS stale & blocks writes
        db_dead_pump = {
            "sensor.bt1": {
                "entity_id": "sensor.bt1",
                "state": "-1.4",
                "last_updated": old_iso,
                "last_reported": old_iso,
                "attributes": {"unit_of_measurement": "°C"},
            },
            "sensor.bt2": {
                "entity_id": "sensor.bt2",
                "state": "44.5",
                "last_updated": old_iso,
                "last_reported": old_iso,
                "attributes": {"unit_of_measurement": "°C"},
            },
        }
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["operation_mode"] = "active"
        cfg["pump_profile"] = {"model_id": "f1245", "pump_series": "f_series", "connection_type": "nibegw"}
        cfg["entities"].update({"outdoor_temp": "sensor.bt1", "supply_temp_s1": "sensor.bt2"})
        tel_a, _ = asyncio.run(self._ha_with_states(db_dead_pump).read_telemetry(cfg))
        self.assertTrue(any("sensor.bt1" in s for s in (tel_a.get("_stale_entities") or [])))
        ok_a, _, _, _ = SafetyValidator.validate_cycle_writes(
            cfg, tel_a, {"combined": {"offset_s1": 2.0}, "hotwater": {}}, now_ts=now.timestamp(), last_write_ts=0.0
        )
        self.assertFalse(ok_a)

        # Case B: Pump is alive, but outdoor sensor itself is 'unavailable' -> STILL stale & blocks
        db_unavail = {
            "sensor.bt1": {
                "entity_id": "sensor.bt1",
                "state": "unavailable",
                "last_updated": fresh_iso,
                "attributes": {"unit_of_measurement": "°C"},
            },
            "sensor.bt2": {
                "entity_id": "sensor.bt2",
                "state": "44.5",
                "last_updated": fresh_iso,
                "attributes": {"unit_of_measurement": "°C"},
            },
        }
        tel_b, _ = asyncio.run(self._ha_with_states(db_unavail).read_telemetry(cfg))
        self.assertTrue(any("sensor.bt1" in s for s in (tel_b.get("_stale_entities") or [])))
        ok_b, _, _, _ = SafetyValidator.validate_cycle_writes(
            cfg, tel_b, {"combined": {"offset_s1": 2.0}, "hotwater": {}}, now_ts=now.timestamp(), last_write_ts=0.0
        )
        self.assertFalse(ok_b)

        # Case C: Pump is alive, but wireless battery room sensor is frozen -> wireless room sensor STILL stale
        db_dead_aqara = {
            "sensor.bt1": {
                "entity_id": "sensor.bt1",
                "state": "-1.4",
                "last_updated": fresh_iso,
                "attributes": {"unit_of_measurement": "°C"},
            },
            "sensor.bt2": {
                "entity_id": "sensor.bt2",
                "state": "44.5",
                "last_updated": fresh_iso,
                "attributes": {"unit_of_measurement": "°C"},
            },
            "sensor.aqara_living_room": {
                "entity_id": "sensor.aqara_living_room",
                "state": "21.2",
                "last_updated": old_iso,
                "last_reported": old_iso,
                "attributes": {"unit_of_measurement": "°C"},
            },
        }
        cfg["entities"]["indoor_temp_s1"] = "sensor.aqara_living_room"
        tel_c, _ = asyncio.run(self._ha_with_states(db_dead_aqara).read_telemetry(cfg))
        self.assertIsNone(tel_c["indoor_temp_s1"])
        self.assertTrue(any("sensor.aqara_living_room" in s for s in (tel_c.get("_stale_entities") or [])))

    def test_explain_cycle_and_run_cycle_report_actual_offset_when_blocked(self) -> None:
        tel = {"current_offset_s1": 1.0, "outdoor_temp": -1.4, "supply_temp_s1": 33.1, "hotwater_top": 56.5}
        ev = {
            "combined": {"offset_s1": 4.0, "base_offset_s1": 1.0},
            "price": {"offset": 0.6},
            "indoor": {"offset_s1": 2.4, "indoor_temp_s1": 20.7, "target_s1": 22.0},
            "weather": {"offset": 0.0},
            "solar": {},
            "hotwater": {"enabled": False},
        }
        sv_blk, en_blk = explain_cycle(
            "active",
            tel,
            ev,
            actions=None,
            blocked_reason_sv="Blockerad: kritisk utegivare är föråldrad (sensor.bt1).",
            blocked_reason_en="Blocked: critical outdoor sensor is stale (sensor.bt1).",
        )
        self.assertIn("Skrivning blockerad", sv_blk)
        self.assertIn("ligger kvar på +1,0 K", sv_blk)
        self.assertIn("önskat: +4,0 K", sv_blk)
        self.assertIn("sensor.bt1", sv_blk)
        self.assertIn("Writes blocked", en_blk)
        self.assertIn("stays at +1.0 K", en_blk)
        self.assertIn("target: +4.0 K", en_blk)

        # Even without explicit block (e.g. rate limit wait), if nothing was written and cur != new,
        # explain_cycle must NOT falsely claim the pump is already at +4,0 K.
        sv_wait, en_wait = explain_cycle("active", tel, ev, actions=None)
        self.assertIn("ligger kvar på +1,0 K", sv_wait)
        self.assertIn("inväntar skrivning till +4,0 K", sv_wait)
        self.assertIn("stays at +1.0 K", en_wait)

        # Full run_cycle test when writes are blocked while engine wants +4.0 K and pump sits at +1.0 K:
        # evaluation sets write_blocked=True, explain_sv reports stays at +1.0 K (target +4.0 K),
        # and history_store records ACTUAL 1.0 instead of desired 4.0!
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                app = NibePilotApp(data_dir=tmp)
                app.config_store.update(
                    {
                        "operation_mode": "active",
                        "pump_profile": {"model_id": "f1245", "pump_series": "f_series", "connection_type": "nibegw"},
                        "pump_settings": {"base_offset_s1": 1.0},
                        "indoor": {"enabled": True, "target_s1": 22.0, "gain_s1": 2.0, "max_indoor_offset": 3.0},
                        "entities": {
                            "curve_offset_s1": "number.offset_s1",
                            "outdoor_temp": "sensor.bt1",
                            "indoor_temp_s1": "sensor.room",
                            "supply_temp_s1": "sensor.bt2",
                        },
                    }
                )
                now_dt = datetime.now(timezone.utc)
                now = now_dt.isoformat()
                old = (now_dt - timedelta(minutes=300)).isoformat()
                states = {
                    "number.offset_s1": {"entity_id": "number.offset_s1", "state": "1.0", "last_updated": now, "attributes": {"min": -10, "max": 10, "step": 1}},
                    "sensor.bt1": {"entity_id": "sensor.bt1", "state": "-1.4", "last_updated": old, "last_reported": old, "attributes": {"unit_of_measurement": "°C"}},
                    "sensor.room": {"entity_id": "sensor.room", "state": "20.5", "last_updated": now, "attributes": {"unit_of_measurement": "°C"}},
                    "sensor.bt2": {"entity_id": "sensor.bt2", "state": "35.0", "last_updated": old, "last_reported": old, "attributes": {"unit_of_measurement": "°C"}},
                }
                app.ha = self._ha_with_states(states)
                app.history_store._last_sample_ts = 0.0
                res = await app.run_cycle()
                self.assertTrue(res["write_blocked"])
                self.assertEqual(res["combined"]["offset_s1"], 4.0)
                self.assertIn("Skrivning blockerad", res["explain_sv"])
                self.assertIn("ligger kvar på +1,0 K", res["explain_sv"])
                self.assertIn("önskat: +4,0 K", res["explain_sv"])
                hist = app.history_store.get_history(hours=1)
                self.assertTrue(hist)
                self.assertEqual(hist[-1]["offset_s1"], 1.0)

        asyncio.run(_run())

        # Also verify foreign_change intentional pause on curve_offset_s1 surfaces write_blocked & honest offset
        async def _run_foreign_pause() -> None:
            import time as _time

            with tempfile.TemporaryDirectory() as tmp:
                app = NibePilotApp(data_dir=tmp)
                app.config_store.update(
                    {
                        "operation_mode": "active",
                        "pump_profile": {"model_id": "f1245", "pump_series": "f_series", "connection_type": "nibegw"},
                        "pump_settings": {"base_offset_s1": 1.0},
                        "indoor": {"enabled": True, "target_s1": 22.0, "gain_s1": 2.0, "max_indoor_offset": 3.0},
                        "entities": {
                            "curve_offset_s1": "number.offset_s1",
                            "outdoor_temp": "sensor.bt1",
                            "indoor_temp_s1": "sensor.room",
                            "supply_temp_s1": "sensor.bt2",
                        },
                    }
                )
                now_iso = datetime.now(timezone.utc).isoformat()
                states = {
                    "number.offset_s1": {"entity_id": "number.offset_s1", "state": "1.0", "last_updated": now_iso, "attributes": {"min": -10, "max": 10, "step": 1}},
                    "sensor.bt1": {"entity_id": "sensor.bt1", "state": "-1.4", "last_updated": now_iso, "attributes": {"unit_of_measurement": "°C"}},
                    "sensor.room": {"entity_id": "sensor.room", "state": "20.5", "last_updated": now_iso, "attributes": {"unit_of_measurement": "°C"}},
                    "sensor.bt2": {"entity_id": "sensor.bt2", "state": "35.0", "last_updated": now_iso, "attributes": {"unit_of_measurement": "°C"}},
                }
                app.ha = self._ha_with_states(states)
                app.ha._known_values["number.offset_s1"] = "1.0"
                app.ha._write_fail_backoff["number.offset_s1"] = (_time.monotonic() + 3600.0, 1, "foreign_change")
                app.history_store._last_sample_ts = 0.0
                res = await app.run_cycle()
                self.assertTrue(res["write_blocked"])
                self.assertEqual(res["combined"]["offset_s1"], 2.0)
                self.assertIn("extern ändring", res["write_block_reason_sv"])
                self.assertIn("ligger kvar på +1,0 K", res["explain_sv"])
                self.assertIn("önskat: +2,0 K", res["explain_sv"])
                hist = app.history_store.get_history(hours=1)
                self.assertTrue(hist)
                self.assertEqual(hist[-1]["offset_s1"], 1.0)

        asyncio.run(_run_foreign_pause())

    def test_warmup_and_warm_tank_cap_luxury_to_prevent_alarm_163(self) -> None:
        tz = timezone(timedelta(hours=1))
        t_cheap = datetime(2026, 12, 15, 3, 0, tzinfo=tz).timestamp()
        slots = [
            {
                "start_ts": t_cheap + h * 3600,
                "end_ts": t_cheap + (h + 1) * 3600,
                "price": 0.20 if h == 0 else (2.50 if h in (1, 2) else 1.20),
            }
            for h in range(24)
        ]

        with tempfile.TemporaryDirectory() as tmp:
            eng = ControlEngine(data_dir=tmp, seed_demo=False)
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["price"].update({"enabled": True, "pricing_mode": "fixed", "fixed_very_cheap_sek": 0.50})
            cfg["hotwater"].update(
                {
                    "enabled": True,
                    "strategy": "vv_ai",
                    "vv_ai_use_price": True,
                    "vv_ai_cycle_weeks": 2,
                    "stop_temp_normal_c": 52.0,
                    "hw_mode_very_cheap": "luxury",
                }
            )
            # 1. During VV-AI warmup fallback with VERY_CHEAP price, cap luxury -> normal even when tank is cool
            res_warm = eng.evaluate(cfg, {"hotwater_top": 48.0, "hw_stop_normal": 52.0}, [], slots, now_ts=t_cheap)
            self.assertEqual(res_warm["price"]["hw_level"], "VERY_CHEAP")
            self.assertEqual(res_warm["hotwater"]["demand_mode"], "normal")
            self.assertFalse(res_warm["hotwater"]["trigger_temp_lux"])
            self.assertFalse(any(s.get("hw_mode") == "luxury" for s in res_warm["schedule"]))

            # 2. In explicit price_levels strategy: tank already warm (53.7 >= 52.0) -> skip LUXURY (-> normal)
            cfg_pl = copy.deepcopy(cfg)
            cfg_pl["hotwater"]["strategy"] = "price_levels"
            res_hot = eng.evaluate(cfg_pl, {"hotwater_top": 53.7, "hw_stop_normal": 52.0}, [], slots, now_ts=t_cheap)
            self.assertEqual(res_hot["price"]["hw_level"], "VERY_CHEAP")
            self.assertEqual(res_hot["hotwater"]["demand_mode"], "normal")
            self.assertFalse(res_hot["hotwater"]["trigger_temp_lux"])

            # 3. In price_levels when tank is actually below normal stop (46.0 < 52.0) -> LUXURY allowed
            res_cool = eng.evaluate(cfg_pl, {"hotwater_top": 46.0, "hw_stop_normal": 52.0}, [], slots, now_ts=t_cheap)
            self.assertEqual(res_cool["price"]["hw_level"], "VERY_CHEAP")
            self.assertEqual(res_cool["hotwater"]["demand_mode"], "luxury")
            self.assertTrue(res_cool["hotwater"]["trigger_temp_lux"])

    def test_legacy_gm_write_config_loads_cleanly_while_ui_hides_dead_controls(self) -> None:
        import json

        legacy_raw = {
            "indoor": {"enabled": True, "dm_brake_enabled": True, "dm_reset_enabled": True},
            "price": {"enabled": True, "fast_start_dm_enabled": True},
            "entities": {"degree_minutes_write": "number.degree_minutes_43005"},
        }
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "config.json").write_text(json.dumps(legacy_raw), encoding="utf-8")
            store = ConfigStore(data_dir=tmp)
            cleaned = store.get()
            self.assertTrue(cleaned["indoor"]["dm_brake_enabled"])
            self.assertTrue(cleaned["price"]["fast_start_dm_enabled"])
            self.assertFalse(store.load_warnings)

        forms_js = (Path(__file__).resolve().parent.parent / "nibepilot/frontend/js/forms.js").read_text(encoding="utf-8")
        app_js = (Path(__file__).resolve().parent.parent / "nibepilot/frontend/app.js").read_text(encoding="utf-8")
        self.assertNotIn("indoor.dm_brake_enabled", forms_js)
        self.assertNotIn("indoor.dm_reset_enabled", forms_js)
        self.assertNotIn("price.fast_start_dm_enabled", forms_js)
        self.assertNotIn('["writes", "degree_minutes_write"', forms_js)
        self.assertNotIn("indoor.dm_brake_enabled", app_js)
        self.assertNotIn("price.fast_start_dm_enabled", app_js)


if __name__ == "__main__":
    unittest.main()
