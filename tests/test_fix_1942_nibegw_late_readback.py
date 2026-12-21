"""#82: NibeGW reports a written curve offset 6-7 min late.

TheMiZMiZ (F750, NibeGW, 1.9.41), 21 Dec:
  13:33:40 NibePilot writes 47011 -3 -> -2
  13:38:49 "Pumpen tog inte värdet ... skulle bli -2.0 men är -3.0" (5 min give-up)
  13:40:53 -2 shows up -> "ändrades utanför NibePilot", control paused
The pump took the value; only the read-back was slow.
"""

from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.ha_client import HomeAssistantClient  # noqa: E402

EID = "number.heat_offset_s1_47011"


def _cfg():
    return {"operation_mode": "active", "entities": {"curve_offset_s1": EID}, "safety": {"foreign_change_pause_hours": 6.0}}


def _st(v):
    return {EID: {"entity_id": EID, "state": v}}


def _client_after_write(expected, before, age_s):
    """Client that wrote `expected` (was `before`) `age_s` seconds ago."""
    ha = HomeAssistantClient()
    ha._known_values[EID] = before
    ha._last_states_cache[EID] = {"entity_id": EID, "state": expected}
    ha._queue_verify(EID, "curve_offset_s1")
    back = time.monotonic() - age_s
    ha._pending_verify[EID]["at"] = back
    ha._pending_verify[EID]["sent_at"] = back
    ha._own_write_at[EID] = back
    return ha


def _cycle(ha, state):
    """One read cycle in the order the controller runs it."""
    failed = ha.verify_pending_writes(_st(state))
    foreign = ha.detect_foreign_changes(_cfg(), _st(state))
    return failed, foreign


class TestNibeGWLateReadBack(unittest.TestCase):
    def test_seven_minute_lag_is_confirmation_not_failure(self):
        """Timeline from #82: old value until 7 min, then the written one."""
        ha = _client_after_write("-2.0", "-3.0", 309)  # 13:38:49
        self.assertEqual(_cycle(ha, "-3.0"), ([], []))
        self.assertEqual(_cycle(ha, "-3.0"), ([], []))
        ha._pending_verify[EID]["at"] -= 124  # 13:40:53
        ha._own_write_at[EID] -= 124
        self.assertEqual(_cycle(ha, "-2.0"), ([], []))
        self.assertNotIn(EID, ha._pending_verify)
        self.assertNotIn(EID, ha._write_fail_backoff)
        self.assertEqual(ha.write_verify_failures, [])
        self.assertEqual(ha.foreign_changes, [])
        self.assertEqual(ha.write_verify_ok_count, 1)

    def test_value_later_than_give_up_is_late_confirmation(self):
        """Read-back past 10 min: warned, then withdrawn when the value arrives."""
        ha = _client_after_write("-2.0", "-3.0", 610)
        failed, _ = _cycle(ha, "-3.0")
        self.assertEqual(failed, [])  # needs two checks
        failed, foreign = _cycle(ha, "-3.0")
        self.assertEqual(len(failed), 1)
        self.assertIn(EID, ha._write_fail_backoff)
        ha._own_write_at[EID] -= 120
        failed, foreign = _cycle(ha, "-2.0")
        self.assertEqual((failed, foreign), ([], []))
        self.assertNotIn(EID, ha._write_fail_backoff)
        self.assertEqual(ha.write_verify_failures, [])
        self.assertEqual(ha.foreign_changes, [])

    def test_other_value_after_failure_is_still_foreign(self):
        """A different value (e.g. set on the display) still pauses."""
        ha = _client_after_write("-2.0", "-3.0", 610)
        _cycle(ha, "-3.0")
        _cycle(ha, "-3.0")
        ha._own_write_at[EID] -= 120
        _, foreign = _cycle(ha, "+1.0")
        self.assertEqual(len(foreign), 1)
        self.assertEqual(ha._write_fail_backoff[EID][2], "foreign_change")

    def test_real_foreign_change_without_own_write(self):
        ha = HomeAssistantClient()
        ha._known_values[EID] = "-3.0"
        self.assertEqual(len(ha.detect_foreign_changes(_cfg(), _st("-1.0"))), 1)

    def test_late_confirmation_expires(self):
        ha = _client_after_write("-2.0", "-3.0", 610)
        _cycle(ha, "-3.0")
        _cycle(ha, "-3.0")
        exp, _ = ha._late_confirm[EID]
        ha._late_confirm[EID] = (exp, time.monotonic() - 1)
        ha._own_write_at[EID] -= 3600
        _, foreign = _cycle(ha, "-2.0")
        self.assertEqual(len(foreign), 1)


if __name__ == "__main__":
    unittest.main()
