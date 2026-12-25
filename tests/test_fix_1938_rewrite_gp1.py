"""Regression tests for v1.9.38:
1. #60: a rewrite of the same curve offset target while NibeGW has not read the
   first write back is held (up to REWRITE_HOLD_SEC) and never costs daily K.
2. #61: F730/F750 map GP1 to 43181 (Chargepump speed); other F models keep 43437.
4. Daily cap fallback: when the cap stops a curve offset, ONE write back to the
   base offset past the cap, an HA notice, then nothing more that day.
3. Startup grace: an unavailable alarm entity right after start blocks writes
   silently; the block is logged only if it outlasts ALARM_STARTUP_GRACE_SEC.
"""

from __future__ import annotations

import asyncio
import copy
import json
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, List
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import DEFAULT_CONFIG  # noqa: E402
from backend.entity_specs import resolve_mapping_profile, validate_entity_for_profile  # noqa: E402
from backend.ha_client import HomeAssistantClient  # noqa: E402
from backend.main import NibePilotApp  # noqa: E402
from backend.pump_models import export_catalog_for_client  # noqa: E402

EID = "number.heat_offset_s1_47011"


def _f750_active_cfg() -> dict:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["operation_mode"] = "active"
    cfg["pump_profile"] = {"model_id": "f750", "pump_series": "f_series", "connection_type": "nibegw", "climate_systems": 1}
    cfg["entities"]["curve_offset_s1"] = EID
    return cfg


def _ev(target: float) -> dict:
    return {"combined": {"auto_heating_enabled": True, "offset_s1": target}, "hotwater": {}, "fan": {}, "rmu40": {}}


class TestRewriteHoldV1938(unittest.TestCase):
    def _ha(self, posted: List[Any]) -> HomeAssistantClient:
        ha = HomeAssistantClient()
        ha.base_url = "http://fake-ha/api"
        ha.token = "tok"
        ha.mode = "supervisor"

        async def fake_http(method: str, path: str, payload: Any = None) -> Any:
            if method == "POST":
                posted.append(payload)
            return {}

        ha._http = fake_http  # type: ignore[method-assign]
        ha._last_states_cache[EID] = {"entity_id": EID, "state": "1", "attributes": {"min": -10, "max": 10, "step": 1}}
        return ha

    def _stale_readback(self, ha: HomeAssistantClient, value: str = "1") -> None:
        # NibeGW lag: HA reads the old value back after our write.
        ha._last_states_cache[EID]["state"] = value

    def test_same_target_rewrite_is_held_while_awaiting_readback(self) -> None:
        posted: List[Any] = []
        ha = self._ha(posted)
        cfg = _f750_active_cfg()
        asyncio.run(ha.apply_controls(cfg, _ev(0.0)))
        self.assertEqual(len(posted), 1)
        self.assertAlmostEqual(ha.daily_caps_summary()["kelvin"], 1.0)

        # One minute later HA still shows 1: the same target is not sent again.
        self._stale_readback(ha)
        actions = asyncio.run(ha.apply_controls(cfg, _ev(0.0)))
        self.assertEqual(len(posted), 1)
        self.assertEqual(actions, [])
        self.assertFalse(ha.last_apply_any_failed)
        self.assertAlmostEqual(ha.daily_caps_summary()["kelvin"], 1.0)
        self.assertEqual(ha.daily_caps_summary()["writes"].get(EID), 1)

    def test_rewrite_after_hold_costs_no_kelvin(self) -> None:
        posted: List[Any] = []
        ha = self._ha(posted)
        cfg = _f750_active_cfg()
        asyncio.run(ha.apply_controls(cfg, _ev(0.0)))
        self._stale_readback(ha)
        ha._pending_verify[EID]["sent_at"] = time.monotonic() - (ha.REWRITE_HOLD_SEC + 1)
        asyncio.run(ha.apply_controls(cfg, _ev(0.0)))
        self.assertEqual(len(posted), 2)
        caps = ha.daily_caps_summary()
        self.assertAlmostEqual(caps["kelvin"], 1.0)  # 1 -> 0 once, the rewrite is free
        self.assertEqual(caps["writes"].get(EID), 2)  # but still counts as a write
        # The resend starts a new hold: no third send on the next cycle.
        self._stale_readback(ha)
        asyncio.run(ha.apply_controls(cfg, _ev(0.0)))
        self.assertEqual(len(posted), 2)

    def test_new_target_while_pending_is_counted_from_value_sent(self) -> None:
        posted: List[Any] = []
        ha = self._ha(posted)
        cfg = _f750_active_cfg()
        asyncio.run(ha.apply_controls(cfg, _ev(0.0)))
        self._stale_readback(ha)
        # Engine now wants -1; HA still shows 1 but the pump is getting 0.
        self.assertIsNone(ha.daily_cap_block_reason(EID, "curve_offset_s1", -1.0, cfg))
        asyncio.run(ha.apply_controls(cfg, _ev(-1.0)))
        self.assertEqual(len(posted), 2)
        self.assertAlmostEqual(ha.daily_caps_summary()["kelvin"], 2.0)  # 1 -> 0 -> -1, not 1 + 2

    def test_issue_60_night_reaches_24_real_changes(self) -> None:
        """24 alternating 1 K changes, each re-sent once during lag, fit in 24 K."""
        posted: List[Any] = []
        ha = self._ha(posted)
        cfg = _f750_active_cfg()
        cfg["safety"]["max_writes_per_entity_per_day"] = 64  # test the kelvin budget only
        cur = 1.0
        for i in range(24):
            target = 0.0 if cur == 1.0 else 1.0
            asyncio.run(ha.apply_controls(cfg, _ev(target)))
            self._stale_readback(ha, str(int(cur)))
            ha._pending_verify[EID]["sent_at"] = time.monotonic() - (ha.REWRITE_HOLD_SEC + 1)
            asyncio.run(ha.apply_controls(cfg, _ev(target)))  # lagged rewrite
            ha.verify_pending_writes({EID: {"entity_id": EID, "state": str(target)}})
            ha._last_states_cache[EID]["state"] = str(target)
            cur = target
        self.assertAlmostEqual(ha.daily_caps_summary()["kelvin"], 24.0)
        self.assertEqual(ha.daily_caps_summary()["writes"].get(EID), 48)


