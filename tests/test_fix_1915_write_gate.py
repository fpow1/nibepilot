"""v1.9.15 write gate: only F-series via NibeGW writes, and only the keys the
optimisation needs. S-series (Modbus TCP) and myUplink are monitor-only.

Register truth for S-series: yozik04/nibe nibe/data/s1155_s1255.json,
s735.json, s320_s325.json, s2125.json (the files Home Assistant's Nibe
integration uses), checked 2026-12-12.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.entity_specs import (  # noqa: E402
    CONNECTION_PROFILES,
    NEVER_WRITTEN_KEYS,
    physical_write_allowed,
    resolve_mapping_profile,
)
from backend.engine.safety_validator import SafetyValidator  # noqa: E402


def _cfg(conn: str, series: str, model: str):
    return {"pump_profile": {"connection_type": conn, "pump_series": series, "model_id": model, "climate_systems": 1}}


class TestWriteGate1915(unittest.TestCase):
    def test_f1245_nibegw_may_write_offset(self):
        prof = resolve_mapping_profile(_cfg("nibegw", "f_series", "f1245"))
        ok, reason = physical_write_allowed("curve_offset_s1", "number.heat_offset_s1_47011", prof)
        self.assertTrue(ok, reason)

    def test_s_series_and_myuplink_never_write(self):
        cases = [
            ("modbus_tcp", "s_series", "s1255", "number.heating_offset_climate_system_1_40031"),
            ("modbus_tcp", "s_series", "s735", "number.heating_offset_climate_system_1_40031"),
            ("myuplink", "s_series", "s735", "number.s735_heating_offset_climate_system_1_47011"),
            ("myuplink", "f_series", "f1245", "number.f1245_heating_offset_climate_system_1_47011"),
        ]
        for conn, series, model, eid in cases:
            with self.subTest(conn=conn, model=model):
                prof = resolve_mapping_profile(_cfg(conn, series, model))
                ok, _ = physical_write_allowed("curve_offset_s1", eid, prof)
                self.assertFalse(ok)
                self.assertFalse(
                    SafetyValidator.entity_target_allowed("curve_offset_s1", eid, config=_cfg(conn, series, model))
                )

    def test_risky_keys_never_written_even_on_nibegw(self):
        prof = resolve_mapping_profile(_cfg("nibegw", "f_series", "f1245"))
        for key, eid in [
            ("max_supply_s1_write", "number.max_supply_s1_47019"),
            ("min_supply_s1_write", "number.min_supply_s1_47015"),
            ("heat_curve_write_s1", "number.heat_curve_s1_47007"),
            ("stop_heating_write", "number.stop_temperature_heating_47375"),
            ("degree_minutes_write", "number.degree_minutes_16_bit_43005"),
        ]:
            with self.subTest(key=key):
                self.assertIn(key, NEVER_WRITTEN_KEYS)
                self.assertFalse(physical_write_allowed(key, eid, prof)[0])

    def test_wrong_register_number_is_refused(self):
        prof = resolve_mapping_profile(_cfg("nibegw", "f_series", "f1245"))
        ok, _ = physical_write_allowed("curve_offset_s1", "number.heat_offset_s2_47010", prof)
        self.assertFalse(ok)

    def test_no_profile_no_write(self):
        self.assertFalse(physical_write_allowed("curve_offset_s1", "number.heat_offset_s1_47011", None)[0])
        self.assertFalse(SafetyValidator.entity_target_allowed("curve_offset_s1", "number.heat_offset_s1_47011"))

    def test_s_series_register_map_matches_yozik04(self):
        regs = CONNECTION_PROFILES["modbus_tcp"]["verified_registers"]
        self.assertEqual(regs["supply_temp_s1"], ("30006", "31691"))
        self.assertEqual(regs["outdoor_temp"], ("30002",))
        self.assertEqual(regs["return_temp"], ("30008",))
        self.assertEqual(regs["heat_curve_s1"], ("40027",))
        self.assertEqual(regs["curve_offset_s1"], ("40031",))
        self.assertEqual(regs["hotwater_demand_mode"], ("40057",))
        self.assertEqual(regs["degree_minutes"], ("40012",))
        for wrong in ("30005", "40019", "40026", "40030", "40056", "40940"):
            for key, vals in regs.items():
                self.assertNotIn(wrong, vals, f"{wrong} must not be verified for {key}")


if __name__ == "__main__":
    unittest.main()
