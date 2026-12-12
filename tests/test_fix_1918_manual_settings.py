"""v1.9.18: pump settings changed by hand, behind confirmation (F/NibeGW only)."""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.entity_specs import manual_write_scope, physical_write_allowed, resolve_mapping_profile  # noqa: E402
from backend.ha_client import HomeAssistantClient  # noqa: E402

MAX_SUP = "number.max_supply_s1_47019"


def _cfg(conn="nibegw", series="f_series", model="f1245", mode="active"):
    return {
        "operation_mode": mode,
        "pump_profile": {"connection_type": conn, "pump_series": series, "model_id": model, "climate_systems": 1},
        "entities": {"max_supply_s1_write": MAX_SUP},
        "safety": {},
    }


def _client(state="55"):
    ha = HomeAssistantClient()
    ha.token, ha.base_url = "t", "http://ha.invalid"
    ha._last_states_cache[MAX_SUP] = {
        "entity_id": MAX_SUP, "state": state,
        "attributes": {"unit_of_measurement": "°C", "device_class": "temperature", "min": 25, "max": 80, "step": 1,
                       "friendly_name": "Max supply S1 (47019)"},
    }
    calls = []

    async def fake_http(method, path, payload=None):
        calls.append((path, payload))
        return {}

    async def fake_ensure(eid):
        return ha._last_states_cache.get(eid)

    ha._http = fake_http
    ha._ensure_entity_cached = fake_ensure
    return ha, calls


def run(coro):
    return asyncio.run(coro)


class TestManualGate(unittest.TestCase):
    def test_automation_never_writes_max_supply(self):
        prof = resolve_mapping_profile(_cfg())
        self.assertFalse(physical_write_allowed("max_supply_s1_write", MAX_SUP, prof)[0])

    def test_manual_scope_allows_on_nibegw_only(self):
        prof = resolve_mapping_profile(_cfg())
        with manual_write_scope():
            self.assertTrue(physical_write_allowed("max_supply_s1_write", MAX_SUP, prof)[0])
            self.assertFalse(physical_write_allowed("degree_minutes_write", "number.dm_43005", prof)[0])
            prof_s = resolve_mapping_profile(_cfg("modbus_tcp", "s_series", "s1255"))
            self.assertFalse(physical_write_allowed("max_supply_s1_write", "number.max_supply_40039", prof_s)[0])
            prof_m = resolve_mapping_profile(_cfg("myuplink", "s_series", "s735"))
            self.assertFalse(physical_write_allowed("max_supply_s1_write", "number.max_supply_40039", prof_m)[0])
        # scope is gone again afterwards
        self.assertFalse(physical_write_allowed("max_supply_s1_write", MAX_SUP, prof)[0])


class TestManualWrite(unittest.TestCase):
    def test_success_writes_and_queues_verify(self):
        ha, calls = _client("55")
        res = run(ha.apply_manual_pump_setting(_cfg(), "max_supply_s1_write", 50, {}))
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["changed"])
        self.assertEqual((res["from"], res["to"]), (55.0, 50.0))
        self.assertEqual(calls[0][1], {"entity_id": MAX_SUP, "value": 50.0})
        self.assertIn(MAX_SUP, ha._pending_verify)
        self.assertIn("Max framledning S1", res["message_sv"])

    def test_too_big_step_refused(self):
        ha, calls = _client("55")
        res = run(ha.apply_manual_pump_setting(_cfg(), "max_supply_s1_write", 30, {}))
        self.assertFalse(res["ok"])
        self.assertEqual(calls, [])

    def test_out_of_entity_range_refused_not_clamped(self):
        ha, calls = _client("28")
        res = run(ha.apply_manual_pump_setting(_cfg(), "max_supply_s1_write", 20, {}))
        self.assertFalse(res["ok"])
        self.assertEqual(calls, [])

    def test_simulation_mode_refused(self):
        ha, calls = _client("55")
        res = run(ha.apply_manual_pump_setting(_cfg(mode="simulation"), "max_supply_s1_write", 50, {}))
        self.assertFalse(res["ok"])
        self.assertEqual(calls, [])

    def test_myuplink_refused(self):
        ha, calls = _client("55")
        cfg = _cfg("myuplink", "s_series", "s735")
        res = run(ha.apply_manual_pump_setting(cfg, "max_supply_s1_write", 50, {}))
        self.assertFalse(res["ok"])
        self.assertEqual(calls, [])

    def test_degree_minutes_never(self):
        ha, calls = _client("55")
        res = run(ha.apply_manual_pump_setting(_cfg(), "degree_minutes_write", -100, {}))
        self.assertFalse(res["ok"])


if __name__ == "__main__":
    unittest.main()


class TestManualEndpoint(unittest.TestCase):
    def _app(self, tmpdir):
        from backend.main import NibePilotApp
        app = NibePilotApp(data_dir=tmpdir)
        ha, calls = _client("55")
        app.ha = ha
        cfg = _cfg()
        app.config_store.update({"operation_mode": "active", "pump_profile": cfg["pump_profile"], "entities": cfg["entities"]})
        return app, calls

    def _post(self, app, payload):
        import json
        from backend.main import route_request
        raw = asyncio.run(route_request(app, "POST", "/api/pump_setting", {}, json.dumps(payload).encode()))
        head, _, body = raw.partition(b"\r\n\r\n")
        return head, json.loads(body.decode())

    def test_requires_confirm(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            app, calls = self._app(d)
            head, data = self._post(app, {"key": "max_supply_s1_write", "value": 50})
            self.assertIn(b"400", head.split(b"\r\n")[0])
            self.assertEqual(calls, [])

    def test_confirmed_change_logged_and_mirrored(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            app, calls = self._app(d)
            head, data = self._post(app, {"key": "max_supply_s1_write", "value": 50, "confirm": True})
            self.assertTrue(data["result"]["ok"], data)
            self.assertEqual(data["config"]["pump_settings"]["max_supply_s1_c"], 50.0)
            self.assertTrue(any("Max framledning S1" in (l.get("msg_sv") or "") for l in data["logs"]))
            self.assertEqual(len(calls), 1)
