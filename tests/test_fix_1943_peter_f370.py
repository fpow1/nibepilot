"""v1.9.43 (#49, Peter F370 myUplink): compressor text + weekly price wording."""
import sys
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend import weekly_report  # noqa: E402
from backend.ha_telemetry import _compressor_text_running  # noqa: E402

TZ = "Europe/Stockholm"


class TestCompressorText1943(unittest.TestCase):
    def test_running_words(self):
        for raw in ("Operating", "operating", "Running", "Run", "On", "Start-up", "Starting", "Active", "Igång", "Till"):
            self.assertTrue(_compressor_text_running(raw), raw)

    def test_not_running_words(self):
        for raw in ("Off", "Stopped", "Stopping", "Inactive", "Idle", "Standby", "Från", "Blocked", "Disconnected", ""):
            self.assertFalse(_compressor_text_running(raw), raw)


class TestWeeklyPriceWording1943(unittest.TestCase):
    def _rep(self, lang, p_avg, p_run):
        rows = [{"day": f"2026-12-0{d}", "samples": 1440, "covered_hours": 24.0, "outdoor_avg": 0.0, "price_avg": p_avg, "price_run_avg": p_run} for d in range(1, 7)]
        cfg = {"location": {"time_zone": TZ}, "operation_mode": "active", "language": lang}
        now = datetime(2026, 12, 12, 12, tzinfo=ZoneInfo(TZ)).timestamp()
        return weekly_report.build_report(rows, {}, cfg, now)["message"]

    def test_higher_price_says_higher(self):
        self.assertIn("25\u00a0% högre", self._rep("sv", 0.8, 1.0))
        self.assertIn("25\u00a0% higher", self._rep("en", 0.8, 1.0))
        self.assertNotIn("-25", self._rep("sv", 0.8, 1.0))

    def test_lower_price_says_lower(self):
        self.assertIn("20\u00a0% lägre", self._rep("sv", 1.0, 0.8))
        self.assertIn("20\u00a0% lower", self._rep("en", 1.0, 0.8))


if __name__ == "__main__":
    unittest.main()