class TestGp1RegisterV1938(unittest.TestCase):
    CHARGE = {
        "entity_id": "sensor.chargepump_speed_43181",
        "friendly_name": "Chargepump speed",
        "unit": "%",
        "attributes": {"unit_of_measurement": "%"},
    }
    EP14 = {
        "entity_id": "sensor.supply_pump_speed_ep14_43437",
        "friendly_name": "Supply Pump Speed EP14",
        "unit": "%",
        "attributes": {"unit_of_measurement": "%"},
    }

    def _discover(self, model_id: str) -> dict:
        ha = HomeAssistantClient()
        ha.base_url = "http://fake-ha/api"
        ha.token = "tok"
        ha.mode = "supervisor"

        async def entities():
            return [self.EP14, self.CHARGE]

        ha.list_entities = entities  # type: ignore[method-assign]
        return asyncio.run(ha.auto_discover(connection_type="nibegw", pump_series="f_series", model_id=model_id))

    def test_f730_f750_prefer_43181_others_keep_43437(self) -> None:
        for mid in ("f750", "f730"):
            res = self._discover(mid)
            self.assertEqual(res["matched_entities"].get("supply_pump_speed"), "sensor.chargepump_speed_43181", mid)
        res = self._discover("f1245")
        self.assertEqual(res["matched_entities"].get("supply_pump_speed"), "sensor.supply_pump_speed_ep14_43437")

    def test_43181_validates_for_f_series(self) -> None:
        prof = resolve_mapping_profile({
            "pump_profile": {"model_id": "f750", "pump_series": "f_series", "connection_type": "nibegw", "climate_systems": 1}
        })
        self.assertTrue(validate_entity_for_profile("supply_pump_speed", self.CHARGE, prof)[0])

    def test_catalog_exposes_model_register_hint(self) -> None:
        cat = export_catalog_for_client()
        self.assertEqual(cat["model_registers"]["f750"]["supply_pump_speed"], "43181")
        self.assertEqual(cat["model_registers"]["f730"]["supply_pump_speed"], "43181")
        self.assertEqual(cat["registers"]["nibegw"]["supply_pump_speed"], "43437")


