"""v1.9.23: advisor defers to Nibe on GP1, forecast shown with weather off."""
import copy
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import DEFAULT_CONFIG  # noqa: E402
from backend.engine.advisor import evaluate_advisor  # noqa: E402
from backend.engine.controller import ControlEngine  # noqa: E402


class TestAdvisorGp1(unittest.TestCase):
    def _adv(self, tel, stats):
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["house_profile"] = {"floors": "3", "emitter_sizing": "modern_rad", "heated_area_m2": 260}
        return evaluate_advisor(cfg, tel, {"price": {"avg_price": 1.0}}, [], stats)

    def test_gp1_standby_is_info_without_score(self):
        base = {"total_hours": 24.0, "heating_hours": 8.0, "compressor_starts": 8}
        quiet = self._adv({"supply_pump_speed": 20.0, "compressor_running": False}, base)
        loud = self._adv({"supply_pump_speed": 44.0, "compressor_running": False}, base)
        card = next(c for c in loud["cards"] if c["id"] == "gp1_standby")
        self.assertEqual(card["level"], "info")
        self.assertEqual(card["saving_kr_yr"], 0)
        self.assertIn("inte viloläge-inställningen", card["body_sv"])
        self.assertEqual(quiet["health_score"], loud["health_score"])

    def test_low_vb_dt_defers_to_nibe(self):
        adv = self._adv({}, {"total_hours": 24.0, "heating_hours": 8.0, "median_vb_dt": 3.0})
        card = next(c for c in adv["cards"] if c["id"] == "vb_dt")
        self.assertEqual(card["level"], "info")
        self.assertIn("Auto", card["body_sv"])
        self.assertNotIn("sänka GP1", card["body_sv"])


class TestWeatherOffShowsForecast(unittest.TestCase):
    def test_forecast_without_offset(self):
        with tempfile.TemporaryDirectory() as d:
            eng = ControlEngine(data_dir=d, seed_demo=False)
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["weather"]["enabled"] = False
            now = time.time()
            fc = [{"ts": now + h * 3600, "temp": -5.0 - h, "wind_ms": 3.0} for h in range(12)]
            res = eng._eval_weather(cfg, {"outdoor_temp": -5.0}, fc, now)
            self.assertFalse(res["enabled"])
            self.assertEqual(res["offset"], 0.0)
            self.assertIsNotNone(res["forecast_temp"])
            self.assertIsNone(eng._eval_weather(cfg, {}, [], now)["forecast_temp"])


if __name__ == "__main__":
    unittest.main()
