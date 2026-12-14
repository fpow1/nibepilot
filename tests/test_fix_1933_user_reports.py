"""Regression tests for v1.9.33 user-reported bugs (last_reported, failsafe logs, S1256 40063, F370 offset)."""

from __future__ import annotations

import asyncio
import copy
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import DEFAULT_CONFIG  # noqa: E402
from backend.entity_specs import (  # noqa: E402
    resolve_mapping_profile,
    validate_entity_for_profile,
    validate_write_target,
)
from backend.ha_client import HomeAssistantClient  # noqa: E402
from backend.main import NibePilotApp, route_request  # noqa: E402


def _body_json(raw: bytes) -> dict:
    _, body = raw.split(b"\r\n\r\n", 1)
    return json.loads(body.decode("utf-8"))


class TestStaleSensorLastReportedV1933(unittest.TestCase):
    def _ha_with_states(self, db: dict) -> HomeAssistantClient:
        ha = HomeAssistantClient()
        ha.base_url = "http://fake-ha/api"
        ha.token = "tok"
        ha.mode = "supervisor"

        async def fake_http(method: str, path: str, payload=None):
            if method == "GET" and path.startswith("/states/"):
                return db[path[len("/states/"):]]
            return {}

        ha._http = fake_http  # type: ignore[method-assign]
        return ha

    def test_fresh_last_reported_prevents_false_stale_when_last_updated_old(self) -> None:
        now = datetime.now(timezone.utc)
        old_iso = (now - timedelta(minutes=295)).isoformat()
        fresh_iso = (now - timedelta(minutes=2)).isoformat()
        db = {
            "sensor.s735_outdoor": {
                "entity_id": "sensor.s735_outdoor",
                "state": "-3.5",
                "last_changed": old_iso,
                "last_updated": old_iso,
                "last_reported": fresh_iso,
                "attributes": {"unit_of_measurement": "°C"},
            },
            "sensor.f370_bt50": {
                "entity_id": "sensor.f370_bt50",
                "state": "19.6",
                "last_changed": old_iso,
                "last_updated": old_iso,
                "last_reported": fresh_iso,
                "attributes": {"unit_of_measurement": "°C"},
            },
        }
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["pump_profile"] = {"model_id": "s735", "pump_series": "s_series", "connection_type": "modbus_tcp"}
        cfg["entities"]["outdoor_temp"] = "sensor.s735_outdoor"
        cfg["entities"]["indoor_temp_s1"] = "sensor.f370_bt50"

        tel, _ = asyncio.run(self._ha_with_states(db).read_telemetry(cfg))
        self.assertEqual(tel["outdoor_temp"], -3.5)
        self.assertEqual(tel["indoor_temp_s1"], 19.6)
        self.assertFalse(tel.get("_stale_entities"))

    def test_old_last_reported_and_last_updated_still_marks_stale(self) -> None:
        now = datetime.now(timezone.utc)
        old_iso = (now - timedelta(minutes=295)).isoformat()
        db = {
            "sensor.room_dead": {
                "entity_id": "sensor.room_dead",
                "state": "20.0",
                "last_changed": old_iso,
                "last_updated": old_iso,
                "last_reported": old_iso,
                "attributes": {"unit_of_measurement": "°C"},
            },
        }
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["entities"]["indoor_temp_s1"] = "sensor.room_dead"

        tel, _ = asyncio.run(self._ha_with_states(db).read_telemetry(cfg))
        self.assertIsNone(tel["indoor_temp_s1"])
        self.assertTrue(tel.get("_stale_entities"))


