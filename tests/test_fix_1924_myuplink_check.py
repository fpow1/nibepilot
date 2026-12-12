"""v1.9.24: does myUplink let NibePilot control the pump (offset S1)?"""
import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend import ha_ws  # noqa: E402
from backend.main import NibePilotApp, myuplink_control_status, route_request  # noqa: E402

# Shape of HA's entity registry, unique_id "<device id>-<point id>" as in
# HA's own myUplink test snapshots (number.*_heating_offset_climate_system_1).
REG = [
    {"platform": "myuplink", "entity_id": "sensor.s1256_heating_offset_climate_system_1", "unique_id": "dev-1-3671"},
    {"platform": "myuplink", "entity_id": "number.s1256_heating_offset_climate_system_1", "unique_id": "dev-1-3671", "disabled_by": None},
    {"platform": "myuplink", "entity_id": "number.s1256_heating_curve", "unique_id": "dev-1-3667"},
    {"platform": "nibe_heatpump", "entity_id": "number.heating_offset_climate_system_1_40031", "unique_id": "x-40031"},
]


class TestFind(unittest.TestCase):
    def test_only_myuplink_offset_numbers(self):
        found = ha_ws.find_myuplink_offset_entries(REG)
        self.assertEqual([f["entity_id"] for f in found], ["number.s1256_heating_offset_climate_system_1"])
        self.assertEqual(found[0]["point"], "3671")

    def test_f_series_and_enabled_first(self):
        reg = [
            {"platform": "myuplink", "entity_id": "number.a_heating_offset_climate_system_1", "unique_id": "d-47011", "disabled_by": "user"},
            {"platform": "myuplink", "entity_id": "number.b_heating_offset_climate_system_1", "unique_id": "e-47011"},
        ]
        found = ha_ws.find_myuplink_offset_entries(reg)
        self.assertEqual(found[0]["entity_id"], "number.b_heating_offset_climate_system_1")
        self.assertTrue(found[1]["disabled"])


class TestStatus(unittest.TestCase):
    def cfg(self, beta=False, mapped=""):
        return {"pump_profile": {"connection_type": "myuplink", "myuplink_control_beta": beta}, "entities": {"curve_offset_s1": mapped}}

    def test_states(self):
        self.assertEqual(myuplink_control_status(self.cfg(), None)["status"], "unknown")
        self.assertEqual(myuplink_control_status(self.cfg(), [])["status"], "none")
        st = myuplink_control_status(self.cfg(True, "number.x"), [{"entity_id": "number.x", "point": "3671", "disabled": False}])
        self.assertEqual((st["status"], st["mapped"], st["beta_on"]), ("writable", True, True))
        st = myuplink_control_status(self.cfg(), [{"entity_id": "number.x", "point": "3671", "disabled": True}])
        self.assertEqual(st["status"], "disabled")

    def test_route_in_demo_is_unknown(self):
        with tempfile.TemporaryDirectory() as d:
            app = NibePilotApp(data_dir=d)
            raw = asyncio.run(route_request(app, "GET", "/api/myuplink_control_check", {}, b""))
            self.assertIn(b"200 OK", raw.split(b"\r\n", 1)[0])
            self.assertEqual(json.loads(raw.split(b"\r\n\r\n", 1)[1])["status"], "unknown")

    def test_one_click_config_is_accepted(self):
        with tempfile.TemporaryDirectory() as d:
            app = NibePilotApp(data_dir=d)
            cfg = app.config_store.update({
                "pump_profile": {"connection_type": "myuplink", "pump_series": "s_series"},
            })
            cfg = app.config_store.update({
                "entities": {"curve_offset_s1": "number.s1256_heating_offset_climate_system_1"},
                "pump_profile": {"myuplink_control_beta": True},
            })
            self.assertTrue(cfg["pump_profile"]["myuplink_control_beta"])
            self.assertEqual(cfg["entities"]["curve_offset_s1"], "number.s1256_heating_offset_climate_system_1")


if __name__ == "__main__":
    unittest.main()
