"""Regression tests for HA location sync, WeatherProvider sources/cache/TZ/units, and forecast display."""

from __future__ import annotations

import asyncio
import copy
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import DEFAULT_CONFIG  # noqa: E402
from backend.engine.controller import ControlEngine  # noqa: E402
from backend.main import NibePilotApp  # noqa: E402
from backend.providers.weather_provider import WeatherProvider  # noqa: E402


class TestHaLocationSync(unittest.TestCase):
    def test_initialize_syncs_ha_coords_when_wizard_completed_and_still_stockholm_default(self):
        async def _run():
            with tempfile.TemporaryDirectory() as tmp:
                app = NibePilotApp(data_dir=tmp)
                app.config_store.update({
                    "wizard_completed": True,
                    "location": {"latitude": 59.3293, "longitude": 18.0686, "time_zone": "Europe/Stockholm"},
                })

                async def fake_fetch_ha_config():
                    return {
                        "language": "sv",
                        "latitude": 57.7089,
                        "longitude": 11.9746,
                        "time_zone": "Europe/Stockholm",
                        "connected": True,
                        "connection_mode": "supervisor",
                    }

                async def fake_run_cycle(force_write=False):
                    return {}

                app.ha.fetch_ha_config = fake_fetch_ha_config  # type: ignore[method-assign]
                app.run_cycle = fake_run_cycle  # type: ignore[method-assign]
                await app.initialize()
                loc = app.config_store.get()["location"]
                self.assertAlmostEqual(loc["latitude"], 57.7089, places=4)
                self.assertAlmostEqual(loc["longitude"], 11.9746, places=4)

        asyncio.run(_run())

    def test_initialize_preserves_custom_user_coords(self):
        async def _run():
            with tempfile.TemporaryDirectory() as tmp:
                app = NibePilotApp(data_dir=tmp)
                app.config_store.update({
                    "wizard_completed": True,
                    "location": {"latitude": 63.8258, "longitude": 20.2630, "time_zone": "Europe/Stockholm"},
                })

                async def fake_fetch_ha_config():
                    return {
                        "language": "sv",
                        "latitude": 57.7089,
                        "longitude": 11.9746,
                        "time_zone": "Europe/Stockholm",
                        "connected": True,
                        "connection_mode": "supervisor",
                    }

                async def fake_run_cycle(force_write=False):
                    return {}

                app.ha.fetch_ha_config = fake_fetch_ha_config  # type: ignore[method-assign]
                app.run_cycle = fake_run_cycle  # type: ignore[method-assign]
                await app.initialize()
                loc = app.config_store.get()["location"]
                self.assertAlmostEqual(loc["latitude"], 63.8258, places=4)
                self.assertAlmostEqual(loc["longitude"], 20.2630, places=4)

        asyncio.run(_run())