class TestS1256Reg40063V1933(unittest.TestCase):
    def test_hw_stop_lux_40063_accepted_for_modbus_tcp_and_rejected_for_nibegw(self) -> None:
        s1256_cfg = {
            "pump_profile": {"model_id": "s1256", "pump_series": "s_series", "connection_type": "modbus_tcp"},
        }
        s_prof = resolve_mapping_profile(s1256_cfg)
        cand = {
            "entity_id": "number.stop_temperature_hw_high_temperature_40063",
            "domain": "number",
            "friendly_name": "Stop temperature HW high temperature",
            "state": "60",
            "unit": "°C",
        }
        ok_s, err_s = validate_entity_for_profile("hw_stop_lux", cand, s_prof)
        self.assertTrue(ok_s, err_s)

        f1245_cfg = {
            "pump_profile": {"model_id": "f1245", "pump_series": "f_series", "connection_type": "nibegw"},
        }
        f_prof = resolve_mapping_profile(f1245_cfg)
        ok_f, _ = validate_entity_for_profile("hw_stop_lux", cand, f_prof)
        self.assertFalse(ok_f)

        # Unverified register 40159 must report "unverified register", never "NibeGW/F-series"
        ok_40159, err_40159 = validate_entity_for_profile(
            "dm_start_heating",
            {"entity_id": "number.unknown_40159", "domain": "number", "state": "-60", "unit": "DM"},
            s_prof,
        )
        self.assertFalse(ok_40159)
        self.assertIn("unverified register", err_40159)
        self.assertNotIn("F-series", err_40159)

    def test_hw_stop_lux_40063_autodiscovered_on_s1256_when_vv_ai_enabled(self) -> None:
        pool = [
            {
                "entity_id": "number.stop_temperature_hw_high_temperature_40063",
                "domain": "number",
                "friendly_name": "Stop temperature HW high temperature",
                "state": "60",
                "unit": "°C",
            },
            {
                "entity_id": "number.nibe_unverified_40063",
                "domain": "number",
                "friendly_name": "Mystery register 40063",
                "state": "48",
                "unit": "°C",
            },
        ]
        ha = HomeAssistantClient()
        res = asyncio.run(
            ha.auto_discover(
                "modbus_tcp",
                "s_series",
                "s1256",
                entities=pool,
                gate_ctx={"vv_ai_enabled": True},
            )
        )
        self.assertEqual(
            res["matched_entities"].get("hw_stop_lux"),
            "number.stop_temperature_hw_high_temperature_40063",
        )


class TestF370MyUplinkOffsetV1933(unittest.TestCase):
    def test_f370_offset_with_live_range_accepted_while_bad_offset_stays_blocked(self) -> None:
        f370_prof = resolve_mapping_profile(
            {
                "pump_profile": {
                    "model_id": "f370",
                    "pump_series": "f_series",
                    "connection_type": "myuplink",
                    "climate_systems": 1,
                }
            }
        )
        good_obj = {
            "entity_id": "number.nibe_f370_offset",
            "state": "0",
            "attributes": {"min": -10, "max": 10, "step": 1},
        }
        ok, err = validate_write_target("curve_offset_s1", good_obj, f370_prof)
        self.assertTrue(ok, err)

        # Missing attributes (like boot-time bare entity string) stays blocked fail-closed
        ok_no_attr, _ = validate_write_target("curve_offset_s1", "number.nibe_f370_offset", f370_prof)
        self.assertFalse(ok_no_attr)

        # Wrong min/max range or cooling/calibration offset stays blocked even with attributes
        for bad_eid, bad_attrs in (
            ("number.nibe_f370_cooling_offset", {"min": -10, "max": 10, "step": 1}),
            ("number.nibe_f370_room_sensor_offset", {"min": -10, "max": 10, "step": 1}),
            ("number.nibe_f370_offset", {"min": -5, "max": 5, "step": 1}),
        ):
            ok_bad, _ = validate_write_target(
                "curve_offset_s1",
                {"entity_id": bad_eid, "state": "0", "attributes": bad_attrs},
                f370_prof,
            )
            self.assertFalse(ok_bad, f"Should reject {bad_eid} {bad_attrs}")


