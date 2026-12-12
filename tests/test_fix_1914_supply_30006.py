"""Regression tests for NibePilot v1.9.14: S-series Modbus TCP register
off-by-one (Oscar Sandstedt, F2050 + VVM S325).

Background: the HA integration (yozik04/nibe) numbers S-series Modbus
entities with suffix = 30001 + Nibe register ID for input registers and
40001 + ID for holding registers, while NibePilot's allowlists since
v1.9.7 used 30000 + ID / 40000 + ID for the low registers. Verified
against yozik04/nibe s320_s325.json + s1155_s1255.json, Oscar's own
pump export (modbus_addresses_all_20261010, Register = Nibe ID) and
his live HA values (2026-12-11):

    Nibe ID  Framledning BT2   -> HA suffix 30006 (not 30005)
    Nibe ID 7  Returledning BT3 -> HA suffix 30008 (not 30007)
    Nibe ID 8  Varmvatten topp BT7 -> HA suffix 30009 (not 30008)
    Nibe ID 1  Utetemp BT1     -> HA suffix 30002 (not 30001)
    Nibe ID 26 Varmekurva S1  -> HA suffix 40027 (not 40026)
    Nibe ID 30 Kurvjustering S1 -> HA suffix 40031 (not 40030)
    Nibe ID 56 VV-behovslage  -> HA suffix 40057 (not 40056)

This resolves the old 30008 puzzle: the pump export says register 8
is hot-water top (BT7) and Oscar's HA says 30008 is return — both are
right, because HA 30008 = Nibe ID 7 (return) and HA 30009 = Nibe ID 8
(hot-water top). The old suffixes stay allowed (additive fix) so
setups where they occur do not break; where both exist the correct
HA suffix wins (30005 still wins for supply, per the original 1.9.14
rule; 40027/40031/40057 win for curve/offset/demand).
"""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path

PROJECT_APP_DIR = Path(__file__).resolve().parent.parent / "nibepilot"
sys.path.insert(0, str(PROJECT_APP_DIR))

from backend.entity_specs import (  # noqa: E402
    resolve_mapping_profile,
    validate_entity_for_profile,
)
from backend.ha_client import HomeAssistantClient  # noqa: E402


def _oscar_entities(with_30005: bool = False, with_holding: bool = False):
    """F2050 + VVM S325 Modbus TCP entities, Oscar's real IDs and live
    values (2026-12-11). The hot-water charging value is a fixture
    value, not Oscar's live reading."""
    ents = [
        {"entity_id": "sensor.current_outdoor_temperature_bt1_30002", "domain": "sensor",
         "friendly_name": "Current outdoor temperature (BT1)", "state": "-2.0", "unit": "°C",
         "attributes": {}},
        {"entity_id": "sensor.supply_line_bt2_30006", "domain": "sensor",
         "friendly_name": "Supply line (BT2)", "state": "46.9", "unit": "°C",
         "attributes": {}},
        {"entity_id": "sensor.return_line_bt3_30008", "domain": "sensor",
         "friendly_name": "Return line (BT3)", "state": "38.3", "unit": "°C",
         "attributes": {}},
        {"entity_id": "sensor.hot_water_top_bt7_30009", "domain": "sensor",
         "friendly_name": "Hot water top (BT7)", "state": "47.0", "unit": "°C",
         "attributes": {}},
        {"entity_id": "sensor.hot_water_charging_bt6_30010", "domain": "sensor",
         "friendly_name": "Hot water charging (BT6)", "state": "45.0", "unit": "°C",
         "attributes": {}},
    ]
    if with_30005:
        ents.insert(1, {
            "entity_id": "sensor.supply_line_ep21_bt2_30005", "domain": "sensor",
            "friendly_name": "Supply line (EP21-BT2)", "state": "46.9",
            "unit": "°C", "attributes": {},
        })
    if with_holding:
        ents += [
            {"entity_id": "number.heating_curve_climate_system_1_40027", "domain": "number",
             "friendly_name": "Heating curve climate system 1", "state": "8.0", "unit": "",
             "attributes": {"min": 0, "max": 15}},
            {"entity_id": "number.heating_curve_climate_system_1_40026", "domain": "number",
             "friendly_name": "Heating curve climate system 2", "state": "7.0", "unit": "",
             "attributes": {"min": 0, "max": 15}},
            {"entity_id": "number.heating_offset_climate_system_1_40031", "domain": "number",
             "friendly_name": "Heating offset climate system 1", "state": "3.0", "unit": "",
             "attributes": {"min": -10, "max": 10}},
            {"entity_id": "number.heating_offset_climate_system_1_40030", "domain": "number",
             "friendly_name": "Heating offset climate system 2", "state": "2.0", "unit": "",
             "attributes": {"min": -10, "max": 10}},
            {"entity_id": "select.hot_water_demand_mode_40057", "domain": "select",
             "friendly_name": "Hot water demand mode", "state": "Normal", "unit": "",
             "attributes": {"options": ["Liten", "Medel", "Stor"]}},
            {"entity_id": "select.hot_water_demand_mode_40056", "domain": "select",
             "friendly_name": "Hot water demand mode S2", "state": "Normal", "unit": "",
             "attributes": {"options": ["Liten", "Medel", "Stor"]}},
        ]
    return ents


