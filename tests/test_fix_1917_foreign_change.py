"""v1.9.17: curve offset changed outside NibePilot pauses NibePilot there."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.ha_client import HomeAssistantClient  # noqa: E402

EID = "number.heat_offset_s1_47011"


def _cfg(mode="active", pause=0.75):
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
        self.assertIn("45 minuter", found[0]["message_sv"])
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

    def test_any_own_write_updates_baseline(self):
        """Base-offset dial and failsafe restore write outside the cycle."""
        import asyncio
        from backend.ha_client import _WRITE_CTX
        ha = HomeAssistantClient()
        ha.token, ha.base_url = "t", "http://ha.invalid"
        ha._last_states_cache[EID] = {"entity_id": EID, "state": "-1",
                                      "attributes": {"min": -10, "max": 10, "step": 1}}
        ha.detect_foreign_changes(_cfg(), _st("-1"))

        async def fake_http(method, path, payload=None):
            return {}

        async def fake_ensure(eid):
            return ha._last_states_cache.get(eid)

        ha._http = fake_http
        ha._ensure_entity_cached = fake_ensure
        from backend.engine.safety_validator import SafetyValidator
        orig = SafetyValidator.entity_target_allowed
        SafetyValidator.entity_target_allowed = staticmethod(lambda *a, **k: True)
        token = _WRITE_CTX.set(("curve_offset_s1", _cfg()))
        try:
            self.assertTrue(asyncio.run(ha._set_number_if_changed(EID, 2.0)))
        finally:
            _WRITE_CTX.reset(token)
            SafetyValidator.entity_target_allowed = orig
        self.assertEqual(ha.detect_foreign_changes(_cfg(), _st("2")), [])


if __name__ == "__main__":
    unittest.main()
