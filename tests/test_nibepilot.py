"""Comprehensive unit and integration tests for NibePilot (Fresh-Start All-Off, Cascade, VV-AI & Price Trading)."""

from __future__ import annotations

import asyncio
import copy
import json
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

PROJECT_APP_DIR = Path(__file__).resolve().parent.parent / "nibepilot"
sys.path.insert(0, str(PROJECT_APP_DIR))

from backend.config_store import DEFAULT_CONFIG, ConfigStore  # noqa: E402
from backend.engine.controller import ControlEngine  # noqa: E402
from backend.engine.price_trading import classify_price_levels  # noqa: E402
from backend.engine.vv_ai import VvAiEngine, week_hour_index  # noqa: E402
from backend.ha_client import HomeAssistantClient, nibe_write_context  # noqa: E402
from backend.history_store import HistoryStore  # noqa: E402
from backend.engine.safety_validator import SafetyValidator  # noqa: E402
from backend.main import (  # noqa: E402
    NibePilotApp,
    _ingress_peer_allowed,
    route_request,
)
from backend.providers.price_provider import PriceProvider  # noqa: E402
from backend.providers.weather_provider import WeatherProvider  # noqa: E402


class NibePilotEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.engine = ControlEngine(data_dir=self.tmpdir.name, seed_demo=False)
        self.cfg = copy.deepcopy(DEFAULT_CONFIG)
        self.now = 1_760_000_000.0

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_fresh_start_all_disabled_and_parent_child_cascade(self) -> None:
        # 1. Fresh DEFAULT_CONFIG must have ALL modules & sub-switches disabled
        self.assertFalse(self.cfg["indoor"]["enabled"])
        self.assertFalse(self.cfg["indoor"]["dm_brake_enabled"])
        self.assertFalse(self.cfg["indoor"]["dm_reset_enabled"])
        self.assertFalse(self.cfg["weather"]["enabled"])
        self.assertFalse(self.cfg["weather"]["wind_enabled"])
        self.assertFalse(self.cfg["weather"]["sun_enabled"])
        self.assertFalse(self.cfg["price"]["enabled"])
        self.assertFalse(self.cfg["solar"]["enabled"])
        self.assertFalse(self.cfg["safety"]["heater_guard_enabled"])
        self.assertFalse(self.cfg["hotwater"]["enabled"])
        self.assertFalse(self.cfg["hotwater"]["vv_ai_learning_enabled"])
        self.assertFalse(self.cfg["fan"]["enabled"])

        res = self.engine.evaluate(
            self.cfg,
            {"indoor_temp_s1": 18.0, "outdoor_temp": -5.0, "degree_minutes": -200.0},
            [{"ts": self.now + 3600, "temp": -15.0, "wind_ms": 12.0, "solar_wm2": 0.0}],
            [{"start_ts": self.now, "end_ts": self.now + 3600, "price": 0.05}],
            now_ts=self.now,
        )
        self.assertEqual(res["combined"]["offset_s1"], 0.0)
        self.assertFalse(res["hotwater"]["enabled"])

        # 2. Turning off a master switch in ConfigStore automatically turns off all child switches
        store = ConfigStore(data_dir=self.tmpdir.name)
        store.update({
            "weather": {"enabled": True, "wind_enabled": True, "sun_enabled": True},
            "hotwater": {"enabled": True, "vv_ai_learning_enabled": True, "auto_luxury_enabled": True},
        })
        after_on = store.get()
        self.assertTrue(after_on["weather"]["wind_enabled"])
        self.assertTrue(after_on["hotwater"]["vv_ai_learning_enabled"])

        after_off = store.update({
            "weather": {"enabled": False},
            "hotwater": {"enabled": False},
        })
        self.assertFalse(after_off["weather"]["wind_enabled"])
        self.assertFalse(after_off["weather"]["sun_enabled"])
        self.assertFalse(after_off["hotwater"]["vv_ai_learning_enabled"])
        self.assertFalse(after_off["hotwater"]["auto_luxury_enabled"])

    def test_indoor_boost_and_fireplace_dm_reset(self) -> None:
        cfg = copy.deepcopy(self.cfg)
        cfg["indoor"]["enabled"] = True
        cfg["indoor"]["dm_brake_enabled"] = True
        cfg["indoor"]["dm_reset_enabled"] = True

        tel_cold = {"indoor_temp_s1": 20.0, "degree_minutes": -120.0}
        res_cold = self.engine.evaluate(cfg, tel_cold, [], [], now_ts=self.now)
        self.assertGreater(res_cold["indoor"]["offset_s1"], 1.5)
        self.assertIsNone(res_cold["indoor"]["dm_override"])

        tel_hot = {"indoor_temp_s1": 22.1, "degree_minutes": -180.0}
        res_hot = self.engine.evaluate(cfg, tel_hot, [], [], now_ts=self.now)
        self.assertEqual(res_hot["indoor"]["dm_override"], 100.0)
        self.assertEqual(res_hot["indoor"]["dm_action"], "reset_stop")
        self.assertLess(res_hot["indoor"]["offset_s1"], -1.5)

        # Verify 0.55-step hysteresis holds current_offset_s1 when change <= 0.55
        # v1.9.39: the dead band is measured from the governor's target, which a
        # fresh engine takes from the pump's current value.
        tel_hyst = {"indoor_temp_s1": 20.75, "current_offset_s1": 0.0}  # diff=+0.25 * 2.0 = +0.50 <= 0.55
        res_hyst = ControlEngine(seed_demo=False).evaluate(cfg, tel_hyst, [], [], now_ts=self.now)
        self.assertEqual(res_hyst["combined"]["offset_s1"], 0.0)

    def test_weather_cold_front_and_solar_reduction(self) -> None:
        cfg = copy.deepcopy(self.cfg)
        cfg["weather"]["enabled"] = True
        cfg["weather"]["wind_enabled"] = True
        cfg["weather"]["sun_enabled"] = True

        fc_cold = [
            {"ts": self.now, "temp": 0.0, "wind_ms": 2.0, "solar_wm2": 0.0},
            {"ts": self.now + 6 * 3600, "temp": -8.0, "wind_ms": 10.0, "solar_wm2": 0.0},
        ]
        res_cold = self.engine.evaluate(cfg, {"outdoor_temp": 0.0, "heat_curve_s1": 7.0}, fc_cold, [], now_ts=self.now)
        self.assertGreater(res_cold["weather"]["offset"], 2.0)

        fc_sun = [{"ts": self.now + 3600, "temp": 4.0, "wind_ms": 2.0, "solar_wm2": 420.0}]
        res_sun = self.engine.evaluate(cfg, {"outdoor_temp": 4.0, "heat_curve_s1": 7.0}, fc_sun, [], now_ts=self.now)
        self.assertLess(res_sun["weather"]["offset"], -1.0)

    def test_price_trading_levels_and_nordpool_15min_parser(self) -> None:
        cfg = copy.deepcopy(self.cfg)
        cfg["price"]["enabled"] = True

        provider = PriceProvider()
        fake_ha_sensor = {
            "state": "0.45",
            "attributes": {
                "unit_of_measurement": "SEK/kWh",
                "raw_today": [
                    {
                        "start": "2025-10-09T00:00:00+00:00",
                        "end": "2025-10-09T00:15:00+00:00",
                        "value": 0.18,
                    },
                    {
                        "start": "2025-10-09T00:15:00+00:00",
                        "end": "2025-10-09T00:30:00+00:00",
                        "value": 1.95,
                    },
                ],
            },
        }
        slots = provider._parse_ha_price_sensor(fake_ha_sensor)
        self.assertEqual(len(slots), 2)
        self.assertEqual(slots[0]["end_ts"] - slots[0]["start_ts"], 900.0)

        test_slots = []
        for h in range(24):
            p = 0.15 if h in (1, 2, 3) else (2.25 if h in (17, 18) else 0.85)
            test_slots.append({
                "start_ts": self.now + h * 3600,
                "end_ts": self.now + (h + 1) * 3600,
                "price": p,
            })

        res_cheap = self.engine.evaluate(
            cfg, {"outdoor_temp": 0.0, "degree_minutes": -120.0}, [], test_slots, now_ts=self.now + 2 * 3600 + 60
        )
        self.assertEqual(res_cheap["price"]["level"], "cheap")
        self.assertGreater(res_cheap["price"]["offset"], 0.5)

        res_exp = self.engine.evaluate(
            cfg, {"outdoor_temp": 0.0, "degree_minutes": -120.0}, [], test_slots, now_ts=self.now + 17 * 3600 + 60
        )
        self.assertEqual(res_exp["price"]["level"], "expensive")
        self.assertLess(res_exp["price"]["offset"], -1.0)

    def test_smart_auxiliary_heater_guard(self) -> None:
        cfg = copy.deepcopy(self.cfg)
        cfg["price"]["enabled"] = True
        cfg["safety"]["heater_guard_enabled"] = True
        cfg["safety"]["heater_guard_block_price_drop"] = True
        cfg["safety"]["heater_guard_no_drop_below_c"] = -5.0

        # 1. Cheap hour + low GM (-350) -> blocks boost
        slots_cheap = [
            {"start_ts": self.now + h * 3600, "end_ts": self.now + (h + 1) * 3600, "price": 0.15 if h < 3 else 1.60}
            for h in range(12)
        ]
        tel = {"outdoor_temp": -2.0, "indoor_temp_s1": 21.0, "degree_minutes": -350.0, "heater_power": 0.0}
        res = self.engine.evaluate(cfg, tel, [], slots_cheap, now_ts=self.now + 60)
        self.assertTrue(res["combined"]["heater_guard_active"])
        self.assertLessEqual(res["combined"]["offset_s1"], 0.0)

        # 2. Expensive hour + cold outdoor (-7 C <= -5 C) -> blocks price drop to prevent F730 recovery heater spike
        slots_exp = [
            {"start_ts": self.now + h * 3600, "end_ts": self.now + (h + 1) * 3600, "price": 2.80 if h < 3 else 0.40}
            for h in range(12)
        ]
        tel_cold = {"outdoor_temp": -7.0, "indoor_temp_s1": 21.0, "degree_minutes": -120.0, "heater_power": 0.0}
        res_cold = self.engine.evaluate(cfg, tel_cold, [], slots_exp, now_ts=self.now + 60)
        self.assertTrue(res_cold["combined"]["heater_guard_active"])
        self.assertEqual(res_cold["combined"]["offset_s1"], 0.0)

        # 3. Expensive hour + mild outdoor (+2 C) + low GM (-350) -> pauses price drop
        tel_low_dm = {"outdoor_temp": 2.0, "indoor_temp_s1": 21.0, "degree_minutes": -350.0, "heater_power": 0.0}
        res_dm = self.engine.evaluate(cfg, tel_low_dm, [], slots_exp, now_ts=self.now + 60)
        self.assertTrue(res_dm["combined"]["heater_guard_active"])
        self.assertEqual(res_dm["combined"]["offset_s1"], 0.0)

        # 4. Expensive hour + mild outdoor (+2 C) + healthy GM (-100) -> allows normal price savings drop
        tel_ok = {"outdoor_temp": 2.0, "indoor_temp_s1": 21.0, "degree_minutes": -100.0, "heater_power": 0.0}
        res_ok = self.engine.evaluate(cfg, tel_ok, [], slots_exp, now_ts=self.now + 60)
        self.assertFalse(res_ok["combined"]["heater_guard_active"])
        self.assertLess(res_ok["combined"]["offset_s1"], 0.0)

    def test_solar_surplus_uses_meter_export_with_hold_and_guards(self) -> None:
        # This test is about the solar latch; the governor's hold time is off here.
        from backend.engine import write_governor as wg
        no_hold = {k: {**v, "hold_min": 0.0} for k, v in wg._RULES.items()}
        p_rules = patch.object(wg, "_RULES", no_hold)
        p_rules.start()
        self.addCleanup(p_rules.stop)
        cfg = copy.deepcopy(self.cfg)
        cfg["solar"]["enabled"] = True
        cfg["solar"]["boost_k"] = 1.0
        cfg["solar"]["charge_hotwater"] = True
        cfg["hotwater"]["enabled"] = True
        cfg["hotwater"]["strategy"] = "price_levels"
        cfg["price"]["enabled"] = True
        eng = self.engine
        exporting = {"outdoor_temp": 2.0, "degree_minutes": -80.0, "house_power_kw": -2.0, "hotwater_top": 50.0}

        early = eng.evaluate(cfg, exporting, [], [], now_ts=self.now)
        self.assertEqual(early["solar"]["phase"], "arming")
        self.assertEqual(early["combined"]["offset_s1"], 0.0)

        dipped = eng.evaluate(
            cfg, {**exporting, "house_power_kw": -0.2}, [], [], now_ts=self.now + 9 * 60
        )
        self.assertEqual(dipped["solar"]["phase"], "idle")
        still_arming = eng.evaluate(cfg, exporting, [], [], now_ts=self.now + 10 * 60)
        self.assertFalse(still_arming["solar"]["active"])

        latched = eng.evaluate(cfg, exporting, [], [], now_ts=self.now + 20 * 60)
        self.assertTrue(latched["solar"]["active"])
        self.assertEqual(latched["combined"]["offset_s1"], 1.0)
        self.assertIn("Solöverskott", latched["summary_sv"])

        slots_exp = [
            {"start_ts": self.now + 21 * 60, "end_ts": self.now + 21 * 60 + 3600, "price": 2.80},
            {"start_ts": self.now + 21 * 60 + 3600, "end_ts": self.now + 21 * 60 + 7200, "price": 0.40},
        ]
        expensive = eng.evaluate(cfg, exporting, [], slots_exp, now_ts=self.now + 21 * 60)
        self.assertLess(expensive["price"]["offset"], 0.0)
        self.assertEqual(expensive["combined"]["offset_s1"], 1.0)
        self.assertEqual(expensive["hotwater"]["demand_mode"], "economy")
        self.assertFalse(expensive["hotwater"]["trigger_temp_lux"])

        slots_cheap = [
            {"start_ts": self.now + 22 * 60, "end_ts": self.now + 22 * 60 + 3600, "price": 0.15},
            {"start_ts": self.now + 22 * 60 + 3600, "end_ts": self.now + 22 * 60 + 7200, "price": 1.80},
        ]
        cheap = eng.evaluate(cfg, exporting, [], slots_cheap, now_ts=self.now + 22 * 60)
        self.assertEqual(cheap["price"]["offset"], 2.0)
        self.assertEqual(cheap["combined"]["offset_s1"], 2.0)

        held = eng.evaluate(
            cfg, {**exporting, "house_power_kw": -0.5}, [], [], now_ts=self.now + 40 * 60
        )
        self.assertTrue(held["solar"]["active"])
        self.assertEqual(held["solar"]["phase"], "releasing")

        still = eng.evaluate(
            cfg, {**exporting, "house_power_kw": 0.4}, [], [], now_ts=self.now + 41 * 60
        )
        self.assertTrue(still["solar"]["active"])
        released = eng.evaluate(
            cfg, {**exporting, "house_power_kw": 0.4}, [], [], now_ts=self.now + 51 * 60
        )
        self.assertFalse(released["solar"]["active"])
        self.assertEqual(released["combined"]["offset_s1"], 0.0)

        cfg["solar"]["hold_on_min"] = 0
        cfg["safety"]["heater_guard_enabled"] = True
        guarded = eng.evaluate(
            cfg,
            {**exporting, "degree_minutes": -350.0},
            [],
            slots_cheap,
            now_ts=self.now + 52 * 60,
        )
        self.assertTrue(guarded["solar"]["active"])
        self.assertLessEqual(guarded["combined"]["offset_s1"], 0.0)
        self.assertIn("elpatronvakten", guarded["summary_sv"])

        blind = ControlEngine(data_dir=self.tmpdir.name, seed_demo=False)
        missing = blind.evaluate(cfg, {**exporting, "house_power_kw": None}, [], [], now_ts=self.now)
        self.assertEqual(missing["solar"]["phase"], "no_sensor")
        self.assertFalse(missing["solar"]["active"])

    def test_room_sensor_blocks_curve_write_for_that_zone(self) -> None:
        eng = ControlEngine(seed_demo=False)
        cfg = copy.deepcopy(self.cfg)
        cfg["indoor"]["enabled"] = True
        cfg["indoor"]["target_s1"] = 21.0
        cfg["pump_profile"]["climate_systems"] = 2
        cold = {"indoor_temp_s1": 18.0, "indoor_temp_s2": 18.0, "degree_minutes": -80.0}

        active = eng.evaluate(
            cfg,
            {**cold, "room_sensor_use_s1": "on", "room_sensor_factor_s1": "2.0", "room_sensor_use_s2": "off", "room_sensor_factor_s2": "2.0"},
            [],
            [],
            now_ts=self.now,
        )
        self.assertEqual(active["combined"]["curve_blocked_zones"], [1])
        self.assertGreater(active["combined"]["offset_s1"], 0.0)
        self.assertIn("Rumsgivaren styr S1", active["summary_sv"])
        self.assertTrue(any("S1" in a.get("sv", "") for a in active["diagnostics"]["alerts"]))

        factor_only = eng.evaluate(
            cfg,
            {**cold, "room_sensor_factor_s2": "20"},
            [],
            [],
            now_ts=self.now + 60,
        )
        self.assertIn(2, factor_only["combined"]["curve_blocked_zones"])
        self.assertNotIn(1, factor_only["combined"]["curve_blocked_zones"])

        cooling = eng.evaluate(
            cfg,
            {**cold, "room_sensor_use_s1": "cooling", "room_sensor_factor_s1": "2"},
            [],
            [],
            now_ts=self.now + 120,
        )
        self.assertNotIn(1, cooling["combined"]["curve_blocked_zones"])

        async def _skip_write() -> None:
            ha = HomeAssistantClient()
            write_cfg = copy.deepcopy(cfg)
            write_cfg["operation_mode"] = "active"
            write_cfg["entities"]["curve_offset_s1"] = "number.offset_s1"
            evaluation = {
                "combined": {
                    "auto_heating_enabled": True,
                    "offset_s1": 3.0,
                    "offset_s2": None,
                    "offset_s3": None,
                    "offset_s4": None,
                    "curve_blocked_zones": [1],
                    "allow_heating": True,
                    "dm_override": None,
                },
                "hotwater": {"enabled": False},
                "fan": {},
                "rmu40": {},
            }
            actions = await ha.apply_controls(write_cfg, evaluation)
            self.assertEqual(actions, [])
            self.assertEqual(ha._sim_offset_s1, 0.0)

        asyncio.run(_skip_write())

    def test_manual_writes_honor_single_writer_alarm_entity_type_and_ingress_peer(self) -> None:
        self.assertFalse(SafetyValidator.entity_target_allowed("curve_offset_s1", "sensor.not_a_number"))
        # v1.9.15: no config means no connection profile, and no profile means no write.
        self.assertFalse(SafetyValidator.entity_target_allowed("hotwater_temp_lux", "number.temporary_lux_48132"))
        self.assertTrue(
            SafetyValidator.manual_write_block_reason(
                {"operation_mode": "active", "safety": {"external_controller_active": True}}, {}
            )
        )
        self.assertTrue(
            SafetyValidator.manual_write_block_reason({"operation_mode": "active", "safety": {}}, {"alarm_active": True})
        )
        self.assertEqual(
            SafetyValidator.manual_write_block_reason(
                {"operation_mode": "active", "pump_profile": {"connection_type": "nibegw", "pump_series": "f_series"}, "safety": {}},
                {},
            ),
            "",
        )
        self.assertTrue(_ingress_peer_allowed("172.30.32.2"))
        self.assertFalse(_ingress_peer_allowed("10.0.0.8"))
        self.assertFalse(_ingress_peer_allowed(""))

        async def _run() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://supervisor/core/api"
            ha.token = "tok"
            ha.mode = "supervisor"
            calls = []

            async def fake_http(method, path, payload=None):
                calls.append((method, path, payload))
                if method == "GET":
                    return {"state": "0"}
                return {}

            ha._http = fake_http  # type: ignore[method-assign]
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["operation_mode"] = "active"
            cfg["safety"]["external_controller_active"] = True
            cfg["entities"]["hotwater_temp_lux"] = "number.temporary_lux_48132"
            self.assertFalse(await ha.trigger_manual_hotwater_boost(cfg, {}))
            self.assertEqual(calls, [])

            cfg["safety"]["external_controller_active"] = False
            self.assertFalse(await ha.trigger_manual_hotwater_boost(cfg, {"alarm_active": True}))
            self.assertEqual(calls, [])

            cfg["entities"]["curve_offset_s1"] = "sensor.wrong_type"
            written = await ha.apply_direct_pump_settings(cfg, {"base_offset_s1": 3.0}, {})
            self.assertEqual(written, [])
            self.assertEqual(calls, [])

            cfg["entities"]["curve_offset_s1"] = "number.offset_s1"
            cfg["pump_settings"]["base_offset_s1"] = 3.0
            ha._last_states_cache["number.offset_s1"] = {"entity_id": "number.offset_s1", "state": "0"}
            written_ok = await ha.apply_direct_pump_settings(cfg, {"base_offset_s1": 3.0}, {})
            self.assertTrue(written_ok)
            self.assertTrue(any("number/set_value" in path for _, path, _ in calls))

        asyncio.run(_run())

    def test_active_mode_does_not_steer_on_fake_prices_or_ratchet_solar(self) -> None:
        async def _sources() -> None:
            prices = PriceProvider()
            prices._fetch_elprisetjustnu_sync = lambda *args, **kwargs: []  # type: ignore[method-assign]
            active = {"operation_mode": "active", "price": {"source": "spot_api", "tibber_api_token": ""}, "location": {"price_area": "SE3"}}
            self.assertEqual(await prices.get_prices(active, None), [])
            demo = dict(active)
            demo["operation_mode"] = "simulation"
            self.assertTrue(await prices.get_prices(demo, None))

            weather = WeatherProvider()
            weather._fetch_open_meteo_sync = lambda *args, **kwargs: []  # type: ignore[method-assign]
            wcfg = {"operation_mode": "active", "weather": {"source": "coordinates"}, "location": {"latitude": 59.3, "longitude": 18.0}}
            self.assertEqual(await weather.get_forecast(wcfg, current_outdoor=-5.0), [])
            wdemo = dict(wcfg)
            wdemo["operation_mode"] = "simulation"
            self.assertTrue(await weather.get_forecast(wdemo, current_outdoor=-5.0))

        asyncio.run(_sources())

        async def _no_ratchet() -> None:
            app = NibePilotApp(data_dir=self.tmpdir.name)
            app.ha.token = "tok"
            app.ha.base_url = "http://ha/api"
            app.config_store.update({
                "solar": {"enabled": True},
                "indoor": {"enabled": False},
                "weather": {"enabled": False},
                "price": {"enabled": False},
                "pump_settings": {"base_offset_s1": 0.0},
            })
            synced = app._sync_pump_readbacks_into_config(app.config_store.get(), {"current_offset_s1": 1.0})
            self.assertEqual(synced["pump_settings"]["base_offset_s1"], 0.0)

        asyncio.run(_no_ratchet())

        cfg = copy.deepcopy(self.cfg)
        cfg["weather"]["enabled"] = True
        cfg["price"]["enabled"] = False
        cfg["indoor"]["enabled"] = False
        forecast = [
            {"ts": self.now, "temp": 0.0, "wind_ms": 1.0, "solar_wm2": 0.0},
            {"ts": self.now + 24 * 3600, "temp": 0.0, "wind_ms": 1.0, "solar_wm2": 0.0},
        ]
        res = self.engine.evaluate(cfg, {"outdoor_temp": -15.0, "heat_curve_s1": 7.0}, forecast, [], now_ts=self.now)
        far = [row for row in res["schedule"] if row["ts"] >= self.now + 20 * 3600]
        self.assertTrue(far)
        self.assertLess(abs(far[0]["weather_offset"]), 0.5)

        async def _blocked_hw() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://ha/api"
            ha.token = "tok"
            calls = []

            async def fake_http(method, path, payload=None):
                calls.append(payload or {})
                return {}

            ha._http = fake_http  # type: ignore[method-assign]
            live = copy.deepcopy(DEFAULT_CONFIG)
            live["operation_mode"] = "active"
            live["entities"]["hotwater_period"] = "number.period_hw"
            live["entities"]["hotwater_demand_mode"] = "select.hw_mode"
            live["pump_backup_snapshot"] = {"hotwater_period": 20.0}
            ha._last_states_cache["number.period_hw"] = {"entity_id": "number.period_hw", "state": "20"}
            ha._last_states_cache["select.hw_mode"] = {
                "entity_id": "select.hw_mode",
                "state": "Lyx",
                "attributes": {"options": ["Ekonomi", "Normal", "Lyx"]},
            }
            await ha.apply_controls(live, {
                "combined": {},
                "hotwater": {"enabled": True, "strategy": "price_levels", "block_hw": True, "demand_mode": "blocked", "trigger_temp_lux": False},
                "fan": {},
            })
            self.assertTrue(any(c.get("entity_id") == "number.period_hw" and c.get("value") == 0.0 for c in calls))
            self.assertFalse(any(c.get("entity_id") == "select.hw_mode" for c in calls))

            calls.clear()
            live["entities"]["hotwater_period"] = ""
            await ha.apply_controls(live, {
                "combined": {},
                "hotwater": {"enabled": True, "strategy": "price_levels", "block_hw": True, "demand_mode": "blocked", "trigger_temp_lux": False},
                "fan": {},
            })
            self.assertTrue(any(c.get("option") == "Ekonomi" for c in calls))

            chosen = []

            async def capture_select(method, path, payload=None):
                chosen.append((payload or {}).get("option"))
                return {}

            ha._http = capture_select  # type: ignore[method-assign]
            ha._last_states_cache["select.allow"] = {
                "entity_id": "select.allow",
                "state": "Auto",
                "attributes": {"friendly_name": "Allow heating", "options": ["Auto", "Endast varmvatten", "12 hours"]},
            }
            cfg_allow = copy.deepcopy(DEFAULT_CONFIG)
            with nibe_write_context("allow_heating_switch", cfg_allow):
                self.assertTrue(await ha._select_option_fuzzy_if_changed("select.allow", "hot_water_only"))
                self.assertEqual(chosen, ["Endast varmvatten"])
                self.assertFalse(await ha._select_option_fuzzy_if_changed("select.allow", "off"))

        asyncio.run(_blocked_hw())

    def test_vv_ai_learning_standby_rejection_and_charging_blocker(self) -> None:
        vv = VvAiEngine(data_dir=self.tmpdir.name, seed_demo=False)
        hw_cfg = copy.deepcopy(self.cfg["hotwater"])
        hw_cfg["enabled"] = True
        hw_cfg["vv_ai_learning_enabled"] = True

        t0 = self.now
        vv.observe_bt6(hw_cfg, 52.0, "heating", t0)
        vv.observe_bt6(hw_cfg, 34.0, "hotwater", t0 + 120)
        vv.observe_bt6(hw_cfg, 53.0, "heating", t0 + 900)
        self.assertEqual(sum(vv.store["profile"]), 0.0)

        t1 = t0 + 3600
        vv.observe_bt6(hw_cfg, 52.0, "heating", t1)
        vv.observe_bt6(hw_cfg, 50.8, "heating", t1 + 5400)
        vv.observe_bt6(hw_cfg, 50.0, "heating", t1 + 10800)
        vv.observe_bt6(hw_cfg, 50.6, "heating", t1 + 11400)
        self.assertEqual(sum(vv.store["profile"]), 0.0)

        t2 = t1 + 18000
        vv.observe_bt6(hw_cfg, 52.0, "heating", t2)
        vv.observe_bt6(hw_cfg, 48.0, "heating", t2 + 180)
        vv.observe_bt6(hw_cfg, 44.0, "heating", t2 + 480)
        vv.observe_bt6(hw_cfg, 45.2, "heating", t2 + 660)
        learned_idx = week_hour_index(t2 + 180)
        self.assertGreater(vv.store["profile"][learned_idx], 0.5)

    def test_vv_ai_pre_peak_cheapest_hours_and_price_levels_schedule(self) -> None:
        eng_seeded = ControlEngine(data_dir=tempfile.mkdtemp(), seed_demo=True)
        cfg = copy.deepcopy(self.cfg)
        cfg["hotwater"]["enabled"] = True
        cfg["hotwater"]["vv_ai_use_price"] = True

        slots = [
            {
                "start_ts": self.now + h * 3600,
                "end_ts": self.now + (h + 1) * 3600,
                "price": 0.15 if h % 24 in (3, 4) else (2.20 if h % 24 in (17, 18) else 0.90),
            }
            for h in range(36)
        ]
        res = eng_seeded.evaluate(cfg, {"hotwater_top": 49.0, "hotwater_charging": 47.0}, [], slots, now_ts=self.now)
        self.assertEqual(len(res["vv_ai"]["weekly_chart"]), 168)
        self.assertTrue(any(pt["cheap_selected"] for pt in res["vv_ai"]["weekly_chart"]))
        self.assertIn("hw_mode_code", res["schedule"][0])

        cfg_pl = copy.deepcopy(cfg)
        cfg_pl["hotwater"]["strategy"] = "price_levels"
        res_pl = eng_seeded.evaluate(cfg_pl, {"hotwater_top": 49.0}, [], slots, now_ts=self.now)
        codes = {s["hw_mode_code"] for s in res_pl["schedule"]}
        self.assertIn(3, codes)
        self.assertTrue(0 in codes or 1 in codes)

    def test_direct_pump_settings_base_offset_and_summer_stop(self) -> None:
        cfg = copy.deepcopy(self.cfg)
        cfg["pump_settings"]["heat_curve_s1"] = 8.0
        cfg["pump_settings"]["base_offset_s1"] = 2.0
        cfg["pump_settings"]["stop_heating_outdoor_c"] = 16.0
        cfg["pump_settings"]["stop_additive_outdoor_c"] = 4.0

        # Even with all smart modules OFF, manual base_offset_s1 (+2.0) is honored directly
        res_winter = self.engine.evaluate(cfg, {"outdoor_temp": -3.0}, [], [], now_ts=self.now)
        self.assertEqual(res_winter["combined"]["base_offset_s1"], 2.0)
        self.assertEqual(res_winter["combined"]["offset_s1"], 2.0)
        self.assertFalse(res_winter["combined"]["heating_stopped"])

        # Above stop_heating_outdoor_c (16.0 °C), summer heating stop is flagged
        res_summer = self.engine.evaluate(cfg, {"outdoor_temp": 18.5}, [], [], now_ts=self.now)
        self.assertTrue(res_summer["combined"]["heating_stopped"])

    def test_fan_control_visibility_and_triggers(self) -> None:
        res_ground = self.engine.evaluate(self.cfg, {"co2_ppm": 1300}, [], [], now_ts=self.now)
        self.assertFalse(res_ground["fan"]["applicable"])

        exhaust_cfg = copy.deepcopy(self.cfg)
        exhaust_cfg["pump_profile"]["pump_type"] = "exhaust"
        exhaust_cfg["fan"]["enabled"] = True
        exhaust_cfg["fan"]["co2_enabled"] = True
        res_exh = self.engine.evaluate(exhaust_cfg, {"co2_ppm": 1250, "humidity_rh": 45}, [], [], now_ts=self.now)
        self.assertTrue(res_exh["fan"]["applicable"])
        self.assertEqual(res_exh["fan"]["target_speed"], "speed_4")

    def test_nibepi_hourly_quarter_aggregation_price_floor_fast_start_and_calc_supply_history(self) -> None:
        # 1. 96 x 15-min quarter-hour slots must yield identical level within each 4-slot hour
        base_ts = 1_760_000_400
        q_slots = []
        for h in range(24):
            hour_price = 0.30 + (h % 6) * 0.25
            for q in range(4):
                t0 = base_ts + h * 3600 + q * 900
                q_slots.append({
                    "start_ts": float(t0),
                    "end_ts": float(t0 + 900),
                    "price": round(hour_price + (q - 1.5) * 0.04, 4),
                })

        classified = classify_price_levels(q_slots)
        self.assertEqual(len(classified), 96)
        for h in range(24):
            levels_in_hour = {classified[h * 4 + q] for q in range(4)}
            self.assertEqual(len(levels_in_hour), 1, f"Hour {h} split across levels: {levels_in_hour}")
        self.assertTrue(any(lvl in ("VERY_CHEAP", "CHEAP", "EXPENSIVE", "VERY_EXPENSIVE") for lvl in classified))

        # Build hourly price slots aligned to hour boundaries where current hour (self.now)
        # is VERY_EXPENSIVE (after a cheap valley earlier in the horizon)
        base_hr = (int(self.now) // 3600) * 3600
        slots_exp = [
            {"start_ts": float(base_hr - 3600), "end_ts": float(base_hr), "price": 0.30},
            {"start_ts": float(base_hr), "end_ts": float(base_hr + 3600), "price": 2.20},
            {"start_ts": float(base_hr + 3600), "end_ts": float(base_hr + 7200), "price": 1.10},
        ]

        # 2. Indoor floor guard blocks negative curve cuts on VERY_EXPENSIVE
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["price"]["enabled"] = True
        cfg["price"]["min_indoor_guard_enabled"] = True
        cfg["price"]["min_indoor_offset_c"] = -0.5
        cfg["indoor"]["target_s1"] = 21.0
        tel_cold = {
            "indoor_temp_s1": 20.4,
            "supply_temp_s1": 34.0,
            "calc_supply_s1": 35.0,
            "return_temp": 29.0,
            "outdoor_temp": 2.0,
            "degree_minutes": -120.0,
            "curve_s1": 7.0,
            "offset_s1": 0.0,
            "compressor_hz": 45.0,
        }
        res_floor = self.engine.evaluate(cfg, tel_cold, [], slots_exp, now_ts=float(base_hr + 600))
        self.assertTrue(res_floor["price"]["indoor_floor_blocked"])
        self.assertEqual(res_floor["price"]["offset"], 0.0)

        # 3. Fast start DM on VERY_CHEAP when degree_minutes > 0, and indoor dm_reset overrides
        slots_cheap = [
            {"start_ts": float(base_hr), "end_ts": float(base_hr + 3600), "price": 0.20},
            {"start_ts": float(base_hr + 3600), "end_ts": float(base_hr + 7200), "price": 2.00},
        ]
        cfg_fast = copy.deepcopy(DEFAULT_CONFIG)
        cfg_fast["price"]["enabled"] = True
        cfg_fast["price"]["fast_start_dm_enabled"] = True
        cfg_fast["indoor"]["dm_slow_target"] = -60.0
        tel_pos_dm = dict(tel_cold, indoor_temp_s1=21.0, degree_minutes=30.0)
        res_fast = self.engine.evaluate(cfg_fast, tel_pos_dm, [], slots_cheap, now_ts=float(base_hr + 600))
        self.assertEqual(res_fast["price"]["dm_override"], -35.0)
        self.assertEqual(res_fast["combined"]["dm_override"], -35.0)

        # Indoor dm_reset must win over price fast_start_dm_enabled
        cfg_fast["indoor"]["enabled"] = True
        cfg_fast["indoor"]["dm_reset_enabled"] = True
        cfg_fast["indoor"]["target_s1"] = 21.0
        cfg_fast["indoor"]["dm_reset_diff"] = 1.0
        # v1.9.44: the indoor ceiling would block the cheap-hour boost (and with
        # it the fast start) in a 22.1 °C room; this part tests dm_reset priority.
        cfg_fast["price"]["max_indoor_guard_enabled"] = False
        tel_warm = dict(tel_pos_dm, indoor_temp_s1=22.1)
        res_override = self.engine.evaluate(cfg_fast, tel_warm, [], slots_cheap, now_ts=float(base_hr + 600))
        self.assertEqual(res_override["price"]["dm_override"], -35.0)
        self.assertEqual(res_override["combined"]["dm_override"], 100.0)

        # 4. HistoryStore records and returns calc_supply_s1
        with tempfile.TemporaryDirectory() as hdir:
            store = HistoryStore(data_dir=hdir)
            store.record_sample(tel_cold, res_floor)
            hist = store.get_history(hours=24)
            self.assertEqual(len(hist), 1)
            self.assertAlmostEqual(hist[0]["calc_supply_s1"], 35.0, places=2)

    def test_quick_modes_rmu40_rel_price_and_weather_offset(self) -> None:
        base_hr = (int(self.now) // 3600) * 3600
        tel_base = {
            "indoor_temp_s1": 21.0,
            "supply_temp_s1": 34.0,
            "return_temp": 29.0,
            "outdoor_temp": 2.0,
            "degree_minutes": -120.0,
            "hotwater_top": 52.0,
            "hotwater_charging": 49.0,
            "compressor_hz": 45.0,
        }
        forecast = [
            {"ts": float(base_hr + i * 3600), "temp": 2.0 - i * 0.4, "wind_ms": 4.0, "solar_wm2": 50.0}
            for i in range(12)
        ]
        prices = [
            {"start_ts": float(base_hr + i * 3600), "end_ts": float(base_hr + (i + 1) * 3600), "price": 0.4 + (i % 4) * 0.5}
            for i in range(12)
        ]

        # 1. v1.9.22: summer mode removed; nothing in the result asks to
        # turn Allow heating off any more.
        res_sum = self.engine.evaluate(copy.deepcopy(DEFAULT_CONFIG), tel_base, forecast, prices, now_ts=float(base_hr + 600))
        self.assertNotIn("summer_mode_active", res_sum["combined"])
        self.assertNotIn("allow_heating", res_sum["combined"])

        # 2. Bortaläge lowers curve by away_curve_drop_k when indoor.enabled is False
        cfg_away = copy.deepcopy(DEFAULT_CONFIG)
        cfg_away["quick_modes"]["away_mode_enabled"] = True
        cfg_away["quick_modes"]["away_curve_drop_k"] = 2.0
        res_away = self.engine.evaluate(cfg_away, tel_base, forecast, prices, now_ts=float(base_hr + 600))
        self.assertTrue(res_away["combined"]["away_mode_active"])
        self.assertEqual(res_away["combined"]["offset_s1"], -2.0)

        # When indoor.enabled is True, away lowers target_s1 by away_drop_c AND caps HW to economy
        cfg_away["indoor"]["enabled"] = True
        cfg_away["indoor"]["target_s1"] = 21.0
        cfg_away["indoor"]["away_drop_c"] = 2.5
        cfg_away["hotwater"]["enabled"] = True
        cfg_away["hotwater"]["strategy"] = "price_levels"
        cfg_away["hotwater"]["hw_mode_very_cheap"] = "luxury"
        cfg_away["hotwater"]["hw_mode_normal"] = "normal"
        res_away_in = self.engine.evaluate(cfg_away, tel_base, forecast, prices, now_ts=float(base_hr + 600))
        self.assertEqual(res_away_in["indoor"]["target_s1"], 18.5)
        self.assertEqual(res_away_in["hotwater"]["demand_mode"], "economy")

        # 3. VV-AI rel_price and Weather schedule weather_offset populated
        cfg_wp = copy.deepcopy(DEFAULT_CONFIG)
        cfg_wp["weather"]["enabled"] = True
        cfg_wp["hotwater"]["enabled"] = True
        cfg_wp["hotwater"]["strategy"] = "vv_ai"
        res_wp = self.engine.evaluate(cfg_wp, tel_base, forecast, prices, now_ts=float(base_hr + 600))
        self.assertTrue(len(res_wp["schedule"]) > 0)
        self.assertIn("weather_offset", res_wp["schedule"][0])
        has_rel = [w["rel_price"] for w in res_wp["vv_ai"]["weekly_chart"] if w.get("rel_price") is not None]
        self.assertTrue(len(has_rel) > 0)
        self.assertTrue(all(0.0 <= rp <= 1.0 for rp in has_rel))

        # 4. RMU-40 status checks & parent-child cascade
        cfg_rmu = copy.deepcopy(DEFAULT_CONFIG)
        cfg_rmu["rmu40"]["enabled"] = True
        cfg_rmu["rmu40"]["s1_enabled"] = True
        res_rmu_ok = self.engine.evaluate(cfg_rmu, tel_base, [], [], now_ts=float(base_hr + 600))
        self.assertEqual(res_rmu_ok["rmu40"]["s1_status"], "ok")
        self.assertEqual(res_rmu_ok["rmu40"]["s1_temp"], 21.0)

        tel_no_in = dict(tel_base, indoor_temp_s1=None)
        res_rmu_miss = self.engine.evaluate(cfg_rmu, tel_no_in, [], [], now_ts=float(base_hr + 600))
        self.assertEqual(res_rmu_miss["rmu40"]["s1_status"], "missing")

        with tempfile.TemporaryDirectory() as cdir:
            cs = ConfigStore(data_dir=cdir)
            cs.update({"rmu40": {"enabled": True, "s1_enabled": True, "s2_enabled": True}})
            updated_off = cs.update({"rmu40": {"enabled": False}})
            self.assertFalse(updated_off["rmu40"]["s1_enabled"])
            self.assertFalse(updated_off["rmu40"]["s2_enabled"])

        # 5. POST /api/quick_modes persists and logs cleanly
        async def _run_qm_api() -> None:
            with tempfile.TemporaryDirectory() as adir:
                app = NibePilotApp(data_dir=adir)
                await app.initialize()
                raw = await route_request(
                    app,
                    "POST",
                    "/api/quick_modes",
                    {},
                    json.dumps({"summer_mode_enabled": True, "away_mode_enabled": True}).encode("utf-8"),
                )
                body = json.loads(raw.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                # v1.9.22: an old client's summer_mode_enabled is ignored.
                self.assertNotIn("summer_mode_enabled", body["config"]["quick_modes"])
                self.assertTrue(body["config"]["quick_modes"]["away_mode_enabled"])
                self.assertTrue(any("Bortaläge" in row["msg_sv"] for row in body["logs"]))

        asyncio.run(_run_qm_api())

    def test_dynamic_four_climate_systems_and_rmu40_s1_to_s4(self) -> None:
        base_hr = (int(self.now) // 3600) * 3600
        tel_4 = {
            "indoor_temp_s1": 20.0,
            "indoor_temp_s2": 19.5,
            "indoor_temp_s3": 19.0,
            "indoor_temp_s4": 18.5,
            "outdoor_temp": 0.0,
            "degree_minutes": -120.0,
        }

        # 1. With climate_systems = 4, S1-S4 all compute indoor + combined + rmu40 statuses
        cfg4 = copy.deepcopy(DEFAULT_CONFIG)
        cfg4["pump_profile"]["climate_systems"] = 4
        cfg4["indoor"]["enabled"] = True
        cfg4["indoor"]["target_s1"] = 21.0
        cfg4["indoor"]["target_s2"] = 20.5
        cfg4["indoor"]["target_s3"] = 20.0
        cfg4["indoor"]["target_s4"] = 20.0
        cfg4["rmu40"]["enabled"] = True
        cfg4["rmu40"]["s1_enabled"] = True
        cfg4["rmu40"]["s2_enabled"] = True
        cfg4["rmu40"]["s3_enabled"] = True
        cfg4["rmu40"]["s4_enabled"] = True

        res4 = self.engine.evaluate(cfg4, tel_4, [], [], now_ts=float(base_hr + 600))
        self.assertEqual(res4["indoor"]["offset_s1"], 2.0)
        self.assertEqual(res4["indoor"]["offset_s2"], 2.0)
        self.assertEqual(res4["indoor"]["offset_s3"], 2.0)
        self.assertEqual(res4["indoor"]["offset_s4"], 3.0)
        self.assertEqual(res4["combined"]["offset_s3"], 2.0)
        self.assertEqual(res4["combined"]["offset_s4"], 3.0)
        self.assertEqual(res4["rmu40"]["systems"], 4)
        for z in (1, 2, 3, 4):
            self.assertEqual(res4["rmu40"][f"s{z}_status"], "ok")

        # 2. Switching climate_systems back to 1 suppresses S2-S4 cleanly
        cfg4["pump_profile"]["climate_systems"] = 1
        res1 = self.engine.evaluate(cfg4, tel_4, [], [], now_ts=float(base_hr + 600))
        self.assertIsNone(res1["combined"]["offset_s2"])
        self.assertIsNone(res1["combined"]["offset_s3"])
        self.assertIsNone(res1["combined"]["offset_s4"])
        self.assertTrue(res1["rmu40"]["s1_enabled"])
        for z in (2, 3, 4):
            self.assertFalse(res1["rmu40"][f"s{z}_enabled"])
            self.assertEqual(res1["rmu40"][f"s{z}_status"], "off")

        # 3. Parent-child cascade turns off s1..s4 when rmu40.enabled = False
        with tempfile.TemporaryDirectory() as cdir:
            cs = ConfigStore(data_dir=cdir)
            cs.update({"rmu40": {"enabled": True, "s1_enabled": True, "s2_enabled": True, "s3_enabled": True, "s4_enabled": True}})
            off_cfg = cs.update({"rmu40": {"enabled": False}})
            for z in (1, 2, 3, 4):
                self.assertFalse(off_cfg["rmu40"][f"s{z}_enabled"])



if __name__ == "__main__":
    unittest.main()