def _s1256_entities():
    """Nibe S1256 (ground source) Modbus TCP entities, HA suffixes per
    s1155_s1255.json: brine in BT10 = 30011, brine out BT11 = 30012."""
    return [
        {"entity_id": "sensor.current_outdoor_temperature_bt1_30002", "domain": "sensor",
         "friendly_name": "Current outdoor temperature (BT1)", "state": "-2.0", "unit": "°C",
         "attributes": {}},
        {"entity_id": "sensor.supply_line_bt2_30006", "domain": "sensor",
         "friendly_name": "Supply line (BT2)", "state": "46.9", "unit": "°C",
         "attributes": {}},
        {"entity_id": "sensor.brine_in_bt10_30011", "domain": "sensor",
         "friendly_name": "Brine in (BT10)", "state": "0.5", "unit": "°C",
         "attributes": {}},
        {"entity_id": "sensor.brine_out_bt11_30012", "domain": "sensor",
         "friendly_name": "Brine out (BT11)", "state": "-3.0", "unit": "°C",
         "attributes": {}},
    ]


def _modbus_profile(model_id: str = "f2050_vvm_s"):
    """Real verified modbus_tcp profile, as auto_discover builds it."""
    return resolve_mapping_profile({
        "pump_profile": {
            "connection_type": "modbus_tcp",
            "pump_series": "s_series",
            "model_id": model_id,
            "climate_systems": 1,
        }
    })


def _discover(entities, model_id="f2050_vvm_s", connection_type="modbus_tcp"):
    ha = HomeAssistantClient()

    async def _fake_list():
        return entities

    ha.list_entities = _fake_list  # type: ignore[method-assign]
    return asyncio.run(ha.auto_discover(
        connection_type=connection_type, pump_series="s_series",
        model_id=model_id))


