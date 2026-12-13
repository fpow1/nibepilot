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
        tel561, _ = _run(561, class1="1")
        self.assertTrue(tel561["alarm_active"])
        tel0, _ = _run(0, class1="Alarm")
        self.assertTrue(tel0["alarm_active"])

    def test_info_codes_are_notices(self):
        for code in (183, 270, 561):
            tel, _ = _run(code)
            self.assertFalse(tel["alarm_active"], code)
            self.assertTrue(tel["alarm_notice"], code)
            if code == 561:
                self.assertIn("EEV", tel["pump_notice_sv"])
                self.assertIn("EEV", tel["pump_notice_en"])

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


def _ents(spec):
    """spec: list of (domain, reg, name, unit, attrs)."""
    out = []
    for dom, reg, name, unit, extra in spec:
        slug = "".join(c if c.isalnum() else "_" for c in name.lower()).strip("_")
        attrs = {"unit_of_measurement": unit, **(extra or {})}
        state = (extra or {}).get("_state", "1")
        out.append({"entity_id": f"{dom}.{slug}_{reg}", "friendly_name": name, "state": state,
                    "domain": dom, "unit": unit, "attributes": attrs})
    return out


def _discover(ents, conn, series, model):
    import asyncio

    ha = HomeAssistantClient()
    res = asyncio.run(ha.auto_discover(connection_type=conn, pump_series=series, model_id=model,
                                       climate_systems=1, entities=ents))
    return {**(res.get("matched_entities") or {}), **(res.get("gated_matched_entities") or {})}


class TestPerModelMappingAudit(unittest.TestCase):
    """1.9.22 per-model audit against yozik04/nibe 2.27.0 register names."""

    def test_f_allow_heating_never_operational_mode(self):
        # 47137 "Operational mode" (Auto/Manual/Add. heat only) exists on every
        # F model next to 47371 "Allow Heating"; only 47371 may be used.
        ents = _ents([
            ("select", "47137", "Operational mode", "", {"options": ["Auto", "Manual", "Add. heat only"], "_state": "Auto"}),
            ("switch", "47371", "Allow Heating", "", {"_state": "on"}),
        ])
        m = _discover(ents, "nibegw", "f_series", "f1245")
        self.assertEqual(m.get("allow_heating_switch"), "switch.allow_heating_47371")
        m2 = _discover(ents[:1], "nibegw", "f_series", "f1245")
        self.assertNotIn("allow_heating_switch", m2)
        from backend.entity_specs import _NIBEGW_VERIFIED_REGISTERS
        self.assertNotIn("47137", _NIBEGW_VERIFIED_REGISTERS["allow_heating_switch"])

    def test_solar_and_pump_price_registers_not_house_data(self):
        f = _ents([
            ("sensor", "42035", "AA23-BE5 EME20 Total Power", "W", {"device_class": "power"}),
            ("sensor", "41427", "Smart energy source, actual electricity price", "", {}),
        ])
        m = _discover(f, "nibegw", "f_series", "f1245")
        self.assertNotIn("house_power_sensor", m)
        self.assertNotIn("price_sensor", m)
        s = _ents([
            ("sensor", "32179", "Total average power (Solar PV)", "W", {"device_class": "power"}),
            ("sensor", "32177", "Current power (EME 20)", "W", {"device_class": "power"}),
        ])
        self.assertNotIn("house_power_sensor", _discover(s, "modbus_tcp", "s_series", "s1256"))

    def test_s_more_hot_water_mode_not_minutes(self):
        ents = _ents([
            ("number", "40226", "More hot water (Number of minutes)", "", {"min": 0, "max": 600}),
            ("select", "40698", "More hot water", "", {"options": ["Off", "3 hrs", "6 hrs", "12 hrs", "One time"], "_state": "Off"}),
        ])
        m = _discover(ents, "modbus_tcp", "s_series", "s1255")
        self.assertEqual(m.get("hotwater_temp_lux"), "select.more_hot_water_40698")

    def test_s735_ventilation_mode_not_fan_step_percent(self):
        ents = _ents([
            ("number", "40106", "Exhaust air fan speed 4", "%", {"min": 0, "max": 100}),
            ("sensor", "32134", "Exhaust air fan speed (GQ2)", "%", {}),
            ("number", "42674", "Fan speed (AZ20-GQ3)", "%", {"min": 0, "max": 100}),
            ("number", "40105", "Ventilation mode", "", {"min": 0, "max": 4}),
        ])
        m = _discover(ents, "modbus_tcp", "s_series", "s735")
        self.assertEqual(m.get("fan_speed_mode"), "number.ventilation_mode_40105")

    def test_s_air_water_bt16_is_outdoor_unit_not_s135(self):
        ents = _ents([
            ("sensor", "30363", "Evaporator (S135-BT16)", "°C", {}),
            ("sensor", "31619", "Evaporator (EB102-BT16)", "°C", {}),
            ("sensor", "31623", "Evaporator (EB101-BT16)", "°C", {}),
        ])
        for model in ("f2050_vvm_s", "smo_s40"):
            m = _discover(ents, "modbus_tcp", "s_series", model)
            self.assertEqual(m.get("evaporator_temp"), "sensor.evaporator__eb101_bt16_31623", model)

    def test_f_vvm_smo_bt16_is_outdoor_unit_not_f135(self):
        ents = _ents([
            ("sensor", "40949", "F135 AZ10-BT16 Evaporator temp", "°C", {}),
            ("sensor", "44363", "EB101-EP14-BT16 Evaporator", "°C", {}),
        ])
        for model in ("f2120_vvm", "f_smo"):
            m = _discover(ents, "nibegw", "f_series", model)
            self.assertEqual(m.get("evaporator_temp"), "sensor.eb101_ep14_bt16_evaporator_44363", model)

    def test_register_tables_agree(self):
        """ENTITY_SPECS and the connection profiles list the same verified
        registers; drift between the two copies caused the 1.9.21 S mix-ups."""
        from backend import entity_specs as es

        for series, table in (("f_series", es._NIBEGW_VERIFIED_REGISTERS),
                              ("s_series", es._MODBUS_TCP_VERIFIED_REGISTERS)):
            for key, spec in es.ENTITY_SPECS.items():
                a = set((spec.get("verified_registers") or {}).get(series, ()) or ())
                b = set(table.get(key, ()) or ())
                self.assertEqual(a, b, f"{series} {key}")
            for key in table:
                self.assertIn(key, es.ENTITY_SPECS)

    def test_pump_operating_mode_read_only(self):
        ents = _ents([
            ("select", "47137", "Operational mode", "", {"options": ["Auto", "Manual", "Add. heat only"], "_state": "Auto"}),
            ("switch", "47371", "Allow Heating", "", {"_state": "on"}),
        ])
        m = _discover(ents, "nibegw", "f_series", "f1245")
        self.assertEqual(m.get("pump_operating_mode"), "select.operational_mode_47137")
        self.assertEqual(m.get("allow_heating_switch"), "switch.allow_heating_47371")
        from backend import entity_specs as es
        self.assertEqual(es.ENTITY_SPECS["pump_operating_mode"]["access"], "read")
        for name in dir(es):
            val = getattr(es, name)
            if "WRITE" in name.upper() and isinstance(val, (set, frozenset, tuple, list)):
                self.assertNotIn("pump_operating_mode", val, name)
        ha = HomeAssistantClient()
        eid = "select.operational_mode_47137"
        for state, want in (("Auto", "auto"), ("Manual", "manual"), ("Add. heat only", "add_heat_only"), ("weird", None)):
            got = ha._pump_operating_mode({"pump_operating_mode": eid}, {eid: {"state": state}}, set())
            self.assertEqual(got, want, state)
        self.assertIsNone(ha._pump_operating_mode({}, {}, set()))

    def test_summer_mode_removed_migration(self):
        import json as _json
        import tempfile
        from pathlib import Path
        from backend.config_store import ConfigStore

        for was_on in (True, False):
            with tempfile.TemporaryDirectory() as d:
                Path(d, "config.json").write_text(_json.dumps({"quick_modes": {"summer_mode_enabled": was_on, "away_mode_enabled": False}}))
                store = ConfigStore(data_dir=d)
                cfg = store.get()
                self.assertNotIn("summer_mode_enabled", cfg["quick_modes"])
                self.assertIs(cfg["allow_heating_restore_pending"], was_on)
                self.assertFalse(any("summer" in w for w in store.load_warnings), store.load_warnings)


