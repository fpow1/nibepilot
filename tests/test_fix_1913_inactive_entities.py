"""Tests for the inactive-entities banner (v1.9.13 addition).

The banner (GET /api/inactive-entities, backend find_inactive_entities)
lists entities the user could enable: discovery found a candidate but the
slot is empty. Three states are told apart:

- "available": candidate found, slot empty, function on — mappable now.
- "unavailable": candidate exists in HA but its state is
  unavailable/unknown — must be checked/enabled in HA first.
- "optional": an empty, gate-active slot from OPTIONAL_ENTITY_KEYS with
  no candidate at all — voluntary, never an error.

Deliberately NOT listed: already-mapped keys; gated-off keys with no
candidate (e.g. S4 fields with one climate system); gate-active keys
outside OPTIONAL_ENTITY_KEYS with no candidate (a missing core sensor
is a setup matter, not something to "turn on").
"""

from __future__ import annotations

import asyncio
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_APP_DIR = Path(__file__).resolve().parent.parent / "nibepilot"
sys.path.insert(0, str(PROJECT_APP_DIR))

from backend.config_store import DEFAULT_CONFIG  # noqa: E402
from backend.ha_client import HomeAssistantClient  # noqa: E402
from backend.main import NibePilotApp, route_request  # noqa: E402

# Freddie-like F1245 + NibeGW catalog: two mapped core sensors, one
# unmapped available candidate (Start kompressor GM 47206), one gated
# candidate (CO2, ventilation off), one gated + unavailable candidate
# (humidity), and nothing for S4 / borehole 2 / the core BT2 sensor.
FAKE_ENTITIES = [
    {
        "entity_id": "sensor.nibe_f1245_utomhustemperatur_bt1",
        "domain": "sensor",
        "friendly_name": "Utomhustemperatur BT1",
        "state": "-3.2",
        "unit": "°C",
        "attributes": {},
    },
    {
        "entity_id": "sensor.nibe_f1245_bt10_koldbarare_in",
        "domain": "sensor",
        "friendly_name": "Köldbärare in BT10",
        "state": "3.8",
        "unit": "°C",
        "attributes": {},
    },
    {
        "entity_id": "number.nibe_start_compressor_gm_47206",
        "domain": "number",
        "friendly_name": "Start compressor GM 47206",
        "state": "-60",
        "unit": "DM",
        "attributes": {},
    },
    {
        "entity_id": "sensor.co2_indoor_ppm",
        "domain": "sensor",
        "friendly_name": "CO2 inomhus",
        "state": "450",
        "unit": "ppm",
        "device_class": "carbon_dioxide",
        "attributes": {},
    },
    {
        "entity_id": "sensor.badrum_luftfuktighet",
        "domain": "sensor",
        "friendly_name": "Luftfuktighet badrum",
        "state": "unavailable",
        "unit": "%",
        "device_class": "humidity",
        "attributes": {},
    },
]


def _f1245_config(mapped=None):
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["pump_profile"].update(
        {
            "connection_type": "nibegw",
            "pump_series": "f_series",
            "model_id": "f1245",
            "model_name": "Nibe F1245",
            "pump_type": "ground",
            "compressor_type": "on_off",
            "climate_systems": 1,
            "boreholes": 1,
            "has_flm": False,
        }
    )
    cfg["hotwater"]["strategy"] = "vv_ai"
    if mapped:
        cfg["entities"].update(mapped)
    return cfg