class TestFix1914Supply30006(unittest.TestCase):
    def test_30006_passes_profile_validation(self):
        """30006 is an allowed register for supply_temp_s1 under modbus_tcp."""
        ent = {"entity_id": "sensor.supply_line_bt2_30006",
               "friendly_name": "Supply line (BT2)", "unit": "°C"}
        ok, _reason = validate_entity_for_profile(
            "supply_temp_s1", ent, _modbus_profile())
        self.assertTrue(ok)

    def test_oscars_four_entities_pass_profile_validation(self):
        """Oscar's four live entities (30002/30006/30008/30009) plus
        hot-water charging 30010 all pass modbus_tcp validation."""
        cases = [
            ("outdoor_temp", "sensor.current_outdoor_temperature_bt1_30002",
             "Current outdoor temperature (BT1)"),
            ("supply_temp_s1", "sensor.supply_line_bt2_30006", "Supply line (BT2)"),
            ("return_temp", "sensor.return_line_bt3_30008", "Return line (BT3)"),
            ("hotwater_top", "sensor.hot_water_top_bt7_30009", "Hot water top (BT7)"),
            ("hotwater_charging", "sensor.hot_water_charging_bt6_30010",
             "Hot water charging (BT6)"),
        ]
        prof = _modbus_profile()
        for key, eid, fname in cases:
            with self.subTest(key=key):
                ok, reason = validate_entity_for_profile(
                    key, {"entity_id": eid, "friendly_name": fname, "unit": "°C"}, prof)
                self.assertTrue(ok, f"{key} {eid} rejected: {reason}")

    def test_oscars_entities_discovered(self):
        """auto_discover maps all five of Oscar's entities, and 30008
        goes to return (not hot-water top) while 30009 goes to HW top."""
        res = _discover(_oscar_entities())
        matched = res["matched_entities"]
        self.assertTrue(res["profile_verified"])
        self.assertEqual(res["detected_connection"], "modbus_tcp")
        self.assertEqual(matched.get("outdoor_temp"),
                         "sensor.current_outdoor_temperature_bt1_30002")
        self.assertEqual(matched.get("supply_temp_s1"),
                         "sensor.supply_line_bt2_30006")
        self.assertEqual(matched.get("return_temp"),
                         "sensor.return_line_bt3_30008")
        self.assertEqual(matched.get("hotwater_top"),
                         "sensor.hot_water_top_bt7_30009")
        self.assertEqual(matched.get("hotwater_charging"),
                         "sensor.hot_water_charging_bt6_30010")

    def test_30006_wins_over_ep21_30005(self):
        """v1.9.15: 30005 is EP21-BT2 (an accessory) in yozik04/nibe, so
        BT2 at 30006 maps even when both exist."""
        res = _discover(_oscar_entities(with_30005=True))
        self.assertEqual(res["matched_entities"].get("supply_temp_s1"),
                         "sensor.supply_line_bt2_30006")

    def test_30006_only_setup_detects_modbus_tcp(self):
        """A pure-30006 setup still gives an S-Modbus signal, so auto
        detection picks modbus_tcp instead of finding nothing."""
        res = _discover(_oscar_entities(with_30005=False),
                        connection_type="auto")
        self.assertEqual(res["detected_connection"], "modbus_tcp")
        self.assertEqual(res["matched_entities"].get("supply_temp_s1"),
                         "sensor.supply_line_bt2_30006")

    def test_old_input_registers_rejected(self):
        """v1.9.15: the off-by-one suffixes (30001/30007/30008/30009 in
        their old roles) are other sensors or do not exist, so they are
        rejected instead of silently mapped."""
        cases = [
            ("outdoor_temp", "sensor.outdoor_bt1_30001", "Outdoor (BT1)"),
            ("return_temp", "sensor.return_line_bt3_30007", "Return line (BT3)"),
            ("hotwater_top", "sensor.hot_water_top_bt7_30008", "Hot water top (BT7)"),
            ("hotwater_charging", "sensor.hot_water_charging_bt6_30009",
             "Hot water charging (BT6)"),
        ]
        prof = _modbus_profile()
        for key, eid, fname in cases:
            with self.subTest(key=key):
                ok, reason = validate_entity_for_profile(
                    key, {"entity_id": eid, "friendly_name": fname, "unit": "°C"}, prof)
                self.assertFalse(ok, f"{key} {eid} accepted")

    def test_brine_30011_30012_validate_and_map_s1256(self):
        """Ground-source S1256: brine in 30011 / brine out 30012 pass
        validation and discovery (old 30010/30011 still allowed)."""
        prof = _modbus_profile(model_id="s1256")
        for key, eid, fname in [
            ("brine_in", "sensor.brine_in_bt10_30011", "Brine in (BT10)"),
            ("brine_out", "sensor.brine_out_bt11_30012", "Brine out (BT11)"),
        ]:
            with self.subTest(key=key):
                ok, reason = validate_entity_for_profile(
                    key, {"entity_id": eid, "friendly_name": fname, "unit": "°C"}, prof)
                self.assertTrue(ok, f"{key} {eid} rejected: {reason}")
        res = _discover(_s1256_entities(), model_id="s1256")
        matched = res["matched_entities"]
        self.assertEqual(matched.get("brine_in"), "sensor.brine_in_bt10_30011")
        self.assertEqual(matched.get("brine_out"), "sensor.brine_out_bt11_30012")
        self.assertEqual(matched.get("supply_temp_s1"), "sensor.supply_line_bt2_30006")

    def test_holding_registers_validate_and_map(self):
        """40027 (heating curve S1), 40031 (curve offset S1) and 40057
        (HW demand mode) pass validation and win discovery over the old
        40026/40030/40056 when both exist."""
        prof = _modbus_profile()
        for key, eid, fname, unit in [
            ("heat_curve_s1", "number.heating_curve_climate_system_1_40027",
             "Heating curve climate system 1", ""),
            ("heat_curve_write_s1", "number.heating_curve_climate_system_1_40027",
             "Heating curve climate system 1", ""),
            ("curve_offset_s1", "number.heating_offset_climate_system_1_40031",
             "Heating offset climate system 1", ""),
            ("hotwater_demand_mode", "select.hot_water_demand_mode_40057",
             "Hot water demand mode", ""),
        ]:
            with self.subTest(key=key):
                ok, reason = validate_entity_for_profile(
                    key, {"entity_id": eid, "friendly_name": fname, "unit": unit}, prof)
                self.assertTrue(ok, f"{key} {eid} rejected: {reason}")
        res = _discover(_oscar_entities(with_holding=True))
        matched = res["matched_entities"]
        self.assertEqual(matched.get("heat_curve_s1"),
                         "number.heating_curve_climate_system_1_40027")
        self.assertEqual(matched.get("heat_curve_write_s1"),
                         "number.heating_curve_climate_system_1_40027")
        self.assertEqual(matched.get("curve_offset_s1"),
                         "number.heating_offset_climate_system_1_40031")
        self.assertEqual(matched.get("hotwater_demand_mode"),
                         "select.hot_water_demand_mode_40057")

    def test_old_holding_registers_rejected(self):
        """v1.9.15: 40026/40030 are climate system 2 and 40056 is the
        external room-sensor adjustment, so none may map as S1."""
        prof = _modbus_profile()
        for key, eid, fname, unit in [
            ("heat_curve_s1", "number.heating_curve_climate_system_1_40026",
             "Heating curve climate system 1", ""),
            ("curve_offset_s1", "number.heating_offset_climate_system_1_40030",
             "Heating offset climate system 1", ""),
            ("hotwater_demand_mode", "select.hot_water_demand_mode_40056",
             "Hot water demand mode", ""),
        ]:
            with self.subTest(key=key):
                ok, reason = validate_entity_for_profile(
                    key, {"entity_id": eid, "friendly_name": fname, "unit": unit}, prof)
                self.assertFalse(ok, f"{key} {eid} accepted")

    def test_new_s_registers_rejected_for_nibegw(self):
        """The new HA suffixes must not leak into F-series/NibeGW
        profiles: 40027/40031/40057 are S-only."""
        prof = resolve_mapping_profile({
            "pump_profile": {
                "connection_type": "nibegw",
                "pump_series": "f_series",
                "model_id": "f1245",
                "climate_systems": 1,
            }
        })
        for key, eid, fname in [
            ("heat_curve_s1", "number.heating_curve_climate_system_1_40027",
             "Heating curve climate system 1"),
            ("curve_offset_s1", "number.heating_offset_climate_system_1_40031",
             "Heating offset climate system 1"),
            ("hotwater_demand_mode", "select.hot_water_demand_mode_40057",
             "Hot water demand mode"),
        ]:
            with self.subTest(key=key):
                ok, _reason = validate_entity_for_profile(
                    key, {"entity_id": eid, "friendly_name": fname, "unit": ""}, prof)
                self.assertFalse(ok, f"{key} {eid} wrongly accepted for nibegw")


if __name__ == "__main__":
    unittest.main()
