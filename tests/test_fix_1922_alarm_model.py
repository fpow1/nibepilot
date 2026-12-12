"""v1.9.22: one alarm model: real alarms, pump notices and defrost."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.ha_client import DEFROST_LINKED_GRACE_SEC, HomeAssistantClient  # noqa: E402

ALARM = "sensor.alarm_number_31976_2"
CLASS1 = "sensor.class_1_alarm_32196"
DEFROST = "sensor.defrosting_eb100_ep14_31820"


def _run(code, defrost=None, class1=None, ha=None):
    """Feed the classifier the state the alarm block leaves behind."""
    ha = ha or HomeAssistantClient()
    ent_map = {"alarm_number": ALARM}
    by_id = {ALARM: {"entity_id": ALARM, "state": str(code)}}
    if defrost is not None:
        ent_map["defrosting"] = DEFROST
        by_id[DEFROST] = {"entity_id": DEFROST, "state": defrost}
    if class1 is not None:
        ent_map["alarm_class1"] = CLASS1
        by_id[CLASS1] = {"entity_id": CLASS1, "state": class1}
    tel = {
        "alarm_active": code != 0,
        "alarm_code": code,
        "alarm_text": f"Larmkod {code}" if code else "",
    }
    ha._classify_alarm(tel, ent_map, by_id, set())
    return tel, ha


class TestAlarmModel(unittest.TestCase):
    def test_221_during_defrost_is_a_notice(self):
        tel, _ = _run(221, defrost="1")
        self.assertFalse(tel["alarm_active"])
        self.assertTrue(tel["alarm_notice"])
        self.assertIn("Avfrostning", tel["pump_notice_sv"])

    def test_221_without_defrost_is_a_real_alarm(self):
        tel, _ = _run(221, defrost="0")
        self.assertTrue(tel["alarm_active"])
        self.assertFalse(tel["alarm_notice"])

    def test_221_with_defrost_unmapped_gets_a_grace_then_alarms(self):
        tel, ha = _run(221)
        self.assertFalse(tel["alarm_active"])
        self.assertTrue(tel["alarm_notice"])
        ha._defrost_code_seen_at -= DEFROST_LINKED_GRACE_SEC + 1
        tel2, _ = _run(221, ha=ha)
        self.assertTrue(tel2["alarm_active"])

    def test_grace_restarts_after_code_clears(self):
        _, ha = _run(221)
        ha._defrost_code_seen_at -= DEFROST_LINKED_GRACE_SEC + 1
        _run(0, ha=ha)
        tel, _ = _run(221, ha=ha)
        self.assertFalse(tel["alarm_active"])

    def test_class1_flag_off_makes_any_number_a_notice(self):
        tel, _ = _run(999, class1="0")
        self.assertFalse(tel["alarm_active"])
        self.assertTrue(tel["alarm_notice"])

    def test_class1_flag_on_is_always_an_alarm(self):
        tel, _ = _run(221, defrost="1", class1="1")
        self.assertTrue(tel["alarm_active"])
        tel0, _ = _run(0, class1="Alarm")
        self.assertTrue(tel0["alarm_active"])

    def test_info_codes_are_notices(self):
        for code in (183, 270):
            tel, _ = _run(code)
            self.assertFalse(tel["alarm_active"], code)
            self.assertTrue(tel["alarm_notice"], code)

    def test_other_codes_stay_alarms(self):
        for code in (163, 222, 228):
            tel, _ = _run(code)
            self.assertTrue(tel["alarm_active"], code)

    def test_defrost_without_alarm_shows_status(self):
        tel, _ = _run(0, defrost="on")
        self.assertFalse(tel["alarm_active"])
        self.assertTrue(tel["defrosting"])
        self.assertIn("Avfrostning", tel["pump_notice_sv"])

    def test_no_alarm_no_notice(self):
        tel, _ = _run(0, defrost="off", class1="No alarm")
        self.assertFalse(tel["alarm_active"])
        self.assertFalse(tel["alarm_notice"])


class TestAlarmDiscovery(unittest.TestCase):
    def test_s_series_and_myuplink_find_class1_and_defrost(self):
        import asyncio

        ha = HomeAssistantClient()
        ents = [
            {"entity_id": "sensor.alarm_number_31976", "friendly_name": "Alarm number", "state": "0", "domain": "sensor"},
            {"entity_id": "sensor.class_1_alarm_32196", "friendly_name": "Class 1 alarm", "state": "No alarm", "domain": "sensor"},
            {"entity_id": "sensor.defrosting_eb100_ep14_31820", "friendly_name": "Defrosting (EB100-EP14)", "state": "0", "domain": "sensor"},
            {"entity_id": "sensor.time_to_defrosting_eb101_30408", "friendly_name": "Time to defrosting (EB101)", "state": "40", "domain": "sensor"},
        ]
        for conn in ("modbus_tcp", "myuplink"):
            res = asyncio.run(
                ha.auto_discover(connection_type=conn, pump_series="s_series", model_id="s735", climate_systems=1, entities=ents)
            )
            m = {**(res.get("matched_entities") or {}), **(res.get("gated_matched_entities") or {})}
            self.assertEqual(m.get("alarm_class1"), "sensor.class_1_alarm_32196", conn)
            self.assertEqual(m.get("defrosting"), "sensor.defrosting_eb100_ep14_31820", conn)


class TestSimulationEverywhere(unittest.TestCase):
    def test_simulation_badge_without_beta(self):
        import tempfile
        from backend.main import NibePilotApp

        for conn, series in (("myuplink", "s_series"), ("modbus_tcp", "s_series"), ("myuplink", "f_series"), ("nibegw", "f_series")):
            with tempfile.TemporaryDirectory() as d:
                app = NibePilotApp(data_dir=d)
                app.config_store.update({"pump_profile": {"connection_type": conn, "pump_series": series}, "operation_mode": "simulation"})
                self.assertEqual(app._control_mode()["mode"], "simulation", conn)
                app.config_store.update({"operation_mode": "active"})
                expected = "controls" if conn == "nibegw" else "monitor"
                self.assertEqual(app._control_mode()["mode"], expected, conn)


class TestEvaporatorForExhaustAir(unittest.TestCase):
    def test_bt16_allowed_for_exhaust_and_air_water_only(self):
        from backend.entity_specs import entity_key_active as entity_gate_active

        self.assertTrue(entity_gate_active("evaporator_temp", {"pump_type": "exhaust"}))
        self.assertTrue(entity_gate_active("evaporator_temp", {"pump_type": "air_water"}))
        self.assertFalse(entity_gate_active("evaporator_temp", {"pump_type": "ground"}))
        self.assertFalse(entity_gate_active("pump_power_sensor_2", {"pump_type": "exhaust"}))


class TestSSeriesMappingAudit(unittest.TestCase):
    """Register names straight from yozik04/nibe s1155_s1255.json."""

    def test_s1255_modbus_full_mapping(self):
        import asyncio

        names = {
            "30002": ("Current outdoor temperature (BT1)", "°C"), "30006": ("Supply line (BT2)", "°C"),
            "30008": ("Return line (BT3)", "°C"), "30009": ("Hot water top (BT7)", "°C"),
            "30010": ("Hot water charging (BT6)", "°C"), "30011": ("Brine in (BT10)", "°C"),
            "30012": ("Brine out (BT11)", "°C"), "31018": ("Calculated supply climate system 1", "°C"),
            "31028": ("Power internal additional heat", "kW"), "31047": ("Compressor frequency, current", "Hz"),
            "30141": ("Requested compressor frequency", "Hz"), "31103": ("Heating medium pump speed (GP1)", "%"),
            "31105": ("Brine pump speed (GP2)", "%"),
        }
        ents = []
        for reg, (name, unit) in names.items():
            slug = name.lower().replace(" ", "_").replace("(", "").replace(")", "").replace(",", "")
            ents.append({"entity_id": f"sensor.{slug}_{reg}", "friendly_name": name, "state": "1", "domain": "sensor",
                         "unit": unit, "attributes": {"unit_of_measurement": unit}})
        ha = HomeAssistantClient()
        res = asyncio.run(ha.auto_discover(connection_type="modbus_tcp", pump_series="s_series", model_id="s1255",
                                           climate_systems=1, entities=ents))
        m = {**(res.get("matched_entities") or {}), **(res.get("gated_matched_entities") or {})}
        expect = {
            "brine_in": "30011", "brine_out": "30012", "hotwater_top": "30009", "hotwater_charging": "30010",
            "return_temp": "30008", "supply_temp_s1": "30006", "calc_supply_s1": "31018", "heater_power": "31028",
            "compressor_freq": "31047", "supply_pump_speed": "31103", "brine_pump_speed": "31105",
        }
        for key, reg in expect.items():
            self.assertTrue(str(m.get(key, "")).endswith("_" + reg), f"{key}: {m.get(key)}")

    def test_s_series_spec_has_no_swapped_alternatives(self):
        from backend.entity_specs import ENTITY_SPECS

        self.assertEqual(ENTITY_SPECS["brine_in"]["verified_registers"]["s_series"], ("30011",))
        self.assertEqual(ENTITY_SPECS["brine_out"]["verified_registers"]["s_series"], ("30012",))
        self.assertEqual(ENTITY_SPECS["hotwater_top"]["verified_registers"]["s_series"], ("30009",))
        self.assertEqual(ENTITY_SPECS["hotwater_charging"]["verified_registers"]["s_series"], ("30010",))


if __name__ == "__main__":
    unittest.main()
