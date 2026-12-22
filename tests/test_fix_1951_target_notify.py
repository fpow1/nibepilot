"""v1.9.51: #76 external indoor target S1 from HA + #1 notification after confirmed pump write."""

from __future__ import annotations

import asyncio
import copy
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import DEFAULT_CONFIG, ConfigStore  # noqa: E402
from backend.engine.controller import ControlEngine  # noqa: E402
from backend.entity_specs import ENTITY_SPECS, validate_runtime_entity_value  # noqa: E402
from backend.ha_client import HomeAssistantClient  # noqa: E402
from backend.main import NibePilotApp  # noqa: E402

DAY0 = 1_765_666_800.0


class TestExternalIndoorTargetS1(unittest.TestCase):
    def test_external_target_entity_spec_and_telemetry_bounds(self) -> None:
        self.assertIn("indoor_target_s1", ENTITY_SPECS)
        spec = ENTITY_SPECS["indoor_target_s1"]
        self.assertEqual(spec["access"], "read")
        self.assertEqual(spec["domains"], ("input_number", "number", "sensor"))
        self.assertEqual(spec["value_range"], (15.0, 25.0))

        ok_obj = {"entity_id": "input_number.house_target", "state": "20.5", "attributes": {"unit_of_measurement": "°C"}}
        val, err = validate_runtime_entity_value("indoor_target_s1", ok_obj, 20.5)
        self.assertEqual((val, err), (20.5, None))

        for bad_val in (14.9, 25.1):
            v, e = validate_runtime_entity_value("indoor_target_s1", {**ok_obj, "state": str(bad_val)}, bad_val)
            self.assertIsNone(v)
            self.assertIsNotNone(e)

        for bad_unit in ("°F", "%"):
            bad_obj = {"entity_id": "input_number.house_target", "state": "20.5", "attributes": {"unit_of_measurement": bad_unit}}
            v, e = validate_runtime_entity_value("indoor_target_s1", bad_obj, 20.5)
            self.assertIsNone(v)
            self.assertIsNotNone(e)

        # Telemetry read via HomeAssistantClient
        ha = HomeAssistantClient()
        ha.base_url = "http://mock-ha/api"
        ha.token = "tok"
        ha.mode = "supervisor"
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["entities"]["indoor_target_s1"] = "input_number.house_target"
        cfg["entities"]["outdoor_temp"] = "sensor.out_40004"

        async def run_read(raw_state: str) -> Any:
            now_iso = datetime.now(timezone.utc).isoformat()
            states = {
                "sensor.out_40004": {"entity_id": "sensor.out_40004", "state": "2.0", "last_updated": now_iso, "last_reported": now_iso, "attributes": {"unit_of_measurement": "°C"}},
                "input_number.house_target": {"entity_id": "input_number.house_target", "state": raw_state, "last_updated": now_iso, "last_reported": now_iso, "attributes": {"unit_of_measurement": "°C"}},
            }

            async def fake_http(method: str, path: str, payload: Any = None, timeout: float = 8.0) -> Any:
                if path.startswith("/states/"):
                    return states[path.split("/states/", 1)[1]]
                return list(states.values())

            ha._http = fake_http  # type: ignore[method-assign]
            tel, _ = await ha.read_telemetry(cfg)
            return tel.get("indoor_target_s1")

        self.assertEqual(asyncio.run(run_read("22.5")), 22.5)
        self.assertIsNone(asyncio.run(run_read("unavailable")))
        self.assertIsNone(asyncio.run(run_read("30.0")))

    def test_external_target_propagates_to_all_subsystems_without_mutating_config(self) -> None:
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["pump_profile"].update({"model_id": "f1245", "pump_type": "ground", "pump_series": "f_series"})
        cfg["entities"]["indoor_target_s1"] = "input_number.house_target"
        cfg["indoor"].update({"enabled": True, "target_s1": 20.0, "gain_s1": 2.0, "deadband_c": 0.1})
        cfg["price"].update({
            "enabled": True,
            "min_indoor_guard_enabled": True,
            "min_indoor_offset_c": -0.5,  # floor = 22.5 - 0.5 = 22.0
            "max_indoor_guard_enabled": True,
            "max_indoor_offset_c": 0.5,   # ceiling = 22.5 + 0.5 = 23.0
            "max_boost_offset": 2.0,
            "max_cut_offset": 2.0,
            "hourly_plan_enabled": False,
        })
        cfg["safety"].update({
            "heater_guard_enabled": True,
            "heater_start_dm": -400.0,
            "heater_start_from_pump": False,
            "heater_margin_dm": 90.0,
            "heater_guard_indoor_drop_c": 1.0,
        })
        # Expensive prices so price control tries to cut (tests floor)
        exp_slots = [{"start_ts": DAY0 + h * 3600, "end_ts": DAY0 + (h + 1) * 3600, "price": 3.0 if h == 0 else 1.0} for h in range(24)]
        eng = ControlEngine(seed_demo=False)
        res = eng.evaluate(
            cfg,
            {"outdoor_temp": 2.0, "indoor_temp_s1": 21.0, "indoor_target_s1": 22.5, "degree_minutes": -350.0, "current_offset_s1": 0.0},
            [],
            exp_slots,
            now_ts=DAY0 + 1800,
        )
        # Indoor sees 22.5 from HA (never 20.0)
        self.assertEqual(res["indoor"]["target_s1"], 22.5)
        self.assertEqual(res["indoor"]["target_s1_source"], "ha")
        self.assertEqual(res["indoor"]["target_s1_entity"], "input_number.house_target")
        # Price floor blocks cut at 21.0 < 22.0 (even though 21.0 > 20.0 config target!)
        self.assertTrue(res["price"]["indoor_floor_blocked"])
        # Heater guard allows indoor boost since 21.0 is 1.5°C below 22.5 (> 1.0 drop limit)
        self.assertTrue(res["combined"].get("heater_guard", {}).get("latched"))
        self.assertGreater(res["combined"]["offset_s1"], 0.0)
        self.assertNotIn("håller tillbaka inne-höjning", res["combined"].get("reason_sv", ""))
        # Config must NEVER be mutated
        self.assertEqual(cfg["indoor"]["target_s1"], 20.0)

        # Ceiling check: cheap hour at 22.7 (< 23.0 = 22.5 + 0.5) must NOT block boost
        cheap_slots = [{"start_ts": DAY0 + h * 3600, "end_ts": DAY0 + (h + 1) * 3600, "price": 0.2 if h == 0 else 2.0} for h in range(24)]
        eng2 = ControlEngine(seed_demo=False)
        res2 = eng2.evaluate(
            cfg,
            {"outdoor_temp": 2.0, "indoor_temp_s1": 22.7, "indoor_target_s1": 22.5, "degree_minutes": -100.0, "current_offset_s1": 0.0},
            [],
            cheap_slots,
            now_ts=DAY0 + 1800,
        )
        self.assertFalse(res2["price"].get("indoor_ceiling_blocked", False))
        # At 23.1 (> 23.0) ceiling MUST block boost
        eng3 = ControlEngine(seed_demo=False)
        res3 = eng3.evaluate(
            cfg,
            {"outdoor_temp": 2.0, "indoor_temp_s1": 23.1, "indoor_target_s1": 22.5, "degree_minutes": -100.0, "current_offset_s1": 0.0},
            [],
            cheap_slots,
            now_ts=DAY0 + 1800,
        )
        self.assertTrue(res3["price"].get("indoor_ceiling_blocked", False))

        # Away preheat uses 22.5 (deficit = 22.5 - 21.0 = 1.5°C, higher than against 20.0!)
        cfg_away = copy.deepcopy(cfg)
        ret_dt = datetime.now(timezone.utc) + timedelta(hours=2)
        cfg_away["quick_modes"].update({"away_mode_enabled": True, "away_preheat_enabled": True, "away_return_at": ret_dt.strftime("%Y-%m-%dT%H:%M")})
        eng_ext = ControlEngine(seed_demo=False)
        res_ext = eng_ext.evaluate(
            cfg_away,
            {"outdoor_temp": 2.0, "indoor_temp_s1": 19.5, "indoor_target_s1": 22.5, "current_offset_s1": 0.0},
            [],
            [],
        )
        eng_cfg = ControlEngine(seed_demo=False)
        cfg_no_ext = copy.deepcopy(cfg_away)
        cfg_no_ext["entities"]["indoor_target_s1"] = ""
        res_cfg = eng_cfg.evaluate(
            cfg_no_ext,
            {"outdoor_temp": 2.0, "indoor_temp_s1": 19.5, "current_offset_s1": 0.0},
            [],
            [],
        )
        self.assertGreater(res_ext["away"]["required_preheat_hours"], res_cfg["away"]["required_preheat_hours"])

    def test_external_target_missing_or_invalid_falls_back_and_logs_once(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            app = NibePilotApp(data_dir=d)
            app.config_store.update({
                "entities": {"indoor_target_s1": "input_number.house_target"},
                "indoor": {"enabled": True, "target_s1": 20.0},
            })
            app.history_store.clear_logs()

            async def fake_read(raw_val: Any) -> Dict[str, Any]:
                async def _rt(_cfg: Any) -> Tuple[Dict[str, Any], Dict[str, Any]]:
                    return {"outdoor_temp": 2.0, "indoor_temp_s1": 20.0, "indoor_target_s1": raw_val, "current_offset_s1": 0.0}, {}

                app.ha.read_telemetry = _rt  # type: ignore[method-assign]
                return await app.run_cycle(force_write=False)

            # 3 cycles with missing target -> fallback to 20.0, logged ONCE.
            for _ in range(3):
                ev = asyncio.run(fake_read(None))
                self.assertEqual(ev["indoor"]["target_s1"], 20.0)
                self.assertEqual(ev["indoor"]["target_s1_source"], "config_fallback")
            fb_logs = [r for r in app.history_store.get_logs(50) if "input_number.house_target" in r["msg_sv"]]
            self.assertEqual(len(fb_logs), 1)

            # Recover with valid value, then drop again -> logged a second time.
            ev_ok = asyncio.run(fake_read(21.5))
            self.assertEqual(ev_ok["indoor"]["target_s1"], 21.5)
            self.assertEqual(ev_ok["indoor"]["target_s1_source"], "ha")

            asyncio.run(fake_read(29.0))  # out of bounds -> fallback
            fb_logs2 = [r for r in app.history_store.get_logs(50) if "input_number.house_target" in r["msg_sv"]]
            self.assertEqual(len(fb_logs2), 2)
            self.assertEqual(app.config_store.get()["indoor"]["target_s1"], 20.0)


class TestWriteNotificationOnConfirm(unittest.TestCase):
    def test_write_notify_config_defaults_and_validation(self) -> None:
        from backend.config_store import export_config_defaults_for_client

        self.assertIs(DEFAULT_CONFIG["safety"]["write_notify_enabled"], False)
        self.assertEqual(DEFAULT_CONFIG["safety"]["write_notify_target"], "")
        self.assertEqual(DEFAULT_CONFIG["safety"]["write_notify_max_per_hour"], 6)

        defs = export_config_defaults_for_client()["safety"]
        self.assertIn("write_notify_enabled", defs)
        self.assertIn("write_notify_max_per_hour", defs)
        self.assertNotIn("write_notify_target", defs)

        with tempfile.TemporaryDirectory() as d:
            cs = ConfigStore(data_dir=d)
            for good in ("", "notify.mobile_app_phone", "script.nibe_changed"):
                cs.update({"safety": {"write_notify_target": good}})
                self.assertEqual(cs.get()["safety"]["write_notify_target"], good)
            for bad in ("light.turn_on", "homeassistant.restart", "notify.", "bad service"):
                with self.assertRaises(ValueError, msg=f"Should reject {bad!r}"):
                    cs.update({"safety": {"write_notify_target": bad}})

    def test_write_notify_fires_only_after_confirmed_readback(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as d:
                app = NibePilotApp(data_dir=d)
                app.ha.base_url = "http://mock-ha/api"
                app.ha.token = "tok"
                app.ha.mode = "supervisor"
                calls: List[Tuple[str, str, Dict[str, Any]]] = []

                async def fake_http(method: str, path: str, payload: Any = None, timeout: float = 8.0) -> Any:
                    calls.append((method, path, payload))
                    return {}

                app.ha._http = fake_http  # type: ignore[method-assign]
                app.config_store.update({
                    "safety": {"write_notify_enabled": True, "write_notify_target": "notify.mobile_app_freddie"},
                })

                # Queued write (not yet read back) -> NO notification!
                app.ha._known_values["number.offset_s1"] = "2.0"
                app.ha._last_states_cache["number.offset_s1"] = {"entity_id": "number.offset_s1", "state": "3.0"}
                app.ha._queue_verify("number.offset_s1", "curve_offset_s1")
                app.ha._pending_verify["number.offset_s1"]["at"] -= 120.0
                self.assertEqual(await app._dispatch_write_notifications(app.config_store.get()), 0)
                self.assertEqual(calls, [])

                # Read-back mismatch & timeout -> NO notification!
                app.ha._pending_verify["number.offset_s1"]["at"] -= 700.0
                app.ha._pending_verify["number.offset_s1"]["checks"] = 2
                app.ha.verify_pending_writes({"number.offset_s1": {"state": "2.0"}})
                self.assertEqual(await app._dispatch_write_notifications(app.config_store.get()), 0)
                self.assertEqual(calls, [])

                # Late confirmation -> notification fires in background task!
                self.assertTrue(app.ha._confirm_late_write("number.offset_s1", "3.0"))
                sent = await app._dispatch_write_notifications(app.config_store.get())
                await asyncio.gather(*list(app._pending_notify_tasks))
                self.assertEqual(sent, 1)
                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0][1], "/services/notify/mobile_app_freddie")
                self.assertIn("title", calls[0][2])
                self.assertIn("message", calls[0][2])

                # Normal confirmation -> script.* target works!
                app.config_store.update({"safety": {"write_notify_target": "script.pump_log"}})
                app.ha._known_values["number.offset_s1"] = "3.0"
                app.ha._last_states_cache["number.offset_s1"] = {"entity_id": "number.offset_s1", "state": "2.0"}
                app.ha._queue_verify("number.offset_s1", "curve_offset_s1")
                app.ha._pending_verify["number.offset_s1"]["at"] -= 120.0
                app.ha.verify_pending_writes({"number.offset_s1": {"state": "2.0"}})
                self.assertEqual(await app._dispatch_write_notifications(app.config_store.get()), 1)
                await asyncio.gather(*list(app._pending_notify_tasks))
                self.assertEqual(calls[-1][1], "/services/script/pump_log")

                # Disabled -> queue drained, no call made!
                app.config_store.update({"safety": {"write_notify_enabled": False}})
                app.ha._last_states_cache["number.offset_s1"] = {"entity_id": "number.offset_s1", "state": "1.0"}
                app.ha._queue_verify("number.offset_s1", "curve_offset_s1")
                app.ha._pending_verify["number.offset_s1"]["at"] -= 120.0
                app.ha.verify_pending_writes({"number.offset_s1": {"state": "1.0"}})
                count_before = len(calls)
                self.assertEqual(await app._dispatch_write_notifications(app.config_store.get()), 0)
                self.assertEqual(len(calls), count_before)
                self.assertEqual(app.ha.pop_confirmed_writes(), [])

        asyncio.run(_run())

    def test_write_notify_error_never_disrupts_control_and_rate_limit_applies(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as d:
                app = NibePilotApp(data_dir=d)
                app.ha.base_url = "http://mock-ha/api"
                app.ha.token = "tok"
                app.ha.mode = "supervisor"
                cfg = app.config_store.update({
                    "safety": {
                        "write_notify_enabled": True,
                        "write_notify_target": "notify.mobile_app_phone",
                        "write_notify_max_per_hour": 2,
                    },
                })

                attempts = 0

                async def flaky_notify(target: str, title: str, message: str) -> bool:
                    nonlocal attempts
                    attempts += 1
                    if attempts == 1:
                        raise RuntimeError("HA 500")
                    return True

                app.ha.call_notify_target = flaky_notify  # type: ignore[method-assign]

                def enqueue_confirmed(val: str) -> None:
                    app.ha._confirmed_writes_queue.append({
                        "entity_id": "number.offset_s1",
                        "key": "curve_offset_s1",
                        "from": "0.0",
                        "to": val,
                        "late": False,
                        "ts": DAY0,
                    })

                # First attempt fails with exception -> caught cleanly, still COUNTS toward max_per_hour!
                enqueue_confirmed("1.0")
                self.assertEqual(await app._dispatch_write_notifications(cfg, now_ts=DAY0), 1)
                await asyncio.gather(*list(app._pending_notify_tasks))
                self.assertEqual(attempts, 1)

                # Second attempt succeeds within the hour -> allowed (2 of 2).
                enqueue_confirmed("2.0")
                self.assertEqual(await app._dispatch_write_notifications(cfg, now_ts=DAY0 + 60), 1)
                await asyncio.gather(*list(app._pending_notify_tasks))
                self.assertEqual(attempts, 2)

                # Third attempt within the same hour -> rate-limited even though first failed!
                enqueue_confirmed("3.0")
                self.assertEqual(await app._dispatch_write_notifications(cfg, now_ts=DAY0 + 120), 0)
                self.assertEqual(attempts, 2)

                # After >1 hour -> allowed again!
                enqueue_confirmed("4.0")
                self.assertEqual(await app._dispatch_write_notifications(cfg, now_ts=DAY0 + 3700), 1)
                await asyncio.gather(*list(app._pending_notify_tasks))
                self.assertEqual(attempts, 3)

        asyncio.run(_run())

    def test_write_notify_timeout_does_not_block_and_counts_toward_limit(self) -> None:
        import time

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as d:
                app = NibePilotApp(data_dir=d)
                app.ha.base_url = "http://mock-ha/api"
                app.ha.token = "tok"
                app.ha.mode = "supervisor"
                cfg = app.config_store.update({
                    "safety": {
                        "write_notify_enabled": True,
                        "write_notify_target": "script.slow_notify",
                        "write_notify_max_per_hour": 2,
                    },
                })
                attempts = 0

                async def always_timeout(target: str, title: str, message: str) -> bool:
                    nonlocal attempts
                    attempts += 1
                    await asyncio.sleep(0.25)
                    raise asyncio.TimeoutError("simulated >8s script timeout")

                app.ha.call_notify_target = always_timeout  # type: ignore[method-assign]

                def enqueue_confirmed(val: str) -> None:
                    app.ha._confirmed_writes_queue.append({
                        "entity_id": "number.offset_s1",
                        "key": "curve_offset_s1",
                        "from": "0.0",
                        "to": val,
                        "late": False,
                        "ts": DAY0,
                    })

                enqueue_confirmed("1.0")
                t0 = time.monotonic()
                r1 = await app._dispatch_write_notifications(cfg, now_ts=DAY0)
                elapsed = time.monotonic() - t0
                self.assertEqual(r1, 1)
                self.assertLess(elapsed, 0.1, f"Notify must not block control cycle (took {elapsed:.3f}s)")

                enqueue_confirmed("2.0")
                self.assertEqual(await app._dispatch_write_notifications(cfg, now_ts=DAY0 + 60), 1)
                enqueue_confirmed("3.0")
                self.assertEqual(await app._dispatch_write_notifications(cfg, now_ts=DAY0 + 120), 0)

                await asyncio.gather(*list(app._pending_notify_tasks))
                self.assertEqual(attempts, 2)

                # After >1 hour, a new attempt is allowed again.
                enqueue_confirmed("4.0")
                self.assertEqual(await app._dispatch_write_notifications(cfg, now_ts=DAY0 + 3700), 1)
                await asyncio.gather(*list(app._pending_notify_tasks))
                self.assertEqual(attempts, 3)

        asyncio.run(_run())

    def test_write_notify_skips_equal_from_to_and_counts_only_real_changes(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as d:
                app = NibePilotApp(data_dir=d)
                app.ha.base_url = "http://mock-ha/api"
                app.ha.token = "tok"
                app.ha.mode = "supervisor"
                cfg = app.config_store.update({
                    "language": "sv",
                    "safety": {
                        "write_notify_enabled": True,
                        "write_notify_target": "notify.mobile_app_phone",
                        "write_notify_max_per_hour": 6,
                    },
                })
                sent: list[tuple[str, str, str]] = []

                async def fake_notify(target: str, title: str, message: str) -> bool:
                    sent.append((target, title, message))
                    return True

                app.ha.call_notify_target = fake_notify  # type: ignore[method-assign]

                # 1. from="-3.0", to="-3.0" -> no call, hourly cap untouched.
                app.ha._confirmed_writes_queue.append({
                    "entity_id": "number.offset_s1",
                    "key": "curve_offset_s1",
                    "from": "-3.0",
                    "to": "-3.0",
                    "late": False,
                    "ts": DAY0,
                })
                self.assertEqual(await app._dispatch_write_notifications(cfg, now_ts=DAY0), 0)
                self.assertEqual(sent, [])
                self.assertEqual(app._write_notify_sent_ts, [])

                # 2. from="-3", to="-3.0" -> numeric equality, no call, cap untouched.
                app.ha._confirmed_writes_queue.append({
                    "entity_id": "number.offset_s1",
                    "key": "curve_offset_s1",
                    "from": "-3",
                    "to": "-3.0",
                    "late": False,
                    "ts": DAY0 + 10,
                })
                self.assertEqual(await app._dispatch_write_notifications(cfg, now_ts=DAY0 + 10), 0)
                self.assertEqual(sent, [])
                self.assertEqual(app._write_notify_sent_ts, [])

                # 3. One equal + one real (-3 -> -2) -> one call with single-change text.
                app.ha._confirmed_writes_queue.extend([
                    {
                        "entity_id": "number.offset_s1",
                        "key": "curve_offset_s1",
                        "from": "-3.0",
                        "to": "-3.0",
                        "late": False,
                        "ts": DAY0 + 20,
                    },
                    {
                        "entity_id": "number.offset_s1",
                        "key": "curve_offset_s1",
                        "from": "-3",
                        "to": "-2",
                        "late": False,
                        "ts": DAY0 + 25,
                    },
                ])
                self.assertEqual(await app._dispatch_write_notifications(cfg, now_ts=DAY0 + 25), 1)
                await asyncio.gather(*list(app._pending_notify_tasks))
                self.assertEqual(len(sent), 1)
                self.assertEqual(sent[0][2], "Kurvjustering S1: -3 → -2")
                self.assertNotIn("2 bekräftade ändringar", sent[0][2])

                # 4. from=None -> still sent as before.
                app.ha._confirmed_writes_queue.append({
                    "entity_id": "number.offset_s1",
                    "key": "curve_offset_s1",
                    "from": None,
                    "to": "-2",
                    "late": False,
                    "ts": DAY0 + 40,
                })
                self.assertEqual(await app._dispatch_write_notifications(cfg, now_ts=DAY0 + 40), 1)
                await asyncio.gather(*list(app._pending_notify_tasks))
                self.assertEqual(len(sent), 2)
                self.assertEqual(sent[1][2], "Kurvjustering S1: -2")

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