class TestDiagnosticsLogsAndWarningSuppressionV1933(unittest.TestCase):
    def test_mode_exit_restore_logs_safety_row(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as d:
                app = NibePilotApp(data_dir=d)
                app.ha.base_url = "http://fake-ha/api"
                app.ha.token = "tok"
                app.ha.mode = "supervisor"
                now_iso = datetime.now(timezone.utc).isoformat()
                db = {
                    "sensor.out": {"entity_id": "sensor.out", "state": "1.0", "last_reported": now_iso, "attributes": {"unit_of_measurement": "°C"}},
                    "sensor.sup": {"entity_id": "sensor.sup", "state": "35.0", "attributes": {"unit_of_measurement": "°C"}},
                    "sensor.ret": {"entity_id": "sensor.ret", "state": "31.0", "attributes": {"unit_of_measurement": "°C"}},
                    "sensor.csup": {"entity_id": "sensor.csup", "state": "35.0", "attributes": {"unit_of_measurement": "°C"}},
                    "sensor.hw": {"entity_id": "sensor.hw", "state": "52.0", "attributes": {"unit_of_measurement": "°C"}},
                    "sensor.alarm": {"entity_id": "sensor.alarm", "state": "0", "attributes": {}},
                    "number.offset": {"entity_id": "number.offset", "state": "-3.0", "attributes": {"min": -10, "max": 10, "step": 1}},
                }

                async def fake_http(method: str, path: str, payload=None):
                    if method == "GET" and path.startswith("/states/"):
                        return db[path[len("/states/"):]]
                    if method == "POST" and path == "/services/number/set_value":
                        db[payload["entity_id"]]["state"] = str(payload["value"])
                    return {}

                app.ha._http = fake_http  # type: ignore[method-assign]
                app.config_store.update({
                    "operation_mode": "active",
                    "pump_profile": {"model_id": "f1245", "pump_series": "f_series", "connection_type": "nibegw"},
                    "pump_settings": {"base_offset_s1": 0.0},
                    "entities": {
                        "outdoor_temp": "sensor.out",
                        "supply_temp_s1": "sensor.sup",
                        "return_temp": "sensor.ret",
                        "calc_supply_s1": "sensor.csup",
                        "hotwater_top": "sensor.hw",
                        "alarm_number": "sensor.alarm",
                        "curve_offset_s1": "number.offset",
                    },
                })
                raw_resp = await route_request(app, "POST", "/api/config", "", json.dumps({"operation_mode": "simulation"}).encode("utf-8"))
                resp = _body_json(raw_resp)
                self.assertEqual(resp["config"]["operation_mode"], "simulation")
                logs = app.history_store.get_logs(20)
                self.assertTrue(
                    any("Failsafe: återställde pumpen" in row["msg_sv"] for row in logs),
                    logs,
                )

        asyncio.run(_run())

    def test_stale_block_logged_once_and_f370_boot_warning_suppressed_by_live_state(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as d:
                Path(d, "config.json").write_text(
                    json.dumps({
                        "operation_mode": "active",
                        "pump_profile": {
                            "model_id": "f370",
                            "pump_series": "f_series",
                            "connection_type": "myuplink",
                            "myuplink_control_beta": True,
                        },
                        "entities": {
                            "outdoor_temp": "sensor.nibe_f370_outdoor",
                            "curve_offset_s1": "number.nibe_f370_offset",
                            "alarm_number": "binary_sensor.nibe_f370_alarm",
                        },
                    }),
                    encoding="utf-8",
                )
                app = NibePilotApp(data_dir=d)
                # Boot-time load warning exists because live attributes aren't known yet
                self.assertTrue(any("Blockerad skrivmappning" in w for w in app.config_store.load_warnings))

                app.ha.base_url = "http://fake-ha/api"
                app.ha.token = "tok"
                app.ha.mode = "supervisor"
                now = datetime.now(timezone.utc)
                old_iso = (now - timedelta(minutes=295)).isoformat()
                db = {
                    "sensor.nibe_f370_outdoor": {
                        "entity_id": "sensor.nibe_f370_outdoor",
                        "state": "-2.0",
                        "last_updated": old_iso,
                        "last_reported": old_iso,
                        "attributes": {"unit_of_measurement": "°C"},
                    },
                    "number.nibe_f370_offset": {
                        "entity_id": "number.nibe_f370_offset",
                        "state": "0",
                        "attributes": {"min": -10, "max": 10, "step": 1},
                    },
                    "binary_sensor.nibe_f370_alarm": {
                        "entity_id": "binary_sensor.nibe_f370_alarm",
                        "state": "off",
                        "attributes": {},
                    },
                }

                async def fake_http(method: str, path: str, payload=None):
                    if method == "GET" and path.startswith("/states/"):
                        return db[path[len("/states/"):]]
                    return {}

                app.ha._http = fake_http  # type: ignore[method-assign]
                await app.run_cycle()
                await app.run_cycle()

                # Live state confirmed F370 offset range -> stale boot warning is suppressed
                self.assertFalse(app.latest_telemetry.get("_config_warnings"))
                # Stale outdoor block is logged once in Diagnostics without repeating every cycle
                stale_logs = [
                    r for r in app.history_store.get_logs(20) if "föråldrad" in r["msg_sv"].lower()
                ]
                self.assertEqual(len(stale_logs), 1, stale_logs)

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