class TestWeatherProviderFixes(unittest.TestCase):
    def test_ha_entity_source_never_returns_stale_open_meteo_cache(self):
        async def _run():
            wp = WeatherProvider()
            now = time.time()
            wp._cache = [{"ts": now + 3600, "temp": -9.0, "wind_ms": 2.0, "solar_wm2": 0.0}]
            wp._cache_until = now + 1800
            wp._cache_key = "59.329,18.069"

            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["operation_mode"] = "simulation"
            cfg["weather"]["source"] = "ha_entity"
            cfg["location"].update({"latitude": 59.3293, "longitude": 18.0686})
            # HA weather entity missing/empty -> should NOT leak Open-Meteo cache
            pts = await wp.get_forecast(cfg, ha_weather_state=None, current_outdoor=3.5)
            self.assertEqual(wp.last_source, "demo")
            self.assertTrue(pts)
            self.assertNotEqual(pts[0]["temp"], -9.0)

        asyncio.run(_run())

    def test_auto_with_stockholm_default_and_ha_entity_uses_ha_service_and_tracks_source(self):
        async def _run():
            wp = WeatherProvider()
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["operation_mode"] = "active"
            cfg["weather"]["source"] = "auto"

            class FakeHA:
                is_connected_to_ha = True
                _last_states_cache = {
                    "weather.smhi_hem": {
                        "entity_id": "weather.smhi_hem",
                        "attributes": {"temperature_unit": "°C", "wind_speed_unit": "km/h"},
                    }
                }

                async def _http(self, method, path, payload=None):
                    return {
                        "service_response": {
                            "weather.smhi_hem": {
                                "forecast": [
                                    {"datetime": "2026-12-13T12:00:00+01:00", "temperature": 4.2, "wind_speed": 18.0},
                                ]
                            }
                        }
                    }

            ha_state = {"entity_id": "weather.smhi_hem", "state": "cloudy", "attributes": {}}
            with patch.object(wp, "_fetch_open_meteo_sync") as om_spy:
                pts = await wp.get_forecast(cfg, ha_weather_state=ha_state, ha_client=FakeHA())
                om_spy.assert_not_called()
            self.assertEqual(wp.last_source, "ha_entity")
            self.assertEqual(wp.last_source_detail, "weather.smhi_hem")
            self.assertEqual(len(pts), 1)
            self.assertEqual(pts[0]["temp"], 4.2)
            self.assertAlmostEqual(pts[0]["wind_ms"], 5.0, places=1)

        asyncio.run(_run())

    def test_auto_with_real_coords_uses_open_meteo_with_3_days_and_coords_detail(self):
        async def _run():
            wp = WeatherProvider()
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["operation_mode"] = "active"
            cfg["weather"]["source"] = "auto"
            cfg["location"].update({"latitude": 57.7089, "longitude": 11.9746})

            seen_urls = []

            class FakeResp:
                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False

                def read(self):
                    return (
                        b'{"hourly":{"time":["2026-12-13T11:00"],'
                        b'"temperature_2m":[2.5],"wind_speed_10m":[3.2],"shortwave_radiation":[50.0]}}'
                    )

            def fake_urlopen(req, timeout=6):
                seen_urls.append(req.full_url)
                return FakeResp()

            with patch("urllib.request.urlopen", side_effect=fake_urlopen):
                pts = await wp.get_forecast(cfg, ha_weather_state=None)
            self.assertEqual(len(seen_urls), 1)
            self.assertIn("forecast_days=3", seen_urls[0])
            self.assertIn("latitude=57.7089", seen_urls[0])
            self.assertEqual(wp.last_source, "open_meteo")
            self.assertIn("57.71", wp.last_source_detail)
            self.assertIn("11.97", wp.last_source_detail)
            self.assertEqual(pts[0]["temp"], 2.5)

        asyncio.run(_run())

    def test_naive_datetime_uses_configured_timezone_and_converts_fahrenheit(self):
        wp = WeatherProvider()
        # 2026-12-13 12:00 naive in Europe/Stockholm (UTC+1) must become 11:00 UTC
        from datetime import datetime, timezone
        expected_ts = datetime(2026, 12, 13, 11, 0, tzinfo=timezone.utc).timestamp()
        parsed = wp._parse_ha_weather(
            {
                "entity_id": "weather.home",
                "attributes": {
                    "temperature_unit": "°F",
                    "forecast": [
                        {"datetime": "2026-12-13T12:00:00", "temperature": 32.0, "wind_speed": 2.0},
                    ],
                },
            },
            tz_name="Europe/Stockholm",
        )
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["ts"], expected_ts)
        self.assertEqual(parsed[0]["temp"], 0.0)

    def test_synthetic_forecast_anchors_h0_to_current_outdoor(self):
        wp = WeatherProvider()
        now_hour = int(time.time() // 3600) * 3600
        pts = wp._synthetic_forecast(-4.3, tz_name="Europe/Stockholm")
        h0_pt = next(p for p in pts if abs(p["ts"] - now_hour) < 1.0)
        self.assertEqual(h0_pt["temp"], -4.3)


class TestForecastDisplayAlignment(unittest.TestCase):
    def test_eval_weather_shows_raw_forecast_temp_while_keeping_calibrated_control(self):
        with tempfile.TemporaryDirectory() as tmp:
            eng = ControlEngine(data_dir=tmp, seed_demo=False)
            now = 1_796_000_000.0
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["weather"].update({
                "enabled": True,
                "lookahead_hours": 6,
                "forecast_adjust": True,
                "heat_curve_fallback": 7.0,
                "temp_factor": 1.0,
            })
            # Outdoor sensor now is +2.0 C, forecast now is 0.0 C (+2 C local bias),
            # forecast in +6h is -5.0 C.
            # Bias-calibrated horizon temp = 2.0 - 0.0 + (-5.0) = -3.0 C (drop = +5.0 K),
            # while uncalibrated displayed forecast_temp at +6h is -5.0 C (matching chart).
            fc = [
                {"ts": now, "temp": 0.0, "wind_ms": 1.0, "solar_wm2": 0.0},
                {"ts": now + 6 * 3600, "temp": -5.0, "wind_ms": 1.0, "solar_wm2": 0.0},
            ]
            res = eng._eval_weather(cfg, {"outdoor_temp": 2.0}, fc, now)
            self.assertEqual(res["forecast_temp"], -5.0)
            self.assertEqual(res["forecast_temp_calibrated"], -3.0)
            expected_ratio = (7.0 * 1.2 / 10.0) / ((7.0 / 10.0) + 1.0)
            self.assertAlmostEqual(res["temp_component"], round(5.0 * expected_ratio, 2), places=2)
            self.assertIn("-5.0°C", res["reason_sv"])


if __name__ == "__main__":
    unittest.main()
