"""v1.9.17: plain-language decision log."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.engine.explain import explain_cycle  # noqa: E402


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
        self.assertIn("Ändrade kurvan från 0 till \u22121.", sv)
        self.assertIn("prisjustering \u22121,0", sv)
        self.assertIn("Varmvatten 50,2 °C.", sv)
        self.assertIn("Ute \u22122,0 °C", sv)
        self.assertIn("Changed the curve from 0 to \u22121.", en)
        self.assertIn("price adjustment \u22121.0", en)

    def test_simulation_without_change(self):
        sv, en = explain_cycle("simulation", TEL, _ev(offset=0.0, price_off=0.0))
        self.assertIn("Ingen ändring behövs", sv)
        self.assertIn("No change needed", en)
        self.assertIn("Kurvan är 0.", sv)

    def test_simulation_with_change(self):
        sv, _ = explain_cycle("simulation", TEL, _ev())
        self.assertIn("Skulle ändra kurvan från 0 till \u22121.", sv)

    def test_unmeasured_dm_not_shown(self):
        tel = dict(TEL, degree_minutes_is_measured=False)
        sv, _ = explain_cycle("simulation", tel, _ev())
        self.assertNotIn("gradminuter", sv)


if __name__ == "__main__":
    unittest.main()
