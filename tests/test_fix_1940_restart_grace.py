"""#60 follow-up: the shutdown failsafe write must not look like an outside
change to the next process.

Seen on an F750 (NibeGW) when updating 1.9.37 -> 1.9.39: the old process
restored the base offset (-2 -> -1) on shutdown, NibeGW reported -2 again
for about a minute, and the new process logged two "changed outside
NibePilot" events and paused for 6 h.
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.ha_client import HomeAssistantClient, _WRITE_CTX  # noqa: E402
from backend.engine.safety_validator import SafetyValidator  # noqa: E402

EID = "number.heat_offset_s1_47011"


def _cfg():
    return {"operation_mode": "active", "entities": {"curve_offset_s1": EID}, "safety": {"foreign_change_pause_hours": 0.75}}


def _st(v):
    return {EID: {"entity_id": EID, "state": v}}


def _client(d):
    ha = HomeAssistantClient()
    ha.set_state_dir(d)
    return ha


def _write(ha, value, current):
    """Write through the real write primitive (as the shutdown failsafe does)."""
    ha.token, ha.base_url = "t", "http://ha.invalid"
    ha._last_states_cache[EID] = {"entity_id": EID, "state": str(current), "attributes": {"min": -10, "max": 10, "step": 1}}

    async def fake_http(method, path, payload=None):
        return {}

    async def fake_ensure(eid):
        return ha._last_states_cache.get(eid)

    ha._http = fake_http
    ha._ensure_entity_cached = fake_ensure
    orig = SafetyValidator.entity_target_allowed
    SafetyValidator.entity_target_allowed = staticmethod(lambda *a, **k: True)
    token = _WRITE_CTX.set(("curve_offset_s1", _cfg()))
    try:
        return asyncio.run(ha._set_number_if_changed(EID, float(value)))
    finally:
        _WRITE_CTX.reset(token)
        SafetyValidator.entity_target_allowed = orig


class TestRestartReadBackGrace(unittest.TestCase):
    def test_shutdown_write_then_nibegw_lag_is_not_foreign(self):
        with tempfile.TemporaryDirectory() as d:
            old = _client(d)
            self.assertTrue(_write(old, -1, -2))  # shutdown failsafe: -2 -> -1
            new = _client(d)  # the updated add-on starts seconds later
            # NibeGW lag: -2 is read back once more, then the pump confirms -1.
            self.assertEqual(new.detect_foreign_changes(_cfg(), _st("-2.0")), [])
            self.assertEqual(new.detect_foreign_changes(_cfg(), _st("-1.0")), [])
            self.assertNotIn(EID, new._write_fail_backoff)
            self.assertEqual(new.foreign_changes, [])

    def test_without_the_saved_write_the_lag_pauses(self):
        """The 1.9.39 behaviour this fix removes (no state dir = nothing saved)."""
        old = HomeAssistantClient()
        _write(old, -1, -2)
        new = HomeAssistantClient()
        new.detect_foreign_changes(_cfg(), _st("-2.0"))
        self.assertEqual(len(new.detect_foreign_changes(_cfg(), _st("-1.0"))), 1)
        self.assertIn(EID, new._write_fail_backoff)

    def test_real_change_after_the_grace_is_still_caught(self):
        with tempfile.TemporaryDirectory() as d:
            old = _client(d)
            _write(old, -1, -2)
            new = _client(d)
            new.detect_foreign_changes(_cfg(), _st("-2.0"))
            # Grace over: the pump has settled on -1, then someone sets +3.
            new._own_write_at[EID] -= new.FOREIGN_WRITE_GRACE_SEC + 1
            self.assertEqual(new.detect_foreign_changes(_cfg(), _st("-1.0")), [])
            found = new.detect_foreign_changes(_cfg(), _st("3.0"))
            self.assertEqual(len(found), 1)

    def test_old_saved_write_gives_no_grace(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "own_writes.json"
            path.write_text(json.dumps({EID: {"ts": time.time() - 3600, "value": "-1.0"}}), encoding="utf-8")
            new = _client(d)
            self.assertNotIn(EID, new._own_write_at)
            new.detect_foreign_changes(_cfg(), _st("-1.0"))
            self.assertEqual(len(new.detect_foreign_changes(_cfg(), _st("2.0"))), 1)

    def test_bad_file_is_ignored(self):
        for content in ("not json", "[]", json.dumps({EID: "x"}), json.dumps({EID: {"ts": "nan"}}), json.dumps({EID: {"ts": True}})):
            with tempfile.TemporaryDirectory() as d:
                (Path(d) / "own_writes.json").write_text(content, encoding="utf-8")
                new = _client(d)
                self.assertNotIn(EID, new._own_write_at)
                self.assertTrue(_write(new, 1, 0))  # and writing still works


if __name__ == "__main__":
    unittest.main()
