"""NibePilot server integration tests, part 3 of 4 (split from test_nibepilot.py in v1.9.22)."""

from __future__ import annotations

import asyncio
import copy
import json
import sys
import tempfile
import unittest
from typing import Any
from pathlib import Path

PROJECT_APP_DIR = Path(__file__).resolve().parent.parent / "nibepilot"
sys.path.insert(0, str(PROJECT_APP_DIR))

from backend.config_store import DEFAULT_CONFIG, ConfigStore  # noqa: E402
from backend.engine.controller import ControlEngine  # noqa: E402
from backend.ha_client import HomeAssistantClient, nibe_write_context  # noqa: E402
from backend.engine.safety_validator import SafetyValidator  # noqa: E402
from backend.main import (  # noqa: E402
    NibePilotApp,
    route_request,
)



class NibePilotServerIntegrationTests3(unittest.TestCase):
    def test_quick_modes_strict_boolean_validation(self) -> None:
        from backend.main import NibePilotApp, route_request

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                await app.initialize()
                orig_qm = copy.deepcopy(app.config_store.get()["quick_modes"])

                for field in ("away_mode_enabled", "away_preheat_enabled"):
                    for bad_val in ("false", "true", "0", "1", 0, 1, None, []):
                        raw = await route_request(
                            app,
                            "POST",
                            "/api/quick_modes",
                            {},
                            json.dumps({field: bad_val}).encode("utf-8"),
                        )
                        self.assertTrue(
                            raw.startswith(b"HTTP/1.1 400"),
                            f"Expected 400 for {field}={bad_val!r}, got {raw[:80]!r}",
                        )
                self.assertEqual(app.config_store.get()["quick_modes"], orig_qm)

                for bad_other in (
                    {"away_hw_mode": 123},
                    {"away_return_at": False},
                    {"away_curve_drop_k": "2.0"},
                ):
                    raw_other = await route_request(
                        app,
                        "POST",
                        "/api/quick_modes",
                        {},
                        json.dumps(bad_other).encode("utf-8"),
                    )
                    self.assertTrue(
                        raw_other.startswith(b"HTTP/1.1 400"),
                        f"Expected 400 for {bad_other!r}, got {raw_other[:80]!r}",
                    )

                raw_mode_bad = await route_request(
                    app,
                    "POST",
                    "/api/mode",
                    {},
                    json.dumps({"operation_mode": "active", "clear_log": "false"}).encode("utf-8"),
                )
                self.assertTrue(raw_mode_bad.startswith(b"HTTP/1.1 400"))

                # Valid JSON booleans succeed with HTTP 200 and persist exact values
                raw_on = await route_request(
                    app,
                    "POST",
                    "/api/quick_modes",
                    {},
                    json.dumps({
                        "away_mode_enabled": True,
                        "away_preheat_enabled": True,
                    }).encode("utf-8"),
                )
                self.assertTrue(raw_on.startswith(b"HTTP/1.1 200"))
                qm_on = json.loads(raw_on.split(b"\r\n\r\n", 1)[1].decode("utf-8"))["config"]["quick_modes"]
                self.assertIs(qm_on["away_mode_enabled"], True)
                self.assertIs(qm_on["away_preheat_enabled"], True)

                raw_off = await route_request(
                    app,
                    "POST",
                    "/api/quick_modes",
                    {},
                    json.dumps({
                        "away_mode_enabled": False,
                        "away_preheat_enabled": False,
                    }).encode("utf-8"),
                )
                self.assertTrue(raw_off.startswith(b"HTTP/1.1 200"))
                qm_off = json.loads(raw_off.split(b"\r\n\r\n", 1)[1].decode("utf-8"))["config"]["quick_modes"]
                self.assertIs(qm_off["away_mode_enabled"], False)
                self.assertIs(qm_off["away_preheat_enabled"], False)

        asyncio.run(_run())

    def test_consolidated_entity_specs_s1256_config_preservation_mode_restore_and_nan(self) -> None:
        import time
        from unittest import mock
        from backend.engine.safety_validator import SafetyValidator
        from backend.ha_client import HomeAssistantClient
        from backend.main import NibePilotApp, route_request

        async def _run() -> None:
            # 1. S1256 auto-discovery & runtime reject Hz / switch for dm_start_heating and isolate 40012 DM vs return_temp
            ha = HomeAssistantClient()
            ha.base_url = "http://mock-ha"
            ha.token = "mock-token"
            ha.mode = "supervisor"
            s1256_entities = [
                {
                    "entity_id": "sensor.degree_minutes_40012",
                    "domain": "sensor",
                    "friendly_name": "S1256 Degree minutes (32 bit)",
                    "state": "-240.8",
                    "unit": "DM",
                    "attributes": {"unit_of_measurement": "DM"},
                },
                {
                    "entity_id": "sensor.compressor_frequency_current_31047_2",
                    "domain": "sensor",
                    "friendly_name": "S1256 Compressor frequency, current",
                    "state": "95.1",
                    "unit": "Hz",
                    "device_class": "frequency",
                    "attributes": {"unit_of_measurement": "Hz", "device_class": "frequency"},
                },
                {
                    "entity_id": "switch.step_controlled_additional_heat_accessory_40159",
                    "domain": "switch",
                    "friendly_name": "S1256 Step controlled additional heat accessory",
                    "state": "off",
                    "unit": "",
                    "attributes": {},
                },
                {
                    "entity_id": "sensor.nibe_40018_bt14",
                    "domain": "sensor",
                    "friendly_name": "Nibe BT14 Hot gas 40018",
                    "state": "68.0",
                    "unit": "°C",
                    "device_class": "temperature",
                    "attributes": {"unit_of_measurement": "°C", "device_class": "temperature"},
                },
                {
                    "entity_id": "sensor.nibe_start_compressor_generic",
                    "domain": "sensor",
                    "friendly_name": "Start compressor",
                    "state": "-60",
                    "unit": "",
                    "attributes": {},
                },
            ]
            ha.list_entities = lambda: asyncio.sleep(0, result=s1256_entities)  # type: ignore[method-assign,assignment]
            disc = await ha.auto_discover(connection_type="modbus_tcp", pump_series="s_series", model_id="s1256")
            matched = disc["matched_entities"]
            self.assertEqual(matched.get("degree_minutes"), "sensor.degree_minutes_40012")
            self.assertNotIn("return_temp", matched)
            self.assertNotIn("dm_start_heating", matched)
            self.assertEqual(matched.get("compressor_freq"), "sensor.compressor_frequency_current_31047_2")

            # If a user manually forced the Hz sensor into dm_start_heating, runtime rejects it & raises diagnostics warning
            async def _fake_fetch(eid: str):
                for item in s1256_entities:
                    if item["entity_id"] == eid:
                        return eid, item, None
                return eid, None, "not_found"

            ha._fetch_single_entity = _fake_fetch  # type: ignore[method-assign]
            tel_bad, _ = await ha.read_telemetry({
                "pump_profile": {"model_id": "s1256", "pump_series": "s_series", "connection_type": "modbus_tcp"},
                "entities": {
                    "dm_start_heating": "sensor.compressor_frequency_current_31047_2",
                    "degree_minutes": "sensor.nibe_40018_bt14",
                    "alarm_number": "sensor.compressor_frequency_current_31047_2",
                },
                "safety": {},
            })
            self.assertIsNone(tel_bad["dm_start_heating"])
            self.assertIsNone(tel_bad["degree_minutes"])
            self.assertFalse(tel_bad["degree_minutes_is_measured"])
            self.assertTrue(tel_bad["alarm_unknown"])
            # v1.9.15: 40018 is no S-series DM register, so the BT14 entity is
            # now refused as unverified instead of misconfigured. Either way it
            # is never used as degree minutes (asserted above).
            self.assertGreaterEqual(len(tel_bad.get("_misconfigured_entities") or []), 1)
            self.assertIn("degree_minutes", tel_bad.get("_unverified_entity_keys") or [])
            self.assertIn("alarm_number", tel_bad.get("_unverified_entity_keys") or [])
            self.assertGreaterEqual(
                len(tel_bad.get("_misconfigured_entities") or []) + len(tel_bad.get("_unverified_entities") or []),
                3,
            )

            ev_bad = ControlEngine(seed_demo=False).evaluate(copy.deepcopy(DEFAULT_CONFIG), tel_bad, [], [])
            self.assertTrue(any("entitetsmappning" in a["sv"].lower() for a in ev_bad["diagnostics"]["alerts"]))

            # 2. Fast-start on inverter without dm_start_heating uses indoor.dm_slow_target and still ignores unmeasured DM
            cfg_fast = copy.deepcopy(DEFAULT_CONFIG)
            cfg_fast["pump_profile"]["compressor_type"] = "inverter"
            cfg_fast["price"]["enabled"] = True
            cfg_fast["price"]["fast_start_dm_enabled"] = True
            cfg_fast["indoor"]["dm_slow_target"] = -80.0
            t_slot = (int(time.time()) // 3600) * 3600
            slots = [
                {"start_ts": float(t_slot), "end_ts": float(t_slot + 3600), "price": 0.10},
                {"start_ts": float(t_slot + 3600), "end_ts": float(t_slot + 7200), "price": 2.50},
            ]
            # Unmeasured DM or setpoint value cannot trigger fast-start; measured +50.0 > (-80 + 25 = -55) CAN trigger -> -55
            ev_unmeas = ControlEngine(seed_demo=False).evaluate(
                cfg_fast,
                {"degree_minutes": 50.0, "degree_minutes_is_measured": False, "dm_start_heating": -90.0, "priority_mode": "heating"},
                [],
                slots,
                now_ts=float(t_slot + 60),
            )
            self.assertIsNone(ev_unmeas["combined"]["dm_override"])
            ev_meas = ControlEngine(seed_demo=False).evaluate(
                cfg_fast,
                {"degree_minutes": 50.0, "degree_minutes_is_measured": True, "dm_start_heating": None, "priority_mode": "heating"},
                [],
                slots,
                now_ts=float(t_slot + 60),
            )
            self.assertEqual(ev_meas["combined"]["dm_override"], -55.0)

            # 3. _set_number_if_changed fails closed on invalid min>max / step<=0 while letting valid independent write proceed
            ha2 = HomeAssistantClient()
            ha2.base_url = "http://mock-ha"
            ha2.token = "mock-token"
            ha2.mode = "supervisor"
            calls_attr = []

            async def _http_attr(method: str, path: str, payload=None):
                calls_attr.append((method, path, payload))
                if method == "GET" and path == "/states/number.bad_minmax":
                    return {"entity_id": "number.bad_minmax", "state": "0", "attributes": {"min": 10, "max": -10}}
                if method == "GET" and path == "/states/number.bad_step":
                    return {"entity_id": "number.bad_step", "state": "0", "attributes": {"min": -4, "max": 4, "step": 0}}
                if method == "GET" and path == "/states/number.good_ent":
                    return {"entity_id": "number.good_ent", "state": "0", "attributes": {"friendly_name": "Offset S1", "min": -4, "max": 4, "step": 1}}
                return {}

            ha2._http = _http_attr  # type: ignore[method-assign]
            cfg_attr = copy.deepcopy(DEFAULT_CONFIG)
            with nibe_write_context("curve_offset_s1", cfg_attr):
                self.assertFalse(await ha2._set_number_if_changed("number.bad_minmax", 2.0))
                self.assertFalse(await ha2._set_number_if_changed("number.bad_step", 2.0))
                self.assertTrue(await ha2._set_number_if_changed("number.good_ent", 2.0))
            self.assertEqual([c[2]["entity_id"] for c in calls_attr if c[0] == "POST"], ["number.good_ent"])

            # 4. RMU-40 invalid port in apply_controls never crashes control cycle
            cfg_rmu = copy.deepcopy(DEFAULT_CONFIG)
            cfg_rmu["operation_mode"] = "active"
            cfg_rmu["rmu40"].update({"enabled": True, "mode": "nibegw_udp", "s1_enabled": True, "nibegw_host": "192.168.1.50", "udp_port_s1": "bad"})
            with mock.patch("socket.socket") as sock_cls:
                await ha2.apply_controls(cfg_rmu, {"combined": {}, "hotwater": {}, "fan": {}, "indoor": {"smoothed_s1": 21.0}})
                sock_cls.assert_not_called()

            # 5. Old/invalid config.json preserves valid user fields, backs up file, forces simulation, and emits load_warnings
            with tempfile.TemporaryDirectory() as tmpdir:
                cfg_path = Path(tmpdir) / "config.json"
                cfg_path.write_text(
                    json.dumps({
                        "operation_mode": "active",
                        "indoor": {"enabled": True, "target_s1": 22.5, "gain_s1": 99.0},
                        "entities": {
                            "outdoor_temp": "sensor.bt1_real",
                            "curve_offset_s1": "sensor.wrong_domain",
                        },
                    }),
                    encoding="utf-8",
                )
                cs = ConfigStore(data_dir=tmpdir)
                self.assertIsNotNone(cs.corrupt_backup_path)
                self.assertTrue(cs.load_warnings)
                loaded_cfg = cs.get()
                self.assertEqual(loaded_cfg["indoor"]["target_s1"], 22.5)
                self.assertTrue(loaded_cfg["indoor"]["enabled"])
                self.assertEqual(loaded_cfg["indoor"]["gain_s1"], DEFAULT_CONFIG["indoor"]["gain_s1"])
                self.assertEqual(loaded_cfg["entities"]["outdoor_temp"], "sensor.bt1_real")
                self.assertEqual(loaded_cfg["entities"]["curve_offset_s1"], "")
                self.assertEqual(loaded_cfg["operation_mode"], "simulation")

            # 6. API validation rejects switch/sensor wrong domains & NaN/Infinity without mutating config or writing to HA
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                await app.initialize()
                ha_writes: list[tuple[str, Any]] = []

                async def _rec_num(eid: str, val: float, tol: float = 0.05):
                    ha_writes.append((eid, val))
                    return True

                async def _rec_trig(eid: str, on_val: bool, force_button: bool = False):
                    ha_writes.append((eid, on_val))
                    return True

                async def _rec_sel(eid: str, target: str):
                    ha_writes.append((eid, target))
                    return True

                app.ha._set_number_if_changed = _rec_num  # type: ignore[method-assign]
                app.ha._trigger_entity_if_changed = _rec_trig  # type: ignore[method-assign]
                app.ha._select_option_fuzzy_if_changed = _rec_sel  # type: ignore[method-assign]
                orig_prop = HomeAssistantClient.is_connected_to_ha
                type(app.ha).is_connected_to_ha = property(lambda self: True)

                try:
                    for bad_ent_patch in (
                        {"entities": {"dm_start_heating": "switch.step_controlled_additional_heat_accessory_40159"}},
                        {"entities": {"curve_offset_s1": "sensor.wrong_domain"}},
                        {"entities": {"alarm_number": "number.not_an_alarm"}},
                    ):
                        r_ent = await route_request(app, "POST", "/api/config", {}, json.dumps(bad_ent_patch).encode("utf-8"))
                        self.assertTrue(r_ent.startswith(b"HTTP/1.1 400"), f"Expected 400 for {bad_ent_patch!r}")

                    # NaN / Infinity rejected with 400 and zero config mutation / zero HA writes
                    before_cfg = app.config_store.get()
                    for raw_nan in (
                        b'{"away_curve_drop_k": NaN}',
                        b'{"away_curve_drop_k": Infinity}',
                        b'{"away_curve_drop_k": -Infinity}',
                        b'{"away_mode_enabled": "false"}',
                    ):
                        r_qm = await route_request(app, "POST", "/api/quick_modes", {}, raw_nan)
                        self.assertTrue(r_qm.startswith(b"HTTP/1.1 400"), f"Expected 400 for {raw_nan!r}")
                    self.assertEqual(app.config_store.get(), before_cfg)
                    self.assertEqual(ha_writes, [])

                    # Mode-exit failsafe restore also blocks on active/unknown alarm!
                    app.config_store.update({
                        "entities": {"curve_offset_s1": "number.offset_s1"},
                        "pump_backup_snapshot": {"captured_at": "2026-12-09T09:00:00+00:00", "base_offset_s1": 1.0},
                        "operation_mode": "active",
                        "safety": {"external_controller_active": False},
                    })
                    app.latest_telemetry = {"alarm_active": True, "alarm_unknown": False}
                    r_exit_alarm = await route_request(
                        app,
                        "POST",
                        "/api/mode",
                        {},
                        json.dumps({"operation_mode": "paused"}).encode("utf-8"),
                    )
                    self.assertTrue(r_exit_alarm.startswith(b"HTTP/1.1 200"))
                    self.assertEqual(ha_writes, [])

                    app.config_store.update({"operation_mode": "active"})
                    app.latest_telemetry = {"alarm_active": False, "alarm_unknown": True}
                    r_exit_unk = await route_request(
                        app,
                        "POST",
                        "/api/mode",
                        {},
                        json.dumps({"operation_mode": "simulation"}).encode("utf-8"),
                    )
                    self.assertTrue(r_exit_unk.startswith(b"HTTP/1.1 200"))
                    self.assertEqual(ha_writes, [])
                    self.assertTrue(SafetyValidator.restore_write_block_reason(app.config_store.get(), telemetry={"alarm_unknown": True}))
                finally:
                    type(app.ha).is_connected_to_ha = orig_prop

        asyncio.run(_run())

    def test_pump_catalog_families_capabilities_and_register_collisions(self) -> None:
        from backend.ha_client import HomeAssistantClient
        from backend.pump_models import PUMP_MODELS, export_catalog_for_client, model_supports_rmu40

        # 1. Verify entire 23-model catalog invariants & RMU-40 gating across all models and connections
        concrete_models = [m for m in PUMP_MODELS if m["id"] != "custom"]
        self.assertGreaterEqual(len(concrete_models), 22)
        for spec in concrete_models:
            if spec["series"] == "s_series":
                self.assertFalse(spec["supports_rmu40"], f"{spec['id']} is s_series and must not support RMU-40")
                self.assertFalse(
                    model_supports_rmu40({"model_id": spec["id"], "pump_series": spec["series"], "connection_type": "nibegw"})
                )
            else:
                self.assertTrue(
                    model_supports_rmu40({"model_id": spec["id"], "pump_series": "f_series", "connection_type": "nibegw"})
                )
            self.assertFalse(
                model_supports_rmu40({"model_id": spec["id"], "pump_series": spec["series"], "connection_type": "myuplink"})
            )
        cat = export_catalog_for_client()
        self.assertIn("unverified_register_keys", cat)
        self.assertIn("dm_start_heating", cat["unverified_register_keys"].get("s_series", []))

        # Mixed entity pool deliberately containing cross-series collisions & unverified bare register IDs
        mixed_pool = [
            {"entity_id": "sensor.bt1_40004", "domain": "sensor", "friendly_name": "BT1 40004", "state": "1.0", "unit": "°C"},
            {"entity_id": "sensor.bt1_30001", "domain": "sensor", "friendly_name": "BT1 30001", "state": "1.0", "unit": "°C"},
            {"entity_id": "sensor.bt3_return_40012", "domain": "sensor", "friendly_name": "BT3 Return temp 40012", "state": "31.0", "unit": "°C"},
            {"entity_id": "sensor.degree_minutes_40012", "domain": "sensor", "friendly_name": "S1256 Degree minutes 40012", "state": "-240", "unit": "DM"},
            {"entity_id": "sensor.nibe_40018", "domain": "sensor", "friendly_name": "BT14 Hot gas 40018", "state": "65.0", "unit": "°C"},
            {"entity_id": "sensor.nibe_s_40019", "domain": "sensor", "friendly_name": "S-series Degree minutes 40019", "state": "-150", "unit": "DM"},
            {"entity_id": "sensor.nibe_40026", "domain": "sensor", "friendly_name": "BT21 Extract air 40026", "state": "2.0", "unit": "°C"},
            {"entity_id": "number.nibe_40027", "domain": "number", "friendly_name": "Heat curve 40027", "state": "7.0", "unit": ""},
            {"entity_id": "sensor.bt50_40030", "domain": "sensor", "friendly_name": "BT50 room 40030", "state": "21.0", "unit": "°C"},
            {"entity_id": "number.nibe_40031", "domain": "number", "friendly_name": "Curve offset S1 40031", "state": "0.0", "unit": ""},
            {"entity_id": "sensor.nibe_30010", "domain": "sensor", "friendly_name": "BT10 Brine In 30010", "state": "3.0", "unit": "°C"},
            {"entity_id": "sensor.nibe_30011", "domain": "sensor", "friendly_name": "BT11 Brine Out 30011", "state": "0.0", "unit": "°C"},
            {"entity_id": "sensor.nibe_30020", "domain": "sensor", "friendly_name": "BT20 Exhaust air 30020", "state": "21.0", "unit": "°C"},
            {"entity_id": "sensor.nibe_30021", "domain": "sensor", "friendly_name": "BT21 Extract air 30021", "state": "4.0", "unit": "°C"},
            {"entity_id": "sensor.nibe_40020", "domain": "sensor", "friendly_name": "BT16 Evaporator 40020", "state": "-2.0", "unit": "°C"},
            {"entity_id": "sensor.nibe_43005", "domain": "sensor", "friendly_name": "Degree minutes 43005", "state": "-120", "unit": "DM"},
            {"entity_id": "number.nibe_47206", "domain": "number", "friendly_name": "Start compressor DM 47206", "state": "-60", "unit": "DM"},
            {"entity_id": "sensor.compressor_state_43427", "domain": "sensor", "friendly_name": "Compressor State EP14 43427", "state": "60", "unit": ""},
            {"entity_id": "sensor.compressor_freq_43136", "domain": "sensor", "friendly_name": "Compressor frequency 43136", "state": "55.0", "unit": "Hz"},
            {"entity_id": "number.nibe_rmu_10060", "domain": "number", "friendly_name": "RMU40 S1 10060", "state": "21.0", "unit": "°C"},
            {"entity_id": "select.nibe_unverified_32134", "domain": "select", "friendly_name": "Mystery register 32134", "state": "Normal", "unit": ""},
            {"entity_id": "number.nibe_unverified_40063", "domain": "number", "friendly_name": "Mystery register 40063", "state": "48", "unit": "°C"},
            {"entity_id": "switch.step_controlled_additional_heat_40159", "domain": "switch", "friendly_name": "Step controlled additional heat 40159", "state": "off", "unit": ""},
        ]

        async def _run() -> None:
            ha = HomeAssistantClient()
            ha.list_entities = lambda: asyncio.sleep(0, result=mixed_pool)  # type: ignore[method-assign,assignment]

            # 2. Family-representative auto_discover() & collision tests
            # F1245 (F Ground On/Off): matches 40012 BT3 Return, 43427, 47206, 10060; skips freq & evaporator
            # v1.9.11: RMU-40 discovery needs the RMU-40 function enabled.
            m_f1245 = (
                await ha.auto_discover(
                    "nibegw", "f_series", "f1245", gate_ctx={"rmu_enabled": True}
                )
            )["matched_entities"]
            self.assertEqual(m_f1245.get("return_temp"), "sensor.bt3_return_40012")
            self.assertEqual(m_f1245.get("degree_minutes"), "sensor.nibe_43005")
            self.assertEqual(m_f1245.get("compressor_state"), "sensor.compressor_state_43427")
            self.assertEqual(m_f1245.get("dm_start_heating"), "number.nibe_47206")
            self.assertEqual(m_f1245.get("rmu40_sensor_s1"), "number.nibe_rmu_10060")
            self.assertNotIn("compressor_freq", m_f1245)
            self.assertNotIn("evaporator_temp", m_f1245)

            # F1255 (F Ground Inverter): matches compressor_freq, skips compressor_state
            m_f1255 = (await ha.auto_discover("nibegw", "f_series", "f1255"))["matched_entities"]
            self.assertEqual(m_f1255.get("compressor_freq"), "sensor.compressor_freq_43136")
            self.assertNotIn("compressor_state", m_f1255)

            # S1256 (S Ground Inverter, Modbus TCP): matches valid S-series DM, 40026 curve, 40030 offset; never BT14/10060/40159/40063
            m_s1256 = (await ha.auto_discover("modbus_tcp", "s_series", "s1256"))["matched_entities"]
            self.assertEqual(m_s1256.get("degree_minutes"), "sensor.degree_minutes_40012")
            self.assertNotEqual(m_s1256.get("degree_minutes"), "sensor.nibe_40018")
            self.assertNotEqual(m_s1256.get("return_temp"), "sensor.degree_minutes_40012")
            self.assertEqual(m_s1256.get("heat_curve_write_s1"), "number.nibe_40027")
            self.assertEqual(m_s1256.get("curve_offset_s1"), "number.nibe_40031")
            self.assertNotIn("rmu40_sensor_s1", m_s1256)
            self.assertNotIn("compressor_state", m_s1256)
            self.assertNotIn("evaporator_temp", m_s1256)
            self.assertNotIn("dm_start_heating", m_s1256)
            self.assertNotIn("hw_stop_normal", m_s1256)

            # F370 (F Exhaust On/Off): skips brine, keeps exhaust/extract & compressor_state.
            # v1.9.22 (#29): exhaust-air pumps have an evaporator BT16 (40020) too.
            m_f370 = (await ha.auto_discover("nibegw", "f_series", "f370"))["matched_entities"]
            self.assertNotIn("brine_in", m_f370)
            self.assertEqual(m_f370.get("evaporator_temp"), "sensor.nibe_40020")
            self.assertEqual(m_f370.get("compressor_state"), "sensor.compressor_state_43427")

            # S735 (S Exhaust Inverter, Modbus TCP): skips brine & rmu40, does not match bare unverified 32134 without fan/GQ2 name
            m_s735 = (await ha.auto_discover("modbus_tcp", "s_series", "s735"))["matched_entities"]
            self.assertEqual(m_s735.get("exhaust_temp"), "sensor.nibe_30020")
            self.assertEqual(m_s735.get("extract_temp"), "sensor.nibe_30021")
            self.assertNotIn("brine_in", m_s735)
            self.assertNotIn("rmu40_sensor_s1", m_s735)
            self.assertNotIn("fan_speed_mode", m_s735)

            # F2120+VVM (F Air/Water) & S2125+VVM-S / SMO-S40 (S Air/Water): skips brine & exhaust/fan; S blocks RMU-40
            m_f2120 = (await ha.auto_discover("nibegw", "f_series", "f2120_vvm"))["matched_entities"]
            self.assertEqual(m_f2120.get("evaporator_temp"), "sensor.nibe_40020")
            self.assertNotIn("brine_in", m_f2120)
            self.assertNotIn("exhaust_temp", m_f2120)
            self.assertNotIn("fan_speed_mode", m_f2120)

            m_smo_s40 = (await ha.auto_discover("auto", "s_series", "smo_s40"))["matched_entities"]
            self.assertNotIn("brine_in", m_smo_s40)
            self.assertNotIn("rmu40_sensor_s1", m_smo_s40)
            self.assertNotIn("fan_speed_mode", m_smo_s40)

            # Auto-series degree_minutes must still reject °C BT14 40018
            auto_bt14_only = [
                {"entity_id": "sensor.nibe_40018", "domain": "sensor", "friendly_name": "Nibe 40018", "state": "65", "unit": "°C"},
            ]
            ha.list_entities = lambda: asyncio.sleep(0, result=auto_bt14_only)  # type: ignore[method-assign,assignment]
            m_auto = (await ha.auto_discover("nibegw", "auto", "custom"))["matched_entities"]
            self.assertNotIn("degree_minutes", m_auto)

            # 3. Runtime behavior: F370 on_off ignores low_cpr_enabled; S1256/SMO-S40 block RMU-40 writes
            cfg_f370 = copy.deepcopy(DEFAULT_CONFIG)
            cfg_f370["pump_profile"].update({"model_id": "f370", "pump_type": "exhaust", "compressor_type": "on_off"})
            cfg_f370["fan"].update({"enabled": True, "low_cpr_enabled": True, "low_cpr_freq_hz": 35.0, "cold_outdoor_limit_c": -5.0})
            ev_f370 = ControlEngine(seed_demo=False).evaluate(
                cfg_f370, {"compressor_freq": 10.0, "outdoor_temp": -15.0}, [], []
            )
            self.assertTrue(ev_f370["fan"]["applicable"])
            self.assertEqual(ev_f370["fan"]["target_speed"], "normal")

            cfg_s1256 = copy.deepcopy(DEFAULT_CONFIG)
            cfg_s1256["operation_mode"] = "active"
            cfg_s1256["pump_profile"].update({"model_id": "s1256", "pump_series": "s_series", "connection_type": "nibegw"})
            cfg_s1256["rmu40"].update({"enabled": True, "mode": "nibegw_udp", "s1_enabled": True, "nibegw_host": "192.168.1.50"})
            cfg_s1256["entities"]["rmu40_sensor_s1"] = "number.nibe_rmu_10060"
            ev_s1256 = ControlEngine(seed_demo=False).evaluate(cfg_s1256, {"indoor_temp_s1": 21.0}, [], [])
            self.assertFalse(ev_s1256["rmu40"]["enabled"])
            self.assertFalse(ev_s1256["rmu40"]["supported"])
            ha_rmu = HomeAssistantClient()
            ha_rmu.base_url = "http://mock-ha"
            ha_rmu.token = "mock-token"
            ha_writes = []

            async def _fake_http(method: str, path: str, payload=None):
                ha_writes.append((method, path, payload))
                if method == "GET" and path == "/states/number.fan_pct":
                    return {"entity_id": "number.fan_pct", "state": "50", "attributes": {"min": 0, "max": 100, "step": 1}}
                if method == "GET" and path == "/states/number.fan_step":
                    return {"entity_id": "number.fan_step", "state": "0", "attributes": {"min": 0, "max": 4, "step": 1}}
                return {}

            ha_rmu._http = _fake_http  # type: ignore[method-assign]
            acts_rmu = await ha_rmu.apply_controls(cfg_s1256, ev_s1256)
            self.assertEqual(acts_rmu, [])
            self.assertEqual(ha_writes, [])

            # 4. Number fan_speed_mode: fails closed on 0..100% entity, writes discrete step on verified 0..4 entity
            cfg_s735 = copy.deepcopy(DEFAULT_CONFIG)
            cfg_s735["operation_mode"] = "active"
            # v1.9.15: S-series is monitor-only; the fan step logic is tested on F730 via NibeGW
            cfg_s735["pump_profile"].update({
                "model_id": "f730",
                "pump_series": "f_series",
                "pump_type": "exhaust",
                "connection_type": "nibegw",
            })
            cfg_s735["entities"]["fan_speed_mode"] = "number.fan_pct"
            ev_fan = {"combined": {}, "hotwater": {}, "rmu40": {}, "fan": {"applicable": True, "enabled": True, "target_speed": "speed_4"}}
            await ha_rmu.apply_controls(cfg_s735, ev_fan)
            self.assertFalse(any(m == "POST" for m, _, _ in ha_writes))

            cfg_s735["entities"]["fan_speed_mode"] = "number.fan_step"
            await ha_rmu.apply_controls(cfg_s735, ev_fan)
            post_fan = [p for m, _, p in ha_writes if m == "POST"]
            self.assertEqual(post_fan, [{"entity_id": "number.fan_step", "value": 4.0}])

        asyncio.run(_run())

    def test_connection_type_mapping_profiles_isolation_and_fail_closed(self) -> None:
        from backend.config_store import DEFAULT_CONFIG
        from backend.engine.controller import ControlEngine
        from backend.engine.safety_validator import SafetyValidator
        from backend.entity_specs import resolve_mapping_profile
        from backend.ha_client import HomeAssistantClient
        from backend.main import NibePilotApp, route_request
        from backend.pump_models import model_supports_rmu40

        # 1. Profile resolution: valid profiles vs unknown/auto & series mismatch fail closed
        p_gw = resolve_mapping_profile({"pump_profile": {"connection_type": "nibegw", "pump_series": "f_series"}})
        self.assertTrue(p_gw["verified"])
        self.assertEqual(p_gw["id"], "nibegw")
        self.assertTrue(p_gw["supports_rmu40"])
        self.assertTrue(p_gw["supports_hw_period"])

        p_mtcp = resolve_mapping_profile({"pump_profile": {"connection_type": "modbus_tcp", "pump_series": "s_series"}})
        self.assertTrue(p_mtcp["verified"])
        self.assertEqual(p_mtcp["id"], "modbus_tcp")
        self.assertFalse(p_mtcp["supports_rmu40"])
        self.assertFalse(p_mtcp["supports_hw_period"])

        p_up = resolve_mapping_profile({"pump_profile": {"connection_type": "myuplink", "pump_series": "f_series"}})
        self.assertTrue(p_up["verified"])
        self.assertEqual(p_up["id"], "myuplink")
        self.assertFalse(p_up["supports_rmu40"])
        self.assertFalse(p_up["supports_hw_period"])
        self.assertEqual(p_up["min_write_interval_min"], 15.0)

        for bad_prof in (
            {"pump_profile": {"connection_type": "auto", "pump_series": "f_series"}},
            {"pump_profile": {"connection_type": "nibegw", "pump_series": "s_series"}},
            {"pump_profile": {"connection_type": "modbus_tcp", "pump_series": "f_series"}},
            {},
        ):
            rp = resolve_mapping_profile(bad_prof)
            self.assertFalse(rp["verified"])
            self.assertEqual(rp["id"], "unknown")
            cfg_bad = copy.deepcopy(DEFAULT_CONFIG)
            cfg_bad["operation_mode"] = "active"
            cfg_bad["pump_profile"] = copy.deepcopy(bad_prof.get("pump_profile") or {"connection_type": "auto"})
            if not bad_prof:
                cfg_bad.pop("pump_profile", None)
            self.assertTrue(SafetyValidator.manual_write_block_reason(cfg_bad, {}))
            self.assertTrue(SafetyValidator.restore_write_block_reason(cfg_bad, require_active=False, telemetry={}))
            ok_cycle, _, _, _ = SafetyValidator.validate_cycle_writes(
                cfg_bad, {}, {"combined": {}}, now_ts=1_768_400_000.0, last_write_ts=0.0
            )
            self.assertFalse(ok_cycle)
            self.assertFalse(SafetyValidator.entity_target_allowed("curve_offset_s1", "number.nibe_47011", config=cfg_bad))

        self.assertTrue(model_supports_rmu40({"model_id": "f1245", "pump_series": "f_series", "connection_type": "nibegw"}))
        self.assertFalse(model_supports_rmu40({"model_id": "f1245", "pump_series": "f_series", "connection_type": "modbus_tcp"}))
        self.assertFalse(model_supports_rmu40({"model_id": "f1245", "pump_series": "f_series", "connection_type": "auto"}))

        async def _run() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://mock-ha"
            ha.token = "mock-token"

            mixed_pool = [
                # F-series NibeGW entities
                {"entity_id": "sensor.nibe_40004", "domain": "sensor", "friendly_name": "Nibe BT1 Outdoor 40004", "state": "2.0", "unit": "°C", "device_class": "temperature", "attributes": {"unit_of_measurement": "°C", "device_class": "temperature"}},
                {"entity_id": "number.nibe_47011", "domain": "number", "friendly_name": "Nibe F Curve offset 47011", "state": "0.0", "unit": "", "attributes": {"min": -10, "max": 10, "step": 1}},
                {"entity_id": "number.nibe_47134", "domain": "number", "friendly_name": "Nibe F HW period 47134", "state": "14", "unit": "", "attributes": {"min": 0, "max": 90, "step": 1}},
                {"entity_id": "number.nibe_rmu_10060", "domain": "number", "friendly_name": "Nibe RMU40 S1 10060", "state": "21.0", "unit": "°C", "attributes": {"unit_of_measurement": "°C", "device_class": "temperature", "min": 5, "max": 30, "step": 0.5}},
                {"entity_id": "sensor.nibe_45001", "domain": "sensor", "friendly_name": "Nibe F Alarm 45001", "state": "0", "unit": "", "attributes": {}},
                # S-series Modbus TCP entities
                {"entity_id": "sensor.nibe_30002", "domain": "sensor", "friendly_name": "Nibe S BT1 Outdoor 30002", "state": "2.0", "unit": "°C", "device_class": "temperature", "attributes": {"unit_of_measurement": "°C", "device_class": "temperature"}},
                {"entity_id": "number.nibe_40031", "domain": "number", "friendly_name": "Nibe S Curve offset 40031", "state": "0.0", "unit": "", "attributes": {"min": -10, "max": 10, "step": 1}},
                {"entity_id": "select.nibe_40057", "domain": "select", "friendly_name": "Nibe S HW demand 40057", "state": "Normal", "unit": "", "attributes": {"options": ["Liten", "Medel", "Stor"]}},
                {"entity_id": "sensor.nibe_31976", "domain": "sensor", "friendly_name": "Nibe S Alarm 31976", "state": "0", "unit": "", "attributes": {}},
                # myUplink cloud entities (no 5-digit Modbus register numbers)
                {"entity_id": "sensor.myuplink_outd_temp_bt1", "domain": "sensor", "friendly_name": "Current outd temp (BT1)", "state": "2.0", "unit": "°C", "device_class": "temperature", "attributes": {"unit_of_measurement": "°C", "device_class": "temperature"}},
                {"entity_id": "number.myuplink_heating_offset_climate_system_1", "domain": "number", "friendly_name": "Heating offset climate system 1", "state": "0.0", "unit": "", "attributes": {"min": -10, "max": 10, "step": 1}},
                {"entity_id": "select.myuplink_comfort_mode", "domain": "select", "friendly_name": "comfort mode", "state": "Normal", "unit": "", "attributes": {"options": ["Economy", "Normal", "Luxury"]}},
                {"entity_id": "binary_sensor.myuplink_s1256_alarm", "domain": "binary_sensor", "friendly_name": "myUplink Alarm", "state": "off", "unit": "", "attributes": {}},
            ]
            ha.list_entities = lambda: asyncio.sleep(0, result=mixed_pool)  # type: ignore[method-assign,assignment]

            # 2. auto_discover() strictly isolates profiles without mixing registers, names or writability
            # v1.9.11: RMU-40 discovery needs the RMU-40 function enabled.
            d_gw = await ha.auto_discover(
                "nibegw", "f_series", "f1245", gate_ctx={"rmu_enabled": True}
            )
            self.assertTrue(d_gw["profile_verified"])
            self.assertEqual(d_gw["matched_entities"].get("outdoor_temp"), "sensor.nibe_40004")
            self.assertEqual(d_gw["matched_entities"].get("curve_offset_s1"), "number.nibe_47011")
            self.assertEqual(d_gw["matched_entities"].get("hotwater_period"), "number.nibe_47134")
            self.assertEqual(d_gw["matched_entities"].get("rmu40_sensor_s1"), "number.nibe_rmu_10060")
            self.assertEqual(d_gw["matched_entities"].get("alarm_number"), "sensor.nibe_45001")

            d_mtcp = await ha.auto_discover("modbus_tcp", "s_series", "s1256")
            self.assertTrue(d_mtcp["profile_verified"])
            self.assertEqual(d_mtcp["matched_entities"].get("outdoor_temp"), "sensor.nibe_30002")
            self.assertEqual(d_mtcp["matched_entities"].get("curve_offset_s1"), "number.nibe_40031")
            self.assertEqual(d_mtcp["matched_entities"].get("hotwater_demand_mode"), "select.nibe_40057")
            self.assertEqual(d_mtcp["matched_entities"].get("alarm_number"), "sensor.nibe_31976")
            self.assertNotIn("hotwater_period", d_mtcp["matched_entities"])
            self.assertNotIn("rmu40_sensor_s1", d_mtcp["matched_entities"])

            d_up = await ha.auto_discover("myuplink", "s_series", "s1256")
            self.assertTrue(d_up["profile_verified"])
            self.assertEqual(d_up["matched_entities"].get("outdoor_temp"), "sensor.myuplink_outd_temp_bt1")
            self.assertEqual(d_up["matched_entities"].get("curve_offset_s1"), "number.myuplink_heating_offset_climate_system_1")
            self.assertEqual(d_up["matched_entities"].get("hotwater_demand_mode"), "select.myuplink_comfort_mode")
            self.assertEqual(d_up["matched_entities"].get("alarm_number"), "binary_sensor.myuplink_s1256_alarm")
            self.assertNotIn("hotwater_period", d_up["matched_entities"])
            self.assertNotIn("rmu40_sensor_s1", d_up["matched_entities"])

            # Ambiguous mixed pool under connection_type="auto" must mark unverified and never mix pump profiles
            d_ambig = await ha.auto_discover("auto", "auto", "custom")
            self.assertFalse(d_ambig["profile_verified"])
            self.assertEqual(d_ambig["profile_id"], "unknown")
            self.assertEqual(d_ambig["detected_connection"], "unknown")
            self.assertEqual(d_ambig["matched_entities"], {})

            # Mismatched series/connection returns unverified with zero pump matches
            d_mismatch = await ha.auto_discover("nibegw", "s_series", "s1256")
            self.assertFalse(d_mismatch["profile_verified"])
            self.assertEqual(d_mismatch["profile_reason"], "series_connection_mismatch")
            self.assertEqual(d_mismatch["matched_entities"], {})

            # 3. Runtime cross-profile entities are flagged unverified, ignored for sensing, and blocked from writing
            by_eid = {e["entity_id"]: e for e in mixed_pool}
            by_eid["number.nibe_fan_47260"] = {
                "entity_id": "number.nibe_fan_47260",
                "domain": "number",
                "friendly_name": "Nibe F Fan 47260",
                "state": "0",
                "unit": "",
                "attributes": {"min": 0, "max": 4, "step": 1},
            }
            writes = []

            async def _fake_http(method: str, path: str, payload=None):
                if method == "GET" and path.startswith("/states/"):
                    eid = path.split("/states/", 1)[1]
                    return by_eid.get(eid) or {}
                if method == "POST":
                    writes.append((path, payload))
                return {}

            ha._http = _fake_http  # type: ignore[method-assign]
            cfg_mix = copy.deepcopy(DEFAULT_CONFIG)
            cfg_mix["operation_mode"] = "active"
            cfg_mix["pump_profile"].update({"model_id": "s735", "pump_series": "s_series", "pump_type": "exhaust", "connection_type": "modbus_tcp"})
            cfg_mix["entities"].update({
                "outdoor_temp": "sensor.nibe_40004",          # F-series register under modbus_tcp -> unverified & nulled
                "alarm_number": "binary_sensor.myuplink_s1256_alarm",  # myUplink binary_sensor under modbus_tcp -> unverified & alarm_unknown
                "curve_offset_s1": "number.nibe_40031",       # Valid modbus_tcp offset
                "hotwater_period": "number.nibe_47134",       # Unsupported in modbus_tcp + F-reg -> unverified & blocked
                "hotwater_demand_mode": "select.nibe_40057",  # Valid modbus_tcp select -> fallback blocked->economy
                "fan_speed_mode": "number.nibe_fan_47260",    # F-series register under modbus_tcp -> disabled in _eval_fan
            })
            tel_mix, _ = await ha.read_telemetry(cfg_mix)
            self.assertIsNone(tel_mix["outdoor_temp"])
            self.assertTrue(tel_mix["alarm_unknown"])
            uv_keys = set(tel_mix.get("_unverified_entity_keys") or [])
            self.assertTrue({"outdoor_temp", "alarm_number", "hotwater_period", "fan_speed_mode"}.issubset(uv_keys))
            self.assertNotIn("curve_offset_s1", uv_keys)
            self.assertNotIn("hotwater_demand_mode", uv_keys)

            ev_mix = ControlEngine(seed_demo=False).evaluate(cfg_mix, tel_mix, [], [])
            self.assertFalse(ev_mix["fan"]["enabled"])
            self.assertTrue(any("anslutningsprofil" in a["sv"].lower() for a in ev_mix["diagnostics"]["alerts"]))

            acts_mix = await ha.apply_controls(
                cfg_mix,
                {
                    "combined": {"auto_heating_enabled": True, "offset_s1": 2.0},
                    "hotwater": {"enabled": True, "block_hw": True, "demand_mode": "blocked"},
                    "fan": {"applicable": True, "enabled": True, "target_speed": "speed_3"},
                    "rmu40": {},
                },
            )
            # v1.9.15: modbus_tcp (S-series) is monitor-only, so nothing is written
            written_eids = [a["target"] for a in acts_mix]
            self.assertNotIn("number.nibe_40031", written_eids)
            self.assertNotIn("select.nibe_40057", written_eids)
            self.assertNotIn("number.nibe_47134", written_eids)
            self.assertNotIn("number.nibe_fan_47260", written_eids)

            # 4. API endpoints accept modbus_tcp and export connection_profiles + mapping_profile
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                await app.initialize()
                raw_cfg = await route_request(
                    app,
                    "POST",
                    "/api/config",
                    {},
                    json.dumps({
                        "pump_profile": {
                            "model_id": "s1256",
                            "pump_series": "s_series",
                            "connection_type": "modbus_tcp",
                        }
                    }).encode("utf-8"),
                )
                self.assertIn(b"200 OK", raw_cfg.split(b"\r\n\r\n", 1)[0])

                raw_boot = await route_request(app, "GET", "/api/bootstrap", {}, b"")
                boot = json.loads(raw_boot.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                self.assertEqual(set(boot["connection_profiles"].keys()), {"nibegw", "modbus_tcp", "myuplink"})
                self.assertEqual(boot["mapping_profile"]["id"], "modbus_tcp")
                self.assertTrue(boot["mapping_profile"]["verified"])

        asyncio.run(_run())

    def test_s1256_myuplink_degree_minutes_40012_vs_semantic_rejections(self) -> None:
        from backend.entity_specs import resolve_mapping_profile, validate_entity_for_profile

        async def _run() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://mock-ha"
            ha.token = "mock-token"
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["pump_profile"].update({
                "model_id": "s1256",
                "pump_series": "s_series",
                "pump_type": "ground",
                "compressor_type": "inverter",
                "connection_type": "myuplink",
            })
            profile = resolve_mapping_profile(cfg)
            self.assertEqual(profile["id"], "myuplink")
            self.assertTrue(profile["verified"])

            dm_40012 = {
                "entity_id": "sensor.degree_minutes_40012",
                "domain": "sensor",
                "friendly_name": "Degree minutes 40012",
                "state": "-145",
                "unit": "DM",
                "device_class": "",
                "attributes": {"unit_of_measurement": "DM"},
            }
            bt3_40012 = {
                "entity_id": "sensor.nibe_bt3_return_40012",
                "domain": "sensor",
                "friendly_name": "Return line BT3 40012",
                "state": "31.4",
                "unit": "°C",
                "device_class": "temperature",
                "attributes": {"unit_of_measurement": "°C", "device_class": "temperature"},
            }
            bt14_40018 = {
                "entity_id": "sensor.nibe_bt14_hot_gas_40018",
                "domain": "sensor",
                "friendly_name": "Hot gas BT14 40018",
                "state": "68.2",
                "unit": "°C",
                "device_class": "temperature",
                "attributes": {"unit_of_measurement": "°C", "device_class": "temperature"},
            }
            freq_31047 = {
                "entity_id": "sensor.compressor_frequency_current_31047_2",
                "domain": "sensor",
                "friendly_name": "Compressor frequency current 31047",
                "state": "52",
                "unit": "Hz",
                "device_class": "frequency",
                "attributes": {"unit_of_measurement": "Hz", "device_class": "frequency"},
            }
            bare_nibe = {
                "entity_id": "sensor.nibe_30002",
                "domain": "sensor",
                "friendly_name": "Nibe 30001",
                "state": "2.0",
                "unit": "°C",
                "device_class": "temperature",
                "attributes": {},
            }

            self.assertTrue(validate_entity_for_profile("degree_minutes", dm_40012, profile)[0])
            self.assertFalse(validate_entity_for_profile("degree_minutes", bt3_40012, profile)[0])
            self.assertFalse(validate_entity_for_profile("degree_minutes", bt14_40018, profile)[0])
            self.assertFalse(validate_entity_for_profile("degree_minutes", freq_31047, profile)[0])
            self.assertFalse(validate_entity_for_profile("dm_start_heating", freq_31047, profile)[0])
            self.assertFalse(validate_entity_for_profile("outdoor_temp", bare_nibe, profile)[0])
            self.assertTrue(validate_entity_for_profile("compressor_freq", freq_31047, profile)[0])

            entities_map = {
                item["entity_id"]: item
                for item in (dm_40012, bt3_40012, bt14_40018, freq_31047, bare_nibe)
            }

            async def _fake_list():
                return list(entities_map.values())

            async def _fake_http(method: str, path: str, payload=None):
                if method == "GET" and path.startswith("/states/"):
                    eid = path.split("/states/", 1)[1]
                    st = entities_map.get(eid)
                    return {
                        "entity_id": eid,
                        "state": st["state"],
                        "attributes": {
                            "friendly_name": st["friendly_name"],
                            "unit_of_measurement": st["unit"],
                            "device_class": st["device_class"],
                        },
                    } if st else {}
                return {}

            ha.list_entities = _fake_list  # type: ignore[method-assign]
            ha._http = _fake_http  # type: ignore[method-assign]

            disc = await ha.auto_discover("myuplink", "s_series", "s1256")
            matched = disc["matched_entities"]
            self.assertEqual(matched.get("degree_minutes"), "sensor.degree_minutes_40012")
            self.assertEqual(matched.get("compressor_freq"), "sensor.compressor_frequency_current_31047_2")

            cfg_ok = copy.deepcopy(cfg)
            cfg_ok["entities"]["degree_minutes"] = "sensor.degree_minutes_40012"
            cfg_ok["entities"]["compressor_freq"] = "sensor.compressor_frequency_current_31047_2"
            tel_ok, _ = await ha.read_telemetry(cfg_ok)
            self.assertEqual(tel_ok["degree_minutes"], -145.0)
            self.assertTrue(tel_ok["degree_minutes_is_measured"])
            self.assertNotIn("degree_minutes", tel_ok.get("_unverified_entity_keys") or [])
            self.assertEqual(tel_ok["compressor_freq"], 52.0)

            cfg_bad = copy.deepcopy(cfg)
            cfg_bad["entities"]["degree_minutes"] = "sensor.nibe_bt3_return_40012"
            tel_bad, _ = await ha.read_telemetry(cfg_bad)
            self.assertIsNone(tel_bad["degree_minutes"])
            self.assertIn("degree_minutes", tel_bad.get("_unverified_entity_keys") or [])

        asyncio.run(_run())

    def test_fail_closed_unverified_write_targets_and_valid_profile_writes(self) -> None:
        from backend.entity_specs import resolve_mapping_profile, validate_write_target

        async def _run() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://mock-ha"
            ha.token = "mock-token"
            writes = []
            by_eid = {
                "number.myuplink_unrelated_parameter": {
                    "entity_id": "number.myuplink_unrelated_parameter",
                    "state": "0",
                    "attributes": {
                        "friendly_name": "Unrelated Parameter",
                        "unit_of_measurement": "",
                        "min": -10,
                        "max": 10,
                        "step": 1,
                    },
                },
                "number.nibe_s1256_offset_climate_system_1": {
                    "entity_id": "number.nibe_s1256_offset_climate_system_1",
                    "state": "0",
                    "attributes": {
                        "friendly_name": "Offset climate system 1",
                        "unit_of_measurement": "",
                        "min": -10,
                        "max": 10,
                        "step": 1,
                    },
                },
                "number.nibe_f1245_current_value": {
                    "entity_id": "number.nibe_f1245_current_value",
                    "state": "-120",
                    "attributes": {
                        "friendly_name": "Degree minutes current value",
                        "unit_of_measurement": "DM",
                        "min": -3000,
                        "max": 3000,
                        "step": 1,
                    },
                },
                "number.nibe_offset_s1_47011": {
                    "entity_id": "number.nibe_offset_s1_47011",
                    "state": "0",
                    "attributes": {
                        "friendly_name": "Offset S1 47011",
                        "min": -10,
                        "max": 10,
                        "step": 1,
                    },
                },
                "number.nibe_40031": {
                    "entity_id": "number.nibe_40031",
                    "state": "0",
                    "attributes": {
                        "friendly_name": "Curve offset S1 40030",
                        "min": -10,
                        "max": 10,
                        "step": 1,
                    },
                },
            }

            async def _fake_http(method: str, path: str, payload=None):
                if method == "GET" and path.startswith("/states/"):
                    return by_eid.get(path.split("/states/", 1)[1]) or {}
                if method == "POST":
                    writes.append((path, payload))
                return {}

            ha._http = _fake_http  # type: ignore[method-assign]

            cfg_bad = copy.deepcopy(DEFAULT_CONFIG)
            cfg_bad["operation_mode"] = "active"
            cfg_bad["pump_profile"].update({
                "model_id": "s1256",
                "pump_series": "s_series",
                "pump_type": "ground",
                "connection_type": "myuplink",
            })
            cfg_bad["entities"]["curve_offset_s1"] = "number.myuplink_unrelated_parameter"

            prof_mu = resolve_mapping_profile(cfg_bad)
            ok_wt, reason_wt = validate_write_target(
                "curve_offset_s1",
                by_eid["number.myuplink_unrelated_parameter"],
                prof_mu,
            )
            self.assertFalse(ok_wt)
            self.assertTrue(bool(reason_wt))
            self.assertFalse(
                SafetyValidator.entity_target_allowed(
                    "curve_offset_s1",
                    "number.myuplink_unrelated_parameter",
                    cfg_bad,
                    by_eid["number.myuplink_unrelated_parameter"],
                )
            )

            tel_bad, _ = await ha.read_telemetry(cfg_bad)
            self.assertIn("curve_offset_s1", tel_bad.get("_unverified_entity_keys") or [])

            acts_cycle = await ha.apply_controls(
                cfg_bad,
                {"combined": {"auto_heating_enabled": True, "offset_s1": 2.0}, "hotwater": {}, "rmu40": {}},
            )
            self.assertEqual(acts_cycle, [])
            self.assertEqual(writes, [])

            cfg_bad["pump_settings"]["base_offset_s1"] = 2.0
            acts_direct = await ha.apply_direct_pump_settings(
                cfg_bad, {"base_offset_s1": 2.0}, telemetry=tel_bad
            )
            self.assertEqual(acts_direct, [])
            self.assertEqual(writes, [])

            acts_restore = await ha.restore_safe_defaults(
                cfg_bad, require_active=False, telemetry=tel_bad
            )
            self.assertEqual(acts_restore, [])
            self.assertEqual(writes, [])

            # Recognized valid write mappings succeed for all three connection profiles
            for conn, series, model_id, eid in (
                ("nibegw", "f_series", "f1245", "number.nibe_offset_s1_47011"),
                ("modbus_tcp", "s_series", "s1256", "number.nibe_40031"),
                ("myuplink", "s_series", "s1256", "number.nibe_s1256_offset_climate_system_1"),
            ):
                writes.clear()
                cfg_ok = copy.deepcopy(DEFAULT_CONFIG)
                cfg_ok["operation_mode"] = "active"
                cfg_ok["pump_profile"].update({
                    "model_id": model_id,
                    "pump_series": series,
                    "connection_type": conn,
                })
                cfg_ok["entities"]["curve_offset_s1"] = eid
                # v1.9.15: only F-series via NibeGW writes; S-series and myUplink are monitor-only.
                writes_expected = conn == "nibegw"
                self.assertEqual(
                    SafetyValidator.entity_target_allowed("curve_offset_s1", eid, cfg_ok, by_eid[eid]),
                    writes_expected,
                )
                acts_ok = await ha.apply_controls(
                    cfg_ok,
                    {"combined": {"auto_heating_enabled": True, "offset_s1": 2.0}, "hotwater": {}, "rmu40": {}},
                )
                self.assertEqual([a["target"] for a in acts_ok], [eid] if writes_expected else [])
                self.assertEqual(len(writes), 1 if writes_expected else 0)

            # Recognized myUplink current-value DM write target without 5-digit register
            cfg_mu_f = copy.deepcopy(DEFAULT_CONFIG)
            cfg_mu_f["pump_profile"].update({
                "model_id": "f1245",
                "pump_series": "f_series",
                "connection_type": "myuplink",
            })
            # v1.9.15: degree minutes are never written (and myUplink is monitor-only)
            self.assertFalse(
                SafetyValidator.entity_target_allowed(
                    "degree_minutes_write",
                    "number.nibe_f1245_current_value",
                    cfg_mu_f,
                    by_eid["number.nibe_f1245_current_value"],
                )
            )

        asyncio.run(_run())

    def test_unknown_pump_series_with_nibegw_or_modbus_tcp_fails_closed(self) -> None:
        from backend.entity_specs import resolve_mapping_profile
        from backend.pump_models import model_supports_rmu40

        async def _run() -> None:
            for conn, target_eid in (
                ("nibegw", "number.nibe_offset_s1_47011"),
                ("modbus_tcp", "number.nibe_40031"),
            ):
                cfg = copy.deepcopy(DEFAULT_CONFIG)
                cfg["operation_mode"] = "active"
                cfg["pump_profile"].update({
                    "model_id": "custom",
                    "model_name": "",
                    "pump_series": "auto",
                    "connection_type": conn,
                })
                cfg["entities"]["curve_offset_s1"] = target_eid

                prof = resolve_mapping_profile(cfg)
                self.assertFalse(prof["verified"])
                self.assertEqual(prof["id"], "unknown")
                self.assertEqual(prof["reason"], "unknown_pump_series")
                self.assertFalse(model_supports_rmu40(cfg["pump_profile"]))

                tel = {"alarm_unknown": False, "alarm_active": False}
                ok_cycle, r_sv, r_en, _ = SafetyValidator.validate_cycle_writes(
                    cfg, tel, {"combined": {"offset_s1": 2.0}}, 1_760_000_000.0, 0.0
                )
                self.assertFalse(ok_cycle)
                self.assertTrue(bool(r_sv) and bool(r_en))
                self.assertTrue(bool(SafetyValidator.manual_write_block_reason(cfg, tel)))
                self.assertTrue(
                    bool(SafetyValidator.restore_write_block_reason(cfg, require_active=False, telemetry=tel))
                )

                ev = ControlEngine(seed_demo=False).evaluate(cfg, tel, [], [])
                alerts = ev["diagnostics"]["alerts"]
                self.assertTrue(
                    any("pumpserie" in a["sv"].lower() or "series" in a["en"].lower() for a in alerts)
                )

                writes = []
                ha = HomeAssistantClient()
                ha.base_url = "http://mock-ha"
                ha.token = "mock-token"

                async def _fake_http(method: str, path: str, payload=None):
                    if method == "GET" and path.startswith("/states/"):
                        return {
                            "entity_id": target_eid,
                            "state": "0",
                            "attributes": {"min": -10, "max": 10, "step": 1},
                        }
                    if method == "POST":
                        writes.append((path, payload))
                    return {}

                ha._http = _fake_http  # type: ignore[method-assign]
                acts = await ha.apply_controls(
                    cfg,
                    {"combined": {"auto_heating_enabled": True, "offset_s1": 2.0}, "hotwater": {}, "rmu40": {}},
                )
                self.assertEqual(acts, [])
                self.assertEqual(writes, [])

        asyncio.run(_run())

    def test_all_catalog_models_x_connection_profiles_matrix(self) -> None:
        from backend.entity_specs import resolve_mapping_profile
        from backend.pump_models import PUMP_MODELS, model_supports_rmu40

        self.assertEqual(len(PUMP_MODELS), 23)
        for model_id, model in PUMP_MODELS.items() if isinstance(PUMP_MODELS, dict) else [(m["id"], m) for m in PUMP_MODELS]:
            series = model.get("series")
            for conn in ("nibegw", "modbus_tcp", "myuplink", "auto"):
                cfg = copy.deepcopy(DEFAULT_CONFIG)
                cfg["pump_profile"].update({
                    "model_id": model_id,
                    "model_name": "" if model_id == "custom" else str(model.get("name") or ""),
                    "pump_series": "auto",
                    "connection_type": conn,
                })
                prof = resolve_mapping_profile(cfg)
                rmu40_ok = model_supports_rmu40(cfg["pump_profile"])

                if conn == "auto":
                    self.assertFalse(prof["verified"], f"{model_id}+{conn} should not verify")
                    self.assertEqual(prof["reason"], "unknown_connection_type")
                    self.assertFalse(rmu40_ok)
                elif series == "f_series":
                    if conn == "nibegw":
                        self.assertTrue(prof["verified"], f"{model_id}+nibegw")
                        self.assertEqual(prof["id"], "nibegw")
                        self.assertTrue(rmu40_ok)
                    elif conn == "modbus_tcp":
                        self.assertFalse(prof["verified"], f"{model_id}+modbus_tcp")
                        self.assertEqual(prof["reason"], "series_connection_mismatch")
                        self.assertFalse(rmu40_ok)
                    else:  # myuplink
                        self.assertTrue(prof["verified"], f"{model_id}+myuplink")
                        self.assertEqual(prof["id"], "myuplink")
                        self.assertFalse(rmu40_ok)
                elif series == "s_series":
                    self.assertFalse(rmu40_ok, f"S-series {model_id} must never enable RMU-40")
                    if conn == "modbus_tcp":
                        self.assertTrue(prof["verified"], f"{model_id}+modbus_tcp")
                        self.assertEqual(prof["id"], "modbus_tcp")
                    elif conn == "nibegw":
                        self.assertFalse(prof["verified"], f"{model_id}+nibegw")
                        self.assertEqual(prof["reason"], "series_connection_mismatch")
                    else:  # myuplink
                        self.assertTrue(prof["verified"], f"{model_id}+myuplink")
                        self.assertEqual(prof["id"], "myuplink")
                else:  # custom with series='auto'
                    if conn in ("nibegw", "modbus_tcp"):
                        self.assertFalse(prof["verified"], f"custom+auto+{conn} must stay unverified")
                        self.assertEqual(prof["reason"], "unknown_pump_series")
                        self.assertFalse(rmu40_ok)
                    else:  # myuplink
                        self.assertTrue(prof["verified"])
                        self.assertEqual(prof["id"], "myuplink")
                        self.assertFalse(rmu40_ok)

    def test_climate_system_s1_s4_write_target_mismatch_blocked(self) -> None:
        from backend.entity_specs import (
            check_climate_system_match,
            resolve_mapping_profile,
            validate_entity_for_profile,
            validate_write_target,
        )

        async def _run() -> None:
            def _make_cfg(conn: str, series: str, model_id: str) -> dict:
                cfg = copy.deepcopy(DEFAULT_CONFIG)
                cfg["operation_mode"] = "active"
                cfg["pump_profile"].update({
                    "model_id": model_id,
                    "pump_series": series,
                    "connection_type": conn,
                    "climate_systems": 2,
                })
                return cfg

            def _ent(eid: str, fname: str, *, mn: float = -10.0, mx: float = 15.0) -> dict:
                return {
                    "entity_id": eid,
                    "domain": eid.split(".", 1)[0],
                    "friendly_name": fname,
                    "state": "0",
                    "attributes": {"friendly_name": fname, "min": mn, "max": mx, "step": 1},
                }

            cfg_mu = _make_cfg("myuplink", "s_series", "s1256")
            prof_mu = resolve_mapping_profile(cfg_mu)
            cfg_gw = _make_cfg("nibegw", "f_series", "f1245")
            prof_gw = resolve_mapping_profile(cfg_gw)
            cfg_mtcp = _make_cfg("modbus_tcp", "s_series", "s1256")
            prof_mtcp = resolve_mapping_profile(cfg_mtcp)

            # 1. Negativa fall: S1-fält mappade mot S2-entiteter (myUplink, NibeGW, Modbus TCP)
            s1_mismatches = [
                # myUplink utan registernummer
                (prof_mu, "curve_offset_s1", _ent("number.myuplink_offset_climate_system_2", "Offset climate system 2")),
                (prof_mu, "heat_curve_write_s1", _ent("number.myuplink_heating_curve_climate_system_2", "Heating curve climate system 2")),
                (prof_mu, "heat_curve_write_s1", _ent("number.nibe_heat_curve_2", "Heat curve 2")),
                (prof_mu, "curve_offset_s1", _ent("number.myuplink_curve_adj", "Kurvjustering klimatsystem 2")),
                (prof_mu, "heat_curve_write_s1", _ent("number.myuplink_curve_plain", "Värmekurva S2")),
                # NibeGW: fel register (47010/47006) OCH godkänt S1-register (47011/47007) med S2 i entity_id eller friendly_name
                (prof_gw, "curve_offset_s1", _ent("number.nibe_47010", "Offset S2 47010")),
                (prof_gw, "heat_curve_write_s1", _ent("number.nibe_47006", "Heat curve S2 47006")),
                (prof_gw, "curve_offset_s1", _ent("number.nibe_offset_s2_47011", "Offset 47011")),
                (prof_gw, "heat_curve_write_s1", _ent("number.nibe_heat_curve_s2_47007", "Heat curve 47007")),
                (prof_gw, "curve_offset_s1", _ent("number.nibe_47011", "Offset climate system 2")),
                (prof_gw, "heat_curve_write_s1", _ent("number.nibe_47007", "Värmekurva 2")),
                # Modbus TCP: godkänt S1-register (40030/40026) med S2 i friendly_name eller entity_id
                (prof_mtcp, "curve_offset_s1", _ent("number.nibe_40031", "Offset climate system 2")),
                (prof_mtcp, "heat_curve_write_s1", _ent("number.nibe_heat_curve_s2_40026", "Heat curve 40026")),
            ]
            for prof, key, ent in s1_mismatches:
                ok_wt, reason_wt = validate_write_target(key, ent, prof)
                ok_ep, _ = validate_entity_for_profile(key, ent, prof)
                self.assertFalse(ok_wt, f"{key} must reject {ent['entity_id']} ({ent['friendly_name']}) under {prof['id']}")
                self.assertFalse(ok_ep, f"validate_entity_for_profile must reject {key} -> {ent['entity_id']} under {prof['id']}")
                self.assertTrue(bool(reason_wt))

            # 2. Negativa fall: S2-fält mappade mot S1-entiteter (myUplink, NibeGW, Modbus TCP)
            s2_mismatches = [
                # myUplink utan registernummer
                (prof_mu, "curve_offset_s2", _ent("number.myuplink_offset_climate_system_1", "Offset climate system 1")),
                (prof_mu, "heat_curve_write_s2", _ent("number.myuplink_heating_curve_climate_system_1", "Heating curve climate system 1")),
                (prof_mu, "curve_offset_s2", _ent("number.nibe_offset_s1", "Offset S1")),
                (prof_mu, "heat_curve_write_s2", _ent("number.nibe_heat_curve_1", "Heat curve 1")),
                # NibeGW: fel register (47011/47007) OCH godkänt S2-register (47010/47006) med S1 i entity_id eller friendly_name
                (prof_gw, "curve_offset_s2", _ent("number.nibe_47011", "Offset S1 47011")),
                (prof_gw, "heat_curve_write_s2", _ent("number.nibe_47007", "Heat curve S1 47007")),
                (prof_gw, "curve_offset_s2", _ent("number.nibe_offset_s1_47010", "Offset 47010")),
                (prof_gw, "heat_curve_write_s2", _ent("number.nibe_heat_curve_s1_47006", "Heat curve 47006")),
                (prof_gw, "curve_offset_s2", _ent("number.nibe_47010", "Offset climate system 1")),
                (prof_gw, "heat_curve_write_s2", _ent("number.nibe_47006", "Värmekurva 1")),
                # Modbus TCP: S1-namngivna entiteter på S2-fält
                (prof_mtcp, "curve_offset_s2", _ent("number.nibe_offset_climate_system_1", "Offset climate system 1")),
                (prof_mtcp, "heat_curve_write_s2", _ent("number.nibe_heat_curve_s1", "Heat curve S1")),
            ]
            for prof, key, ent in s2_mismatches:
                ok_wt, _ = validate_write_target(key, ent, prof)
                ok_ep, _ = validate_entity_for_profile(key, ent, prof)
                self.assertFalse(ok_wt, f"{key} must reject {ent['entity_id']} ({ent['friendly_name']}) under {prof['id']}")
                self.assertFalse(ok_ep, f"validate_entity_for_profile must reject {key} -> {ent['entity_id']} under {prof['id']}")

            self.assertFalse(check_climate_system_match("curve_offset_s1", _ent("number.nibe_47011", "Offset climate system 2"))[0])
            self.assertFalse(check_climate_system_match("heat_curve_write_s2", _ent("number.nibe_47006", "Värmekurva 1"))[0])

            # 3. Runtime-spärr före HA-skrivning (0 POST-anrop), både vid fel i entity_id och i live friendly_name
            writes = []
            by_eid = {
                "number.myuplink_offset_climate_system_2": _ent("number.myuplink_offset_climate_system_2", "Offset climate system 2"),
                "number.myuplink_heating_curve_climate_system_2": _ent("number.myuplink_heating_curve_climate_system_2", "Heating curve climate system 2"),
                "number.nibe_47011": _ent("number.nibe_47011", "Offset climate system 2"),  # Register ok men live friendly_name avslöjar S2!
                "number.nibe_47006": _ent("number.nibe_47006", "Värmekurva 1"),             # Register ok men live friendly_name avslöjar S1!
            }
            ha = HomeAssistantClient()
            ha.base_url = "http://mock-ha"
            ha.token = "mock-token"

            async def _fake_http(method: str, path: str, payload=None):
                if method == "GET" and path.startswith("/states/"):
                    return by_eid.get(path.split("/states/", 1)[1]) or {}
                if method == "POST":
                    writes.append((path, payload))
                return {}

            ha._http = _fake_http  # type: ignore[method-assign]

            # Fall A: S1->S2 via myUplink entity_id
            cfg_bad_mu = _make_cfg("myuplink", "s_series", "s1256")
            cfg_bad_mu["entities"]["curve_offset_s1"] = "number.myuplink_offset_climate_system_2"
            cfg_bad_mu["entities"]["heat_curve_write_s1"] = "number.myuplink_heating_curve_climate_system_2"
            tel_bad_mu, _ = await ha.read_telemetry(cfg_bad_mu)
            uv_mu = set(tel_bad_mu.get("_unverified_entity_keys") or [])
            self.assertTrue({"curve_offset_s1", "heat_curve_write_s1"}.issubset(uv_mu))
            acts_bad_mu = await ha.apply_controls(
                cfg_bad_mu,
                {"combined": {"auto_heating_enabled": True, "offset_s1": 2.0}, "hotwater": {}, "rmu40": {}},
            )
            self.assertEqual(acts_bad_mu, [])
            cfg_bad_mu["pump_settings"]["heat_curve_s1"] = 8.0
            direct_bad_mu = await ha.apply_direct_pump_settings(
                cfg_bad_mu, {"heat_curve_s1": 8.0, "base_offset_s1": 2.0}, telemetry=tel_bad_mu
            )
            self.assertEqual(direct_bad_mu, [])
            self.assertEqual(writes, [])

            # Fall B: live-hämtat friendly_name avslöjar fel klimatsystem trots godkänt NibeGW-register & utan föregående cache
            ha._last_states_cache.clear()
            cfg_bad_gw = _make_cfg("nibegw", "f_series", "f1245")
            cfg_bad_gw["entities"]["curve_offset_s1"] = "number.nibe_47011"
            cfg_bad_gw["entities"]["heat_curve_write_s2"] = "number.nibe_47006"
            acts_bad_gw = await ha.apply_controls(
                cfg_bad_gw,
                {"combined": {"auto_heating_enabled": True, "offset_s1": 2.0, "offset_s2": 1.0}, "hotwater": {}, "rmu40": {}},
            )
            self.assertEqual(acts_bad_gw, [])
            cfg_bad_gw["pump_settings"]["heat_curve_s2"] = 6.0
            direct_bad_gw = await ha.apply_direct_pump_settings(
                cfg_bad_gw, {"heat_curve_s2": 6.0, "base_offset_s1": 2.0}, telemetry={"alarm_active": False, "alarm_unknown": False}
            )
            self.assertEqual(direct_bad_gw, [])
            self.assertEqual(writes, [])

            # 4. Positiva fall: en-system (climate_systems=1) tillåter generiska namn; flersystem (climate_systems=2) kräver markör eller kretsregister
            cfg_mu_1 = copy.deepcopy(cfg_mu)
            cfg_mu_1["pump_profile"]["climate_systems"] = 1
            prof_mu_1 = resolve_mapping_profile(cfg_mu_1)
            self.assertEqual(prof_mu_1["climate_systems"], 1)
            self.assertEqual(prof_mu["climate_systems"], 2)

            generic_curve = _ent("number.nibe_s1256_heating_curve", "Heating curve", mn=0.0, mx=15.0)
            generic_offset = _ent("number.nibe_s1256_heating_offset", "Heating offset")
            generic_no_reg = _ent("number.nibe_offset", "Offset")

            # Vid climate_systems=1 godkänns generiska namn (inkl. modellnamn s1256)
            self.assertTrue(validate_write_target("heat_curve_write_s1", generic_curve, prof_mu_1)[0])
            self.assertTrue(validate_write_target("curve_offset_s1", generic_offset, prof_mu_1)[0])

            # Vid climate_systems=2 blockeras generiska namn utan systemmarkör eller kretsregister
            for key, ent in (
                ("heat_curve_write_s1", generic_curve),
                ("curve_offset_s1", generic_offset),
                ("curve_offset_s1", generic_no_reg),
                ("curve_offset_s2", generic_offset),
            ):
                self.assertFalse(validate_write_target(key, ent, prof_mu)[0], f"{key} should reject generic {ent['entity_id']} at cs=2")
                self.assertFalse(validate_entity_for_profile(key, ent, prof_mu)[0])
                cfg_chk = _make_cfg("myuplink", "s_series", "s1256")
                self.assertFalse(SafetyValidator.entity_target_allowed(key, ent["entity_id"], cfg_chk, ent))

            # Runtime-verifiering vid climate_systems=2 mot generisk entitet: flaggas som overifierad & 0 HA-skrivningar
            by_eid.update({
                "number.nibe_s1256_heating_curve": generic_curve,
                "number.nibe_s1256_heating_offset": generic_offset,
                "number.nibe_offset": generic_no_reg,
            })
            writes.clear()
            cfg_generic_cs2 = _make_cfg("myuplink", "s_series", "s1256")
            cfg_generic_cs2["entities"]["curve_offset_s1"] = "number.nibe_s1256_heating_offset"
            cfg_generic_cs2["entities"]["heat_curve_write_s1"] = "number.nibe_s1256_heating_curve"
            tel_gen_cs2, _ = await ha.read_telemetry(cfg_generic_cs2)
            self.assertTrue({"curve_offset_s1", "heat_curve_write_s1"}.issubset(set(tel_gen_cs2.get("_unverified_entity_keys") or [])))
            self.assertEqual(
                await ha.apply_controls(
                    cfg_generic_cs2,
                    {"combined": {"auto_heating_enabled": True, "offset_s1": 2.0}, "hotwater": {}, "rmu40": {}},
                ),
                [],
            )
            cfg_generic_cs2["pump_settings"]["heat_curve_s1"] = 8.0
            self.assertEqual(
                await ha.apply_direct_pump_settings(
                    cfg_generic_cs2, {"heat_curve_s1": 8.0, "base_offset_s1": 2.0}, telemetry=tel_gen_cs2
                ),
                [],
            )
            self.assertEqual(
                await ha.restore_safe_defaults(cfg_generic_cs2, require_active=False, telemetry=tel_gen_cs2),
                [],
            )
            self.assertEqual(writes, [])

            # Men vid climate_systems=1 skriver samma generiska entitet till HA
            cfg_generic_cs1 = copy.deepcopy(cfg_generic_cs2)
            cfg_generic_cs1["pump_profile"]["climate_systems"] = 1
            tel_gen_cs1, _ = await ha.read_telemetry(cfg_generic_cs1)
            self.assertFalse({"curve_offset_s1", "heat_curve_write_s1"} & set(tel_gen_cs1.get("_unverified_entity_keys") or []))
            acts_gen_cs1 = await ha.apply_controls(
                cfg_generic_cs1,
                {"combined": {"auto_heating_enabled": True, "offset_s1": 1.5}, "hotwater": {}, "rmu40": {}},
            )
            # v1.9.15: myUplink is monitor-only, so the verified mapping is still not written
            self.assertEqual([a["target"] for a in acts_gen_cs1], [])
            self.assertEqual(len(writes), 0)
            writes.clear()

            # Uttryckliga S1/S2-markörer och verifierade kretsregister godkänns även vid climate_systems=2
            valid_cases = [
                (prof_mu, "curve_offset_s1", _ent("number.nibe_s1256_offset_climate_system_1", "Offset climate system 1")),
                (prof_mu, "heat_curve_write_s1", _ent("number.nibe_s1256_heat_curve_climate_system_1", "Heat curve climate system 1")),
                (prof_gw, "curve_offset_s1", _ent("number.nibe_offset_s1_47011", "Offset S1 47011")),
                (prof_gw, "curve_offset_s1", _ent("number.nibe_47011", "Curve offset 47011")),  # Verifierat kretsregister utan motsägande namn
                (prof_mtcp, "curve_offset_s1", _ent("number.nibe_40031", "Curve offset 40031")),
                (prof_mtcp, "heat_curve_write_s1", _ent("number.nibe_40027", "Heat curve S1 40027")),
                (prof_mu, "curve_offset_s2", _ent("number.nibe_s1256_offset_climate_system_2", "Offset climate system 2")),
                (prof_mu, "heat_curve_write_s2", _ent("number.nibe_s1256_heat_curve_climate_system_2", "Heat curve climate system 2")),
                (prof_gw, "curve_offset_s2", _ent("number.nibe_offset_s2_47010", "Offset S2 47010")),
                (prof_gw, "curve_offset_s2", _ent("number.nibe_47010", "Curve offset 47010")),
                (prof_gw, "heat_curve_write_s2", _ent("number.nibe_heat_curve_s2_47006", "Heat curve S2 47006")),
            ]
            for prof, key, ent in valid_cases:
                ok_wt, reason_wt = validate_write_target(key, ent, prof)
                self.assertTrue(ok_wt, f"{key} should accept {ent['entity_id']}: {reason_wt}")

            # auto_discover() respekterar climate_systems=1 vs 2 för generiska namn
            ha.list_entities = lambda: asyncio.sleep(0, result=[generic_offset, generic_curve])  # type: ignore[method-assign,assignment]
            disc_cs1 = await ha.auto_discover("myuplink", "s_series", "s1256", climate_systems=1)
            self.assertEqual(disc_cs1["matched_entities"].get("curve_offset_s1"), "number.nibe_s1256_heating_offset")
            disc_cs2 = await ha.auto_discover("myuplink", "s_series", "s1256", climate_systems=2)
            self.assertNotIn("curve_offset_s1", disc_cs2["matched_entities"])
            self.assertNotIn("heat_curve_write_s1", disc_cs2["matched_entities"])

            # /api/discover (1 vs 2 + ogiltiga climate_systems -> 400) och /api/bootstrap (mapping_profile.climate_systems)
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                await app.initialize()
                app.ha.list_entities = lambda: asyncio.sleep(0, result=[generic_offset, generic_curve])  # type: ignore[method-assign,assignment]
                raw_d1 = await route_request(
                    app,
                    "POST",
                    "/api/discover",
                    {},
                    json.dumps({"connection_type": "myuplink", "pump_series": "s_series", "model_id": "s1256", "climate_systems": 1}).encode("utf-8"),
                )
                self.assertEqual(json.loads(raw_d1.split(b"\r\n\r\n", 1)[1])["matched_entities"].get("curve_offset_s1"), "number.nibe_s1256_heating_offset")
                raw_d2 = await route_request(
                    app,
                    "POST",
                    "/api/discover",
                    {},
                    json.dumps({"connection_type": "myuplink", "pump_series": "s_series", "model_id": "s1256", "climate_systems": 2}).encode("utf-8"),
                )
                self.assertNotIn("curve_offset_s1", json.loads(raw_d2.split(b"\r\n\r\n", 1)[1])["matched_entities"])
                for bad_cs in (0, 5, "2", True):
                    raw_bad_cs = await route_request(
                        app,
                        "POST",
                        "/api/discover",
                        {},
                        json.dumps({"connection_type": "myuplink", "climate_systems": bad_cs}).encode("utf-8"),
                    )
                    self.assertIn(b"400 Bad Request", raw_bad_cs.split(b"\r\n\r\n", 1)[0])
                await route_request(
                    app,
                    "POST",
                    "/api/config",
                    {},
                    json.dumps({"pump_profile": {"model_id": "s1256", "pump_series": "s_series", "connection_type": "myuplink", "climate_systems": 2}}).encode("utf-8"),
                )
                raw_boot = await route_request(app, "GET", "/api/bootstrap", {}, b"")
                boot = json.loads(raw_boot.split(b"\r\n\r\n", 1)[1])
                self.assertEqual(boot["mapping_profile"]["climate_systems"], 2)

            # Verifiera faktisk HA-skrivning för giltiga S1 + S2 myUplink-entiteter vid climate_systems=2
            by_eid.update({
                "number.nibe_s1256_offset_climate_system_1": _ent("number.nibe_s1256_offset_climate_system_1", "Offset climate system 1"),
                "number.nibe_s1256_offset_climate_system_2": _ent("number.nibe_s1256_offset_climate_system_2", "Offset climate system 2"),
                "number.nibe_s1256_heat_curve_climate_system_1": _ent("number.nibe_s1256_heat_curve_climate_system_1", "Heat curve climate system 1", mn=0.0, mx=15.0),
                "number.nibe_s1256_heat_curve_climate_system_2": _ent("number.nibe_s1256_heat_curve_climate_system_2", "Heat curve climate system 2", mn=0.0, mx=15.0),
            })
            cfg_ok_mu = _make_cfg("myuplink", "s_series", "s1256")
            cfg_ok_mu["entities"].update({
                "curve_offset_s1": "number.nibe_s1256_offset_climate_system_1",
                "curve_offset_s2": "number.nibe_s1256_offset_climate_system_2",
                "heat_curve_write_s1": "number.nibe_s1256_heat_curve_climate_system_1",
                "heat_curve_write_s2": "number.nibe_s1256_heat_curve_climate_system_2",
            })
            acts_ok = await ha.apply_controls(
                cfg_ok_mu,
                {"combined": {"auto_heating_enabled": True, "offset_s1": 1.5, "offset_s2": -1.0}, "hotwater": {}, "rmu40": {}},
            )
            # v1.9.15: myUplink is monitor-only, so valid S1/S2 mappings are still not written
            self.assertEqual({a["target"] for a in acts_ok}, set())
            cfg_ok_mu["pump_settings"]["heat_curve_s1"] = 7.5
            cfg_ok_mu["pump_settings"]["heat_curve_s2"] = 5.5
            direct_ok = await ha.apply_direct_pump_settings(
                cfg_ok_mu,
                {"heat_curve_s1": 7.5, "heat_curve_s2": 5.5},
                telemetry={"alarm_active": False, "alarm_unknown": False},
            )
            # v1.9.15: the heating curve slope is never written
            self.assertEqual(direct_ok, [])

            # 5. Fail-closed när config/profil eller climate_systems saknas för S1-S4, utan att påverka andra skrivfält
            self.assertFalse(SafetyValidator.entity_target_allowed("curve_offset_s1", "number.offset_s1", config=None))
            self.assertFalse(
                SafetyValidator.entity_target_allowed("heat_curve_write_s2", "number.nibe_heat_curve_s2_47006", config=None)
            )
            self.assertFalse(validate_write_target("curve_offset_s1", _ent("number.offset_s1", "Offset S1"), profile=None)[0])
            self.assertFalse(
                validate_write_target(
                    "heat_curve_write_s2",
                    _ent("number.nibe_heat_curve_s2_47006", "Heat curve S2 47006"),
                    profile={"id": "nibegw", "verified": True},
                )[0]
            )
            # v1.9.15: without a config there is no profile, and nothing is written
            self.assertFalse(
                SafetyValidator.entity_target_allowed("hotwater_temp_lux", "number.temporary_lux_48132", config=None)
            )

            writes.clear()
            cfg_missing_cs = _make_cfg("myuplink", "s_series", "s1256")
            cfg_missing_cs["pump_profile"].pop("climate_systems", None)
            cfg_missing_cs["entities"]["curve_offset_s1"] = "number.nibe_s1256_offset_climate_system_1"
            cfg_missing_cs["entities"]["heat_curve_write_s2"] = "number.nibe_s1256_heat_curve_climate_system_2"
            cfg_missing_cs["entities"]["hotwater_temp_lux"] = "switch.myuplink_more_hot_water"
            by_eid["switch.myuplink_more_hot_water"] = {
                "entity_id": "switch.myuplink_more_hot_water",
                "domain": "switch",
                "friendly_name": "More hot water",
                "state": "off",
                "attributes": {"friendly_name": "More hot water"},
            }
            tel_missing_cs, _ = await ha.read_telemetry(cfg_missing_cs)
            self.assertTrue({"curve_offset_s1", "heat_curve_write_s2"}.issubset(set(tel_missing_cs.get("_unverified_entity_keys") or [])))
            self.assertNotIn("hotwater_temp_lux", set(tel_missing_cs.get("_unverified_entity_keys") or []))
            acts_missing_cs = await ha.apply_controls(
                cfg_missing_cs,
                {"combined": {"auto_heating_enabled": True, "offset_s1": 2.0}, "hotwater": {}, "rmu40": {}},
            )
            self.assertEqual(acts_missing_cs, [])
            cfg_missing_cs["pump_settings"]["heat_curve_s2"] = 6.0
            direct_missing_cs = await ha.apply_direct_pump_settings(
                cfg_missing_cs,
                {"base_offset_s1": 2.0, "heat_curve_s2": 6.0},
                telemetry=tel_missing_cs,
            )
            self.assertEqual(direct_missing_cs, [])
            restore_missing_cs = await ha.restore_safe_defaults(
                cfg_missing_cs,
                require_active=False,
                telemetry=tel_missing_cs,
            )
            self.assertEqual(restore_missing_cs, [])
            self.assertEqual(writes, [])

            # Med giltig en-systemkonfiguration (climate_systems=1) skriver även generisk värmekurva som väntat
            cfg_generic_cs1["pump_settings"]["heat_curve_s1"] = 7.0
            direct_gen_cs1 = await ha.apply_direct_pump_settings(
                cfg_generic_cs1,
                {"heat_curve_s1": 7.0},
                telemetry=tel_gen_cs1,
            )
            # v1.9.15: the heating curve slope is never written
            self.assertEqual(direct_gen_cs1, [])
            self.assertEqual(len(writes), 0)

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
