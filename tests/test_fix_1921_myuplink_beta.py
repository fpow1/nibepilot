"""v1.9.21: opt-in myUplink control beta (curve offset S1 only)."""

from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.engine.safety_validator import SafetyValidator  # noqa: E402
from backend.entity_specs import physical_write_allowed, resolve_mapping_profile  # noqa: E402
from backend.ha_client import HomeAssistantClient  # noqa: E402
from backend.main import NibePilotApp  # noqa: E402

OFFSET = "number.f2120_heating_offset_climate_system_1_47011"


def _cfg(beta, series="f_series", model="f2120"):
    return {
        "pump_profile": {
            "connection_type": "myuplink",
            "pump_series": series,
            "model_id": model,
            "climate_systems": 1,
            "myuplink_control_beta": beta,
        },
        "entities": {"curve_offset_s1": OFFSET},
        "safety": {"max_writes_per_entity_per_day": 48, "max_offset_kelvin_per_day": 16.0},
    }


def _offset_obj(mn=-10, mx=10, state="0"):
    return {
        "entity_id": OFFSET,
        "state": state,
        "attributes": {"min": mn, "max": mx, "step": 1, "friendly_name": "F2120 Heating offset climate system 1"},
    }


class TestMyuplinkBetaGate(unittest.TestCase):
    def test_off_by_default_is_monitor_only(self):
        prof = resolve_mapping_profile(_cfg(False))
        self.assertEqual(prof["control_beta"], "")
        self.assertFalse(prof.get("auto_write_keys"))
        self.assertFalse(physical_write_allowed("curve_offset_s1", _offset_obj(), prof)[0])

    def test_beta_allows_only_offset_s1(self):
        for series, model in (("f_series", "f2120"), ("s_series", "s735")):
            prof = resolve_mapping_profile(_cfg(True, series, model))
            self.assertEqual(prof["control_beta"], "myuplink")
            self.assertFalse(prof["s_control_beta"])
            self.assertEqual(tuple(prof["auto_write_keys"]), ("curve_offset_s1",))
            self.assertTrue(physical_write_allowed("curve_offset_s1", _offset_obj(), prof)[0])
            for key, eid in (
                ("curve_offset_s2", "number.heating_offset_climate_system_2_47010"),
                ("hotwater_demand_mode", "select.hot_water_demand_mode"),
                ("max_supply_s1_write", "number.max_supply_climate_system_1"),
                ("degree_minutes_write", "number.degree_minutes"),
            ):
                self.assertFalse(physical_write_allowed(key, eid, prof)[0], key)

    def test_entity_must_look_like_an_offset(self):
        prof = resolve_mapping_profile(_cfg(True))
        # wider range than -10..10 is not a curve offset
        self.assertFalse(physical_write_allowed("curve_offset_s1", _offset_obj(-50, 50), prof)[0])
        # no range known (no attributes) -> refused
        self.assertFalse(physical_write_allowed("curve_offset_s1", {"entity_id": OFFSET}, prof)[0])
        # not a number entity
        self.assertFalse(physical_write_allowed("curve_offset_s1", {"entity_id": "sensor.heating_offset", "attributes": {"min": -10, "max": 10}}, prof)[0])

    def test_end_to_end_target_check(self):
        cfg = _cfg(True)
        self.assertTrue(SafetyValidator.entity_target_allowed("curve_offset_s1", OFFSET, config=cfg, entity_obj=_offset_obj()))
        cfg_off = _cfg(False)
        self.assertFalse(SafetyValidator.entity_target_allowed("curve_offset_s1", OFFSET, config=cfg_off, entity_obj=_offset_obj()))

    def test_manual_pump_settings_stay_nibegw_only(self):
        from backend.entity_specs import manual_write_profile_ok
        self.assertFalse(manual_write_profile_ok(resolve_mapping_profile(_cfg(True)))[0])


