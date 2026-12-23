"""v1.9.22: compressor health from the pump's own log (read only)."""
import asyncio
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.engine import compressor_health  # noqa: E402
from backend.entity_specs import ENTITY_SPECS  # noqa: E402
from backend.ha_client import HomeAssistantClient  # noqa: E402
from backend.history_store import HistoryStore  # noqa: E402
from backend import weekly_report  # noqa: E402


def _days(n, starts, hours, hw, hot=86.0, start_day=1):
    return [{"day": f"2026-12-{start_day + i:02d}", "starts": starts, "hours": hours, "hw_hours": hw, "hot_gas_max": hot}
            for i in range(n)]


class TestCompressorHealth(unittest.TestCase):
    def test_even_running_is_ok(self):
        res = compressor_health.evaluate(_days(8, 18, 17.0, 2.0), {}, "2026-12-08")
        ids = {c["id"]: c for c in res["cards"]}
        self.assertIn("compressor_cycling_ok", ids)
        self.assertEqual(res["this_week"]["starts_per_day"], 18.0)
        self.assertEqual(res["this_week"]["min_per_start"], 57.0)
        self.assertEqual(res["this_week"]["hw_share_pct"], 12.0)
        self.assertIn("tumregler", ids["compressor_cycling_ok"]["body_sv"])

    def test_short_cycling_and_many_starts_warn(self):
        short = compressor_health.evaluate(_days(8, 30, 6.0, 1.0), {}, "2026-12-08")  # 12 min/start
        self.assertIn("compressor_short_cycling", {c["id"] for c in short["cards"]})
        many = compressor_health.evaluate(_days(8, 30, 20.0, 1.0), {}, "2026-12-08")  # 40 min, 30/day
        self.assertIn("compressor_short_cycling", {c["id"] for c in many["cards"]})

    def test_hot_gas_is_information_only_and_live_values(self):
        days = _days(7, 18, 17.0, 2.0, hot=80.0) + _days(7, 18, 17.0, 2.0, hot=92.0, start_day=8)
        res = compressor_health.evaluate(days, {"suction_gas_temp": 1.0, "brine_in": 2.5,
                                                "compressor_starts_total": 61920, "compressor_hours_total": 57719}, "2026-12-20")
        hot = [c for c in res["cards"] if c["id"] == "compressor_hot_gas"][0]
        self.assertEqual(hot["level"], "tip")
        self.assertIn("92", hot["title_sv"])
        self.assertIn("80", hot["title_sv"])
        self.assertEqual(res["live"]["suction_minus_brine_in"], -1.5)
        self.assertEqual(res["live"]["lifetime_min_per_start"], 56.0)

    def test_history_daily_deltas(self):
        with tempfile.TemporaryDirectory() as d:
            hs = HistoryStore(data_dir=d)
            base = time.mktime((2026, 12, 10, 12, 0, 0, 0, 0, -1))
            for day, (st, hr, hot) in enumerate([(100, 50.0, 80.0), (118, 67.0, 85.0), (139, 85.5, 90.0)]):
                for k in range(2):
                    hs._record_compressor({"compressor_starts_total": st + k, "compressor_hours_total": hr + k * 0.5,
                                           "compressor_hours_hw": 5.0 + day, "hot_gas_temp": hot - k},
                                          base + day * 86400 + k * 600, None)
            days = hs.compressor_days(10)
            self.assertEqual([d["starts"] for d in days], [1.0, 18.0, 21.0])
            self.assertEqual(days[1]["hours"], 17.0)
            self.assertEqual(days[2]["hot_gas_max"], 90.0)

    def test_specs_are_read_only_and_f_series_only(self):
        for key in ("compressor_starts_total", "compressor_hours_total", "compressor_hours_hw",
                    "hot_gas_temp", "suction_gas_temp", "condenser_out_temp"):
            spec = ENTITY_SPECS[key]
            self.assertEqual(spec["access"], "read", key)
            self.assertNotIn("s_series", spec["verified_registers"], key)

    def test_discovery_on_f1245_names(self):
        ha = HomeAssistantClient()
        ents = [
            {"entity_id": "sensor.compressor_starts_eb100_ep14_43416", "friendly_name": "Compressor starts EB100-EP14", "state": "61920", "domain": "sensor"},
            {"entity_id": "sensor.compressor_starts_eb100_ep15_43414", "friendly_name": "Compressor starts EB100-EP15", "state": "0", "domain": "sensor"},
            {"entity_id": "sensor.tot_op_time_compr_eb100_ep14_43420", "friendly_name": "Tot. op.time compr. EB100-EP14", "state": "57719", "domain": "sensor", "unit": "h"},
            {"entity_id": "sensor.tot_hw_op_time_compr_eb100_ep14_43424", "friendly_name": "Tot. HW op.time compr. EB100-EP14", "state": "7816", "domain": "sensor", "unit": "h"},
            {"entity_id": "sensor.eb100_ep14_bt14_hot_gas_temp_40018", "friendly_name": "EB100-EP14-BT14 Hot Gas Temp", "state": "85.8", "domain": "sensor", "unit": "°C"},
            {"entity_id": "sensor.eb100_ep14_bt17_suction_40022", "friendly_name": "EB100-EP14-BT17 Suction", "state": "1.2", "domain": "sensor", "unit": "°C"},
            {"entity_id": "sensor.eb100_ep14_bt12_condensor_out_40017", "friendly_name": "EB100-EP14-BT12 Condensor Out", "state": "45.0", "domain": "sensor", "unit": "°C"},
            {"entity_id": "sensor.bt1_outdoor_temperature_40004", "friendly_name": "BT1 Outdoor Temperature", "state": "1.0", "domain": "sensor", "unit": "°C"},
        ]
        res = asyncio.run(ha.auto_discover(connection_type="nibegw", pump_series="f_series", model_id="f1245", climate_systems=1, entities=ents))
        m = res.get("matched_entities") or {}
        self.assertEqual(m.get("compressor_starts_total"), "sensor.compressor_starts_eb100_ep14_43416")
        self.assertEqual(m.get("compressor_hours_total"), "sensor.tot_op_time_compr_eb100_ep14_43420")
        self.assertEqual(m.get("compressor_hours_hw"), "sensor.tot_hw_op_time_compr_eb100_ep14_43424")
        self.assertEqual(m.get("hot_gas_temp"), "sensor.eb100_ep14_bt14_hot_gas_temp_40018")
        self.assertEqual(m.get("suction_gas_temp"), "sensor.eb100_ep14_bt17_suction_40022")
        self.assertEqual(m.get("condenser_out_temp"), "sensor.eb100_ep14_bt12_condensor_out_40017")

    def test_weekly_report_compressor_lines(self):
        comp = {"this": compressor_health.week_summary(_days(7, 18, 17.0, 2.0, hot=88.0)),
                "prev": compressor_health.week_summary(_days(7, 20, 16.0, 2.0, hot=84.0))}
        rows = [
            {"day": f"2026-12-0{d}", "samples": 1440, "covered_hours": 24.0, "outdoor_avg": 1.0,
             "heating_hours": 1.0, "hotwater_hours": 1.0, "compressor_starts": 99}
            for d in range(1, 7)
        ]
        cfg = {"location": {"time_zone": "Europe/Stockholm"}, "language": "sv"}
        from datetime import datetime
        from zoneinfo import ZoneInfo
        now = datetime(2026, 12, 12, 12, tzinfo=ZoneInfo("Europe/Stockholm")).timestamp()
        msg = weekly_report.build_report(rows, {}, cfg, now, compressor=comp)["message"]
        self.assertIn("Kompressorn gick 119\u00a0h: 105\u00a0h värme och 14\u00a0h varmvatten, 18 starter per dygn", msg)
        self.assertNotIn("99 starter per dygn", msg)  # pump's own log replaces NibePilot's count
        self.assertIn("Hetgas BT14, högst: 88\u00a0°C", msg)
        plain = weekly_report.build_report(rows, {}, cfg, now)["message"]
        self.assertNotIn("Hetgas BT14", plain)
        self.assertIn("12\u00a0h: 6\u00a0h värme och 6\u00a0h varmvatten", plain)


if __name__ == "__main__":
    unittest.main()
