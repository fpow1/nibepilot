"""v1.9.17: curve offset changed outside NibePilot pauses NibePilot there."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.ha_client import HomeAssistantClient  # noqa: E402

EID = "number.heat_offset_s1_47011"


def _cfg(mode="active", pause=6.0):
    return {"operation_mode": mode, "entities": {"curve_offset_s1": EID}, "safety": {"foreign_change_pause_hours": pause}}


def _st(v):
    return {EID: {"entity_id": EID, "state": v}}


class TestForeignChange(unittest.TestCase):
    def test_first_read_sets_baseline_only(self):
        ha = HomeAssistantClient()
        self.assertEqual(ha.detect_foreign_changes(_cfg(), _st("-1")), [])
        self.assertEqual(ha.detect_foreign_changes(_cfg(), _st("-1.0")), [])
        self.assertNotIn(EID, ha._write_fail_backoff)

    def test_outside_change_pauses_and_logs(self):
        ha = HomeAssistantClient()
        ha.detect_foreign_changes(_cfg(), _st("-1"))
        found = ha.detect_foreign_changes(_cfg(), _st("2"))
        self.assertEqual(len(found), 1)
        self.assertEqual((found[0]["from"], found[0]["to"]), ("-1", "2"))
        self.assertIn("6 h", found[0]["message_sv"])
        self.assertIn(EID, ha._write_fail_backoff)
        # Same value again is not a new change.
        self.assertEqual(ha.detect_foreign_changes(_cfg(), _st("2")), [])

    def test_own_write_in_flight_is_not_foreign(self):
        ha = HomeAssistantClient()
        ha.detect_foreign_changes(_cfg(), _st("-1"))
        ha._last_states_cache[EID] = {"entity_id": EID, "state": "0"}
        ha._queue_verify(EID, "curve_offset_s1")
        self.assertEqual(ha.detect_foreign_changes(_cfg(), _st("0")), [])

    def test_confirmed_own_write_updates_baseline(self):
        ha = HomeAssistantClient()
        ha.detect_foreign_changes(_cfg(), _st("-1"))
        ha._last_states_cache[EID] = {"entity_id": EID, "state": "0"}
        ha._queue_verify(EID, "curve_offset_s1")
        ha._pending_verify[EID]["at"] -= 120
        ha.verify_pending_writes(_st("0"))
        self.assertEqual(ha.detect_foreign_changes(_cfg(), _st("0")), [])

    def test_simulation_mode_never_flags(self):
        ha = HomeAssistantClient()
        ha.detect_foreign_changes(_cfg("simulation"), _st("-1"))
        self.assertEqual(ha.detect_foreign_changes(_cfg("simulation"), _st("3")), [])

    def test_pause_zero_logs_without_pausing(self):
        ha = HomeAssistantClient()
        ha.detect_foreign_changes(_cfg(pause=0), _st("-1"))
        found = ha.detect_foreign_changes(_cfg(pause=0), _st("1"))
        self.assertEqual(len(found), 1)
        self.assertNotIn(EID, ha._write_fail_backoff)


if __name__ == "__main__":
    unittest.main()
