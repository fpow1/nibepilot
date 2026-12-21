"""v1.9.43 (#78): indoor sensor marked stale although HA still gets reports.

Replays Freddie's 21 Dec timeline (F750 NibeGW, 1.9.41): the indoor sensor
sensor.median_temp_inomhus (a min_max median of room sensors) held 20.7 from
07:06:24. HA's UI showed last_reported 10:03:08, but the REST state that
NibePilot reads kept last_reported at 07:06:24 (HA caches the serialised
state and updates last_reported in place). At 150 min NibePilot dropped the
sensor without a log line; at 10:06 it showed "(180 min)".
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import logging
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import DEFAULT_CONFIG  # noqa: E402
from backend.ha_client import HomeAssistantClient  # noqa: E402

EID = "sensor.median_temp_inomhus"


def _ha(db: dict, live: dict, calls: list) -> HomeAssistantClient:
    ha = HomeAssistantClient()
    ha.base_url = "http://fake-ha/api"
    ha.token = "tok"
    ha.mode = "supervisor"

    async def fake_http(method: str, path: str, payload=None, timeout: float = 8.0):
        if method == "GET" and path.startswith("/states/"):
            return db[path[len("/states/"):]]
        if method == "POST" and path == "/template":
            calls.append(payload["template"])
            for eid, val in live.items():
                if f"states.{eid} " in payload["template"]:
                    if isinstance(val, Exception):
                        raise val
                    return val
            return ""
        return {}

    ha._http = fake_http  # type: ignore[method-assign]
    return ha


@contextlib.contextmanager
def _no_warnings(test: unittest.TestCase):
    """assertNoLogs needs Python 3.10; CI also runs 3.9."""
    records: list = []

    class _H(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            if record.levelno >= logging.WARNING:
                records.append(record.getMessage())

    h = _H()
    lg = logging.getLogger("nibepilot.ha")
    lg.addHandler(h)
    try:
        yield
    finally:
        lg.removeHandler(h)
    test.assertEqual(records, [])


def _cfg() -> dict:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["entities"]["indoor_temp_s1"] = EID
    return cfg


def _db(rest_iso: str) -> dict:
    return {
        EID: {
            "entity_id": EID,
            "state": "20.7",
            "last_changed": rest_iso,
            "last_updated": rest_iso,
            "last_reported": rest_iso,  # stale cached copy, as in the 10:07 reading
            "attributes": {"unit_of_measurement": "°C", "device_class": "temperature"},
        }
    }


class TestStaleLiveLastReported1943(unittest.TestCase):
    def setUp(self) -> None:
        self.now = datetime.now(timezone.utc)
        self.rest_iso = (self.now - timedelta(minutes=180)).isoformat()

    def test_live_last_reported_keeps_sensor_in_use(self) -> None:
        calls: list = []
        live = {EID: (self.now - timedelta(minutes=3, seconds=28)).isoformat()}
        ha = _ha(_db(self.rest_iso), live, calls)
        with _no_warnings(self):
            tel, _ = asyncio.run(ha.read_telemetry(_cfg()))
        self.assertEqual(tel["indoor_temp_s1"], 20.7)
        self.assertFalse(tel.get("_stale_entities"))
        self.assertEqual(len(calls), 1)
        self.assertIn("last_reported", calls[0])

    def test_really_frozen_sensor_still_dropped_and_logged_once(self) -> None:
        calls: list = []
        live = {EID: self.rest_iso}
        ha = _ha(_db(self.rest_iso), live, calls)
        with self.assertLogs("nibepilot.ha", level="WARNING") as cm:
            tel, _ = asyncio.run(ha.read_telemetry(_cfg()))
        self.assertIsNone(tel["indoor_temp_s1"])
        self.assertTrue(any(EID in s for s in tel["_stale_entities"]))
        self.assertTrue(any(EID in line and "180 min" in line for line in cm.output))
        # Second cycle: still stale, no new warning.
        with _no_warnings(self):
            tel2, _ = asyncio.run(ha.read_telemetry(_cfg()))
        self.assertIsNone(tel2["indoor_temp_s1"])
        # Sensor comes back: logged at info.
        fresh = (self.now - timedelta(minutes=1)).isoformat()
        ha2_db = _db(fresh)

        async def fresh_http(method: str, path: str, payload=None, timeout: float = 8.0):
            if method == "GET" and path.startswith("/states/"):
                return ha2_db[path[len("/states/"):]]
            return ""

        ha._http = fresh_http  # type: ignore[method-assign]
        with self.assertLogs("nibepilot.ha", level="INFO") as cm2:
            tel3, _ = asyncio.run(ha.read_telemetry(_cfg()))
        self.assertEqual(tel3["indoor_temp_s1"], 20.7)
        self.assertTrue(any("används igen" in line for line in cm2.output))

    def test_template_failure_keeps_old_behaviour(self) -> None:
        calls: list = []
        live = {EID: RuntimeError("HTTP 502")}
        ha = _ha(_db(self.rest_iso), live, calls)
        tel, _ = asyncio.run(ha.read_telemetry(_cfg()))
        self.assertIsNone(tel["indoor_temp_s1"])
        self.assertTrue(tel.get("_stale_entities"))

    def test_fresh_rest_state_needs_no_template_call(self) -> None:
        calls: list = []
        fresh = (self.now - timedelta(minutes=2)).isoformat()
        ha = _ha(_db(fresh), {}, calls)
        tel, _ = asyncio.run(ha.read_telemetry(_cfg()))
        self.assertEqual(tel["indoor_temp_s1"], 20.7)
        self.assertEqual(calls, [])

    def test_odd_entity_id_is_never_put_into_a_template(self) -> None:
        ha = HomeAssistantClient()
        called: list = []

        async def fake_http(*a, **k):
            called.append(a)
            return ""

        ha._http = fake_http  # type: ignore[method-assign]
        self.assertIsNone(asyncio.run(ha._live_last_reported("sensor.x }} {{ 1")))
        self.assertEqual(called, [])


if __name__ == "__main__":
    unittest.main()
