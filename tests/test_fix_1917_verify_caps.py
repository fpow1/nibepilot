"""v1.9.17: read-back verification after writes, and daily write caps."""

from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.ha_client import HomeAssistantClient  # noqa: E402


def _client() -> HomeAssistantClient:
    return HomeAssistantClient()


class TestReadBackVerify(unittest.TestCase):
    def test_confirmed_write_is_cleared(self):
        ha = _client()
        eid = "number.heat_offset_s1_47011"
        ha._last_states_cache[eid] = {"entity_id": eid, "state": "-1.0", "attributes": {}}
        ha._queue_verify(eid, "curve_offset_s1")
        ha._pending_verify[eid]["at"] -= 120
        failed = ha.verify_pending_writes({eid: {"entity_id": eid, "state": "-1"}})
        self.assertEqual(failed, [])
        self.assertNotIn(eid, ha._pending_verify)
        self.assertEqual(ha.write_verify_ok_count, 1)

    def test_too_young_is_not_checked(self):
        ha = _client()
        eid = "number.heat_offset_s1_47011"
        ha._last_states_cache[eid] = {"entity_id": eid, "state": "-1.0", "attributes": {}}
        ha._queue_verify(eid, "curve_offset_s1")
        ha.verify_pending_writes({eid: {"entity_id": eid, "state": "0"}})
        self.assertIn(eid, ha._pending_verify)
        self.assertEqual(ha._pending_verify[eid]["checks"], 0)

    def test_pump_that_does_not_take_value_pauses_entity(self):
        ha = _client()
        eid = "number.heat_offset_s1_47011"
        ha._last_states_cache[eid] = {"entity_id": eid, "state": "-1.0", "attributes": {}}
        ha._queue_verify(eid, "curve_offset_s1")
        ha._pending_verify[eid]["at"] -= 120
        self.assertEqual(ha.verify_pending_writes({eid: {"entity_id": eid, "state": "0"}}), [])
        ha._pending_verify[eid]["at"] -= ha.VERIFY_GIVE_UP_SEC  # past give-up (10 min since 1.9.42, #82)
        failed = ha.verify_pending_writes({eid: {"entity_id": eid, "state": "0"}})
        self.assertEqual(len(failed), 1)
        self.assertEqual(failed[0]["expected"], "-1.0")
        self.assertEqual(failed[0]["actual"], "0")
        self.assertIn(eid, ha._write_fail_backoff)
        self.assertGreater(ha._write_fail_backoff[eid][0], time.monotonic() + 1000)
        self.assertNotIn(eid, ha._pending_verify)
        self.assertTrue(ha.write_verify_failures)

    def test_select_compare_is_case_insensitive(self):
        self.assertTrue(HomeAssistantClient._states_match("Economy", "economy"))
        self.assertFalse(HomeAssistantClient._states_match("Luxury", "economy"))


class TestDailyCaps(unittest.TestCase):
    def test_write_count_cap(self):
        ha = _client()
        cfg = {"safety": {"max_writes_per_entity_per_day": 2, "max_offset_kelvin_per_day": 16.0}}
        eid = "select.hot_water_comfort_mode_47041"
        self.assertIsNone(ha.daily_cap_block_reason(eid, "hotwater_demand_mode", None, cfg))
        ha._record_daily_write(eid, "hotwater_demand_mode", None, None)
        ha._record_daily_write(eid, "hotwater_demand_mode", None, None)
        self.assertIsNotNone(ha.daily_cap_block_reason(eid, "hotwater_demand_mode", None, cfg))

    def test_kelvin_cap_for_curve_offset(self):
        ha = _client()
        cfg = {"safety": {"max_writes_per_entity_per_day": 48, "max_offset_kelvin_per_day": 3.0}}
        eid = "number.heat_offset_s1_47011"
        ha._last_states_cache[eid] = {"entity_id": eid, "state": "0", "attributes": {}}
        ha._record_daily_write(eid, "curve_offset_s1", 0.0, 1.0)
        ha._record_daily_write(eid, "curve_offset_s1", 1.0, 2.0)
        ha._last_states_cache[eid]["state"] = "2"
        self.assertIsNone(ha.daily_cap_block_reason(eid, "curve_offset_s1", 3.0, cfg))
        ha._record_daily_write(eid, "curve_offset_s1", 2.0, 3.0)
        ha._last_states_cache[eid]["state"] = "3"
        self.assertIsNotNone(ha.daily_cap_block_reason(eid, "curve_offset_s1", 2.0, cfg))

    def test_rmu40_mirror_is_exempt(self):
        ha = _client()
        cfg = {"safety": {"max_writes_per_entity_per_day": 1}}
        eid = "number.rmu40_s1_10060"
        ha._record_daily_write(eid, "rmu40_sensor_s1", None, None)
        ha._record_daily_write(eid, "rmu40_sensor_s1", None, None)
        self.assertIsNone(ha.daily_cap_block_reason(eid, "rmu40_sensor_s1", 21.0, cfg))

    def test_caps_reset_on_new_day(self):
        ha = _client()
        ha._record_daily_write("number.x", "hotwater_period", None, None)
        ha._daily_caps["day"] = "2000-01-01"
        self.assertEqual(ha.daily_caps_summary()["writes"], {})


if __name__ == "__main__":
    unittest.main()
