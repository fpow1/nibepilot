"""v1.9.17: opt-in S-series control beta (Modbus TCP, curve offset S1 on 40031 only)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.entity_specs import physical_write_allowed, resolve_mapping_profile  # noqa: E402
from backend.ha_client import HomeAssistantClient  # noqa: E402


def _cfg(conn, series, model, beta):
    return {"pump_profile": {"connection_type": conn, "pump_series": series, "model_id": model,
                             "climate_systems": 1, "s_control_beta": beta}}


OFFSET_40031 = "number.heating_offset_climate_system_1_40031"


class TestSBeta(unittest.TestCase):
    def test_off_by_default(self):
        prof = resolve_mapping_profile(_cfg("modbus_tcp", "s_series", "s1255", False))
        self.assertFalse(prof["s_control_beta"])
        self.assertFalse(physical_write_allowed("curve_offset_s1", OFFSET_40031, prof)[0])

    def test_beta_allows_only_offset_on_40031(self):
        prof = resolve_mapping_profile(_cfg("modbus_tcp", "s_series", "s1255", True))
        self.assertTrue(prof["s_control_beta"])
        self.assertEqual(tuple(prof["auto_write_keys"]), ("curve_offset_s1",))
        self.assertTrue(physical_write_allowed("curve_offset_s1", OFFSET_40031, prof)[0])
        # wrong register (40030 = system 2), no register, and other keys stay blocked
        self.assertFalse(physical_write_allowed("curve_offset_s1", "number.heating_offset_climate_system_2_40030", prof)[0])
        self.assertFalse(physical_write_allowed("curve_offset_s1", "number.heating_offset", prof)[0])
        self.assertFalse(physical_write_allowed("hotwater_demand_mode", "select.hot_water_demand_40057", prof)[0])
        self.assertFalse(physical_write_allowed("max_supply_s1_write", "number.max_supply_40039", prof)[0])
        self.assertFalse(physical_write_allowed("degree_minutes_write", "number.degree_minutes_40012", prof)[0])

    def test_beta_flag_ignored_for_myuplink_and_f_series(self):
        prof = resolve_mapping_profile(_cfg("myuplink", "s_series", "s735", True))
        self.assertFalse(prof["s_control_beta"])
        self.assertFalse(physical_write_allowed("curve_offset_s1", "number.s735_offset_40031", prof)[0])
        prof_f = resolve_mapping_profile(_cfg("nibegw", "f_series", "f1245", True))
        self.assertFalse(prof_f["s_control_beta"])
        self.assertIn("hotwater_demand_mode", prof_f["auto_write_keys"])

    def test_beta_has_tighter_daily_caps(self):
        ha = HomeAssistantClient()
        cfg = _cfg("modbus_tcp", "s_series", "s1255", True)
        cfg["safety"] = {"max_writes_per_entity_per_day": 48, "max_offset_kelvin_per_day": 24.0}
        ha._last_states_cache[OFFSET_40031] = {"entity_id": OFFSET_40031, "state": "0", "attributes": {}}
        for i in range(6):
            ha._record_daily_write(OFFSET_40031, "curve_offset_s1", float(i), float(i + 1))
        self.assertIsNone(ha.daily_cap_block_reason(OFFSET_40031, "curve_offset_s1", 1.0, cfg))
        for i in range(6, 12):
            ha._record_daily_write(OFFSET_40031, "curve_offset_s1", float(i), float(i + 1))
        # S-beta hard cap stays at 12 K / 36 writes regardless of higher setting
        self.assertIsNotNone(ha.daily_cap_block_reason(OFFSET_40031, "curve_offset_s1", 1.0, cfg))


if __name__ == "__main__":
    unittest.main()