class TestMyuplinkBetaLimits(unittest.TestCase):
    def test_twelve_writes_per_day(self):
        # v1.9.60 (#98): myUplink beta allows 8 writes / 8 K per rolling 6 h and
        # 24 writes / 20 K per calendar day (with 1 write reserved for fallback).
        ha = HomeAssistantClient()
        cfg = _cfg(True)
        ha._last_states_cache[OFFSET] = _offset_obj()
        for _ in range(7):
            ha._record_daily_write(OFFSET, "curve_offset_s1", 0.0, 0.0)
        self.assertIsNone(ha.daily_cap_block_reason(OFFSET, "curve_offset_s1", 0.0, cfg))
        ha._record_daily_write(OFFSET, "curve_offset_s1", 0.0, 0.0)
        self.assertIsNotNone(ha.myuplink_window_block_info(OFFSET, "curve_offset_s1", 0.0, cfg))
        self.assertIsNotNone(ha.daily_cap_block_reason(OFFSET, "curve_offset_s1", 0.0, cfg))
        # Calendar-day cap with older writes outside the 6 h window: 24th write reserved for fallback.
        caps = ha._caps_today()
        caps["writes"][OFFSET] = 22
        caps["window_writes"] = []
        self.assertIsNone(ha.daily_cap_block_reason(OFFSET, "curve_offset_s1", 0.0, cfg))
        caps["writes"][OFFSET] = 23
        self.assertIsNotNone(ha.daily_cap_only_block_reason(OFFSET, "curve_offset_s1", 0.0, cfg))
        caps["fallback"][OFFSET] = 0.0  # fallback done
        caps["writes"][OFFSET] = 24
        self.assertEqual(ha.daily_caps_summary()["writes"][OFFSET], 24)
        self.assertIsNotNone(ha.daily_cap_only_block_reason(OFFSET, "curve_offset_s1", 0.0, cfg))

    def test_ten_minute_read_back_window(self):
        ha = HomeAssistantClient()
        ha._last_states_cache[OFFSET] = _offset_obj(state="-1")
        ha._queue_verify(OFFSET, "curve_offset_s1", 600.0)
        ha._pending_verify[OFFSET]["at"] -= 120
        ha.verify_pending_writes({OFFSET: {"state": "0"}})
        ha._pending_verify[OFFSET]["at"] -= 300  # 7 min: still waiting
        self.assertEqual(ha.verify_pending_writes({OFFSET: {"state": "0"}}), [])
        self.assertIn(OFFSET, ha._pending_verify)
        ha._pending_verify[OFFSET]["at"] -= 240  # 11 min: give up
        self.assertEqual(len(ha.verify_pending_writes({OFFSET: {"state": "0"}})), 1)

    def test_smart_price_adaption_detected(self):
        ha = HomeAssistantClient()
        ha._last_states_cache = {
            "sensor.electricity_price": {"state": "1.23", "attributes": {"friendly_name": "Smart price"}},
            "switch.f2120_smart_price_adaption": {"state": "off", "attributes": {}},
        }
        self.assertIsNone(ha.smart_price_adaption_on())
        ha._last_states_cache["switch.f2120_smart_price_adaption"]["state"] = "on"
        self.assertEqual(ha.smart_price_adaption_on(), "switch.f2120_smart_price_adaption")


class TestMyuplinkBetaAutoOff(unittest.TestCase):
    def test_failed_read_back_switches_beta_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = NibePilotApp(data_dir=tmp)
            cfg = app.config_store.update({"pump_profile": _cfg(True)["pump_profile"], "operation_mode": "active"})
            self.assertEqual(app._control_mode()["beta"], "myuplink")
            app.ha.write_verify_failures = [{"ts": int(time.time()) + 5, "message_sv": "x", "message_en": "x"}]
            cfg = app._handle_new_verify_failures(cfg)
            self.assertFalse(cfg["pump_profile"]["myuplink_control_beta"])
            self.assertEqual(app._control_mode()["mode"], "monitor")


if __name__ == "__main__":
    unittest.main()