class TestAlarmStartupGraceV1938(unittest.TestCase):
    def test_unknown_alarm_silent_during_grace_logged_after(self) -> None:
        async def _run() -> None:
            fresh = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
            with tempfile.TemporaryDirectory() as d:
                Path(d, "config.json").write_text(json.dumps({
                    "operation_mode": "active",
                    "location": {"time_zone": "Europe/Stockholm"},
                    "pump_profile": {"model_id": "f1245", "pump_series": "f_series", "connection_type": "nibegw", "climate_systems": 1},
                    "entities": {
                        "outdoor_temp": "sensor.bt1_40004",
                        "curve_offset_s1": "number.offset_47011",
                        "alarm_number": "sensor.alarm_45001",
                    },
                }), encoding="utf-8")
                app = NibePilotApp(data_dir=d)
                app.ha.base_url = "http://fake-ha/api"
                app.ha.token = "tok"
                app.ha.mode = "supervisor"

                def st(eid: str, state: str, attrs: dict) -> dict:
                    return {"entity_id": eid, "state": state, "last_updated": fresh, "last_reported": fresh, "attributes": attrs}

                db = {
                    "sensor.bt1_40004": st("sensor.bt1_40004", "2.0", {"unit_of_measurement": "°C"}),
                    "number.offset_47011": st("number.offset_47011", "0", {"min": -10, "max": 10, "step": 1}),
                    "sensor.alarm_45001": st("sensor.alarm_45001", "unavailable", {}),
                }

                async def fake_http(method: str, path: str, payload: Any = None) -> Any:
                    if method == "GET" and path.startswith("/states/"):
                        return db.get(path[len("/states/"):])
                    return {}

                app.ha._http = fake_http  # type: ignore[method-assign]

                def alarm_logs() -> list:
                    return [r for r in app.history_store.get_logs(50) if "larmstatus är okänd" in r["msg_sv"]]

                ev = await app.run_cycle()
                self.assertTrue(ev["write_blocked"])
                self.assertIn("Väntar på larmstatus", ev["write_block_reason_sv"])
                self.assertEqual(alarm_logs(), [])

                # Still unavailable after the grace: block is logged, once.
                app._alarm_grace_from -= app.ALARM_STARTUP_GRACE_SEC + 1
                ev = await app.run_cycle()
                await app.run_cycle()
                self.assertIn("larmstatus är okänd", ev["write_block_reason_sv"])
                self.assertEqual(len(alarm_logs()), 1)

                # The alarm sensor answers: grace flag off, writes allowed again.
                db["sensor.alarm_45001"] = st("sensor.alarm_45001", "0", {})
                ev = await app.run_cycle()
                self.assertNotIn("larmstatus", ev["write_block_reason_sv"])

        asyncio.run(_run())

    def test_grace_restarts_after_long_ha_outage_through_real_read_path(self) -> None:
        """Grok review: after an HA outage longer than the grace, the first
        cycles with HA back must still be silent while the alarm entity loads."""
        async def _run() -> None:
            fresh = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
            with tempfile.TemporaryDirectory() as d:
                Path(d, "config.json").write_text(json.dumps({
                    "operation_mode": "active",
                    "pump_profile": {"model_id": "f1245", "pump_series": "f_series", "connection_type": "nibegw", "climate_systems": 1},
                    "entities": {"outdoor_temp": "sensor.bt1_40004", "curve_offset_s1": "number.offset_47011",
                                 "alarm_number": "sensor.alarm_45001"},
                }), encoding="utf-8")
                app = NibePilotApp(data_dir=d)
                app.ha.base_url = "http://fake-ha/api"
                app.ha.token = "tok"
                app.ha.mode = "supervisor"
                ha_up = {"v": False}

                def st(eid: str, state: str) -> dict:
                    return {"entity_id": eid, "state": state, "last_updated": fresh, "last_reported": fresh,
                            "attributes": {"unit_of_measurement": "°C"} if "bt1" in eid else {"min": -10, "max": 10, "step": 1}}

                db = {"sensor.bt1_40004": st("sensor.bt1_40004", "2.0"),
                      "number.offset_47011": st("number.offset_47011", "0"),
                      "sensor.alarm_45001": st("sensor.alarm_45001", "unavailable")}

                async def fake_http(method: str, path: str, payload: Any = None) -> Any:
                    if not ha_up["v"]:
                        raise ConnectionRefusedError("HA is restarting")
                    if method == "GET" and path.startswith("/states/"):
                        return db.get(path[len("/states/"):])
                    return {}

                app.ha._http = fake_http  # type: ignore[method-assign]
                # The add-on has been up for long; HA then goes away for a while.
                app._alarm_grace_from -= app.ALARM_STARTUP_GRACE_SEC * 10
                await app.run_cycle()  # HA down: real read path, connection errors
                ha_up["v"] = True
                ev = await app.run_cycle()  # HA back, Nibe alarm entity still loading
                self.assertIn("Väntar på larmstatus", ev["write_block_reason_sv"])
                logs = [r for r in app.history_store.get_logs(50) if "larmstatus är okänd" in r["msg_sv"]]
                self.assertEqual(logs, [])

        asyncio.run(_run())

    def test_grace_restarts_after_ha_connection_loss(self) -> None:
        app = NibePilotApp(data_dir=tempfile.mkdtemp())
        app._alarm_grace_from -= app.ALARM_STARTUP_GRACE_SEC + 1
        tel = {"alarm_unknown": True}
        app._mark_alarm_startup_grace(tel)
        self.assertFalse(tel["alarm_startup_grace"])
        app.ha._last_read_had_conn_errors = True
        app._mark_alarm_startup_grace(tel)
        self.assertTrue(tel["alarm_startup_grace"])


