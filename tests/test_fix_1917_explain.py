"""v1.9.17: plain-language decision log."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.engine.explain import explain_cycle  # noqa: E402
from backend.ha_client import HomeAssistantClient  # noqa: E402


def _ev(offset=-1.0, price_off=-1.0):
    return {
        "combined": {"offset_s1": offset, "base_offset_s1": 0.0},
        "price": {"offset": price_off, "current_price": 3.2, "avg_price": 1.4, "level": "expensive"},
        "indoor": {"offset_s1": 0.0, "indoor_temp_s1": 21.2, "target_s1": 21.0},
        "weather": {"offset": 0.0},
        "solar": {},
        "hotwater": {"enabled": True, "demand_mode": "economy", "reason_sv": "dyr timme", "reason_en": "expensive hour"},
        "summary_sv": "Elpris dyrt.",
        "summary_en": "Price expensive.",
    }


TEL = {"current_offset_s1": 0.0, "outdoor_temp": -2.0, "supply_temp_s1": 34.1, "degree_minutes": -120, "hotwater_top": 50.2}


class TestExplain(unittest.TestCase):
    def test_active_change_says_from_to_and_why(self):
        sv, en = explain_cycle("active", TEL, _ev(), [{"target": "number.x", "value": "-1.0"}])
        self.assertIn("från +0,0 till -1,0 K", sv)
        self.assertIn("elpris -1,0 (dyrt: 3,20 kr/kWh, snitt 1,40)", sv)
        self.assertIn("Varmvatten: Ekonomi (dyr timme)", sv)
        self.assertIn("ute -2,0 °C", sv)
        self.assertIn("from +0.0 to -1.0 K", en)
        self.assertIn("price -1.0", en)

    def test_simulation_without_change(self):
        sv, en = explain_cycle("simulation", TEL, _ev(offset=0.0, price_off=0.0))
        self.assertIn("Ingen ändring behövs", sv)
        self.assertIn("No change needed", en)
        self.assertIn("Elpris dyrt.", sv)

    def test_simulation_with_change(self):
        sv, _ = explain_cycle("simulation", TEL, _ev())
        self.assertIn("Skulle ändra kurvjusteringen S1", sv)

    def test_simulation_uses_read_only_offset_and_measured_base_curve(self):
        tel = dict(TEL, current_offset_s1=None, curve_offset_read_s1=-2.0, heat_curve_s1=7.0)
        sv, en = explain_cycle("simulation", tel, _ev(offset=0.0))
        self.assertIn("från -2,0 K till +0,0 K (grundkurva 7).", sv)
        self.assertIn("from -2.0 K to +0.0 K (base curve 7).", en)

    def test_simulation_marks_missing_readback(self):
        tel = dict(TEL, current_offset_s1=None, curve_offset_read_s1=None)
        sv, en = explain_cycle("simulation", tel, _ev(offset=0.0))
        self.assertIn("kunde inte läsas, föreslaget värde är +0,0 K.", sv)
        self.assertIn("unavailable, proposed value is +0.0 K.", en)

    def test_unmeasured_dm_not_shown(self):
        tel = dict(TEL, degree_minutes_is_measured=False)
        sv, _ = explain_cycle("simulation", tel, _ev())
        self.assertNotIn("gradminuter", sv)


class TestReadOnlyCurveTelemetry(unittest.IsolatedAsyncioTestCase):
    async def test_myuplink_sensors_reach_the_decision_log(self):
        client = HomeAssistantClient()
        client.token = "local-test"
        client.base_url = "http://example.invalid"
        curve = "sensor.example_heating_curve"
        offset = "sensor.example_offset"
        states = {curve: "7.0", offset: "-2.0"}

        async def fetch(entity_id):
            return entity_id, {"entity_id": entity_id, "state": states[entity_id]}, None

        client._fetch_single_entity = fetch
        client.refresh_smart_price_state = AsyncMock()
        telemetry, _ = await client.read_telemetry({
            "pump_profile": {
                "model_id": "f1345",
                "pump_series": "f_series",
                "connection_type": "myuplink",
                "climate_systems": 2,
            },
            "entities": {"heat_curve_s1": curve, "curve_offset_read_s1": offset},
        })

        self.assertIsNone(telemetry["current_offset_s1"])
        sv, _ = explain_cycle("simulation", telemetry, _ev(offset=0.0))
        self.assertIn("från -2,0 K till +0,0 K (grundkurva 7)", sv)


if __name__ == "__main__":
    unittest.main()