class TestAutoConnectionClimateSystem(unittest.TestCase):
    def test_s_modbus_climate_system_entities_not_myuplink(self):
        """Kristian's S1256: HA nibe_heatpump (Modbus TCP) creates
        climate.climate_system_s1 and *_climate_system_1_40031; auto must
        still pick modbus_tcp, not call it ambiguous with myUplink."""
        import asyncio

        ha = HomeAssistantClient()
        ents = [
            {"entity_id": "climate.climate_system_s1", "friendly_name": "Climate System S1", "state": "heat", "domain": "climate"},
            {"entity_id": "number.heat_offset_climate_system_1_40031", "friendly_name": "Heat offset climate system 1", "state": "0", "domain": "number"},
            {"entity_id": "sensor.current_outd_temp_bt1_30002", "friendly_name": "Current outd temp (BT1)", "state": "3.1", "domain": "sensor"},
            {"entity_id": "sensor.supply_line_bt2_30006", "friendly_name": "Supply line (BT2)", "state": "33.0", "domain": "sensor"},
        ]
        res = asyncio.run(ha.auto_discover(connection_type="auto", pump_series="s_series", model_id="s1256", climate_systems=1, entities=ents))
        self.assertEqual(res.get("detected_connection"), "modbus_tcp", res)
        m = res.get("matched_entities") or {}
        self.assertEqual(m.get("curve_offset_s1"), "number.heat_offset_climate_system_1_40031")
        self.assertEqual(m.get("outdoor_temp"), "sensor.current_outd_temp_bt1_30002")


if __name__ == "__main__":
    unittest.main()