class TestCapFallbackToBaseV1938(unittest.TestCase):
    def _setup(self, base: float = 1.0):
        posted: List[Any] = []
        ha = HomeAssistantClient()
        ha.base_url = "http://fake-ha/api"
        ha.token = "tok"
        ha.mode = "supervisor"

        async def fake_http(method: str, path: str, payload: Any = None) -> Any:
            if method == "POST":
                posted.append((path, dict(payload or {})))
            return {}

        ha._http = fake_http  # type: ignore[method-assign]
        ha._last_states_cache[EID] = {"entity_id": EID, "state": "0", "attributes": {"min": -10, "max": 10, "step": 1}}
        cfg = _f750_active_cfg()
        cfg["pump_settings"]["base_offset_s1"] = base
        cfg.setdefault("safety", {})["max_offset_kelvin_per_day"] = 24.0
        for i in range(24):  # 24 K used up today
            ha._record_daily_write(EID, "curve_offset_s1", float(i % 2), float((i + 1) % 2))
        return ha, cfg, posted

    @staticmethod
    def _sets(posted):
        return [p for p in posted if p[0] == "/services/number/set_value"]

    @staticmethod
    def _notes(posted):
        return [p for p in posted if p[0] == "/services/persistent_notification/create"]

    def test_cap_below_base_writes_base_once_and_notifies(self) -> None:
        ha, cfg, posted = self._setup(base=1.0)
        actions = asyncio.run(ha.apply_controls(cfg, _ev(-1.0)))
        self.assertEqual(self._sets(posted), [("/services/number/set_value", {"entity_id": EID, "value": 1.0})])
        self.assertEqual(actions, [{"target": EID, "value": "1.0", "key": "curve_offset_s1"}])
        notes = self._notes(posted)
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0][1]["notification_id"], "nibepilot_write_guard")
        self.assertIn("grundförskjutningen +1 K", notes[0][1]["message"])
        self.assertIn("base offset +1 K", notes[0][1]["message"])
        self.assertIn("00:00", notes[0][1]["message"])
        self.assertIn("+1 K", ha.last_apply_curve_block_sv)
        self.assertIsNotNone(ha.last_cap_fallback)

        # Later the same day: nothing more is written and no second notice.
        ha._pending_verify.clear()
        for target in (-1.0, 2.0, 0.0):
            self.assertEqual(asyncio.run(ha.apply_controls(cfg, _ev(target))), [])
        self.assertEqual(len(self._sets(posted)), 1)
        self.assertEqual(len(self._notes(posted)), 1)

    def test_myuplink_beta_fallback_fits_inside_12_writes(self) -> None:
        posted: List[Any] = []
        ha = HomeAssistantClient()
        ha.base_url = "http://fake-ha/api"
        ha.token = "tok"
        ha.mode = "supervisor"

        async def fake_http(method: str, path: str, payload: Any = None) -> Any:
            if method == "POST":
                posted.append((path, dict(payload or {})))
            return {}

        ha._http = fake_http  # type: ignore[method-assign]
        eid = "number.f2120_offset_47011"
        ha._last_states_cache[eid] = {"entity_id": eid, "state": "0", "attributes": {"min": -10, "max": 10, "step": 1}}
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["operation_mode"] = "active"
        cfg["pump_profile"] = {"model_id": "f2120", "pump_series": "f_series", "connection_type": "myuplink",
                               "climate_systems": 1, "myuplink_control_beta": True}
        cfg["entities"]["curve_offset_s1"] = eid
        cfg["pump_settings"]["base_offset_s1"] = 1.0
        # v1.9.60 (#98): daily cap for myUplink beta is 24 writes (8/6 h rolling).
        caps = ha._caps_today()
        caps["writes"][eid] = 23
        caps["window_writes"] = []
        # The 24th write is kept for the fallback: a normal write is refused.
        self.assertIsNotNone(ha.daily_cap_only_block_reason(eid, "curve_offset_s1", 0.0, cfg))
        asyncio.run(ha.apply_controls(cfg, {"combined": {"auto_heating_enabled": True, "offset_s1": -1.0},
                                            "hotwater": {}, "fan": {}, "rmu40": {}}))
        self.assertEqual(self._sets(posted), [("/services/number/set_value", {"entity_id": eid, "value": 1.0})])
        self.assertEqual(ha.daily_caps_summary()["writes"][eid], 24)

    def test_failed_fallback_is_retried_then_notified_once(self) -> None:
        ha, cfg, posted = self._setup(base=1.0)
        fail = {"n": 1}

        async def flaky_http(method: str, path: str, payload: Any = None) -> Any:
            if method == "POST" and path == "/services/number/set_value" and fail["n"] > 0:
                fail["n"] -= 1
                raise RuntimeError("HA 500")
            if method == "POST":
                posted.append((path, dict(payload or {})))
            return {}

        ha._http = flaky_http  # type: ignore[method-assign]
        asyncio.run(ha.apply_controls(cfg, _ev(-1.0)))
        self.assertEqual(self._sets(posted), [])
        self.assertEqual(self._notes(posted), [])
        self.assertNotIn(EID, ha._caps_today()["fallback"])
        self.assertIn(EID, ha._write_fail_backoff)  # retried after a pause, not every cycle
        # Pause over: the retry reaches the base offset and notifies once.
        ha._write_fail_backoff.pop(EID)
        asyncio.run(ha.apply_controls(cfg, _ev(-1.0)))
        self.assertEqual(self._sets(posted), [("/services/number/set_value", {"entity_id": EID, "value": 1.0})])
        self.assertEqual(len(self._notes(posted)), 1)
        self.assertIn("grundförskjutningen +1 K", self._notes(posted)[0][1]["message"])

    def test_fallback_gives_up_after_three_failures(self) -> None:
        ha, cfg, posted = self._setup(base=1.0)

        async def broken_http(method: str, path: str, payload: Any = None) -> Any:
            if method == "POST" and path == "/services/number/set_value":
                raise RuntimeError("HA 500")
            if method == "POST":
                posted.append((path, dict(payload or {})))
            return {}

        ha._http = broken_http  # type: ignore[method-assign]
        for _ in range(3):
            ha._write_fail_backoff.pop(EID, None)
            asyncio.run(ha.apply_controls(cfg, _ev(-1.0)))
        notes = self._notes(posted)
        self.assertEqual(len(notes), 1)
        self.assertIn("kunde inte ställa tillbaka", notes[0][1]["message"])
        self.assertIn(EID, ha._caps_today()["fallback"])

    def test_fallback_survives_restart(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            ha, cfg, posted = self._setup(base=1.0)
            ha.set_state_dir(d)
            ha._save_daily_caps()
            asyncio.run(ha.apply_controls(cfg, _ev(-1.0)))
            ha2 = HomeAssistantClient()
            ha2.set_state_dir(d)
            self.assertIn(EID, ha2._caps_today()["fallback"])

    def test_cap_fallback_logged_in_decision_log(self) -> None:
        async def _run() -> None:
            fresh = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
            with tempfile.TemporaryDirectory() as d:
                Path(d, "config.json").write_text(json.dumps({
                    "operation_mode": "active",
                    "location": {"time_zone": "Europe/Stockholm"},
                    "pump_profile": {"model_id": "f1245", "pump_series": "f_series", "connection_type": "nibegw", "climate_systems": 1},
                    "pump_settings": {"base_offset_s1": 1.0},
                    "safety": {"max_offset_kelvin_per_day": 24.0},
                    "indoor": {"enabled": True, "target_s1": 25.0, "gain_s1": 2.0},
                    "entities": {
                        "outdoor_temp": "sensor.bt1_40004",
                        "indoor_temp_s1": "sensor.indoor",
                        "curve_offset_s1": "number.offset_47011",
                        "alarm_number": "sensor.alarm_45001",
                    },
                }), encoding="utf-8")
                app = NibePilotApp(data_dir=d)
                app.ha.base_url = "http://fake-ha/api"
                app.ha.token = "tok"
                app.ha.mode = "supervisor"

                def st(eid: str, state: str, attrs: dict) -> dict:
                    return {"entity_id": eid, "state": state, "last_updated": fresh, "last_reported": fresh, "attributes": attrs}

                db = {
                    "sensor.bt1_40004": st("sensor.bt1_40004", "2.0", {"unit_of_measurement": "°C"}),
                    "sensor.indoor": st("sensor.indoor", "21.0", {"unit_of_measurement": "°C"}),
                    "number.offset_47011": st("number.offset_47011", "0", {"min": -10, "max": 10, "step": 1}),
                    "sensor.alarm_45001": st("sensor.alarm_45001", "0", {}),
                }
                posts: List[Any] = []

                async def fake_http(method: str, path: str, payload: Any = None) -> Any:
                    if method == "GET" and path.startswith("/states/"):
                        return db.get(path[len("/states/"):])
                    posts.append((path, dict(payload or {})))
                    return {}

                app.ha._http = fake_http  # type: ignore[method-assign]
                for i in range(24):
                    app.ha._record_daily_write("number.offset_47011", "curve_offset_s1", float(i % 2), float((i + 1) % 2))
                await app.run_cycle()
                sets = [p for p in posts if p[0] == "/services/number/set_value"]
                self.assertEqual(sets, [("/services/number/set_value", {"entity_id": "number.offset_47011", "value": 1.0})])
                logs = [r for r in app.history_store.get_logs(30) if "Dagens tak för kurvändring" in r["msg_sv"]]
                self.assertEqual(len(logs), 1, logs)
                self.assertIn("Today's curve change cap", logs[0]["msg_en"])

        asyncio.run(_run())


class TestRetryKeepsWriteIntervalV1938(unittest.TestCase):
    """A hot-water entity that fails every cycle must not let the curve
    offset be rewritten every minute (droidgren F750 log, PR 66)."""

    def test_failing_hotwater_does_not_bypass_curve_interval(self) -> None:
        async def _run() -> None:
            fresh = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
            with tempfile.TemporaryDirectory() as d:
                Path(d, "config.json").write_text(json.dumps({
                    "operation_mode": "active",
                    "location": {"time_zone": "Europe/Stockholm"},
                    "pump_profile": {"model_id": "f1245", "pump_series": "f_series", "connection_type": "nibegw", "climate_systems": 1},
                    "safety": {"min_write_interval_min": 10, "max_offset_kelvin_per_day": 64, "max_writes_per_entity_per_day": 288},
                    "entities": {
                        "outdoor_temp": "sensor.bt1_40004",
                        "curve_offset_s1": "number.offset_47011",
                        "alarm_number": "sensor.alarm_45001",
                        "hotwater_period": "number.hw_period_47134",
                    },
                }), encoding="utf-8")
                app = NibePilotApp(data_dir=d)
                app.ha.base_url = "http://fake-ha/api"
                app.ha.token = "tok"
                app.ha.mode = "supervisor"

                def st(eid: str, state: str, attrs: dict) -> dict:
                    return {"entity_id": eid, "state": state, "last_updated": fresh, "last_reported": fresh, "attributes": attrs}

                db = {
                    "sensor.bt1_40004": st("sensor.bt1_40004", "2.0", {"unit_of_measurement": "°C"}),
                    "number.offset_47011": st("number.offset_47011", "0", {"min": -10, "max": 10, "step": 1}),
                    "sensor.alarm_45001": st("sensor.alarm_45001", "0", {}),
                    "number.hw_period_47134": st("number.hw_period_47134", "20", {"min": 0, "max": 180, "step": 1}),
                }
                curve_writes: List[float] = []

                async def fake_http(method: str, path: str, payload: Any = None) -> Any:
                    if method == "GET" and path.startswith("/states/"):
                        return db.get(path[len("/states/"):])
                    if method == "POST" and path == "/services/number/set_value":
                        eid = payload["entity_id"]
                        if eid == "number.hw_period_47134":
                            raise RuntimeError("HTTP 500 Internal Server Error")
                        db[eid]["state"] = str(payload["value"])
                        if eid == "number.offset_47011":
                            curve_writes.append(clock["t"])
                    return {}

                app.ha._http = fake_http  # type: ignore[method-assign]
                orig_eval = app.engine.evaluate
                clock = {"t": 1_800_000_000.0, "n": 0}

                def forced_eval(*a: Any, **kw: Any) -> dict:
                    ev = orig_eval(*a, **kw)
                    clock["n"] += 1
                    ev["combined"]["auto_heating_enabled"] = True
                    ev["combined"]["offset_s1"] = 1.0 if clock["n"] % 2 else 0.0  # wants to flip every cycle
                    ev["hotwater"] = {"enabled": True, "block_hw": True}
                    return ev

                app.engine.evaluate = forced_eval  # type: ignore[method-assign]
                with patch("backend.main.time.time", side_effect=lambda: clock["t"]):
                    for _ in range(25):  # 25 one-minute cycles
                        app.ha._write_fail_backoff.pop("number.hw_period_47134", None)  # it fails every cycle
                        await app.run_cycle()
                        clock["t"] += 60.0
                gaps = [b - a for a, b in zip(curve_writes, curve_writes[1:])]
                self.assertGreaterEqual(len(curve_writes), 2, curve_writes)
                self.assertTrue(all(g >= 600.0 for g in gaps), gaps)

        asyncio.run(_run())


class TestRoundedStepLimitV1938(unittest.TestCase):
    """Copilot review: rounding to the entity step must never take a write
    past the per-write limit or the daily budget (whole and half steps,
    both directions)."""

    def _go(self, step: float, limit: float, cur: float, target: float, kelvin_used: float = 0.0):
        posted: List[Any] = []
        ha = HomeAssistantClient()
        ha.base_url = "http://fake-ha/api"
        ha.token = "tok"
        ha.mode = "supervisor"

        async def fake_http(method: str, path: str, payload: Any = None) -> Any:
            if method == "POST":
                posted.append((path, dict(payload or {})))
            return {}

        ha._http = fake_http  # type: ignore[method-assign]
        ha._last_states_cache[EID] = {"entity_id": EID, "state": str(cur), "attributes": {"min": -10, "max": 10, "step": step}}
        cfg = _f750_active_cfg()
        cfg["safety"]["max_offset_change_per_write"] = limit
        cfg["safety"]["max_offset_kelvin_per_day"] = 24.0  # 1.9.38 budget; 1.9.39 default is 40
        cfg["pump_settings"]["base_offset_s1"] = cur
        if kelvin_used:
            ha._caps_today()["kelvin"] = kelvin_used
        asyncio.run(ha.apply_controls(cfg, _ev(target)))
        sets = [p[1]["value"] for p in posted if p[0] == "/services/number/set_value"]
        return ha, sets

    def test_whole_step_rounding_pulled_back_to_limit_both_directions(self) -> None:
        # 1 K entity, limit 1.5 K: 0 -> 1.5 would round to 2; written 1.
        self.assertEqual(self._go(1.0, 1.5, 0.0, 1.5)[1], [1.0])
        self.assertEqual(self._go(1.0, 1.5, 0.0, -1.5)[1], [-1.0])
        # Within the limit after rounding: unchanged behaviour.
        self.assertEqual(self._go(1.0, 1.0, 0.0, 0.5)[1], [1.0])
        self.assertEqual(self._go(1.0, 1.0, 0.0, -0.5)[1], [-1.0])

    def test_limit_below_hardware_step_is_refused_with_reason(self) -> None:
        for target in (0.5, -0.5):
            ha, sets = self._go(1.0, 0.5, 0.0, target)
            self.assertEqual(sets, [], target)
            self.assertIn("Max kurvförändring per skrivning", ha.last_apply_curve_block_sv)
            self.assertIn("Max curve change per write", ha.last_apply_curve_block_en)

    def test_half_step_entity_both_directions(self) -> None:
        self.assertEqual(self._go(0.5, 0.5, 0.0, 0.25)[1], [0.5])
        self.assertEqual(self._go(0.5, 0.5, 0.0, 0.75)[1], [0.5])   # 1.0 pulled back to 0.5
        self.assertEqual(self._go(0.5, 0.5, 0.0, -0.75)[1], [-0.5])
        self.assertEqual(self._go(0.5, 1.0, 1.0, 0.25)[1], [0.5])   # 0.25 rounds half up to 0.5 (-0.5 K), within 1 K

    def test_daily_budget_checked_on_rounded_value(self) -> None:
        # 23.5 of 24 K used; 0 -> 0.5 rounds to 1 K on a 1 K entity: over budget.
        ha, sets = self._go(1.0, 1.0, 0.0, 0.5, kelvin_used=23.5)
        self.assertEqual(sets, [])
        self.assertIn("Dygnstak", ha.last_write_error or "")
        # On a 0.5 K entity the same request is 0.5 K and fits.
        ha, sets = self._go(0.5, 1.0, 0.0, 0.5, kelvin_used=23.5)
        self.assertEqual(sets, [0.5])


class TestOutdoorStaleExemptionV1938(unittest.TestCase):
    """Review of 1.9.37: only the pump's own outdoor sensor (BT1) may skip
    the stale check while the pump is alive, not any mapped outdoor sensor."""

    def _tel(self, outdoor_eid: str, registry: Any = None) -> dict:
        """registry: list of HA entity-registry entries, or None = WS fails."""
        now = datetime.now(timezone.utc)
        old = (now - timedelta(minutes=300)).isoformat()
        fresh = (now - timedelta(minutes=1)).isoformat()

        def st(eid: str, state: str, ts: str) -> dict:
            return {"entity_id": eid, "state": state, "last_changed": ts, "last_updated": ts, "last_reported": ts,
                    "attributes": {"unit_of_measurement": "°C"}}

        db = {
            outdoor_eid: st(outdoor_eid, "-3.0", old),
            "sensor.nibe_f1245_bt2_40008": st("sensor.nibe_f1245_bt2_40008", "38.0", fresh),
        }
        ha = HomeAssistantClient()
        ha.base_url = "http://fake-ha/api"
        ha.token = "tok"
        ha.mode = "supervisor"

        async def fake_http(method: str, path: str, payload: Any = None) -> Any:
            if path.startswith("/states/"):
                return db.get(path[len("/states/"):])
            return {}

        ha._http = fake_http  # type: ignore[method-assign]
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["pump_profile"] = {"model_id": "f1245", "pump_series": "f_series", "connection_type": "nibegw", "climate_systems": 1}
        cfg["entities"].update({"outdoor_temp": outdoor_eid, "supply_temp_s1": "sensor.nibe_f1245_bt2_40008"})
        from backend import ha_ws

        def fake_registry(*_a: Any, **_k: Any) -> list:
            self.registry_calls += 1
            if registry is None:
                raise ConnectionError("no websocket in test")
            return registry

        self.registry_calls = 0
        with patch.object(ha_ws, "fetch_entity_registry", fake_registry):
            tel, _ = asyncio.run(ha.read_telemetry(cfg))
        return tel

    def test_frozen_battery_outdoor_sensor_still_flags_stale(self) -> None:
        tel = self._tel("sensor.balcony_outdoor_temperature")
        self.assertTrue(any("balcony" in e for e in (tel.get("_stale_entities") or [])), tel.get("_stale_entities"))

    def test_pump_bt1_register_still_exempt(self) -> None:
        for eid in ("sensor.nibe_f1245_bt1_40004", "sensor.outdoor_temperature_40004"):
            self.assertFalse(self._tel(eid).get("_stale_entities"), eid)
            self.assertEqual(self.registry_calls, 0, "register match needs no registry lookup")

    def test_same_ha_device_as_pump_is_exempt(self) -> None:
        reg = [
            {"entity_id": "sensor.nibe_f1245_outdoor", "device_id": "dev_pump"},
            {"entity_id": "sensor.nibe_f1245_bt2_40008", "device_id": "dev_pump"},
        ]
        self.assertFalse(self._tel("sensor.nibe_f1245_outdoor", reg).get("_stale_entities"))

    def test_prefix_without_device_link_is_not_enough(self) -> None:
        # ChatGPT review: a shared name prefix is identity by guess. Without a
        # registry link (other device, no device, or registry unreadable) it blocks.
        other_dev = [
            {"entity_id": "sensor.nibe_f1245_outdoor", "device_id": "dev_weather"},
            {"entity_id": "sensor.nibe_f1245_bt2_40008", "device_id": "dev_pump"},
        ]
        no_dev = [{"entity_id": "sensor.nibe_f1245_bt2_40008", "device_id": "dev_pump"}]
        for reg in (other_dev, no_dev, None):
            self.assertTrue(self._tel("sensor.nibe_f1245_outdoor", reg).get("_stale_entities"), reg)

    def test_name_only_is_not_enough(self) -> None:
        # Grok/Antigravity: a stuck "nibe" weather sensor, a bare "bt1" name, or a
        # myUplink cloud sensor next to a local pump entity must still go stale.
        for eid in ("sensor.nibe_weather_outdoor", "sensor.bt1", "sensor.nibe_s735_outdoor_temperature"):
            self.assertTrue(self._tel(eid).get("_stale_entities"), eid)


if __name__ == "__main__":
    unittest.main()