class TestInactiveEntities(unittest.TestCase):
    def _find(self, cfg):
        ha = HomeAssistantClient()

        async def fake_list():
            return copy.deepcopy(FAKE_ENTITIES)

        ha.list_entities = fake_list  # type: ignore[method-assign]
        return asyncio.run(ha.find_inactive_entities(cfg))

    def test_available_unmapped_start_gm(self):
        res = self._find(
            _f1245_config(
                {
                    "outdoor_temp": "sensor.nibe_f1245_utomhustemperatur_bt1",
                    "brine_in": "sensor.nibe_f1245_bt10_koldbarare_in",
                }
            )
        )
        by_key = {it["key"]: it for it in res["items"]}
        self.assertIn("dm_start_heating", by_key)
        item = by_key["dm_start_heating"]
        self.assertEqual(item["entity_id"], "number.nibe_start_compressor_gm_47206")
        self.assertEqual(item["status"], "available")
        self.assertFalse(item["gated"])
        self.assertEqual(item["requirement"], "kräver on/off-kompressor eller snabbstart")

    def test_mapped_keys_excluded(self):
        res = self._find(
            _f1245_config(
                {
                    "outdoor_temp": "sensor.nibe_f1245_utomhustemperatur_bt1",
                    "brine_in": "sensor.nibe_f1245_bt10_koldbarare_in",
                }
            )
        )
        keys = {it["key"] for it in res["items"]}
        self.assertNotIn("outdoor_temp", keys)
        self.assertNotIn("brine_in", keys)

    def test_gated_co2_with_candidate(self):
        # Ventilation is off, but a real indoor CO2 sensor exists in HA:
        # the banner must show it as gated, with the requirement text.
        res = self._find(
            _f1245_config(
                {
                    "outdoor_temp": "sensor.nibe_f1245_utomhustemperatur_bt1",
                    "brine_in": "sensor.nibe_f1245_bt10_koldbarare_in",
                }
            )
        )
        by_key = {it["key"]: it for it in res["items"]}
        self.assertIn("co2_sensor", by_key)
        item = by_key["co2_sensor"]
        self.assertEqual(item["entity_id"], "sensor.co2_indoor_ppm")
        self.assertEqual(item["status"], "available")
        self.assertTrue(item["gated"])
        self.assertEqual(item["requirement"], "kräver ventilation (frånluft/FLM)")

    def test_unavailable_candidate_separate_category(self):
        res = self._find(
            _f1245_config(
                {
                    "outdoor_temp": "sensor.nibe_f1245_utomhustemperatur_bt1",
                    "brine_in": "sensor.nibe_f1245_bt10_koldbarare_in",
                }
            )
        )
        by_key = {it["key"]: it for it in res["items"]}
        self.assertIn("humidity_sensor", by_key)
        item = by_key["humidity_sensor"]
        self.assertEqual(item["entity_id"], "sensor.badrum_luftfuktighet")
        # Gated (ventilation off) AND unavailable in HA: the HA problem
        # wins the status, the function requirement stays visible.
        self.assertEqual(item["status"], "unavailable")
        self.assertTrue(item["gated"])
        self.assertEqual(item["requirement"], "kräver ventilation (frånluft/FLM)")

    def test_s4_keys_never_listed(self):
        res = self._find(
            _f1245_config(
                {
                    "outdoor_temp": "sensor.nibe_f1245_utomhustemperatur_bt1",
                    "brine_in": "sensor.nibe_f1245_bt10_koldbarare_in",
                }
            )
        )
        item_keys = {it["key"] for it in res["items"]}
        opt_keys = {it["key"] for it in res["optional"]}
        s4 = {k for k in item_keys | opt_keys if k.endswith("_s4")}
        self.assertEqual(s4, set())

    def test_optional_slots_without_candidate(self):
        res = self._find(
            _f1245_config(
                {
                    "outdoor_temp": "sensor.nibe_f1245_utomhustemperatur_bt1",
                    "brine_in": "sensor.nibe_f1245_bt10_koldbarare_in",
                }
            )
        )
        opt_keys = {it["key"] for it in res["optional"]}
        # Voluntary extras with no candidate: shown as optional, not error.
        for key in ("extra_room_1", "extra_room_2", "away_mode_entity", "price_sensor"):
            self.assertIn(key, opt_keys)
        # Core keys with no candidate are NOT optional banner entries.
        self.assertNotIn("outdoor_temp", opt_keys)
        self.assertNotIn("supply_temp_s1", opt_keys)
        self.assertNotIn("heater_power", opt_keys)

    def test_core_key_without_candidate_excluded(self):
        # BT2 Framledning S1 has no candidate in the catalog: nothing to
        # turn on, so it must not appear in either banner list.
        res = self._find(
            _f1245_config(
                {
                    "outdoor_temp": "sensor.nibe_f1245_utomhustemperatur_bt1",
                    "brine_in": "sensor.nibe_f1245_bt10_koldbarare_in",
                }
            )
        )
        keys = {it["key"] for it in res["items"]} | {it["key"] for it in res["optional"]}
        self.assertNotIn("supply_temp_s1", keys)
        self.assertNotIn("indoor_temp_s1", keys)

    def test_all_mapped_is_empty(self):
        mapped = {key: f"sensor.dummy_{key}" for key in DEFAULT_CONFIG["entities"]}
        res = self._find(_f1245_config(mapped))
        self.assertEqual(res["items"], [])
        self.assertEqual(res["optional"], [])

    def test_include_gated_flag(self):
        # Without the flag, gated matches are not computed and the normal
        # discovery result is identical with or without it.
        ha = HomeAssistantClient()

        async def fake_list():
            return copy.deepcopy(FAKE_ENTITIES)

        ha.list_entities = fake_list  # type: ignore[method-assign]
        cfg = _f1245_config(
            {
                "outdoor_temp": "sensor.nibe_f1245_utomhustemperatur_bt1",
                "brine_in": "sensor.nibe_f1245_bt10_koldbarare_in",
            }
        )

        async def _run():
            plain = await ha.auto_discover(
                connection_type="nibegw",
                pump_series="f_series",
                model_id="f1245",
                climate_systems=1,
            )
            gated = await ha.auto_discover(
                connection_type="nibegw",
                pump_series="f_series",
                model_id="f1245",
                climate_systems=1,
                include_gated=True,
            )
            return plain, gated

        plain, gated = asyncio.run(_run())
        self.assertEqual(plain.get("gated_matched_entities"), {})
        self.assertEqual(plain["matched_entities"], gated["matched_entities"])
        self.assertEqual(gated["gated_matched_entities"].get("co2_sensor"), "sensor.co2_indoor_ppm")
        self.assertEqual(
            gated["gated_matched_entities"].get("humidity_sensor"), "sensor.badrum_luftfuktighet"
        )
        self.assertNotIn("dm_start_heating", gated["gated_matched_entities"])

    def test_route_get_inactive_entities(self):
        # The endpoint is wired: GET /api/inactive-entities answers 200
        # with the same list, without a control cycle or a config write.
        async def _run():
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                app.config_store.update(
                    {
                        "pump_profile": {
                            "connection_type": "nibegw",
                            "pump_series": "f_series",
                            "model_id": "f1245",
                            "model_name": "Nibe F1245",
                            "pump_type": "ground",
                            "compressor_type": "on_off",
                            "climate_systems": 1,
                            "boreholes": 1,
                            "has_flm": False,
                        },
                        "hotwater": {"strategy": "vv_ai"},
                        "entities": {
                            "outdoor_temp": "sensor.nibe_f1245_utomhustemperatur_bt1",
                            "brine_in": "sensor.nibe_f1245_bt10_koldbarare_in",
                        },
                    }
                )

                async def fake_list():
                    return copy.deepcopy(FAKE_ENTITIES)

                app.ha.list_entities = fake_list  # type: ignore[method-assign]
                raw = await route_request(app, "GET", "/api/inactive-entities", {}, b"")
                head, body = raw.split(b"\r\n\r\n", 1)
                self.assertIn(b"200 OK", head)
                data = json.loads(body.decode("utf-8"))
                by_key = {it["key"]: it for it in data["items"]}
                self.assertEqual(by_key["dm_start_heating"]["status"], "available")
                self.assertEqual(by_key["co2_sensor"]["status"], "available")
                self.assertTrue(by_key["co2_sensor"]["gated"])
                self.assertEqual(by_key["humidity_sensor"]["status"], "unavailable")
                self.assertIn("extra_room_1", {it["key"] for it in data["optional"]})

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
