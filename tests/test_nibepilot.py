"""Comprehensive unit and integration tests for NibePilot (Fresh-Start All-Off, Cascade, VV-AI & Price Trading)."""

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

from backend.config_store import DEFAULT_CONFIG, ConfigStore  # noqa: E402
from backend.engine.controller import ControlEngine  # noqa: E402
from backend.engine.price_trading import classify_price_levels  # noqa: E402
from backend.engine.vv_ai import VvAiEngine, week_hour_index  # noqa: E402
from backend.ha_client import HomeAssistantClient  # noqa: E402
from backend.history_store import HistoryStore  # noqa: E402
from backend.engine.safety_validator import SafetyValidator  # noqa: E402
from backend.main import (  # noqa: E402
    HttpRequestError,
    NibePilotApp,
    _ingress_peer_allowed,
    _listen_host,
    _normalize_ingress_path,
    _read_http_request,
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
        tel_hyst = {"indoor_temp_s1": 20.75, "current_offset_s1": 0.0}  # diff=+0.25 * 2.0 = +0.50 <= 0.55
        res_hyst = self.engine.evaluate(cfg, tel_hyst, [], [], now_ts=self.now)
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
            {"start_ts": self.now + h * 3600, "end_ts": self.now + (h + 1) * 3600, "price": 0.15 if h == 0 else 1.60}
            for h in range(12)
        ]
        tel = {"outdoor_temp": -2.0, "indoor_temp_s1": 21.0, "degree_minutes": -350.0, "heater_power": 0.0}
        res = self.engine.evaluate(cfg, tel, [], slots_cheap, now_ts=self.now + 60)
        self.assertTrue(res["combined"]["heater_guard_active"])
        self.assertLessEqual(res["combined"]["offset_s1"], 0.0)

        # 2. Expensive hour + cold outdoor (-7 C <= -5 C) -> blocks price drop to prevent F730 recovery heater spike
        slots_exp = [
            {"start_ts": self.now + h * 3600, "end_ts": self.now + (h + 1) * 3600, "price": 2.80 if h == 0 else 0.40}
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
        self.assertTrue(SafetyValidator.entity_target_allowed("hotwater_temp_lux", "number.temporary_lux_48132"))
        self.assertTrue(
            SafetyValidator.manual_write_block_reason(
                {"operation_mode": "active", "safety": {"external_controller_active": True}}, {}
            )
        )
        self.assertTrue(
            SafetyValidator.manual_write_block_reason({"operation_mode": "active", "safety": {}}, {"alarm_active": True})
        )
        self.assertEqual(
            SafetyValidator.manual_write_block_reason({"operation_mode": "active", "safety": {}}, {}),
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
                "attributes": {"options": ["Auto", "Endast varmvatten", "12 hours"]},
            }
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

        # 1. Sommarläge forces heating off & DM override = 100.0
        cfg_sum = copy.deepcopy(DEFAULT_CONFIG)
        cfg_sum["quick_modes"]["summer_mode_enabled"] = True
        res_sum = self.engine.evaluate(cfg_sum, tel_base, forecast, prices, now_ts=float(base_hr + 600))
        self.assertTrue(res_sum["combined"]["summer_mode_active"])
        self.assertTrue(res_sum["combined"]["heating_stopped"])
        self.assertFalse(res_sum["combined"]["allow_heating"])
        self.assertEqual(res_sum["combined"]["dm_override"], 100.0)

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
                self.assertTrue(body["config"]["quick_modes"]["summer_mode_enabled"])
                self.assertTrue(body["evaluation"]["combined"]["summer_mode_active"])
                self.assertTrue(any("Sommarläge" in row["msg_sv"] for row in body["logs"]))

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


class NibePilotServerIntegrationTests(unittest.TestCase):
    def test_api_routes_discovery_vvai_reset_and_ingress(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                await app.initialize()

                raw_boot = await route_request(app, "GET", "/api/bootstrap", {}, b"")
                body_boot = json.loads(raw_boot.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                self.assertEqual(len(body_boot["evaluation"]["vv_ai"]["weekly_chart"]), 168)
                self.assertFalse(body_boot["config"]["indoor"]["enabled"])
                self.assertFalse(body_boot["config"]["price"]["enabled"])
                self.assertIsNotNone(body_boot["telemetry"]["supply_pump_speed"])
                self.assertIsNotNone(body_boot["telemetry"]["brine_pump_speed"])
                self.assertTrue(body_boot["telemetry"]["compressor_running"])
                self.assertIsNone(body_boot["telemetry"]["compressor_freq"])

                raw_disc = await route_request(app, "POST", "/api/discover", {}, b"{}")
                body_disc = json.loads(raw_disc.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                matched = body_disc["matched_entities"]
                self.assertEqual(matched["supply_pump_speed"], "sensor.nibe_gp1_supply_pump_speed_43437")
                self.assertEqual(matched["brine_pump_speed"], "sensor.nibe_gp2_brine_pump_speed_43439")
                self.assertEqual(matched["compressor_state"], "sensor.nibe_compressor_state_43427")
                self.assertEqual(matched["heat_curve_write_s1"], "number.nibe_heat_curve_s1_47007")
                self.assertEqual(matched["stop_heating_write"], "number.nibe_stop_heating_47375")
                self.assertEqual(matched["stop_additive_write"], "number.nibe_stop_additive_47376")

                raw_boost = await route_request(app, "POST", "/api/boost_hotwater", {}, b"{}")
                body_boost = json.loads(raw_boost.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                self.assertTrue(body_boost["ok"])

                raw_reset = await route_request(app, "POST", "/api/vv_ai/reset", {}, b"{}")
                body_reset = json.loads(raw_reset.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                self.assertEqual(sum(body_reset["evaluation"]["vv_ai"]["profile_168"]), 0.0)

                raw_cfg_reset = await route_request(app, "POST", "/api/config/reset", {}, b"{}")
                body_cfg_reset = json.loads(raw_cfg_reset.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                self.assertFalse(body_cfg_reset["config"]["hotwater"]["enabled"])

                norm = _normalize_ingress_path(
                    "/api/hassio_ingress/xyz987/index.html",
                    {"x-ingress-path": "/api/hassio_ingress/xyz987"},
                )
                raw_html = await route_request(app, "GET", norm, {}, b"")
                self.assertIn(b"vvAiCanvas", raw_html)
                self.assertIn(b"./js/utils.js", raw_html)

                # Read-only /api/state endpoint for browser polling
                raw_state = await route_request(app, "GET", "/api/state", {"hours": ["24"]}, b"")
                body_state = json.loads(raw_state.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                self.assertIn("history", body_state)
                self.assertIn("evaluation", body_state)

                # Modular JS static file serving
                raw_js = await route_request(app, "GET", "/js/utils.js", {}, b"")
                self.assertIn(b"escapeHtml", raw_js)

                # Payload size guard (413 Payload Too Large on >1 MB Content-Length)
                reader = asyncio.StreamReader()
                reader.feed_data(b"POST /api/config HTTP/1.1\r\nContent-Length: 5000000\r\n\r\n")
                reader.feed_eof()
                with self.assertRaises(HttpRequestError) as ctx:
                    await _read_http_request(reader)
                self.assertEqual(ctx.exception.status, 413)

        asyncio.run(_run())

    def test_state_diff_guard_targeted_ha_reads_twoway_sync_and_timezone(self) -> None:
        # 1. Explicit ZoneInfo timezone verification (UTC vs Europe/Stockholm)
        winter_utc_ts = 1_736_920_800.0  # 2025-01-15 06:00:00 UTC == 07:00 Europe/Stockholm (Wed)
        idx_utc = week_hour_index(winter_utc_ts, "UTC")
        idx_sto = week_hour_index(winter_utc_ts, "Europe/Stockholm")
        self.assertEqual(idx_sto - idx_utc, 1)

        async def _run_ha_hardening() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                app.ha.base_url = "http://supervisor/core/api"
                app.ha.token = "fake_supervisor_token"
                app.ha.mode = "supervisor"

                fake_ha_db = {
                    "sensor.nibe_bt1_40004": {"entity_id": "sensor.nibe_bt1_40004", "state": "-3.5", "attributes": {}},
                    "number.nibe_offset_s1_47011": {"entity_id": "number.nibe_offset_s1_47011", "state": "3", "attributes": {}},
                    "number.nibe_heat_curve_s1_47007": {"entity_id": "number.nibe_heat_curve_s1_47007", "state": "8", "attributes": {}},
                }
                calls = []

                async def fake_http(method: str, path: str, payload=None):
                    calls.append((method, path, payload))
                    if method == "GET" and path.startswith("/states/"):
                        eid = path.split("/states/", 1)[1]
                        if eid in fake_ha_db:
                            return fake_ha_db[eid]
                        import urllib.error
                        raise urllib.error.HTTPError(path, 404, "Not Found", {}, None)
                    if method == "POST" and path.startswith("/services/number/set_value"):
                        fake_ha_db[payload["entity_id"]]["state"] = str(payload["value"])
                        return {}
                    if method == "POST" and path.startswith("/states/"):
                        return {}
                    raise AssertionError(f"Unexpected HTTP call: {method} {path}")

                app.ha._http = fake_http  # type: ignore[method-assign]

                app.config_store.update({
                    "operation_mode": "active",
                    "entities": {
                        "outdoor_temp": "sensor.nibe_bt1_40004",
                        "curve_offset_s1": "number.nibe_offset_s1_47011",
                        "heat_curve_write_s1": "number.nibe_heat_curve_s1_47007",
                        "return_temp": "sensor.deleted_entity_40012",
                    },
                })

                # A) With ALL heating modules OFF:
                # - Targeted reads ONLY call /states/<eid> (never full /states)
                # - Physical pump values (curve=8, offset=+3) sync INTO config.pump_settings
                # - 0 writes are sent to curve_offset_s1 in background cycle!
                eval_idle = await app.run_cycle(force_write=False)
                self.assertFalse(any(p == "/states" for _, p, _ in calls))
                write_calls_idle = [c for c in calls if c[1].startswith("/services/")]
                self.assertEqual(len(write_calls_idle), 0)
                synced_cfg = app.config_store.get()
                self.assertEqual(synced_cfg["pump_settings"]["heat_curve_s1"], 8.0)
                self.assertEqual(synced_cfg["pump_settings"]["base_offset_s1"], 3.0)
                # Missing entity surfaced in Diagnostics alerts
                self.assertTrue(
                    any("deleted_entity_40012" in a["sv"] for a in eval_idle["diagnostics"]["alerts"])
                )

                # B) Enable Indoor regulation with cold room -> writes once, then 2nd cycle writes 0 times (State-Diff Guard!)
                calls.clear()
                fake_ha_db["sensor.room_s1"] = {"entity_id": "sensor.room_s1", "state": "19.5", "attributes": {}}
                app.config_store.update({
                    "indoor": {"enabled": True, "target_s1": 21.0, "gain_s1": 2.0},
                    "entities": {"indoor_temp_s1": "sensor.room_s1"},
                })
                await app.run_cycle(force_write=True)
                writes_first = [c for c in calls if c[1] == "/services/number/set_value"]
                self.assertEqual(len(writes_first), 1)

                calls.clear()
                await app.run_cycle(force_write=True)
                writes_second = [c for c in calls if c[1] == "/services/number/set_value"]
                self.assertEqual(len(writes_second), 0)

        asyncio.run(_run_ha_hardening())

    def test_auto_discover_outdoor_and_brine_no_swap(self) -> None:
        async def _run_disc() -> None:
            ha = HomeAssistantClient()
            fake_entities = [
                # Tricky entities that previously caused collisions / wrong matches:
                {"entity_id": "number.nibe_f1245_outdoor_temp_stop", "domain": "number", "friendly_name": "Stopptemperatur utomhus", "state": "17", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.nibe_f1245_bt1_average_40067", "domain": "sensor", "friendly_name": "Medelutetemperatur BT1 (40067)", "state": "2.1", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.nibe_f1245_bt12_condenser_out_40017", "domain": "sensor", "friendly_name": "Kondensor fram BT12 (40017)", "state": "38.4", "unit": "°C", "attributes": {}},
                # Real F1245 sensors (Swedish + underscore-separated BT1/BT10/BT11, no register IDs on some):
                {"entity_id": "sensor.nibe_f1245_utomhustemperatur_bt1", "domain": "sensor", "friendly_name": "Utomhustemperatur BT1", "state": "-3.2", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.nibe_f1245_bt10_koldbarare_in", "domain": "sensor", "friendly_name": "Köldbärare in BT10", "state": "3.8", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.nibe_f1245_bt11_koldbarare_ut", "domain": "sensor", "friendly_name": "Köldbärare ut BT11", "state": "0.5", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.borrhal_2_in", "domain": "sensor", "friendly_name": "Köldbärare in borrhål 2", "state": "3.1", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.borrhal_2_ut", "domain": "sensor", "friendly_name": "Köldbärare ut borrhål 2", "state": "0.2", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.eb101_ep14_alarm_condensor_out_level_41773", "domain": "sensor", "friendly_name": "EB101-EP14 Alarm condensor out level", "state": "65", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.alarm_45001", "domain": "sensor", "friendly_name": "Alarm", "state": "0", "unit": "", "attributes": {}},
            ]

            async def fake_list():
                return fake_entities

            ha.list_entities = fake_list  # type: ignore[method-assign]
            res = await ha.auto_discover()
            m = res["matched_entities"]
            self.assertEqual(m.get("outdoor_temp"), "sensor.nibe_f1245_utomhustemperatur_bt1")
            self.assertEqual(m.get("brine_in"), "sensor.nibe_f1245_bt10_koldbarare_in")
            self.assertEqual(m.get("brine_out"), "sensor.nibe_f1245_bt11_koldbarare_ut")
            self.assertEqual(m.get("brine_in_2"), "sensor.borrhal_2_in")
            self.assertEqual(m.get("brine_out_2"), "sensor.borrhal_2_ut")
            self.assertEqual(m.get("alarm_number"), "sensor.alarm_45001")
            fake_entities.extend([
                {"entity_id": "sensor.nibe_bt50_room_temp_s1_40033", "domain": "sensor", "friendly_name": "BT50 Room temp S1", "state": "21.0", "unit": "°C", "attributes": {}},
                {"entity_id": "switch.use_room_sensor_s1_47394", "domain": "switch", "friendly_name": "Use room sensor S1", "state": "on", "unit": "", "attributes": {}},
                {"entity_id": "number.room_sensor_factor_s1_47402", "domain": "number", "friendly_name": "Room sensor factor S1", "state": "2.0", "unit": "", "attributes": {}},
                {"entity_id": "switch.use_room_sensor_s2_47393", "domain": "switch", "friendly_name": "Use room sensor S2", "state": "off", "unit": "", "attributes": {}},
            ])
            res_room = await ha.auto_discover()
            room = res_room["matched_entities"]
            self.assertEqual(room.get("room_sensor_use_s1"), "switch.use_room_sensor_s1_47394")
            self.assertEqual(room.get("room_sensor_factor_s1"), "number.room_sensor_factor_s1_47402")
            self.assertEqual(room.get("room_sensor_use_s2"), "switch.use_room_sensor_s2_47393")
            self.assertNotEqual(room.get("room_sensor_use_s1"), "sensor.nibe_bt50_room_temp_s1_40033")
            self.assertEqual(len({m["outdoor_temp"], m["brine_in"], m["brine_out"], m["alarm_number"]}), 4)

            # Verify diagnostics emits a danger alert with the actual alarm entity when alarm_active is True
            ev = ControlEngine(seed_demo=False).evaluate(
                copy.deepcopy(DEFAULT_CONFIG),
                {"alarm_entity": "sensor.alarm_45001", "alarm_active": True, "alarm_code": 45, "alarm_text": "Larmkod 45"},
                [],
                [],
            )
            self.assertTrue(
                any(
                    a.get("level") == "danger"
                    and "sensor.alarm_45001" in a.get("sv", "")
                    and "Larmkod 45" in a.get("sv", "")
                    for a in ev["diagnostics"]["alerts"]
                )
            )
            self.assertTrue(ev["combined"]["alarm_paused"])

        asyncio.run(_run_disc())

    def test_failsafe_watchdog_hysteresis_smoothing_and_expired_prices(self) -> None:
        eng = ControlEngine(seed_demo=False)
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["pump_settings"]["base_offset_s1"] = 0.0
        cfg["indoor"]["enabled"] = True
        cfg["indoor"]["target_s1"] = 21.0
        cfg["indoor"]["gain_s1"] = 2.0

        # 1. 15-minute indoor smoothing dampens a brief single-sample draft
        t0 = 1_760_000_000.0
        for i in range(4):
            eng.evaluate(cfg, {"indoor_temp_s1": 21.0}, [], [], now_ts=t0 + i * 60.0)
        # Brief 1-min door-open drop to 20.0 -> rolling mean is (4*21 + 20)/5 = 20.8 (within 0.2 deadband -> 0.0!)
        res_draft = eng.evaluate(cfg, {"indoor_temp_s1": 20.0}, [], [], now_ts=t0 + 240.0)
        self.assertEqual(res_draft["indoor"]["offset_s1"], 0.0)

        # 2. Improved hysteresis: when smart target returns to base_s1 (0.0), release immediately from +1.0!
        cfg_hyst = copy.deepcopy(DEFAULT_CONFIG)
        cfg_hyst["pump_settings"]["base_offset_s1"] = 0.0
        cfg_hyst["indoor"]["enabled"] = True
        cfg_hyst["indoor"]["target_s1"] = 21.0
        res_ret = ControlEngine(seed_demo=False).evaluate(
            cfg_hyst,
            {"indoor_temp_s1": 21.0, "current_offset_s1": 1.0},
            [],
            [],
            now_ts=t0,
        )
        self.assertEqual(res_ret["combined"]["offset_s1"], 0.0)

        # 3. Expired electricity price slots (>1h old) safely revert to 0.0
        cfg_pr = copy.deepcopy(DEFAULT_CONFIG)
        cfg_pr["price"]["enabled"] = True
        old_slots = [
            {"start_ts": t0 - 20000.0, "end_ts": t0 - 16400.0, "price": 0.20},
            {"start_ts": t0 - 16400.0, "end_ts": t0 - 12800.0, "price": 2.50},
        ]
        res_exp = ControlEngine(seed_demo=False).evaluate(cfg_pr, {}, [], old_slots, now_ts=t0)
        self.assertEqual(res_exp["price"]["offset"], 0.0)
        self.assertIn("Utgångna", res_exp["price"]["reason_sv"])

        # 4. Stale sensor watchdog + restore_safe_defaults via fake HA
        async def _run_failsafe() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://fake-ha/api"
            ha.token = "tok"
            ha.mode = "supervisor"
            writes: list[tuple[str, dict]] = []
            old_iso = "2020-01-01T00:00:00+00:00"
            fake_db = {
                "sensor.room_stale": {"entity_id": "sensor.room_stale", "state": "18.0", "last_updated": old_iso, "attributes": {}},
                "number.offset_s1": {"entity_id": "number.offset_s1", "state": "-3.0", "attributes": {}},
                "number.period_hw": {"entity_id": "number.period_hw", "state": "0.0", "attributes": {}},
                "select.hw_mode": {"entity_id": "select.hw_mode", "state": "economy", "attributes": {"options": ["economy", "normal", "luxury"]}},
                "switch.allow_heat": {"entity_id": "switch.allow_heat", "state": "off", "attributes": {}},
            }

            async def fake_http(method: str, path: str, payload=None):
                if method == "GET" and path.startswith("/states/"):
                    return fake_db[path[len("/states/"):]]
                writes.append((path, payload or {}))
                return {}

            ha._http = fake_http  # type: ignore[method-assign]
            cfg_fs = copy.deepcopy(DEFAULT_CONFIG)
            cfg_fs["pump_settings"]["base_offset_s1"] = 1.0
            cfg_fs["entities"].update({
                "indoor_temp_s1": "sensor.room_stale",
                "curve_offset_s1": "number.offset_s1",
                "hotwater_period": "number.period_hw",
                "hotwater_demand_mode": "select.hw_mode",
                "allow_heating_switch": "switch.allow_heat",
            })

            tel, _ = await ha.read_telemetry(cfg_fs)
            self.assertIsNone(tel["indoor_temp_s1"])
            self.assertTrue(len(tel.get("_stale_entities", [])) == 1)

            restored = await ha.restore_safe_defaults(cfg_fs)
            targets = {a["target"]: a["value"] for a in restored}
            self.assertEqual(targets.get("number.offset_s1"), "1.0")
            self.assertEqual(targets.get("number.period_hw"), "20.0")
            self.assertEqual(targets.get("select.hw_mode"), "normal")
            self.assertEqual(targets.get("switch.allow_heat"), "on")

        asyncio.run(_run_failsafe())

    def test_grid_tariff_and_peak_shaving_effektvakt(self) -> None:
        # Fixed Wednesday 2026-01-14 12:00 UTC (13:00 Europe/Stockholm -> weekday daytime)
        t_wed_13 = 1_768_392_000.0
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["location"]["time_zone"] = "Europe/Stockholm"
        cfg["price"]["enabled"] = True
        cfg["price"]["grid_tariff_enabled"] = True
        cfg["price"]["grid_high_fee_sek_kwh"] = 0.60
        cfg["price"]["grid_high_start_hour"] = 6
        cfg["price"]["grid_high_end_hour"] = 22
        cfg["price"]["grid_high_weekdays_only"] = True

        # Flat spot price 1.00 across 24h -> grid tariff makes daytime 1.60 and night 1.00!
        slots = [
            {"start_ts": t_wed_13 + (h - 13) * 3600.0, "end_ts": t_wed_13 + (h - 12) * 3600.0, "price": 1.00}
            for h in range(24)
        ]
        eng = ControlEngine(seed_demo=False)
        res_gt = eng.evaluate(cfg, {}, [], slots, now_ts=t_wed_13)
        self.assertAlmostEqual(res_gt["price"]["current_price"], 1.60, places=2)
        self.assertGreater(res_gt["price"]["spread"], 0.5)

        # Peak Shaving (Effektvakt): house load 7.4 kW >= cap 6.0 kW during daytime -> cuts curve & pauses HW!
        cfg["price"]["peak_shaving_enabled"] = True
        cfg["price"]["peak_limit_kw"] = 6.0
        cfg["price"]["peak_curve_drop_k"] = 2.0
        cfg["price"]["peak_start_hour"] = 7
        cfg["price"]["peak_end_hour"] = 21
        cfg["price"]["peak_pause_hw"] = True
        cfg["hotwater"]["enabled"] = True
        res_pk = eng.evaluate(
            cfg,
            {"house_power_kw": 7.4, "hotwater_top": 49.0},
            [],
            slots,
            now_ts=t_wed_13,
        )
        self.assertTrue(res_pk["combined"]["peak_shaving_active"])
        self.assertLessEqual(res_pk["combined"]["offset_s1"], -2.0)
        self.assertTrue(res_pk["hotwater"]["block_hw"])
        self.assertEqual(res_pk["hotwater"]["demand_mode"], "blocked")

    def test_advisor_house_profile_savings_and_temp_scale(self) -> None:
        from backend.engine.advisor import evaluate_advisor

        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["house_profile"] = {
            "energy_class": "B",
            "thermal_mass": "heavy",
            "floors": "2",
            "emitter_sizing": "older_rad",
            "heated_area_m2": 160,
            "compressor_kw": 1.8,
            "extra_room_1_label": "Övervåning",
            "extra_room_2_label": "Källare",
        }
        cfg["pump_settings"]["heat_curve_s1"] = 8.0
        tel = {
            "heat_curve_s1": 8.0,
            "outdoor_temp": 2.0,
            "indoor_temp_s1": 21.5,
            "extra_room_1": 19.2,  # 2.3 C spread -> triggers room_balance tip
            "supply_pump_speed": 40.0,  # 40% in standby on 2-floor house -> triggers gp1_standby tip
            "compressor_running": False,
        }
        hist = [
            {"price": 0.90, "compressor_freq": 50.0, "priority_mode": "heating", "outdoor_temp": 2.0},
            {"price": 1.00, "compressor_freq": 50.0, "priority_mode": "heating", "outdoor_temp": 2.0},
            {"price": 1.10, "compressor_freq": 50.0, "priority_mode": "heating", "outdoor_temp": 2.0},
            {"price": 2.10, "compressor_freq": 0.0, "priority_mode": "off", "outdoor_temp": 2.0},
            {"price": 2.20, "compressor_freq": 0.0, "priority_mode": "off", "outdoor_temp": 2.0},
            {"price": 2.30, "compressor_freq": 0.0, "priority_mode": "off", "outdoor_temp": 2.0},
        ]
        stats = {
            "total_hours": 24.0,
            "heating_hours": 9.0,
            "hotwater_hours": 1.0,
            "compressor_starts": 14,
            "avg_vb_delta_t": 6.5,
            "avg_kb_delta_t": 3.2,
            "aux_heater_kwh": 0.0,
        }
        adv = evaluate_advisor(cfg, tel, {"price": {"avg_price": 1.60}}, hist, stats)
        self.assertEqual(adv["recommended_curve_min"], 7)
        self.assertEqual(adv["recommended_curve_max"], 8)
        self.assertGreater(adv["energy"]["saved_pct"], 25.0)
        self.assertEqual(len(adv["temp_scale"]["rows"]), 5)
        card_ids = {c["id"] for c in adv["cards"]}
        self.assertIn("gp1_standby", card_ids)
        self.assertIn("room_balance", card_ids)
        self.assertIn("curve_manual", card_ids)

    def test_p0_safety_validator_single_writer_sentinel_and_intelligent_compressor_advisor(self) -> None:
        from backend.engine.advisor import evaluate_advisor
        from backend.engine.safety_validator import SafetyValidator
        from backend.ha_client import validate_temperature

        # 1. Data quality filter rejects -3276.8 sentinel & out-of-range temperatures
        self.assertIsNone(validate_temperature(-3276.8))
        self.assertIsNone(validate_temperature("-3276.8"))
        self.assertIsNone(validate_temperature("unavailable"))
        self.assertIsNone(validate_temperature(-99.0))
        self.assertIsNone(validate_temperature(150.0))
        self.assertEqual(validate_temperature("21.4"), 21.4)

        # 2. Central SafetyValidator: simulation never writes, single-writer blocks, alarm blocks, step clamp works
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["operation_mode"] = "simulation"
        ok_sim, _, _, _ = SafetyValidator.validate_cycle_writes(cfg, {}, {"combined": {"offset_s1": 2.0}}, 1000.0, 0.0)
        self.assertFalse(ok_sim)

        cfg["operation_mode"] = "active"
        cfg["safety"]["external_controller_active"] = True
        ok_sw, r_sw, _, _ = SafetyValidator.validate_cycle_writes(cfg, {}, {"combined": {"offset_s1": 2.0}}, 1000.0, 0.0)
        self.assertFalse(ok_sw)
        self.assertIn("Single-writer", r_sw)

        cfg["safety"]["external_controller_active"] = False
        ok_al, _, _, _ = SafetyValidator.validate_cycle_writes(
            cfg, {"alarm_active": True, "alarm_code": 45}, {"combined": {"offset_s1": 2.0}}, 1000.0, 0.0
        )
        self.assertFalse(ok_al)

        cfg["safety"]["max_offset_change_per_write"] = 1.0
        cfg["entities"]["curve_offset_s1"] = "number.offset_s1"
        ok_cl, _, _, ov = SafetyValidator.validate_cycle_writes(
            cfg,
            {"current_offset_s1": 0.0},
            {"combined": {"auto_heating_enabled": True, "offset_s1": 3.0}},
            1000.0,
            0.0,
            force_write=True,
        )
        self.assertTrue(ok_cl)
        self.assertEqual(ov.get("offset_s1"), 1.0)

        ok_missing, reason_missing, _, _ = SafetyValidator.validate_cycle_writes(
            cfg, {}, {"combined": {"auto_heating_enabled": True, "offset_s1": 3.0}}, 1000.0, 0.0, force_write=True
        )
        self.assertFalse(ok_missing)
        self.assertIn("kan inte läsa", reason_missing)
        ok_hw_only, _, _, _ = SafetyValidator.validate_cycle_writes(
            cfg, {}, {"combined": {"auto_heating_enabled": False, "offset_s1": 3.0}}, 1000.0, 0.0, force_write=True
        )
        self.assertTrue(ok_hw_only)
        ok_room, _, _, _ = SafetyValidator.validate_cycle_writes(
            cfg,
            {},
            {"combined": {"auto_heating_enabled": True, "offset_s1": 3.0, "curve_blocked_zones": [1]}},
            1000.0,
            0.0,
            force_write=True,
        )
        self.assertTrue(ok_room)

        ok_unknown, _, _, _ = SafetyValidator.validate_cycle_writes(
            cfg, {"alarm_unknown": True, "current_offset_s1": 0.0}, {"combined": {"offset_s1": 0.5}}, 1000.0, 0.0, force_write=True
        )
        self.assertFalse(ok_unknown)
        self.assertTrue(SafetyValidator.manual_write_block_reason(cfg, {"alarm_unknown": True}))
        self.assertEqual(_listen_host("external", None), "127.0.0.1")
        self.assertEqual(_listen_host("external", "0.0.0.0"), "0.0.0.0")
        self.assertEqual(_listen_host("demo_simulator", None), "127.0.0.1")
        self.assertEqual(_listen_host("demo_simulator", "0.0.0.0"), "127.0.0.1")
        self.assertEqual(_listen_host("demo_simulator", "localhost"), "localhost")
        self.assertEqual(_listen_host("supervisor", None), "0.0.0.0")

        smooth = ControlEngine(seed_demo=False)
        same_ts = 1_760_000_000.0
        smooth._smooth_indoor(1, 20.0, same_ts - 600)
        self.assertEqual(smooth._smooth_indoor(1, 21.0, same_ts), 20.5)
        self.assertEqual(smooth._smooth_indoor(1, 21.0, same_ts), 20.5)
        self.assertEqual(len(smooth._indoor_history[1]), 2)

        async def _partial_restore() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://ha/api"
            ha.token = "tok"
            live = copy.deepcopy(DEFAULT_CONFIG)
            live["entities"]["curve_offset_s1"] = "number.offset_s1"
            live["entities"]["hotwater_period"] = "number.period_hw"
            live["pump_backup_snapshot"] = {"base_offset_s1": 1.0, "hotwater_period": 14.0}

            async def flaky(method, path, payload=None):
                if payload and payload.get("entity_id") == "number.offset_s1":
                    raise RuntimeError("offset write failed")
                return {}

            ha._last_states_cache["number.offset_s1"] = {"entity_id": "number.offset_s1", "state": "0.0", "attributes": {}}
            ha._last_states_cache["number.period_hw"] = {"entity_id": "number.period_hw", "state": "0.0", "attributes": {}}
            ha._http = flaky  # type: ignore[method-assign]
            restored = await ha.restore_safe_defaults(live)
            targets = [item.get("target") for item in restored]
            self.assertNotIn("number.offset_s1", targets)
            self.assertIn("number.period_hw", targets)
            self.assertTrue(any(item.get("target") == "number.offset_s1" for item in ha.restore_failures))

        asyncio.run(_partial_restore())

        # 3. GM reset (+100) must NOT fire during hot water priority
        cfg_dm = copy.deepcopy(DEFAULT_CONFIG)
        cfg_dm["indoor"]["enabled"] = True
        cfg_dm["indoor"]["dm_reset_enabled"] = True
        cfg_dm["indoor"]["target_s1"] = 21.0
        res_hw_dm = ControlEngine(seed_demo=False).evaluate(
            cfg_dm, {"indoor_temp_s1": 23.0, "degree_minutes": -120.0, "priority_mode": "HOT WATER"}, [], []
        )
        self.assertIsNone(res_hw_dm["indoor"]["dm_override"])

        # 4. Intelligent compressor advisor: 20 starts with 28 min median & 0 short cycles -> GOOD (NOT warning!)
        adv_good = evaluate_advisor(
            copy.deepcopy(DEFAULT_CONFIG),
            {"dm_start_heating": -90.0},
            {"price": {"avg_price": 1.40}},
            [],
            {
                "total_hours_24h": 24.0,
                "heating_starts_24h": 20,
                "hotwater_starts_24h": 3,
                "heating_hours_24h": 9.3,
                "hotwater_hours_24h": 1.0,
                "median_heating_cycle_min": 28.0,
                "short_cycles_24h": 0,
            },
        )
        cpr_card = next(c for c in adv_good["cards"] if c["id"] == "compressor_starts")
        self.assertEqual(cpr_card["level"], "ok")
        self.assertIn("-90 GM", cpr_card["body_sv"])

        # 5. Missing Start-GM (47206) blocks GM-change recommendation even on short cycles
        adv_short = evaluate_advisor(
            copy.deepcopy(DEFAULT_CONFIG),
            {"dm_start_heating": None},
            {"price": {"avg_price": 1.40}},
            [],
            {
                "total_hours_24h": 24.0,
                "heating_starts_24h": 35,
                "hotwater_starts_24h": 2,
                "heating_hours_24h": 4.5,
                "hotwater_hours_24h": 0.5,
                "median_heating_cycle_min": 8.0,
                "short_cycles_24h": 12,
            },
        )
        cpr_warn = next(c for c in adv_short["cards"] if c["id"] == "compressor_starts")
        self.assertEqual(cpr_warn["level"], "warn")
        self.assertIn("inte kopplad", cpr_warn["body_sv"])

        # 6. HistoryStore separates heating vs HW cycles and excludes HW from heating-only ΔT
        import time as _t
        with tempfile.TemporaryDirectory() as tmpdir:
            hs = HistoryStore(data_dir=tmpdir)
            base_t = _t.time() - 3600
            with hs._connect() as conn:
                # 15-min heating cycle (ΔT = 6.0 K)
                for m in range(15):
                    conn.execute(
                        "INSERT INTO telemetry (ts, supply_temp_s1, return_temp, compressor_freq, priority_mode, cpr_start) VALUES (?,?,?,?,?,?)",
                        (base_t + m * 60, 38.0, 32.0, 50.0, "HEAT", 1 if m == 0 else 0),
                    )
                # 5-min idle
                for m in range(15, 20):
                    conn.execute(
                        "INSERT INTO telemetry (ts, supply_temp_s1, return_temp, compressor_freq, priority_mode, cpr_start) VALUES (?,?,?,?,?,?)",
                        (base_t + m * 60, 32.0, 31.0, 0.0, "OFF", 0),
                    )
                # 10-min hot water cycle (ΔT = 14.0 K -> MUST be excluded from heating ΔT!)
                for m in range(20, 30):
                    conn.execute(
                        "INSERT INTO telemetry (ts, supply_temp_s1, return_temp, compressor_freq, priority_mode, cpr_start) VALUES (?,?,?,?,?,?)",
                        (base_t + m * 60, 55.0, 41.0, 50.0, "HOT WATER", 1 if m == 20 else 0),
                    )
            st = hs.get_runtime_stats_24h()
            self.assertEqual(st["heating_starts_24h"], 1)
            self.assertEqual(st["hotwater_starts_24h"], 1)
            self.assertEqual(st["median_vb_dt"], 6.0)
            self.assertEqual(st["short_cycles_24h"], 0)

    def test_custom_fixed_and_hybrid_price_thresholds(self) -> None:
        t0 = 1_768_392_000.0
        # Flat 3.10 SEK/kWh all day -> Trading sees 0 spread, but Fixed mode MUST classify VERY_EXPENSIVE!
        flat_high = [{"start_ts": t0 + h * 3600.0, "end_ts": t0 + (h + 1) * 3600.0, "price": 3.10} for h in range(12)]
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["price"]["enabled"] = True
        cfg["price"]["pricing_mode"] = "fixed"
        cfg["price"]["fixed_very_expensive_sek"] = 2.80
        res_hi = ControlEngine(seed_demo=False).evaluate(cfg, {}, [], flat_high, now_ts=t0 + 600.0)
        self.assertEqual(res_hi["price"]["heat_level"], "VERY_EXPENSIVE")
        self.assertLess(res_hi["price"]["offset"], -1.5)

        # Flat 0.20 SEK/kWh -> Fixed mode classifies VERY_CHEAP!
        flat_low = [{"start_ts": t0 + h * 3600.0, "end_ts": t0 + (h + 1) * 3600.0, "price": 0.20} for h in range(12)]
        cfg["price"]["fixed_very_cheap_sek"] = 0.30
        res_lo = ControlEngine(seed_demo=False).evaluate(cfg, {}, [], flat_low, now_ts=t0 + 600.0)
        self.assertEqual(res_lo["price"]["heat_level"], "VERY_CHEAP")
        self.assertGreater(res_lo["price"]["offset"], 1.5)

    def test_code_review_fixes_early_peak_smoothed_dm_s2_bounds_token_mask_and_reset_failsafe(self) -> None:
        from backend.engine.safety_validator import SafetyValidator
        from backend.main import TOKEN_MASK, _sanitize_config_for_client

        t0 = 1_768_392_000.0
        # 1. Early peak BEFORE a cheaper valley MUST be classified as EXPENSIVE / VERY_EXPENSIVE
        early_peak_slots = [
            {"start_ts": t0, "end_ts": t0 + 3600, "price": 2.60},
            {"start_ts": t0 + 3600, "end_ts": t0 + 7200, "price": 2.40},
            {"start_ts": t0 + 7200, "end_ts": t0 + 10800, "price": 0.40},
            {"start_ts": t0 + 10800, "end_ts": t0 + 14400, "price": 0.35},
        ]
        lvls = classify_price_levels(early_peak_slots, window_hours=6.0, min_spread_sek=0.25)
        self.assertIn(lvls[0], ("EXPENSIVE", "VERY_EXPENSIVE"))
        self.assertIn(lvls[3], ("CHEAP", "VERY_CHEAP"))

        # 2. GM brake/reset uses 15-min smoothed indoor temp AND respects min_write_interval_min
        eng = ControlEngine(seed_demo=False)
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["indoor"]["enabled"] = True
        cfg["indoor"]["dm_reset_enabled"] = True
        cfg["indoor"]["target_s1"] = 21.0
        for i in range(4):
            eng.evaluate(cfg, {"indoor_temp_s1": 21.0, "degree_minutes": -150.0}, [], [], now_ts=t0 + i * 60.0)
        # Single brief spike to 22.0 -> smoothed mean = 21.2 (< 21.8 stop threshold -> NO dm_reset!)
        res_sp = eng.evaluate(cfg, {"indoor_temp_s1": 22.0, "degree_minutes": -150.0}, [], [], now_ts=t0 + 240.0)
        self.assertIsNone(res_sp["indoor"]["dm_override"])

        cfg_act = copy.deepcopy(DEFAULT_CONFIG)
        cfg_act["operation_mode"] = "active"
        cfg_act["safety"]["min_write_interval_min"] = 10
        ok_dm_rate, _, _, _ = SafetyValidator.validate_cycle_writes(
            cfg_act, {}, {"combined": {"dm_override": 100.0}}, now_ts=t0 + 120.0, last_write_ts=t0, force_write=False
        )
        self.assertFalse(ok_dm_rate)

        # 3. S2-S4 respect min/max_total_offset, peak shaving & max_offset_change_per_write
        cfg_s2 = copy.deepcopy(DEFAULT_CONFIG)
        cfg_s2["pump_profile"]["climate_systems"] = 2
        cfg_s2["safety"]["min_total_offset"] = -3.0
        cfg_s2["safety"]["max_total_offset"] = 3.0
        cfg_s2["safety"]["max_offset_change_per_write"] = 1.0
        cfg_s2["price"]["enabled"] = True
        cfg_s2["price"]["peak_shaving_enabled"] = True
        cfg_s2["price"]["peak_limit_kw"] = 6.0
        cfg_s2["price"]["peak_curve_drop_k"] = 2.0
        cfg_s2["price"]["peak_start_hour"] = 0
        cfg_s2["price"]["peak_end_hour"] = 24
        res_s2 = ControlEngine(seed_demo=False).evaluate(
            cfg_s2, {"house_power_kw": 8.0, "current_offset_s2": 0.0}, [], [], now_ts=t0
        )
        self.assertLessEqual(res_s2["combined"]["offset_s2"], -2.0)
        cfg_s2["operation_mode"] = "active"
        cfg_s2["entities"]["curve_offset_s2"] = "number.offset_s2"
        ok_s2, _, _, ov_s2 = SafetyValidator.validate_cycle_writes(
            cfg_s2, {"current_offset_s1": 0.0, "current_offset_s2": 0.0}, res_s2, now_ts=t0, last_write_ts=0.0, force_write=True
        )
        self.assertTrue(ok_s2)
        self.assertEqual(ov_s2.get("offset_s2"), -1.0)

        # 4. Tibber token is masked in API config responses
        cfg_tok = copy.deepcopy(DEFAULT_CONFIG)
        cfg_tok["price"]["tibber_api_token"] = "secret-tibber-token-123"
        sanitized = _sanitize_config_for_client(cfg_tok)
        self.assertEqual(sanitized["price"]["tibber_api_token"], TOKEN_MASK)
        self.assertEqual(cfg_tok["price"]["tibber_api_token"], "secret-tibber-token-123")

    def test_connection_type_nibegw_vs_myuplink_discovery_and_cloud_rate_limit(self) -> None:
        from backend.engine.safety_validator import SafetyValidator
        from backend.ha_client import HomeAssistantClient

        ha = HomeAssistantClient()
        mixed_entities = [
            {"entity_id": "sensor.nibe_bt1_outdoor_40004", "friendly_name": "Nibe BT1 Outdoor 40004"},
            {"entity_id": "number.nibe_offset_s1_47011", "friendly_name": "Nibe Offset S1 47011"},
            {"entity_id": "number.nibe_rmu_s1_10060", "friendly_name": "Nibe RMU S1 10060"},
            {"entity_id": "sensor.myuplink_f1245_outdoor_temperature_bt1", "friendly_name": "myUplink Outdoor temperature BT1"},
            {"entity_id": "number.myuplink_f1245_offset_climate_system_1", "friendly_name": "myUplink Offset climate system 1"},
            {"entity_id": "select.myuplink_f1245_hot_water_demand", "friendly_name": "myUplink Hot water demand"},
        ]

        async def _fake_list():
            return mixed_entities

        ha.list_entities = _fake_list  # type: ignore[method-assign]

        disc_gw = asyncio.run(ha.auto_discover(connection_type="nibegw"))
        self.assertEqual(disc_gw["detected_connection"], "nibegw")
        self.assertEqual(disc_gw["matched_entities"].get("outdoor_temp"), "sensor.nibe_bt1_outdoor_40004")
        self.assertEqual(disc_gw["matched_entities"].get("curve_offset_s1"), "number.nibe_offset_s1_47011")
        self.assertEqual(disc_gw["matched_entities"].get("rmu40_sensor_s1"), "number.nibe_rmu_s1_10060")

        disc_up = asyncio.run(ha.auto_discover(connection_type="myuplink"))
        self.assertEqual(disc_up["detected_connection"], "myuplink")
        self.assertEqual(disc_up["matched_entities"].get("outdoor_temp"), "sensor.myuplink_f1245_outdoor_temperature_bt1")
        self.assertEqual(disc_up["matched_entities"].get("curve_offset_s1"), "number.myuplink_f1245_offset_climate_system_1")
        self.assertEqual(disc_up["matched_entities"].get("hotwater_demand_mode"), "select.myuplink_f1245_hot_water_demand")
        self.assertNotIn("rmu40_sensor_s1", disc_up["matched_entities"])

        # myUplink cloud mode enforces >= 15 min write interval even when user configured 10 min
        t0 = 1_768_400_000.0
        cfg_up = copy.deepcopy(DEFAULT_CONFIG)
        cfg_up["operation_mode"] = "active"
        cfg_up["pump_profile"]["connection_type"] = "myuplink"
        cfg_up["safety"]["min_write_interval_min"] = 10
        ok_12m, r_sv, r_en, _ = SafetyValidator.validate_cycle_writes(
            cfg_up, {}, {"combined": {}}, now_ts=t0 + 12 * 60.0, last_write_ts=t0, force_write=False
        )
        self.assertFalse(ok_12m)
        self.assertIn("myUplink", r_sv)
        self.assertIn("myUplink", r_en)

        ok_16m, _, _, _ = SafetyValidator.validate_cycle_writes(
            cfg_up, {}, {"combined": {}}, now_ts=t0 + 16 * 60.0, last_write_ts=t0, force_write=False
        )
        self.assertTrue(ok_16m)

    def test_myuplink_real_parameter_names_skip_cooling_and_find_dm_write(self) -> None:
        from backend.ha_client import HomeAssistantClient

        ha = HomeAssistantClient()
        # Names as myUplink publishes them. Device id does not contain "myuplink".
        # Sorted the way Home Assistant lists entities.
        entities = [
            {"entity_id": "number.nibe_f1245_current_value", "friendly_name": "current value", "unit": "DM"},
            {"entity_id": "number.nibe_f1245_heating_curve", "friendly_name": "heating curve", "unit": ""},
            {"entity_id": "number.nibe_f1245_heating_offset_climate_system_1", "friendly_name": "Heating offset climate system 1", "unit": ""},
            {"entity_id": "number.nibe_f1245_start_compressor", "friendly_name": "start compressor", "unit": "DM"},
            {"entity_id": "number.nibe_f1245_stop_heating", "friendly_name": "stop heating", "unit": "°C"},
            {"entity_id": "select.nibe_f1245_comfort_mode", "friendly_name": "comfort mode", "unit": ""},
            {"entity_id": "sensor.nibe_f1245_calculated_cooling_supply_climate_system_1", "friendly_name": "Calculated cooling supply climate system 1", "unit": "°C"},
            {"entity_id": "sensor.nibe_f1245_calculated_supply_climate_system_1", "friendly_name": "Calculated supply climate system 1", "unit": "°C"},
            {"entity_id": "sensor.nibe_f1245_current_outd_temp_bt1", "friendly_name": "Current outd temp (BT1)", "unit": "°C"},
            {"entity_id": "sensor.nibe_f1245_degree_minutes", "friendly_name": "Degree minutes", "unit": "DM"},
            {"entity_id": "sensor.nibe_f1245_heating_including_int_add_heat", "friendly_name": "Heating, including int. add. heat", "unit": "kWh"},
            {"entity_id": "sensor.nibe_f1245_status_compressor_eb101", "friendly_name": "Status compressor (EB101)", "unit": ""},
            {"entity_id": "sensor.nibe_f1245_supply_line_bt2", "friendly_name": "Supply line (BT2)", "unit": "°C"},
            {"entity_id": "sensor.nibe_f1245_supply_line_bt61", "friendly_name": "Supply line (BT61)", "unit": "°C"},
            {"entity_id": "switch.nibe_f1245_allow_heating", "friendly_name": "Allow heating", "unit": ""},
        ]

        async def _fake_list():
            return entities

        ha.list_entities = _fake_list  # type: ignore[method-assign]
        matched = asyncio.run(ha.auto_discover(connection_type="myuplink"))["matched_entities"]
        self.assertEqual(matched.get("calc_supply_s1"), "sensor.nibe_f1245_calculated_supply_climate_system_1")
        self.assertEqual(matched.get("supply_temp_s1"), "sensor.nibe_f1245_supply_line_bt2")
        self.assertEqual(matched.get("degree_minutes_write"), "number.nibe_f1245_current_value")
        self.assertEqual(matched.get("degree_minutes"), "sensor.nibe_f1245_degree_minutes")
        self.assertEqual(matched.get("compressor_state"), "sensor.nibe_f1245_status_compressor_eb101")
        self.assertEqual(matched.get("curve_offset_s1"), "number.nibe_f1245_heating_offset_climate_system_1")
        self.assertEqual(matched.get("heat_curve_write_s1"), "number.nibe_f1245_heating_curve")
        self.assertEqual(matched.get("allow_heating_switch"), "switch.nibe_f1245_allow_heating")
        self.assertNotEqual(matched.get("heater_power"), "sensor.nibe_f1245_heating_including_int_add_heat")
        self.assertNotIn("rmu40_sensor_s1", matched)

    def test_automatic_pump_backup_snapshot_and_exact_restore(self) -> None:
        from backend.ha_client import HomeAssistantClient
        from backend.main import NibePilotApp, route_request

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                fake_states = {
                    "number.offset_s1": {"entity_id": "number.offset_s1", "state": "2.0"},
                    "number.curve_s1": {"entity_id": "number.curve_s1", "state": "8.0"},
                    "select.hw_mode": {"entity_id": "select.hw_mode", "state": "economy", "attributes": {"options": ["economy", "normal", "lux"]}},
                    "number.period_hw": {"entity_id": "number.period_hw", "state": "14.0"},
                    "switch.allow_heat": {"entity_id": "switch.allow_heat", "state": "on"},
                }
                writes = []

                async def _fake_fetch(eid: str):
                    return eid, fake_states.get(eid), None if eid in fake_states else "not_found"

                async def _fake_set_num(eid: str, val: float):
                    writes.append((eid, float(val)))
                    return True

                async def _fake_sel_opt(eid: str, opt: str):
                    writes.append((eid, str(opt)))
                    return True

                async def _fake_trig(eid: str, on_val: bool):
                    writes.append((eid, "on" if on_val else "off"))
                    return True

                app.ha._fetch_single_entity = _fake_fetch  # type: ignore[method-assign]
                app.ha._set_number_if_changed = _fake_set_num  # type: ignore[method-assign]
                app.ha._select_option_fuzzy_if_changed = _fake_sel_opt  # type: ignore[method-assign]
                app.ha._trigger_entity_if_changed = _fake_trig  # type: ignore[method-assign]
                orig_prop = HomeAssistantClient.is_connected_to_ha
                type(app.ha).is_connected_to_ha = property(lambda self: True)

                try:
                    app.config_store.update({
                        "entities": {
                            "curve_offset_s1": "number.offset_s1",
                            "heat_curve_write_s1": "number.curve_s1",
                            "hotwater_demand_mode": "select.hw_mode",
                            "hotwater_period": "number.period_hw",
                            "allow_heating_switch": "switch.allow_heat",
                        }
                    })

                    # 1. Switching to Active Control automatically captures original pump backup snapshot
                    raw_resp = await route_request(app, "POST", "/api/mode", {}, json.dumps({"operation_mode": "active"}).encode("utf-8"))
                    body = json.loads(raw_resp.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                    snap = body["config"]["pump_backup_snapshot"]
                    self.assertTrue(snap.get("captured_at"))
                    self.assertEqual(snap.get("base_offset_s1"), 2.0)
                    self.assertEqual(snap.get("heat_curve_s1"), 8.0)
                    self.assertEqual(snap.get("hotwater_demand_mode"), "economy")
                    self.assertEqual(snap.get("hotwater_period"), 14.0)

                    # 2. Restoring via POST /api/backup/restore writes back EXACT original values (economy & 14.0, NOT normal/20.0)
                    writes.clear()
                    raw_rest = await route_request(app, "POST", "/api/backup/restore", {}, b"{}")
                    rest_body = json.loads(raw_rest.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                    self.assertTrue(rest_body["ok"])
                    self.assertEqual(rest_body["config"]["operation_mode"], "simulation")
                    write_dict = dict(writes)
                    self.assertEqual(write_dict.get("number.offset_s1"), 2.0)
                    self.assertEqual(write_dict.get("number.curve_s1"), 8.0)
                    self.assertEqual(write_dict.get("select.hw_mode"), "economy")
                    self.assertEqual(write_dict.get("number.period_hw"), 14.0)
                    self.assertEqual(write_dict.get("switch.allow_heat"), "on")
                finally:
                    type(app.ha).is_connected_to_ha = orig_prop

        asyncio.run(_run())

    def test_backup_skips_failed_reads_and_matches_swedish_options(self) -> None:
        from backend.ha_client import HomeAssistantClient
        from backend.main import NibePilotApp, route_request

        async def _partial_restore() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://fake-ha/api"
            ha.token = "tok"
            ha.mode = "supervisor"
            fake_db = {
                "number.offset_s1": {"entity_id": "number.offset_s1", "state": "4.0", "attributes": {}},
                "select.hw_mode": {
                    "entity_id": "select.hw_mode",
                    "state": "Lyx",
                    "attributes": {"options": ["Ekonomi", "Normal", "Lyx"]},
                },
            }

            async def fake_http(method: str, path: str, payload=None):
                if method == "GET" and path.startswith("/states/"):
                    return fake_db[path[len("/states/"):]]
                return {}

            ha._http = fake_http  # type: ignore[method-assign]
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["entities"].update({
                "curve_offset_s1": "number.offset_s1",
                "hotwater_demand_mode": "select.hw_mode",
                "hotwater_period": "number.period_hw",
            })
            cfg["pump_backup_snapshot"] = {
                "captured_at": "2026-01-01T00:00:00+00:00",
                "source": "home_assistant",
                "base_offset_s1": 2.0,
                "hotwater_demand_mode": "Ekonomi",
            }
            restored = await ha.restore_safe_defaults(cfg)
            targets = {a["target"]: a["value"] for a in restored}
            self.assertEqual(targets.get("number.offset_s1"), "2.0")
            self.assertEqual(targets.get("select.hw_mode"), "Ekonomi")
            self.assertNotIn("number.period_hw", targets)

        async def _hollow_then_fill() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                ready = {"ok": False}
                states = {
                    "number.offset_s1": {"entity_id": "number.offset_s1", "state": "2.0"},
                    "select.hw_mode": {
                        "entity_id": "select.hw_mode",
                        "state": "Ekonomi",
                        "attributes": {"options": ["Ekonomi", "Normal", "Lyx"]},
                    },
                }

                async def _fake_fetch(eid: str):
                    if not ready["ok"]:
                        return eid, {"entity_id": eid, "state": "unavailable"}, None
                    return eid, states.get(eid), None

                async def _noop(*_a, **_k):
                    return False

                app.ha._fetch_single_entity = _fake_fetch  # type: ignore[method-assign]
                app.ha._set_number_if_changed = _noop  # type: ignore[method-assign]
                app.ha._select_option_fuzzy_if_changed = _noop  # type: ignore[method-assign]
                app.ha._trigger_entity_if_changed = _noop  # type: ignore[method-assign]
                orig_prop = HomeAssistantClient.is_connected_to_ha
                type(app.ha).is_connected_to_ha = property(lambda self: True)
                try:
                    app.config_store.update({
                        "entities": {
                            "curve_offset_s1": "number.offset_s1",
                            "hotwater_demand_mode": "select.hw_mode",
                        }
                    })
                    raw = await route_request(app, "POST", "/api/mode", {}, json.dumps({"operation_mode": "active"}).encode())
                    body = json.loads(raw.split(b"\r\n\r\n", 1)[1].decode())
                    self.assertFalse(body["config"]["pump_backup_snapshot"].get("captured_at"))

                    await route_request(app, "POST", "/api/mode", {}, json.dumps({"operation_mode": "simulation"}).encode())
                    ready["ok"] = True
                    raw2 = await route_request(app, "POST", "/api/mode", {}, json.dumps({"operation_mode": "active"}).encode())
                    body2 = json.loads(raw2.split(b"\r\n\r\n", 1)[1].decode())
                    snap = body2["config"]["pump_backup_snapshot"]
                    self.assertEqual(snap.get("base_offset_s1"), 2.0)
                    self.assertEqual(snap.get("hotwater_demand_mode"), "Ekonomi")
                finally:
                    type(app.ha).is_connected_to_ha = orig_prop

        asyncio.run(_partial_restore())
        asyncio.run(_hollow_then_fill())

    def test_long_term_daily_history_rollup_boreholes_and_csv_export(self) -> None:
        import time
        from backend.history_store import HistoryStore
        from backend.main import NibePilotApp, route_request

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                hs: HistoryStore = app.history_store
                # Verify fresh demo instance seeded 30+ days of daily history automatically
                self.assertGreaterEqual(len(hs.get_daily_history(days=365)["days"]), 30)

                # Reset tables for deterministic multi-day rollup + 7d retention verification
                with hs._conn_ctx() as conn:
                    conn.execute("DELETE FROM telemetry")
                    conn.execute("DELETE FROM daily_summary")

                now = time.time()
                day_9_ago = now - 9 * 86400.0
                today_ts = now - 600.0

                # Insert raw telemetry across 2 days: 9 days ago (beyond 7d retention) & today
                with hs._conn_ctx() as conn:
                    conn.executemany(
                        """
                        INSERT OR REPLACE INTO telemetry (
                            ts, outdoor_temp, indoor_temp_s1, supply_temp_s1, calc_supply_s1, return_temp,
                            brine_in, brine_out, brine_in_2, brine_out_2, hotwater_top, degree_minutes, compressor_freq,
                            heater_power, priority_mode, offset_s1, price, cpr_start
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            (day_9_ago, -6.0, 21.0, 38.0, 37.5, 32.0, 3.4, 0.2, 2.8, -0.3, 50.0, -180.0, 50.0, 0.0, "heating", 0.0, 0.45, 1),
                            (day_9_ago + 1800.0, -6.2, 21.1, 39.0, 38.0, 33.0, 3.0, -0.2, 2.4, -0.7, 50.2, -140.0, 50.0, 1.5, "heating", 0.0, 0.55, 0),
                            (today_ts, 1.0, 21.2, 34.0, 34.0, 28.5, 4.1, 0.9, 3.6, 0.5, 51.0, -110.0, 50.0, 0.0, "heating", 0.0, 0.80, 1),
                            (today_ts + 300.0, 1.2, 21.2, 33.5, 33.8, 28.5, 4.3, 1.1, 3.8, 0.7, 51.2, -90.0, 0.0, 0.0, "standby", 0.0, 2.10, 0),
                        ],
                    )

                # Roll up all days, then trigger 7-day prune via record_sample
                hs.rollup_daily_summaries(days_back=0)
                hs._last_sample_ts = 0.0
                hs.record_sample(
                    {
                        "outdoor_temp": 1.3,
                        "indoor_temp_s1": 21.2,
                        "supply_temp_s1": 34.0,
                        "return_temp": 28.5,
                        "brine_in": 4.2,
                        "brine_out": 1.0,
                        "brine_in_2": 3.7,
                        "brine_out_2": 0.6,
                        "compressor_freq": 50.0,
                        "compressor_running": True,
                        "priority_mode": "heating",
                    },
                    {"combined": {"offset_s1": 0.0}, "price": {"current_price": 0.75}},
                    min_interval_sec=0.0,
                )

                # Verify 9-day-old raw telemetry was pruned, while daily_summary preserved BOTH days
                raw_recent = hs.get_history(hours=168)
                self.assertTrue(all(r["ts"] >= now - 7 * 86400.0 for r in raw_recent))

                daily = hs.get_daily_history(days=365)
                days_list = daily["days"]
                self.assertGreaterEqual(len(days_list), 2)
                old_day = days_list[0]
                self.assertEqual(old_day["brine_in_min"], 3.0)
                self.assertEqual(old_day["brine_in_2_min"], 2.4)
                self.assertEqual(old_day["kb_dt_avg"], 3.2)
                self.assertEqual(old_day["vb_dt_avg"], 6.0)
                self.assertGreater(old_day["heating_hours"], 0.4)
                self.assertEqual(old_day["compressor_starts"], 1)
                self.assertEqual(old_day["price_run_avg"], 0.5)

                # Verify HTTP routes for daily JSON + daily CSV + telemetry CSV
                raw_json = await route_request(app, "GET", "/api/history/daily", {"days": ["365"]}, b"")
                hdr_j, body_j = raw_json.split(b"\r\n\r\n", 1)
                self.assertIn(b"200 OK", hdr_j)
                parsed = json.loads(body_j.decode("utf-8"))
                self.assertGreaterEqual(parsed["summary"]["total_days"], 2)
                self.assertEqual(parsed["summary"]["min_brine_in"], 3.0)

                raw_dcsv = await route_request(app, "GET", "/api/export/daily.csv", {"days": ["365"]}, b"")
                hdr_d, body_d = raw_dcsv.split(b"\r\n\r\n", 1)
                self.assertIn(b"200 OK", hdr_d)
                self.assertIn(b"Content-Disposition: attachment; filename=\"nibepilot_daily_history.csv\"", hdr_d)
                text_d = body_d.decode("utf-8")
                self.assertTrue(text_d.startswith("\ufeffday,samples,"))
                self.assertIn("brine_in_2_min", text_d)

                raw_tcsv = await route_request(app, "GET", "/api/export/telemetry.csv", {"hours": ["168"]}, b"")
                hdr_t, body_t = raw_tcsv.split(b"\r\n\r\n", 1)
                self.assertIn(b"200 OK", hdr_t)
                self.assertIn(b"Content-Disposition: attachment; filename=\"nibepilot_telemetry_7d.csv\"", hdr_t)
                self.assertTrue(body_t.decode("utf-8").startswith("\ufefftime_iso,outdoor_temp,"))

        asyncio.run(_run())

    def test_s_series_and_myuplink_alarm_and_sensor_discovery(self) -> None:
        from backend.ha_client import HomeAssistantClient

        async def _run() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://mock-ha"
            ha.token = "mock-token"

            # 1. S1256 with unrelated HA alarm sensors (state 688), S-series registers, and cooling degree minutes
            s1256_entities = [
                {"entity_id": "sensor.home_alarm_code", "domain": "sensor", "friendly_name": "Home Alarm Code", "state": "688", "unit": "", "attributes": {}},
                {"entity_id": "sensor.smoke_alarm", "domain": "sensor", "friendly_name": "Smoke Alarm", "state": "688", "unit": "", "attributes": {}},
                {"entity_id": "sensor.nibe_s1256_alarm_action_lower_room_temp", "domain": "sensor", "friendly_name": "Nibe S1256 Alarm action, lower room temp", "state": "0", "unit": "", "attributes": {}},
                {"entity_id": "sensor.nibe_s1256_alarm_delay", "domain": "sensor", "friendly_name": "Nibe S1256 Alarm delay", "state": "688", "unit": "s", "attributes": {}},
                {"entity_id": "sensor.nibe_s1256_high_brine_in_alarm_temp", "domain": "sensor", "friendly_name": "Nibe S1256 High brine in alarm", "state": "30", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.nibe_s1256_outdoor_30001", "domain": "sensor", "friendly_name": "S1256 Outdoor (30001)", "state": "-2.0", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.nibe_s1256_supply_30005", "domain": "sensor", "friendly_name": "S1256 Supply (30005)", "state": "35.0", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.nibe_s1256_return_30007", "domain": "sensor", "friendly_name": "S1256 Return (30007)", "state": "29.0", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.nibe_s1256_hw_top_30008", "domain": "sensor", "friendly_name": "S1256 HW Top (30008)", "state": "52.0", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.nibe_s1256_hw_charge_30009", "domain": "sensor", "friendly_name": "S1256 HW Charging (30009)", "state": "49.0", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.nibe_s1256_brine_in_30010", "domain": "sensor", "friendly_name": "S1256 Brine in (30010)", "state": "3.5", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.nibe_s1256_brine_out_30011", "domain": "sensor", "friendly_name": "S1256 Brine out (30011)", "state": "0.4", "unit": "°C", "attributes": {}},
                {"entity_id": "sensor.nibe_s1256_priority_31029", "domain": "sensor", "friendly_name": "S1256 Priority (31029)", "state": "heating", "unit": "", "attributes": {}},
                {"entity_id": "sensor.nibe_s1256_degree_minutes_cooling", "domain": "sensor", "friendly_name": "Nibe S1256 Degree minutes cooling", "state": "0", "unit": "DM", "attributes": {}},
                {"entity_id": "sensor.nibe_s1256_degree_minutes", "domain": "sensor", "friendly_name": "Nibe S1256 Degree minutes", "state": "-120", "unit": "DM", "attributes": {}},
            ]

            async def fake_list_1():
                return s1256_entities

            ha.list_entities = fake_list_1  # type: ignore[method-assign]
            res1 = await ha.auto_discover()
            m1 = res1["matched_entities"]
            self.assertNotIn("alarm_number", m1)
            self.assertEqual(m1.get("outdoor_temp"), "sensor.nibe_s1256_outdoor_30001")
            self.assertEqual(m1.get("supply_temp_s1"), "sensor.nibe_s1256_supply_30005")
            self.assertEqual(m1.get("return_temp"), "sensor.nibe_s1256_return_30007")
            self.assertEqual(m1.get("hotwater_top"), "sensor.nibe_s1256_hw_top_30008")
            self.assertEqual(m1.get("hotwater_charging"), "sensor.nibe_s1256_hw_charge_30009")
            self.assertEqual(m1.get("brine_in"), "sensor.nibe_s1256_brine_in_30010")
            self.assertEqual(m1.get("brine_out"), "sensor.nibe_s1256_brine_out_30011")
            self.assertEqual(m1.get("priority_mode"), "sensor.nibe_s1256_priority_31029")
            self.assertEqual(m1.get("degree_minutes"), "sensor.nibe_s1256_degree_minutes")

            # 2. S1256 Modbus with register 31976
            s1256_entities.append(
                {"entity_id": "sensor.nibe_s1256_alarm_number_31976", "domain": "sensor", "friendly_name": "Nibe S1256 Alarm number (31976)", "state": "0", "unit": "", "attributes": {}}
            )
            res2 = await ha.auto_discover()
            self.assertEqual(res2["matched_entities"].get("alarm_number"), "sensor.nibe_s1256_alarm_number_31976")

            # 3. S1256 myUplink with binary_sensor.*_alarm
            myuplink_entities = [
                {"entity_id": "sensor.home_alarm_code", "domain": "sensor", "friendly_name": "Home Alarm Code", "state": "688", "unit": "", "attributes": {}},
                {"entity_id": "binary_sensor.s1256_alarm", "domain": "binary_sensor", "friendly_name": "Nibe S1256 Alarm", "state": "off", "unit": "", "attributes": {}},
            ]

            async def fake_list_3():
                return myuplink_entities

            ha.list_entities = fake_list_3  # type: ignore[method-assign]
            res3 = await ha.auto_discover(connection_type="myuplink")
            self.assertEqual(res3["matched_entities"].get("alarm_number"), "binary_sensor.s1256_alarm")

            # 4. read_telemetry() handles binary_sensor off & on correctly (on -> "Aktivt larm", not "Larmkod 1")
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["entities"]["alarm_number"] = "binary_sensor.s1256_alarm"

            alarm_state = "off"

            async def fake_fetch(eid: str):
                return eid, {"entity_id": eid, "state": alarm_state, "attributes": {}}, None

            ha._fetch_single_entity = fake_fetch  # type: ignore[method-assign]
            tel_off, _ = await ha.read_telemetry(cfg)
            self.assertFalse(tel_off["alarm_active"])
            self.assertEqual(tel_off["alarm_entity"], "binary_sensor.s1256_alarm")

            alarm_state = "on"
            tel_on, _ = await ha.read_telemetry(cfg)
            self.assertTrue(tel_on["alarm_active"])
            self.assertEqual(tel_on["alarm_entity"], "binary_sensor.s1256_alarm")
            self.assertEqual(tel_on["alarm_text"], "Aktivt larm")

            # 5. ControlEngine.evaluate() reports actual alarm_entity and does not hardcode 45001
            ev = ControlEngine(seed_demo=False).evaluate(copy.deepcopy(DEFAULT_CONFIG), tel_on, [], [])
            danger_alerts = [a for a in ev["diagnostics"]["alerts"] if a.get("level") == "danger"]
            self.assertEqual(len(danger_alerts), 1)
            self.assertIn("binary_sensor.s1256_alarm", danger_alerts[0]["sv"])
            self.assertNotIn("45001", danger_alerts[0]["sv"])
            self.assertIn("binary_sensor.s1256_alarm", ev["combined"]["reason_sv"])

        asyncio.run(_run())

    def test_pump_model_catalog_config_migration_and_series_isolation(self) -> None:
        from backend.ha_client import HomeAssistantClient
        from backend.main import NibePilotApp, route_request
        from backend.pump_models import (
            PUMP_MODELS,
            export_catalog_for_client,
            get_model_spec,
            infer_model_id,
            infer_pump_series,
        )

        # 1. Catalog completeness and helper accuracy
        ids = {m["id"] for m in PUMP_MODELS}
        for expected in (
            "f1245", "f1145", "f1255", "f1155", "f1345", "f1355",
            "s1255", "s1155", "s1256", "s1156",
            "f370", "f470", "f730", "f750", "s735",
            "f2040_vvm", "f2050_vvm", "f2120_vvm", "f_smo", "f2050_vvm_s", "s2125_vvm_s", "smo_s40", "custom",
        ):
            self.assertIn(expected, ids)

        self.assertEqual(infer_model_id("Nibe S1256-8"), "s1256")
        self.assertEqual(infer_model_id("Nibe SMO S40"), "smo_s40")
        self.assertEqual(infer_model_id("Nibe F2050 + SMO S40"), "smo_s40")
        self.assertEqual(infer_model_id("Nibe F2050 + VVM S325"), "f2050_vvm_s")
        self.assertEqual(infer_model_id("Nibe F2050 + VVM S320"), "f2050_vvm_s")
        self.assertEqual(infer_model_id("Nibe F2050 + S325"), "f2050_vvm_s")
        self.assertEqual(infer_pump_series("f2050_vvm_s"), "s_series")
        self.assertEqual(infer_model_id("Nibe F2050 + VVM 320"), "f2050_vvm")
        self.assertEqual(infer_pump_series("f2050_vvm"), "f_series")
        self.assertEqual(infer_pump_series(model_name="Nibe F2050 + VVM 320"), "f_series")
        self.assertEqual(infer_model_id("Nibe F2050 + SMO 40"), "f_smo")
        self.assertEqual(infer_model_id("Nibe F2050"), "custom")
        self.assertEqual(infer_pump_series(model_name="Nibe F2050"), "auto")
        self.assertEqual(infer_model_id("Nibe VVM S320"), "s2125_vvm_s")
        self.assertEqual(infer_model_id("Nibe SMO 40"), "f_smo")
        self.assertEqual(infer_model_id("Nibe F750"), "f750")
        self.assertEqual(infer_model_id("Okänd maskin"), "custom")
        self.assertEqual(infer_pump_series("s735"), "s_series")
        self.assertEqual(infer_pump_series("f1245"), "f_series")
        self.assertEqual(get_model_spec("f1355")["dual_compressor"], True)

        cat = export_catalog_for_client()
        self.assertIn("f_series", cat["registers"])
        self.assertIn("s_series", cat["registers"])
        self.assertEqual(cat["registers"]["s_series"]["curve_offset_s1"], "40030")
        self.assertEqual(cat["registers"]["f_series"]["curve_offset_s1"], "47011")

        # 2. Legacy config migration infers model_id and pump_series cleanly
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "config.json"
            cfg_path.write_text(
                json.dumps({
                    "pump_profile": {
                        "model_name": "Nibe S1256",
                        "pump_type": "ground",
                        "compressor_type": "inverter",
                    }
                }),
                encoding="utf-8",
            )
            cs = ConfigStore(data_dir=tmpdir)
            prof = cs.get()["pump_profile"]
            self.assertEqual(prof["model_id"], "s1256")
            self.assertEqual(prof["pump_series"], "s_series")

        # 3. Series-isolated discovery prevents F/S register collisions (40018, 40026, 40030, 40056, 30020/30021)
        async def _run() -> None:
            ha = HomeAssistantClient()
            mixed_fs_entities = [
                {"entity_id": "sensor.nibe_40004", "friendly_name": "Nibe BT1 40004", "unit": "°C"},
                {"entity_id": "sensor.nibe_30001", "friendly_name": "Nibe S BT1 30001", "unit": "°C"},
                {"entity_id": "sensor.nibe_40018", "friendly_name": "Nibe BT14 Hot gas 40018", "unit": "°C"},
                {"entity_id": "sensor.nibe_s_40018", "friendly_name": "Nibe S Degree minutes 40018", "unit": "DM"},
                {"entity_id": "number.nibe_40018", "friendly_name": "Nibe S Degree minutes write 40018", "unit": "DM"},
                {"entity_id": "sensor.nibe_40026", "friendly_name": "Nibe F Extract air 40026", "unit": "°C"},
                {"entity_id": "number.nibe_40026", "friendly_name": "Nibe S Heating curve 40026", "unit": ""},
                {"entity_id": "sensor.nibe_30020", "friendly_name": "Nibe S735 Exhaust BT20 30020", "unit": "°C"},
                {"entity_id": "sensor.nibe_30021", "friendly_name": "Nibe S735 Extract BT21 30021", "unit": "°C"},
                {"entity_id": "number.nibe_47011", "friendly_name": "Nibe F Curve offset 47011", "unit": ""},
                {"entity_id": "number.nibe_40030", "friendly_name": "Nibe S Curve offset 40030", "unit": ""},
                {"entity_id": "select.nibe_47041", "friendly_name": "Nibe F Hot water demand 47041", "unit": ""},
                {"entity_id": "select.nibe_40056", "friendly_name": "Nibe S Hot water demand 40056", "unit": ""},
                {"entity_id": "select.nibe_32134", "friendly_name": "Nibe S735 Fan GQ2 32134", "unit": ""},
                {"entity_id": "number.nibe_rmu_10060", "friendly_name": "Nibe RMU40 S1 10060", "unit": "°C"},
                {"entity_id": "sensor.nibe_43005", "friendly_name": "Nibe F Degree minutes 43005", "unit": "DM"},
                {"entity_id": "sensor.nibe_45001", "friendly_name": "Nibe F Alarm 45001", "unit": ""},
                {"entity_id": "sensor.nibe_31976", "friendly_name": "Nibe S Alarm 31976", "unit": ""},
            ]

            async def _fake_list():
                return mixed_fs_entities

            ha.list_entities = _fake_list  # type: ignore[method-assign]

            disc_f = await ha.auto_discover(connection_type="nibegw", pump_series="f_series", model_id="f1245")
            mf = disc_f["matched_entities"]
            self.assertEqual(disc_f["detected_series"], "f_series")
            self.assertEqual(mf.get("outdoor_temp"), "sensor.nibe_40004")
            self.assertEqual(mf.get("curve_offset_s1"), "number.nibe_47011")
            self.assertEqual(mf.get("degree_minutes"), "sensor.nibe_43005")
            self.assertEqual(mf.get("alarm_number"), "sensor.nibe_45001")
            self.assertEqual(mf.get("extract_temp"), "sensor.nibe_40026")
            self.assertEqual(mf.get("rmu40_sensor_s1"), "number.nibe_rmu_10060")

            disc_s = await ha.auto_discover(connection_type="nibegw", pump_series="s_series", model_id="s1256")
            ms = disc_s["matched_entities"]
            self.assertEqual(disc_s["detected_series"], "s_series")
            self.assertEqual(ms.get("outdoor_temp"), "sensor.nibe_30001")
            self.assertEqual(ms.get("curve_offset_s1"), "number.nibe_40030")
            self.assertEqual(ms.get("heat_curve_write_s1"), "number.nibe_40026")
            self.assertEqual(ms.get("hotwater_demand_mode"), "select.nibe_40056")
            self.assertEqual(ms.get("alarm_number"), "sensor.nibe_31976")
            self.assertNotIn("rmu40_sensor_s1", ms)

            disc_s735 = await ha.auto_discover(connection_type="nibegw", pump_series="s_series", model_id="s735")
            ms7 = disc_s735["matched_entities"]
            self.assertEqual(ms7.get("exhaust_temp"), "sensor.nibe_30020")
            self.assertEqual(ms7.get("extract_temp"), "sensor.nibe_30021")
            self.assertEqual(ms7.get("fan_speed_mode"), "select.nibe_32134")

            # 4. Swedish S-series hot-water select synonyms (Liten / Medel / Stor / 3 timmar)
            ha.base_url = "http://mock-ha"
            ha.token = "mock-token"
            chosen_opts = []
            ha._last_states_cache["select.s1256_hw_mode"] = {
                "entity_id": "select.s1256_hw_mode",
                "state": "Medel",
                "attributes": {"options": ["Liten", "Medel", "Stor"]},
            }
            ha._last_states_cache["select.s1256_more_hw"] = {
                "entity_id": "select.s1256_more_hw",
                "state": "Av",
                "attributes": {"options": ["Av", "3 timmar", "6 timmar"]},
            }

            async def fake_http(method: str, path: str, payload: Any = None):
                if path == "/services/select/select_option":
                    chosen_opts.append((payload["entity_id"], payload["option"]))
                    ha._last_states_cache[payload["entity_id"]]["state"] = payload["option"]
                return {}

            ha._http = fake_http  # type: ignore[method-assign]
            self.assertTrue(await ha._select_option_fuzzy_if_changed("select.s1256_hw_mode", "luxury"))
            self.assertTrue(await ha._select_option_fuzzy_if_changed("select.s1256_hw_mode", "economy"))
            self.assertTrue(await ha._select_option_fuzzy_if_changed("select.s1256_more_hw", "one_time"))
            self.assertEqual(
                chosen_opts,
                [
                    ("select.s1256_hw_mode", "Stor"),
                    ("select.s1256_hw_mode", "Liten"),
                    ("select.s1256_more_hw", "3 timmar"),
                ],
            )

            # 5. HTTP routes: /api/bootstrap exposes pump_models & /api/discover respects model_id/pump_series
            with tempfile.TemporaryDirectory() as tmp2:
                app = NibePilotApp(data_dir=tmp2)
                app.ha = ha
                await app.initialize()
                raw_boot = await route_request(app, "GET", "/api/bootstrap", {}, b"")
                _, body_b = raw_boot.split(b"\r\n\r\n", 1)
                boot_json = json.loads(body_b.decode("utf-8"))
                self.assertIn("pump_models", boot_json)
                self.assertGreaterEqual(len(boot_json["pump_models"]["models"]), 20)

                raw_disc = await route_request(
                    app,
                    "POST",
                    "/api/discover",
                    {},
                    json.dumps({"connection_type": "nibegw", "model_id": "s1256", "pump_series": "s_series"}).encode("utf-8"),
                )
                _, body_d = raw_disc.split(b"\r\n\r\n", 1)
                disc_json = json.loads(body_d.decode("utf-8"))
                self.assertEqual(disc_json["detected_series"], "s_series")
                self.assertEqual(disc_json["matched_entities"].get("curve_offset_s1"), "number.nibe_40030")

        asyncio.run(_run())

    def test_erik_s1256_myuplink_alarm_calc_supply_and_acknowledgement(self) -> None:
        from backend.engine.safety_validator import SafetyValidator
        from backend.ha_client import HomeAssistantClient
        from backend.main import NibePilotApp, route_request

        async def _run() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://mock-ha"
            ha.token = "mock-token"

            erik_entities = [
                {
                    "entity_id": "sensor.123456_nibe_s1256_18_cu_em_3x400v_alarm_number",
                    "domain": "sensor",
                    "friendly_name": "NIBE S1256-18 CU EM 3x400V Alarm number",
                    "state": "688",
                    "unit": "",
                    "attributes": {},
                },
                {
                    "entity_id": "binary_sensor.123456_nibe_s1256_18_cu_em_3x400v_alarm",
                    "domain": "binary_sensor",
                    "friendly_name": "NIBE S1256-18 CU EM 3x400V Alarm",
                    "state": "off",
                    "unit": "",
                    "attributes": {},
                },
                {
                    "entity_id": "sensor.123456_nibe_s1256_18_cu_em_3x400v_maximum_allowable_calculated_supply",
                    "domain": "sensor",
                    "friendly_name": "NIBE S1256-18 CU EM 3x400V Maximum allowable calculated supply",
                    "state": "60",
                    "unit": "°C",
                    "attributes": {},
                },
                {
                    "entity_id": "sensor.123456_nibe_s1256_18_cu_em_3x400v_calculated_supply_climate_system_1",
                    "domain": "sensor",
                    "friendly_name": "NIBE S1256-18 CU EM 3x400V Calculated supply climate system 1",
                    "state": "34.5",
                    "unit": "°C",
                    "attributes": {},
                },
            ]

            async def _fake_list():
                return erik_entities

            ha.list_entities = _fake_list  # type: ignore[method-assign]

            # Both auto and myuplink modes must pick binary_sensor.*_alarm & calculated_supply_climate_system_1
            for conn in ("auto", "myuplink"):
                disc = await ha.auto_discover(connection_type=conn, pump_series="s_series", model_id="s1256")
                matched = disc["matched_entities"]
                self.assertEqual(matched.get("alarm_number"), "binary_sensor.123456_nibe_s1256_18_cu_em_3x400v_alarm")
                self.assertEqual(
                    matched.get("calc_supply_s1"),
                    "sensor.123456_nibe_s1256_18_cu_em_3x400v_calculated_supply_climate_system_1",
                )

            # End-to-end per-code alarm acknowledgement test
            alarm_val = "688"

            async def _fake_fetch(eid: str):
                if eid == "sensor.123456_nibe_s1256_18_cu_em_3x400v_alarm_number":
                    return eid, {"entity_id": eid, "state": alarm_val, "attributes": {}}, None
                return eid, None, "not_found"

            ha._fetch_single_entity = _fake_fetch  # type: ignore[method-assign]

            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                app.ha = ha
                app.config_store.update({
                    "operation_mode": "active",
                    "entities": {"alarm_number": "sensor.123456_nibe_s1256_18_cu_em_3x400v_alarm_number"},
                })
                await app.run_cycle(force_write=False)

                # Initially 688 triggers safety stop and can be acknowledged
                self.assertTrue(app.latest_telemetry["alarm_active"])
                self.assertTrue(app.latest_telemetry["alarm_can_acknowledge"])
                self.assertFalse(app.latest_telemetry["alarm_acknowledged"])
                ok0, _, _, _ = SafetyValidator.validate_cycle_writes(
                    app.config_store.get(), app.latest_telemetry, app.latest_evaluation, now_ts=1000.0, last_write_ts=0.0
                )
                self.assertFalse(ok0)

                # Generic binary "on" alarm cannot be acknowledged via API or config
                raw_bin_ack = await route_request(
                    app, "POST", "/api/alarm/acknowledge", {}, json.dumps({"code": "on"}).encode("utf-8")
                )
                self.assertIn(b"400 Bad Request", raw_bin_ack.split(b"\r\n\r\n", 1)[0])

                # Mismatched code ("51" while "688" is active) must be rejected and NOT stored!
                raw_wrong_ack = await route_request(
                    app, "POST", "/api/alarm/acknowledge", {}, json.dumps({"code": "51"}).encode("utf-8")
                )
                self.assertIn(b"400 Bad Request", raw_wrong_ack.split(b"\r\n\r\n", 1)[0])
                self.assertEqual(app.config_store.get()["safety"]["acknowledged_alarm_codes"], [])

                # Acknowledge code 688 -> unblocked and emits info alert
                raw_ack = await route_request(
                    app, "POST", "/api/alarm/acknowledge", {}, json.dumps({"code": "688"}).encode("utf-8")
                )
                _, body_ack = raw_ack.split(b"\r\n\r\n", 1)
                ack_json = json.loads(body_ack.decode("utf-8"))
                self.assertTrue(ack_json["ok"])
                self.assertFalse(ack_json["telemetry"]["alarm_active"])
                self.assertTrue(ack_json["telemetry"]["alarm_acknowledged"])
                self.assertTrue(
                    any(a.get("level") == "info" and "688" in a.get("sv", "") for a in ack_json["evaluation"]["diagnostics"]["alerts"])
                )
                ok1, _, _, _ = SafetyValidator.validate_cycle_writes(
                    app.config_store.get(), ack_json["telemetry"], ack_json["evaluation"], now_ts=1000.0, last_write_ts=0.0
                )
                self.assertTrue(ok1)

                # Different alarm code ("51") immediately blocks again!
                alarm_val = "51"
                await app.run_cycle(force_write=False)
                self.assertTrue(app.latest_telemetry["alarm_active"])
                self.assertFalse(app.latest_telemetry["alarm_acknowledged"])
                ok2, _, _, _ = SafetyValidator.validate_cycle_writes(
                    app.config_store.get(), app.latest_telemetry, app.latest_evaluation, now_ts=1000.0, last_write_ts=0.0
                )
                self.assertFalse(ok2)

                # When alarm returns to OK ("0"), acknowledgement auto-clears & acknowledging inactive alarm is rejected
                alarm_val = "0"
                await app.run_cycle(force_write=False)
                self.assertFalse(app.latest_telemetry["alarm_active"])
                self.assertEqual(app.config_store.get()["safety"]["acknowledged_alarm_codes"], [])
                raw_inactive_ack = await route_request(
                    app, "POST", "/api/alarm/acknowledge", {}, json.dumps({"code": "688"}).encode("utf-8")
                )
                self.assertIn(b"400 Bad Request", raw_inactive_ack.split(b"\r\n\r\n", 1)[0])

                alarm_val = "688"
                await app.run_cycle(force_write=False)
                self.assertTrue(app.latest_telemetry["alarm_active"])
                self.assertFalse(app.latest_telemetry["alarm_acknowledged"])

                # Binary sensor alarm cannot be acknowledged even if acknowledged_alarm_codes contains "on"
                app_bin_cfg = app.config_store.update({
                    "entities": {"alarm_number": "binary_sensor.123456_nibe_s1256_18_cu_em_3x400v_alarm"},
                    "safety": {"acknowledged_alarm_codes": ["on", "Aktivt larm"]},
                })

                async def _fake_fetch_bin(eid: str):
                    if eid == "binary_sensor.123456_nibe_s1256_18_cu_em_3x400v_alarm":
                        return eid, {"entity_id": eid, "state": "on", "attributes": {}}, None
                    return eid, None, "not_found"

                ha._fetch_single_entity = _fake_fetch_bin  # type: ignore[method-assign]
                tel_bin, _ = await ha.read_telemetry(app_bin_cfg)
                self.assertTrue(tel_bin["alarm_active"])
                self.assertFalse(tel_bin["alarm_acknowledged"])
                self.assertFalse(tel_bin["alarm_can_acknowledge"])
                raw_bin_ent = await route_request(
                    app, "POST", "/api/alarm/acknowledge", {}, json.dumps({"code": "688"}).encode("utf-8")
                )
                self.assertIn(b"400 Bad Request", raw_bin_ent.split(b"\r\n\r\n", 1)[0])

        asyncio.run(_run())

    def test_dual_power_meters_shelly_pump_and_house_pulse(self) -> None:
        import time
        from backend.engine.advisor import evaluate_advisor
        from backend.ha_client import HomeAssistantClient
        from backend.history_store import HistoryStore

        async def _run() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://mock-ha"
            ha.token = "mock-token"

            entities = [
                {"entity_id": "sensor.tibber_pulse_power", "domain": "sensor", "friendly_name": "Tibber Pulse Power", "state": "-1500", "unit": "W", "attributes": {"unit_of_measurement": "W"}},
                {"entity_id": "sensor.shelly_3em_nibe_total_active_energy", "domain": "sensor", "friendly_name": "Shelly Nibe Total Energy", "state": "1234", "unit": "kWh", "attributes": {"unit_of_measurement": "kWh"}},
                {"entity_id": "sensor.shelly_3em_nibe_total_active_power", "domain": "sensor", "friendly_name": "Shelly Nibe Active Power", "state": "1850", "unit": "W", "attributes": {"unit_of_measurement": "W"}},
                {"entity_id": "sensor.nibe_heater_power_43084", "domain": "sensor", "friendly_name": "Int el add Power 43084", "state": "0", "unit": "kW", "attributes": {"unit_of_measurement": "kW"}},
            ]

            async def _fake_list():
                return entities

            ha.list_entities = _fake_list  # type: ignore[method-assign]
            disc = await ha.auto_discover()
            m = disc["matched_entities"]
            self.assertEqual(m.get("house_power_sensor"), "sensor.tibber_pulse_power")
            self.assertEqual(m.get("pump_power_sensor"), "sensor.shelly_3em_nibe_total_active_power")
            self.assertEqual(m.get("heater_power"), "sensor.nibe_heater_power_43084")

            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["entities"]["house_power_sensor"] = "sensor.tibber_pulse_power"
            cfg["entities"]["pump_power_sensor"] = "sensor.shelly_3em_nibe_total_active_power"

            async def _fake_fetch(eid: str):
                if eid == "sensor.tibber_pulse_power":
                    return eid, {"entity_id": eid, "state": "-1500", "attributes": {"unit_of_measurement": "W"}}, None
                if eid == "sensor.shelly_3em_nibe_total_active_power":
                    return eid, {"entity_id": eid, "state": "1850", "attributes": {"unit_of_measurement": "W"}}, None
                return eid, None, "not_found"

            ha._fetch_single_entity = _fake_fetch  # type: ignore[method-assign]
            tel, _ = await ha.read_telemetry(cfg)
            self.assertEqual(tel["house_power_kw"], -1.5)
            self.assertEqual(tel["pump_power_kw"], 1.85)

            # Solar surplus anti-ping-pong latch with dual meters
            eng = ControlEngine(seed_demo=False)
            cfg_sol = copy.deepcopy(DEFAULT_CONFIG)
            cfg_sol["solar"]["enabled"] = True
            cfg_sol["solar"]["start_w"] = 1000
            cfg_sol["solar"]["release_w"] = 300
            cfg_sol["solar"]["hold_on_min"] = 10
            cfg_sol["solar"]["hold_off_min"] = 10

            t0 = 1_768_500_000.0
            ev0 = eng.evaluate(cfg_sol, {"outdoor_temp": 8.0, "house_power_kw": -1.5, "pump_power_kw": 0.06}, [], [], now_ts=t0)
            self.assertFalse(ev0["solar"]["active"])
            ev1 = eng.evaluate(cfg_sol, {"outdoor_temp": 8.0, "house_power_kw": -1.5, "pump_power_kw": 0.06}, [], [], now_ts=t0 + 600.0)
            self.assertTrue(ev1["solar"]["active"])

            # Pump starts drawing 1.8 kW -> net export drops to -0.1 kW (import +0.1 kW <= 300 W, solar_covered 1700 W >= 1000 W)
            ev2 = eng.evaluate(cfg_sol, {"outdoor_temp": 8.0, "house_power_kw": 0.1, "pump_power_kw": 1.8}, [], [], now_ts=t0 + 1800.0)
            self.assertTrue(ev2["solar"]["active"])
            self.assertEqual(ev2["solar"]["phase"], "active")

            # Clouds pass -> grid import jumps to +1.4 kW -> releases after hold_off_min
            ev3 = eng.evaluate(cfg_sol, {"outdoor_temp": 8.0, "house_power_kw": 1.4, "pump_power_kw": 1.8}, [], [], now_ts=t0 + 1900.0)
            self.assertTrue(ev3["solar"]["active"])
            ev4 = eng.evaluate(cfg_sol, {"outdoor_temp": 8.0, "house_power_kw": 1.4, "pump_power_kw": 1.8}, [], [], now_ts=t0 + 2505.0)
            self.assertFalse(ev4["solar"]["active"])

            # Peak shaving message breaks down house kW and pump kW
            cfg_pk = copy.deepcopy(DEFAULT_CONFIG)
            cfg_pk["price"]["peak_shaving_enabled"] = True
            cfg_pk["price"]["peak_limit_kw"] = 5.0
            cfg_pk["price"]["peak_start_hour"] = 0
            cfg_pk["price"]["peak_end_hour"] = 24
            ev_pk = eng.evaluate(cfg_pk, {"outdoor_temp": 0.0, "house_power_kw": 6.2, "pump_power_kw": 0.06}, [], [], now_ts=t0)
            self.assertTrue(ev_pk["combined"]["peak_shaving_active"])
            self.assertIn("Hus 6.2 kW", ev_pk["combined"]["reason_sv"])
            self.assertIn("Pump 0.1 kW", ev_pk["combined"]["reason_sv"])
            self.assertIn("hindrar pumpstart", ev_pk["combined"]["reason_sv"])

            # HistoryStore records pump_power_kw, rolls up pump_kwh & pump_cost_sek, and Advisor uses measured energy
            with tempfile.TemporaryDirectory() as tmpdir:
                hs = HistoryStore(data_dir=tmpdir)
                now = time.time()
                with hs._conn_ctx() as conn:
                    conn.execute("DELETE FROM telemetry")
                    conn.execute("DELETE FROM daily_summary")
                    rows = []
                    for i in range(14):  # ~6.5h at 30-min intervals -> qualifies for "extrapolated" (6-18h)
                        rows.append((now - (13 - i) * 1800.0, 2.0, 21.0, 35.0, 35.0, 29.0, 4.0, 1.0, None, None, 50.0, -100.0, 50.0, 0.0, 2.0, "heating", 0.0, 1.20, 0))
                    conn.executemany(
                        """
                        INSERT INTO telemetry (
                            ts, outdoor_temp, indoor_temp_s1, supply_temp_s1, calc_supply_s1, return_temp,
                            brine_in, brine_out, brine_in_2, brine_out_2, hotwater_top, degree_minutes,
                            compressor_freq, heater_power, pump_power_kw, priority_mode, offset_s1, price, cpr_start
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        rows,
                    )

                stats = hs.get_runtime_stats_24h()
                self.assertIsNotNone(stats["measured_pump_kwh_24h"])
                self.assertGreater(stats["measured_pump_kwh_24h"], 4.5)
                self.assertEqual(stats["avg_pump_kw_running"], 2.0)

                daily = hs.get_daily_history(days=30)
                self.assertGreater(daily["summary"]["total_pump_kwh"], 4.5)
                self.assertGreater(daily["summary"]["total_pump_cost_sek"], 5.0)
                self.assertIn("pump_kwh", hs.export_daily_csv(days=30))
                self.assertIn("pump_power_kw", hs.export_telemetry_csv(hours=24))

                # ~6.5h span (6-18h) must be labeled "extrapolated", not "measured"
                adv_short = evaluate_advisor(
                    copy.deepcopy(DEFAULT_CONFIG),
                    {"outdoor_temp": 2.0, "pump_power_kw": 2.0},
                    {"price": {"current_price": 1.2, "avg_price": 1.2}},
                    hs.get_history(hours=24),
                    stats,
                )
                self.assertEqual(adv_short["energy"]["energy_source"], "extrapolated")

                # >= 18h actual pump meter coverage earns full "measured" label
                with hs._conn_ctx() as conn:
                    conn.execute("DELETE FROM telemetry")
                    conn.execute("DELETE FROM daily_summary")
                    rows_20h = [
                        (now - (40 - i) * 1800.0, 2.0, 21.0, 35.0, 35.0, 29.0, 4.0, 1.0, None, None, 50.0, -100.0, 50.0, 0.0, 2.0, "heating", 0.0, 1.20, 0)
                        for i in range(41)
                    ]
                    conn.executemany(
                        """
                        INSERT INTO telemetry (
                            ts, outdoor_temp, indoor_temp_s1, supply_temp_s1, calc_supply_s1, return_temp,
                            brine_in, brine_out, brine_in_2, brine_out_2, hotwater_top, degree_minutes,
                            compressor_freq, heater_power, pump_power_kw, priority_mode, offset_s1, price, cpr_start
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        rows_20h,
                    )
                stats_20h = hs.get_runtime_stats_24h()
                adv_long = evaluate_advisor(
                    copy.deepcopy(DEFAULT_CONFIG),
                    {"outdoor_temp": 2.0, "pump_power_kw": 2.0},
                    {"price": {"current_price": 1.2, "avg_price": 1.2}},
                    hs.get_history(hours=24),
                    stats_20h,
                )
                self.assertEqual(adv_long["energy"]["energy_source"], "measured")

        asyncio.run(_run())

    def test_room_sensor_guard_ignores_temperature_sensors(self) -> None:
        from backend.ha_client import HomeAssistantClient

        async def _run() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://mock-ha"
            ha.token = "mock-token"

            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["entities"]["room_sensor_use_s1"] = "sensor.vardagsrum_temp"
            cfg["entities"]["room_sensor_factor_s1"] = "sensor.vardagsrum_temp"

            async def _fake_fetch(eid: str):
                if eid == "sensor.vardagsrum_temp":
                    return eid, {
                        "entity_id": eid,
                        "state": "21.09",
                        "attributes": {"device_class": "temperature", "unit_of_measurement": "°C"},
                    }, None
                return eid, None, "not_found"

            ha._fetch_single_entity = _fake_fetch  # type: ignore[method-assign]
            tel, _ = await ha.read_telemetry(cfg)
            self.assertIsNone(tel["room_sensor_use_s1"])
            self.assertIsNone(tel["room_sensor_factor_s1"])
            self.assertEqual(tel.get("_misconfigured_room_guard_entities"), ["sensor.vardagsrum_temp"])

            ev = ControlEngine(seed_demo=False).evaluate(cfg, tel, [], [], now_ts=1_768_400_000.0)
            self.assertEqual(ev["combined"]["curve_blocked_zones"], [])
            self.assertTrue(
                any(
                    a.get("level") == "warning" and "sensor.vardagsrum_temp" in a.get("sv", "")
                    for a in ev["diagnostics"]["alerts"]
                )
            )

        asyncio.run(_run())

    def test_timed_away_mode_smart_preheat_and_auto_end(self) -> None:
        import time
        from datetime import datetime
        from backend.main import NibePilotApp, route_request
        from backend.tz_util import get_tzinfo

        tz = get_tzinfo("Europe/Stockholm")
        t_base = 1_768_400_000.0  # 2026-01-14 ~12:33 UTC

        def _fmt_offset(hours_ahead: float) -> str:
            return datetime.fromtimestamp(t_base + hours_ahead * 3600.0, tz=tz).strftime("%Y-%m-%dT%H:%M")

        eng = ControlEngine(seed_demo=False)

        # 1. Indefinite away mode behaves exactly like before
        cfg_indef = copy.deepcopy(DEFAULT_CONFIG)
        cfg_indef["location"]["time_zone"] = "Europe/Stockholm"
        cfg_indef["indoor"]["enabled"] = True
        cfg_indef["indoor"]["target_s1"] = 21.0
        cfg_indef["indoor"]["away_drop_c"] = 2.5
        cfg_indef["quick_modes"]["away_mode_enabled"] = True
        cfg_indef["quick_modes"]["away_return_at"] = ""
        ev_indef = eng.evaluate(cfg_indef, {"outdoor_temp": 2.0, "indoor_temp_s1": 18.5}, [], [], now_ts=t_base)
        self.assertEqual(ev_indef["away"]["phase"], "away")
        self.assertTrue(ev_indef["away"]["effective_away_heating"])
        self.assertEqual(ev_indef["indoor"]["target_s1"], 18.5)

        # 2. Floor > combo > radiators preheat lead time, and cold weather increases lead time
        cfg_floor = copy.deepcopy(cfg_indef)
        cfg_floor["pump_profile"]["emitter_type"] = "floor"
        cfg_floor["quick_modes"]["away_return_at"] = _fmt_offset(48.0)
        cfg_combo = copy.deepcopy(cfg_floor)
        cfg_combo["pump_profile"]["emitter_type"] = "combo"
        cfg_rad = copy.deepcopy(cfg_floor)
        cfg_rad["pump_profile"]["emitter_type"] = "radiators"

        ev_floor_warm = eng.evaluate(cfg_floor, {"outdoor_temp": 8.0, "indoor_temp_s1": 19.0}, [], [], now_ts=t_base)
        ev_combo_warm = eng.evaluate(cfg_combo, {"outdoor_temp": 8.0, "indoor_temp_s1": 19.0}, [], [], now_ts=t_base)
        ev_rad_warm = eng.evaluate(cfg_rad, {"outdoor_temp": 8.0, "indoor_temp_s1": 19.0}, [], [], now_ts=t_base)
        ev_floor_cold = eng.evaluate(cfg_floor, {"outdoor_temp": -12.0, "indoor_temp_s1": 19.0}, [], [], now_ts=t_base)
        self.assertEqual(ev_floor_warm["away"]["phase"], "away")
        self.assertTrue(ev_floor_warm["away"]["effective_away_heating"])
        self.assertTrue(ev_floor_warm["away"]["effective_away_hw"])
        self.assertGreater(ev_floor_warm["away"]["required_preheat_hours"], ev_combo_warm["away"]["required_preheat_hours"])
        self.assertGreater(ev_combo_warm["away"]["required_preheat_hours"], ev_rad_warm["away"]["required_preheat_hours"])
        self.assertGreater(ev_floor_cold["away"]["required_preheat_hours"], ev_floor_warm["away"]["required_preheat_hours"])

        # 3. Inside heating preheat window (5h left for floor heating) -> heating target restored to 21.0, HW still away-capped
        cfg_floor["quick_modes"]["away_return_at"] = _fmt_offset(5.0)
        cfg_floor["hotwater"]["enabled"] = True
        cfg_floor["hotwater"]["strategy"] = "price_levels"
        cfg_floor["hotwater"]["hw_mode_normal"] = "normal"
        cfg_floor["quick_modes"]["away_hw_mode"] = "blocked"
        ev_pre_heat = eng.evaluate(
            cfg_floor,
            {"outdoor_temp": 0.0, "indoor_temp_s1": 19.0, "hotwater_top": 46.0},
            [],
            [],
            now_ts=t_base,
        )
        self.assertEqual(ev_pre_heat["away"]["phase"], "preheat")
        self.assertTrue(ev_pre_heat["away"]["preheat_heating"])
        self.assertFalse(ev_pre_heat["away"]["preheat_hw"])
        self.assertEqual(ev_pre_heat["indoor"]["target_s1"], 21.0)
        self.assertEqual(ev_pre_heat["hotwater"]["demand_mode"], "blocked")

        # 4. At 2h before return -> BOTH heating and hot water release away setback
        cfg_floor["quick_modes"]["away_return_at"] = _fmt_offset(2.0)
        ev_pre_both = eng.evaluate(
            cfg_floor,
            {"outdoor_temp": 0.0, "indoor_temp_s1": 20.0, "hotwater_top": 46.0},
            [],
            [],
            now_ts=t_base,
        )
        self.assertEqual(ev_pre_both["away"]["phase"], "preheat")
        self.assertTrue(ev_pre_both["away"]["preheat_heating"])
        self.assertTrue(ev_pre_both["away"]["preheat_hw"])
        self.assertFalse(ev_pre_both["away"]["effective_away_hw"])
        self.assertEqual(ev_pre_both["hotwater"]["demand_mode"], "normal")

        # 5. API validation + auto-end in run_cycle when return time has passed
        async def _run_api() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                raw_bad = await route_request(
                    app,
                    "POST",
                    "/api/quick_modes",
                    {},
                    json.dumps({"away_mode_enabled": True, "away_return_at": "not-a-date"}).encode("utf-8"),
                )
                self.assertIn(b"400 Bad Request", raw_bad.split(b"\r\n\r\n", 1)[0])

                future_str = datetime.fromtimestamp(time.time() + 72000.0, tz=tz).strftime("%Y-%m-%dT%H:%M")
                raw_ok = await route_request(
                    app,
                    "POST",
                    "/api/quick_modes",
                    {},
                    json.dumps({
                        "away_mode_enabled": True,
                        "away_return_at": future_str,
                        "away_preheat_enabled": True,
                    }).encode("utf-8"),
                )
                _, body_ok = raw_ok.split(b"\r\n\r\n", 1)
                ok_json = json.loads(body_ok.decode("utf-8"))
                self.assertTrue(ok_json["config"]["quick_modes"]["away_mode_enabled"])
                self.assertEqual(ok_json["config"]["quick_modes"]["away_return_at"], future_str)

                # Set return time in the past and run cycle -> automatically turns off away_mode_enabled and clears away_return_at
                past_str = datetime.fromtimestamp(time.time() - 3600.0, tz=tz).strftime("%Y-%m-%dT%H:%M")
                app.config_store.update({"quick_modes": {"away_mode_enabled": True, "away_return_at": past_str}})
                await app.run_cycle(force_write=False)
                after_qm = app.config_store.get()["quick_modes"]
                self.assertFalse(after_qm["away_mode_enabled"])
                self.assertEqual(after_qm["away_return_at"], "")

                # HA-driven away_mode_entity also auto-ends cleanly when scheduled return time passes
                sync_calls = []

                async def _fake_read_tel(_cfg):
                    return {"outdoor_temp": 2.0, "away_mode": True}, {}

                async def _spy_sync(_cfg, changed_qm, _tel=None):
                    sync_calls.append(dict(changed_qm))

                app.ha.read_telemetry = _fake_read_tel  # type: ignore[method-assign]
                app.ha.sync_quick_modes_to_ha = _spy_sync  # type: ignore[method-assign]
                app.config_store.update({
                    "entities": {"away_mode_entity": "input_boolean.bortalage"},
                    "quick_modes": {"away_mode_enabled": False, "away_return_at": past_str},
                })
                await app.run_cycle(force_write=False)
                after_ha_qm = app.config_store.get()["quick_modes"]
                self.assertEqual(after_ha_qm["away_return_at"], "")
                self.assertEqual(sync_calls, [{"away_mode_enabled": False}])

        asyncio.run(_run_api())

    def test_schedule_preserves_full_36h_with_15min_slots_and_1h_lookback(self) -> None:
        now_ts = 1_768_400_000.0
        # 40 hours of 15-min slots starting 2 hours before now_ts (160 slots total)
        slots_15m = [
            {
                "start_ts": (now_ts - 7200.0) + i * 900.0,
                "end_ts": (now_ts - 7200.0) + (i + 1) * 900.0,
                "price": 0.80 + 0.01 * (i % 8),
            }
            for i in range(160)
        ]
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["price"]["enabled"] = True
        ev = ControlEngine(seed_demo=False).evaluate(cfg, {"outdoor_temp": 1.0}, [], slots_15m, now_ts=now_ts)
        sched = ev["schedule"]
        self.assertGreaterEqual(len(sched), 146)
        self.assertLessEqual(float(sched[0]["ts"]), now_ts - 2700.0)
        self.assertGreaterEqual(float(sched[-1]["end_ts"]), now_ts + 35.5 * 3600.0)

    def test_advisor_meter_coverage_ignores_unmeasured_telemetry_span(self) -> None:
        import time
        from backend.engine.advisor import evaluate_advisor
        from backend.history_store import HistoryStore

        with tempfile.TemporaryDirectory() as tmpdir:
            hs = HistoryStore(data_dir=tmpdir)
            now = time.time()

            def _insert_rows(total_slots_30m: int, meter_slots_30m: int) -> None:
                with hs._conn_ctx() as conn:
                    conn.execute("DELETE FROM telemetry")
                    conn.execute("DELETE FROM daily_summary")
                    rows = []
                    for i in range(total_slots_30m):
                        has_meter = i >= (total_slots_30m - meter_slots_30m)
                        rows.append((
                            now - (total_slots_30m - 1 - i) * 1800.0,
                            2.0, 21.0, 35.0, 35.0, 29.0, 4.0, 1.0, None, None, 50.0, -100.0,
                            50.0, 0.0, 2.0 if has_meter else None, "heating", 0.0, 1.20, 0,
                        ))
                    conn.executemany(
                        """
                        INSERT INTO telemetry (
                            ts, outdoor_temp, indoor_temp_s1, supply_temp_s1, calc_supply_s1, return_temp,
                            brine_in, brine_out, brine_in_2, brine_out_2, hotwater_top, degree_minutes,
                            compressor_freq, heater_power, pump_power_kw, priority_mode, offset_s1, price, cpr_start
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        rows,
                    )

            # 1. 24h telemetry span with only ~2.5h (< 6h) of pump meter data -> falls back to "estimated", NOT "extrapolated" or "measured"
            _insert_rows(49, 6)  # 5*1800s + 60s ≈ 2.52h
            stats_sparse = hs.get_runtime_stats_24h()
            self.assertGreater(stats_sparse["total_hours_24h"], 23.0)
            self.assertLess(stats_sparse["pump_power_hours_24h"], 6.0)
            adv_sparse = evaluate_advisor(
                copy.deepcopy(DEFAULT_CONFIG),
                {"outdoor_temp": 2.0, "pump_power_kw": 2.0},
                {"price": {"current_price": 1.2, "avg_price": 1.2}},
                hs.get_history(hours=24),
                stats_sparse,
            )
            self.assertEqual(adv_sparse["energy"]["energy_source"], "estimated")

            # 2. 24h telemetry span with ~7.5h (6-18h) of pump meter at 2.0 kW -> "extrapolated" AND scales by 24/meter_h (~48 kWh)
            _insert_rows(49, 16)  # 15*1800 + 60 = 7.52h
            stats_partial = hs.get_runtime_stats_24h()
            self.assertGreaterEqual(stats_partial["pump_power_hours_24h"], 6.0)
            self.assertLess(stats_partial["pump_power_hours_24h"], 18.0)
            adv_partial = evaluate_advisor(
                copy.deepcopy(DEFAULT_CONFIG),
                {"outdoor_temp": 2.0, "pump_power_kw": 2.0},
                {"price": {"current_price": 1.2, "avg_price": 1.2}},
                hs.get_history(hours=24),
                stats_partial,
            )
            self.assertEqual(adv_partial["energy"]["energy_source"], "extrapolated")
            self.assertGreater(adv_partial["energy"]["kwh_24h"], 40.0)

    def test_set_number_clamps_range_snaps_step_and_skips_unavailable(self) -> None:
        async def _run() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://supervisor/core/api"
            ha.token = "fake_token"
            ha.mode = "supervisor"
            calls = []

            async def fake_http(method: str, path: str, payload=None):
                calls.append((method, path, payload))
                return {}

            ha._http = fake_http  # type: ignore[method-assign]
            ha._last_states_cache = {
                "number.offset_s1": {
                    "entity_id": "number.offset_s1",
                    "state": "0",
                    "attributes": {"min": -5, "max": 5, "step": 1},
                },
                "number.dead_ent": {
                    "entity_id": "number.dead_ent",
                    "state": "unavailable",
                    "attributes": {"min": -10, "max": 10, "step": 1},
                },
            }

            # Clamped to max=5
            changed = await ha._set_number_if_changed("number.offset_s1", 12.0)
            self.assertTrue(changed)
            self.assertEqual(calls[-1][2]["value"], 5.0)

            # Snapped to step=1 (1.6 -> 2.0)
            changed = await ha._set_number_if_changed("number.offset_s1", 1.6)
            self.assertTrue(changed)
            self.assertEqual(calls[-1][2]["value"], 2.0)

            # Out-of-bounds value that clamps right back to current cached value (5.0 -> 5.0) skips write
            ha._last_states_cache["number.offset_s1"]["state"] = "5"
            pre_len = len(calls)
            changed = await ha._set_number_if_changed("number.offset_s1", 9.0)
            self.assertFalse(changed)
            self.assertEqual(len(calls), pre_len)

            # Unavailable entity skips without calling _http
            changed = await ha._set_number_if_changed("number.dead_ent", 3.0)
            self.assertFalse(changed)
            self.assertEqual(len(calls), pre_len)

        asyncio.run(_run())

    def test_apply_controls_isolates_http_500_with_backoff_and_recovery(self) -> None:
        import io
        import urllib.error
        from unittest import mock

        async def _run() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://supervisor/core/api"
            ha.token = "fake_token"
            ha.mode = "supervisor"

            # Verify _http_sync enriches HTTPError reason/msg with body detail
            raw_err = urllib.error.HTTPError(
                "http://supervisor/core/api/services/number/set_value",
                500,
                "Internal Server Error",
                {},
                io.BytesIO(b'{"message":"out of range"}'),
            )
            with mock.patch("urllib.request.urlopen", side_effect=raw_err):
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    ha._http_sync("POST", "/services/number/set_value", {"entity_id": "number.bad", "value": 9})
            self.assertEqual(ctx.exception.code, 500)
            self.assertIn("out of range", str(ctx.exception))

            calls = []

            async def fake_http(method: str, path: str, payload=None):
                calls.append((method, path, payload))
                eid = (payload or {}).get("entity_id", "")
                if eid == "number.offset_s1":
                    err = urllib.error.HTTPError(
                        path, 500, "Internal Server Error", {}, io.BytesIO(b"bad register write")
                    )
                    err.msg = "Internal Server Error (bad register write)"
                    raise err
                return {}

            ha._http = fake_http  # type: ignore[method-assign]
            ha._last_states_cache = {
                "number.offset_s1": {"entity_id": "number.offset_s1", "state": "0", "attributes": {}},
                "number.offset_s2": {"entity_id": "number.offset_s2", "state": "0", "attributes": {}},
            }

            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["operation_mode"] = "active"
            cfg["pump_profile"]["climate_systems"] = 2
            cfg["entities"]["curve_offset_s1"] = "number.offset_s1"
            cfg["entities"]["curve_offset_s2"] = "number.offset_s2"
            ev = {
                "combined": {
                    "auto_heating_enabled": True,
                    "offset_s1": 2.0,
                    "offset_s2": 3.0,
                    "allow_heating": True,
                },
                "hotwater": {"enabled": False},
                "fan": {"enabled": False},
                "rmu40": {"enabled": False},
            }

            # 1) First entity fails with HTTP 500 -> second entity STILL writes, and last_write_error captures entity + body
            actions = await ha.apply_controls(cfg, ev)
            self.assertEqual(actions, [{"target": "number.offset_s2", "value": "3.0"}])
            self.assertIsNotNone(ha.last_write_error)
            self.assertIn("number.offset_s1", ha.last_write_error or "")
            self.assertIn("bad register write", ha.last_write_error or "")

            # 2) Second call immediately skips failing entity due to backoff
            calls.clear()
            ha._last_states_cache["number.offset_s2"]["state"] = "1.0"
            actions2 = await ha.apply_controls(cfg, ev)
            self.assertEqual(actions2, [{"target": "number.offset_s2", "value": "3.0"}])
            self.assertFalse(any((c[2] or {}).get("entity_id") == "number.offset_s1" for c in calls))

            # 3) clear_write_backoff() allows retrying number.offset_s1 on next call
            ha.clear_write_backoff()
            self.assertIsNone(ha.last_write_error)
            calls.clear()
            await ha.apply_controls(cfg, ev)
            self.assertTrue(any((c[2] or {}).get("entity_id") == "number.offset_s1" for c in calls))

        asyncio.run(_run())

    def test_config_accepts_put_trailing_slash_chunked_and_ingress_base_href(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                await app.initialize()

                # 1. PUT /api/config and POST /api/config/ both update config (no 405!)
                res_put = await route_request(
                    app,
                    "PUT",
                    "/api/config",
                    {},
                    json.dumps({"location": {"price_area": "SE4"}}).encode("utf-8"),
                )
                self.assertTrue(res_put.startswith(b"HTTP/1.1 200 OK"))
                body_put = json.loads(res_put.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                self.assertEqual(body_put["config"]["location"]["price_area"], "SE4")

                res_post_slash = await route_request(
                    app,
                    "POST",
                    "/api/config/",
                    {},
                    json.dumps({"location": {"price_area": "SE2"}}).encode("utf-8"),
                )
                self.assertTrue(res_post_slash.startswith(b"HTTP/1.1 200 OK"))
                body_slash = json.loads(res_post_slash.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                self.assertEqual(body_slash["config"]["location"]["price_area"], "SE2")

                # 2. _read_http_request decodes Transfer-Encoding: chunked JSON body
                part1 = b'{"location":'
                part2 = b'{"price_area":"SE1"}}'
                chunked_raw = (
                    b"POST /api/config HTTP/1.1\r\n"
                    b"Host: localhost\r\n"
                    b"Transfer-Encoding: chunked\r\n\r\n"
                    + f"{len(part1):x}\r\n".encode("ascii")
                    + part1
                    + b"\r\n"
                    + f"{len(part2):x}\r\n".encode("ascii")
                    + part2
                    + b"\r\n0\r\n\r\n"
                )
                reader = asyncio.StreamReader()
                reader.feed_data(chunked_raw)
                reader.feed_eof()
                method, target, _, req_body = await _read_http_request(reader)  # type: ignore[misc]
                self.assertEqual(method, "POST")
                self.assertEqual(target, "/api/config")
                self.assertEqual(json.loads(req_body.decode("utf-8")), {"location": {"price_area": "SE1"}})

                # 3. route_request injects <base href="/api/hassio_ingress/abc123/" /> into index.html
                raw_html = await route_request(
                    app, "GET", "/index.html", {}, b"", ingress_prefix="/api/hassio_ingress/abc123"
                )
                self.assertIn(b'<base href="/api/hassio_ingress/abc123/" />', raw_html)

        asyncio.run(_run())

    def test_dual_pump_power_meters_sum_dedup_discovery_and_bt28_guard(self) -> None:
        from backend.ha_client import HomeAssistantClient

        async def _run() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://mock-ha"
            ha.token = "mock-token"

            entities = [
                {
                    "entity_id": "sensor.tibber_pulse_power",
                    "domain": "sensor",
                    "friendly_name": "Tibber Pulse Power",
                    "state": "3200",
                    "unit": "W",
                    "device_class": "power",
                    "attributes": {"friendly_name": "Tibber Pulse Power", "unit_of_measurement": "W", "device_class": "power"},
                },
                {
                    "entity_id": "sensor.shelly_3em_innedel_total_active_power",
                    "domain": "sensor",
                    "friendly_name": "Shelly 3EM Innedel Total Active Power",
                    "state": "1240",
                    "unit": "W",
                    "device_class": "power",
                    "attributes": {"friendly_name": "Shelly 3EM Innedel Total Active Power", "unit_of_measurement": "W", "device_class": "power"},
                },
                {
                    "entity_id": "sensor.shelly_3em_utedel_total_active_power",
                    "domain": "sensor",
                    "friendly_name": "Shelly 3EM Utedel Total Active Power",
                    "state": "0.86",
                    "unit": "kW",
                    "device_class": "power",
                    "attributes": {"friendly_name": "Shelly 3EM Utedel Total Active Power", "unit_of_measurement": "kW", "device_class": "power"},
                },
                {
                    "entity_id": "sensor.nibe_vvm_s325_outdoor_temperature_eb101_bt28",
                    "domain": "sensor",
                    "friendly_name": "Outdoor temperature (EB101-BT28)",
                    "state": "-3.5",
                    "unit": "°C",
                    "device_class": "temperature",
                    "attributes": {"friendly_name": "Outdoor temperature (EB101-BT28)", "unit_of_measurement": "°C", "device_class": "temperature"},
                },
                {
                    "entity_id": "sensor.nibe_vvm_s325_current_outdoor_temperature_bt1",
                    "domain": "sensor",
                    "friendly_name": "Current outdoor temperature (BT1)",
                    "state": "-4.1",
                    "unit": "°C",
                    "device_class": "temperature",
                    "attributes": {"friendly_name": "Current outdoor temperature (BT1)", "unit_of_measurement": "°C", "device_class": "temperature"},
                },
                {
                    "entity_id": "sensor.nibe_vvm_s325_all_sub_units_operating_prio",
                    "domain": "sensor",
                    "friendly_name": "All sub units operating prio",
                    "state": "heating",
                    "unit": "",
                    "device_class": "",
                    "attributes": {"friendly_name": "All sub units operating prio"},
                },
                {
                    "entity_id": "sensor.nibe_vvm_s325_operating_prio",
                    "domain": "sensor",
                    "friendly_name": "Operating prio",
                    "state": "heating",
                    "unit": "",
                    "device_class": "",
                    "attributes": {"friendly_name": "Operating prio"},
                },
                {
                    "entity_id": "sensor.nibe_vvm_s325_additional_heat_bt63",
                    "domain": "sensor",
                    "friendly_name": "Additional heat (BT63)",
                    "state": "32.5",
                    "unit": "",
                    "device_class": "",
                    "attributes": {"friendly_name": "Additional heat (BT63)"},
                },
            ]

            state_by_id = {e["entity_id"]: e for e in entities}

            async def _fake_list():
                return entities

            async def _fake_http(method: str, path: str, payload=None, timeout: float = 8.0):
                if path == "/states":
                    return [
                        {
                            "entity_id": e["entity_id"],
                            "state": e["state"],
                            "attributes": e["attributes"],
                        }
                        for e in entities
                    ]
                if path.startswith("/states/"):
                    eid = path.split("/states/", 1)[1]
                    st = state_by_id[eid]
                    return {
                        "entity_id": st["entity_id"],
                        "state": st["state"],
                        "attributes": st["attributes"],
                    }
                return {}

            ha._http = _fake_http  # type: ignore[method-assign]

            # 1. list_entities includes device_class
            listed = await ha.list_entities()
            by_eid = {item["entity_id"]: item for item in listed}
            self.assertEqual(by_eid["sensor.shelly_3em_innedel_total_active_power"].get("device_class"), "power")
            self.assertEqual(by_eid["sensor.nibe_vvm_s325_current_outdoor_temperature_bt1"].get("device_class"), "temperature")

            # 2. auto_discover finds both Shelly 3EM meters without colliding with house_power_sensor or each other,
            #    and picks BT1 over EB101-BT28
            disc = await ha.auto_discover(connection_type="myuplink", pump_series="s_series", model_id="s2125_vvm_s")
            matched = disc["matched_entities"]
            self.assertEqual(matched.get("house_power_sensor"), "sensor.tibber_pulse_power")
            self.assertEqual(matched.get("pump_power_sensor"), "sensor.shelly_3em_innedel_total_active_power")
            self.assertEqual(matched.get("pump_power_sensor_2"), "sensor.shelly_3em_utedel_total_active_power")
            self.assertNotEqual(matched.get("pump_power_sensor"), matched.get("pump_power_sensor_2"))
            self.assertEqual(matched.get("outdoor_temp"), "sensor.nibe_vvm_s325_current_outdoor_temperature_bt1")
            self.assertEqual(matched.get("priority_mode"), "sensor.nibe_vvm_s325_operating_prio")
            self.assertNotIn("heater_power", matched)

            # 3. Even if BT1 is missing, EB101-BT28 is excluded from outdoor_temp
            ha.list_entities = lambda: asyncio.sleep(  # type: ignore[method-assign,assignment]
                0, result=[e for e in entities if "bt1" not in e["entity_id"]]
            )
            disc_no_bt1 = await ha.auto_discover(connection_type="myuplink", pump_series="s_series", model_id="s2125_vvm_s")
            self.assertNotIn("outdoor_temp", disc_no_bt1["matched_entities"])

            # 4. read_telemetry sums pump_power_sensor (1240 W -> 1.24 kW) + pump_power_sensor_2 (0.86 kW) = 2.10 kW
            cfg_dual = {
                "entities": {
                    "house_power_sensor": "sensor.tibber_pulse_power",
                    "pump_power_sensor": "sensor.shelly_3em_innedel_total_active_power",
                    "pump_power_sensor_2": "sensor.shelly_3em_utedel_total_active_power",
                },
                "safety": {},
            }
            tel_dual, _ = await ha.read_telemetry(cfg_dual)
            self.assertEqual(tel_dual["pump_power_1_kw"], 1.24)
            self.assertEqual(tel_dual["pump_power_2_kw"], 0.86)
            self.assertEqual(tel_dual["pump_power_kw"], 2.1)

            # 5. Same entity mapped in both slots does NOT double-count
            cfg_dup = {
                "entities": {
                    "pump_power_sensor": "sensor.shelly_3em_innedel_total_active_power",
                    "pump_power_sensor_2": "sensor.shelly_3em_innedel_total_active_power",
                },
                "safety": {},
            }
            tel_dup, _ = await ha.read_telemetry(cfg_dup)
            self.assertEqual(tel_dup["pump_power_1_kw"], 1.24)
            self.assertIsNone(tel_dup["pump_power_2_kw"])
            self.assertEqual(tel_dup["pump_power_kw"], 1.24)

            # 6. Only pump_power_sensor_2 mapped still populates pump_power_kw
            cfg_only2 = {
                "entities": {
                    "pump_power_sensor": "",
                    "pump_power_sensor_2": "sensor.shelly_3em_utedel_total_active_power",
                },
                "safety": {},
            }
            tel_only2, _ = await ha.read_telemetry(cfg_only2)
            self.assertIsNone(tel_only2["pump_power_1_kw"])
            self.assertEqual(tel_only2["pump_power_2_kw"], 0.86)
            self.assertEqual(tel_only2["pump_power_kw"], 0.86)

            # 6b. Partial outage when two pump meters are configured fails closed (pump_power_kw = None)
            state_by_id["sensor.shelly_3em_utedel_total_active_power"]["state"] = "unavailable"
            tel_partial, _ = await ha.read_telemetry(cfg_dual)
            self.assertEqual(tel_partial["pump_power_1_kw"], 1.24)
            self.assertIsNone(tel_partial["pump_power_2_kw"])
            self.assertIsNone(tel_partial["pump_power_kw"])
            state_by_id["sensor.shelly_3em_utedel_total_active_power"]["state"] = "0.86"

            # 7. Single Shelly Pro 3EM with per-phase/apparent/reactive entities + unrelated garage meter
            #    must ONLY match total_active_power for pump_power_sensor and leave pump_power_sensor_2 empty
            single_shelly_entities = [
                {"entity_id": "sensor.shelly_3em_nibe_a_active_power", "domain": "sensor", "friendly_name": "Shelly Nibe Phase A Active Power", "state": "610", "unit": "W", "device_class": "power", "attributes": {}},
                {"entity_id": "sensor.shelly_3em_nibe_b_active_power", "domain": "sensor", "friendly_name": "Shelly Nibe Phase B Active Power", "state": "620", "unit": "W", "device_class": "power", "attributes": {}},
                {"entity_id": "sensor.shelly_3em_nibe_channel_a_power", "domain": "sensor", "friendly_name": "Shelly Nibe Channel A Power", "state": "610", "unit": "W", "device_class": "power", "attributes": {}},
                {"entity_id": "sensor.shelly_3em_nibe_total_apparent_power", "domain": "sensor", "friendly_name": "Shelly Nibe Total Apparent Power", "state": "1900", "unit": "VA", "device_class": "apparent_power", "attributes": {}},
                {"entity_id": "sensor.shelly_3em_nibe_total_active_power", "domain": "sensor", "friendly_name": "Shelly Nibe Total Active Power", "state": "1850", "unit": "W", "device_class": "power", "attributes": {}},
                {"entity_id": "sensor.shelly_3em_garage_total_active_power", "domain": "sensor", "friendly_name": "Shelly Garage Total Active Power", "state": "150", "unit": "W", "device_class": "power", "attributes": {}},
            ]
            ha.list_entities = lambda: asyncio.sleep(0, result=single_shelly_entities)  # type: ignore[method-assign,assignment]
            disc_single = await ha.auto_discover(connection_type="nibegw", pump_series="f_series", model_id="f2120_vvm")
            m_single = disc_single["matched_entities"]
            self.assertEqual(m_single.get("pump_power_sensor"), "sensor.shelly_3em_nibe_total_active_power")
            self.assertNotIn("pump_power_sensor_2", m_single)

            # 8. Two sensors sharing the exact same outdoor device stem do not populate both slots
            same_stem_outdoor = [
                {"entity_id": "sensor.shelly_3em_utedel_total_active_power", "domain": "sensor", "friendly_name": "Shelly 3EM Utedel Total Active Power", "state": "860", "unit": "W", "device_class": "power", "attributes": {}},
                {"entity_id": "sensor.shelly_3em_utedel_total_power", "domain": "sensor", "friendly_name": "Shelly 3EM Utedel Total Power", "state": "860", "unit": "W", "device_class": "power", "attributes": {}},
            ]
            ha.list_entities = lambda: asyncio.sleep(0, result=same_stem_outdoor)  # type: ignore[method-assign,assignment]
            disc_stem = await ha.auto_discover(connection_type="nibegw", pump_series="f_series", model_id="f2120_vvm")
            m_stem = disc_stem["matched_entities"]
            self.assertEqual(m_stem.get("pump_power_sensor"), "sensor.shelly_3em_utedel_total_active_power")
            self.assertNotIn("pump_power_sensor_2", m_stem)

            # 9. S735 myUplink: sensor calibration offset (BT12) and cooling offset must NEVER be picked for curve_offset_s1
            s735_offset_entities = [
                {"entity_id": "number.nibe_s735_offset_bt12", "domain": "number", "friendly_name": "Offset BT12", "state": "0", "unit": "°C", "attributes": {}},
                {"entity_id": "number.nibe_s735_cooling_offset_climate_system_1", "domain": "number", "friendly_name": "Cooling offset climate system 1", "state": "0", "unit": "", "attributes": {}},
                {"entity_id": "number.nibe_s735_heating_offset", "domain": "number", "friendly_name": "Heating offset", "state": "0", "unit": "", "attributes": {}},
            ]
            ha.list_entities = lambda: asyncio.sleep(0, result=s735_offset_entities)  # type: ignore[method-assign,assignment]
            disc_s735 = await ha.auto_discover(connection_type="myuplink", pump_series="s_series", model_id="s735")
            self.assertEqual(disc_s735["matched_entities"].get("curve_offset_s1"), "number.nibe_s735_heating_offset")

            # Even when heating_offset is absent, curve_offset_s1 stays empty rather than picking BT12 or cooling offset
            ha.list_entities = lambda: asyncio.sleep(  # type: ignore[method-assign,assignment]
                0, result=s735_offset_entities[:2]
            )
            disc_s735_no_heat = await ha.auto_discover(connection_type="myuplink", pump_series="s_series", model_id="s735")
            self.assertNotIn("curve_offset_s1", disc_s735_no_heat["matched_entities"])

        asyncio.run(_run())

    def test_v194_degree_minutes_write_fallback_and_price_sensor_timestamp_guard(self) -> None:
        from backend.ha_client import HomeAssistantClient

        async def _run() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://mock-ha"
            ha.token = "mock-token"

            entities = [
                {
                    "entity_id": "number.nibe_vvm_s325_degree_minutes",
                    "domain": "number",
                    "friendly_name": "Degree minutes",
                    "state": "-23.0",
                    "unit": "DM",
                    "device_class": "",
                    "attributes": {"friendly_name": "Degree minutes", "unit_of_measurement": "DM"},
                },
                {
                    "entity_id": "sensor.elpriser_se3",
                    "domain": "sensor",
                    "friendly_name": "Elpriser SE3",
                    "state": "2026-12-07T21:00:01.844026+01:00",
                    "unit": "",
                    "device_class": "timestamp",
                    "attributes": {"friendly_name": "Elpriser SE3", "device_class": "timestamp"},
                },
                {
                    "entity_id": "sensor.nordpool_kwh_se3_sek",
                    "domain": "sensor",
                    "friendly_name": "Nordpool kWh SE3 SEK",
                    "state": "0.84",
                    "unit": "SEK/kWh",
                    "device_class": "monetary",
                    "attributes": {"friendly_name": "Nordpool kWh SE3 SEK", "unit_of_measurement": "SEK/kWh", "device_class": "monetary"},
                },
            ]

            state_by_id = {e["entity_id"]: e for e in entities}
            ha.list_entities = lambda: asyncio.sleep(0, result=entities)  # type: ignore[method-assign,assignment]

            async def _fake_http(method: str, path: str, payload=None, timeout: float = 8.0):
                if path.startswith("/states/"):
                    eid = path.split("/states/", 1)[1]
                    st = state_by_id[eid]
                    return {"entity_id": st["entity_id"], "state": st["state"], "attributes": st["attributes"]}
                return {}

            ha._http = _fake_http  # type: ignore[method-assign]

            # 1. degree_minutes falls back to degree_minutes_write, and timestamp elpriser_se3 is skipped for real nordpool sensor
            disc = await ha.auto_discover(connection_type="myuplink", pump_series="s_series", model_id="s2125_vvm_s")
            matched = disc["matched_entities"]
            self.assertEqual(matched.get("degree_minutes_write"), "number.nibe_vvm_s325_degree_minutes")
            self.assertEqual(matched.get("degree_minutes"), "number.nibe_vvm_s325_degree_minutes")
            self.assertEqual(matched.get("price_sensor"), "sensor.nordpool_kwh_se3_sek")

            # 2. When only timestamp sensor exists without price attributes, price_sensor stays empty
            ha.list_entities = lambda: asyncio.sleep(0, result=entities[:2])  # type: ignore[method-assign,assignment]
            disc_ts_only = await ha.auto_discover(connection_type="myuplink", pump_series="s_series", model_id="s2125_vvm_s")
            self.assertNotIn("price_sensor", disc_ts_only["matched_entities"])

            # 3. A sensor whose state is a timestamp WITH a non-empty raw_today price list IS allowed
            ts_with_list = [
                {
                    "entity_id": "sensor.elpris_tibber_se3",
                    "domain": "sensor",
                    "friendly_name": "Elpris Tibber SE3",
                    "state": "2026-12-07T21:00:00+01:00",
                    "unit": "SEK/kWh",
                    "device_class": "timestamp",
                    "attributes": {
                        "raw_today": [{"start": "2026-12-07T21:00:00+01:00", "value": 0.92}],
                    },
                }
            ]
            ha.list_entities = lambda: asyncio.sleep(0, result=ts_with_list)  # type: ignore[method-assign,assignment]
            disc_list = await ha.auto_discover(connection_type="myuplink", pump_series="s_series", model_id="s2125_vvm_s")
            self.assertEqual(disc_list["matched_entities"].get("price_sensor"), "sensor.elpris_tibber_se3")

            # 4. read_telemetry reads degree_minutes from degree_minutes_write when degree_minutes is empty
            tel, _ = await ha.read_telemetry({
                "entities": {
                    "degree_minutes": "",
                    "degree_minutes_write": "number.nibe_vvm_s325_degree_minutes",
                },
                "safety": {},
            })
            self.assertEqual(tel["degree_minutes"], -23.0)

        asyncio.run(_run())

    def test_v194_config_validation_corrupt_backup_cache_miss_and_hardening(self) -> None:
        import time
        from unittest import mock
        from backend.config_store import ConfigStore
        from backend.ha_client import HomeAssistantClient
        from backend.main import NibePilotApp, route_request
        from backend.providers.price_provider import PriceProvider

        async def _run() -> None:
            # 1. Corrupt config.json is backed up to config.corrupt.*.json instead of being silently lost
            with tempfile.TemporaryDirectory() as tmpdir:
                cfg_path = Path(tmpdir) / "config.json"
                corrupt_raw = "{not valid json!!!"
                cfg_path.write_text(corrupt_raw, encoding="utf-8")
                cs = ConfigStore(data_dir=tmpdir)
                self.assertIsNotNone(cs.corrupt_backup_path)
                backup_p = Path(cs.corrupt_backup_path or "")
                self.assertTrue(backup_p.exists())
                self.assertIn("config.corrupt.", backup_p.name)
                self.assertEqual(backup_p.read_text(encoding="utf-8"), corrupt_raw)

            # 2. Config validation + 400 Bad Request on invalid patches, malformed JSON, and invalid query params
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                await app.initialize()
                orig_target = app.config_store.get()["indoor"]["target_s1"]

                bad_patches = [
                    json.dumps({"indoor": {"target_s1": "hot"}}).encode("utf-8"),
                    b'{"indoor": {"target_s1": NaN}}',
                    json.dumps({"pump_profile": {"climate_systems": 99}}).encode("utf-8"),
                    json.dumps({"operation_mode": "turbo"}).encode("utf-8"),
                    json.dumps({"rmu40": {"nibegw_host": "bad host/path"}}).encode("utf-8"),
                    b"{malformed json",
                    b"[1, 2, 3]",
                ]
                for payload in bad_patches:
                    res = await route_request(app, "POST", "/api/config", {}, payload)
                    self.assertTrue(res.startswith(b"HTTP/1.1 400"), f"Expected 400 for {payload!r}, got {res[:40]!r}")

                # Stored config must remain untouched after invalid updates
                self.assertEqual(app.config_store.get()["indoor"]["target_s1"], orig_target)

                # Invalid query param returns 400 instead of 500
                res_q = await route_request(app, "GET", "/api/state", {"hours": ["abc"]}, b"")
                self.assertTrue(res_q.startswith(b"HTTP/1.1 400"))

            # 3. _set_number_if_changed fetches from HA on cache miss, clamps/snaps, and skips unavailable
            ha = HomeAssistantClient()
            ha.base_url = "http://supervisor/core/api"
            ha.token = "fake_token"
            ha.mode = "supervisor"
            calls = []

            async def fake_http(method: str, path: str, payload=None):
                calls.append((method, path, payload))
                if method == "GET" and path == "/states/number.offset_uncached":
                    return {
                        "entity_id": "number.offset_uncached",
                        "state": "0",
                        "attributes": {"min": -4, "max": 4, "step": 1},
                    }
                if method == "GET" and path == "/states/number.dead_uncached":
                    return {
                        "entity_id": "number.dead_uncached",
                        "state": "unavailable",
                        "attributes": {"min": -4, "max": 4, "step": 1},
                    }
                return {}

            ha._http = fake_http  # type: ignore[method-assign]
            ha._last_states_cache = {}  # Explicitly empty cache

            changed = await ha._set_number_if_changed("number.offset_uncached", 99.0)
            self.assertTrue(changed)
            write_calls = [c for c in calls if c[0] == "POST"]
            self.assertEqual(len(write_calls), 1)
            self.assertEqual(write_calls[0][2]["value"], 4.0)

            calls.clear()
            changed_dead = await ha._set_number_if_changed("number.dead_uncached", 2.0)
            self.assertFalse(changed_dead)
            self.assertFalse(any(c[0] == "POST" for c in calls))

            # Unreadable/404 entities while connected must abort writes fail-closed (no POST without state/attributes)
            calls.clear()
            self.assertFalse(await ha._set_number_if_changed("number.unreachable", 5.0))
            self.assertFalse(await ha._trigger_entity_if_changed("switch.unreachable", True))
            self.assertFalse(await ha._select_option_fuzzy_if_changed("select.unreachable", "normal"))
            self.assertFalse(any(c[0] == "POST" for c in calls))

            # 4. PriceProvider Tibber cache key distinguishes tokens sharing the same last 8 chars
            pp = PriceProvider()
            fetch_calls = []

            def fake_tibber(tok: str):
                fetch_calls.append(tok)
                base_ts = int(time.time() // 3600) * 3600
                return [{"start_ts": float(base_ts), "end_ts": float(base_ts + 3600), "price": 1.1 if tok.startswith("a_") else 2.2}]

            pp._fetch_tibber_api_sync = fake_tibber  # type: ignore[method-assign]
            cfg_tb1 = {"operation_mode": "simulation", "price": {"source": "tibber_api", "tibber_api_token": "a_secret_12345678"}, "location": {"price_area": "SE3"}}
            cfg_tb2 = {"operation_mode": "simulation", "price": {"source": "tibber_api", "tibber_api_token": "b_secret_12345678"}, "location": {"price_area": "SE3"}}
            r1 = await pp.get_prices(cfg_tb1)
            r2 = await pp.get_prices(cfg_tb2)
            self.assertEqual(len(fetch_calls), 2)
            self.assertEqual(r1[0]["price"], 1.1)
            self.assertEqual(r2[0]["price"], 2.2)

            # 5. _send_rmu40_nibegw_udp rejects invalid host / out-of-range port without opening UDP socket
            with mock.patch("socket.socket") as sock_cls:
                ha._send_rmu40_nibegw_udp("bad host/path", 9999, 21.0)
                ha._send_rmu40_nibegw_udp("192.168.1.50", 70000, 21.0)
                ha._send_rmu40_nibegw_udp("192.168.1.50", 9999, 120.0)
                sock_cls.assert_not_called()

        asyncio.run(_run())

    def test_v194_vv_ai_normal_fallback_and_second_peak_valley_detection(self) -> None:
        import time
        from backend.tz_util import local_dt

        now = float(local_dt(time.time()).replace(hour=12, minute=0, second=0, microsecond=0).timestamp())
        # 1. Empty/unlearned VV-AI profile falls back to Normal without blocking Period HW
        eng = ControlEngine(data_dir=tempfile.mkdtemp(), seed_demo=False)
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["hotwater"]["enabled"] = True
        cfg["hotwater"]["strategy"] = "vv_ai"
        cfg["hotwater"]["vv_ai_use_price"] = False

        slots = [
            {
                "start_ts": now + h * 3600,
                "end_ts": now + (h + 1) * 3600,
                "price": 0.95,
            }
            for h in range(24)
        ]
        res_empty = eng.evaluate(cfg, {"hotwater_top": 49.0}, [], slots, now_ts=now)
        self.assertFalse(res_empty["vv_ai"]["has_learned_plan"])
        self.assertEqual(res_empty["vv_ai"]["demand_mode"], "normal")
        self.assertFalse(res_empty["vv_ai"]["want_heat"])
        self.assertEqual(res_empty["hotwater"]["demand_mode"], "normal")
        self.assertFalse(res_empty["hotwater"]["block_hw"])
        self.assertFalse(res_empty["hotwater"]["trigger_temp_lux"])
        self.assertEqual(res_empty["schedule"][0]["hw_mode"], "normal")
        self.assertEqual(res_empty["schedule"][0]["hw_mode_code"], 2)

        # A learned peak on a different weekday (+48h) must NOT block today's unlearned weekday
        cur_idx = week_hour_index(now)
        eng.vv_ai.store["profile"][(cur_idx + 48) % 168] = 6.5
        res_other_day = eng.evaluate(cfg, {"hotwater_top": 49.0}, [], slots, now_ts=now)
        self.assertFalse(res_other_day["vv_ai"]["has_learned_plan"])
        self.assertEqual(res_other_day["vv_ai"]["demand_mode"], "normal")
        self.assertFalse(res_other_day["hotwater"]["block_hw"])
        self.assertEqual(res_other_day["schedule"][0]["hw_mode"], "normal")

        # Once the CURRENT weekday has a learned peak (hour 21:00 vs now 12:00), non-planned hours rest as "blocked"
        eng.vv_ai.store["profile"][(cur_idx + 9) % 168] = 6.5
        res_learned = eng.evaluate(cfg, {"hotwater_top": 49.0}, [], slots, now_ts=now)
        self.assertTrue(res_learned["vv_ai"]["has_learned_plan"])
        self.assertEqual(res_learned["vv_ai"]["demand_mode"], "blocked")
        self.assertTrue(res_learned["hotwater"]["block_hw"])

        # 2A. Broad plateau / declining shoulder (08:00..16:00) with no valley -> only 1 charge window
        vv_plateau = VvAiEngine(data_dir=tempfile.mkdtemp(), seed_demo=False)
        for h, drop in zip(range(8, 17), [5.0, 4.6, 4.3, 4.1, 3.9, 3.7, 3.6, 3.5, 3.5]):
            vv_plateau.store["profile"][h] = drop
        hw_cfg = copy.deepcopy(cfg["hotwater"])
        hw_cfg["enabled"] = True
        hw_cfg["vv_ai_learning_enabled"] = False
        hw_cfg["vv_ai_use_price"] = False
        hw_cfg["vv_ai_preheat_hours"] = 2
        res_plateau = vv_plateau.build_plan_and_evaluate(hw_cfg, {"hotwater_top": 50.0}, [], now_ts=now)
        planned_plateau = [m for m in res_plateau["mode_plan_168"][:24] if m > 0]
        self.assertEqual(len(planned_plateau), 2)

        # 2B. Two distinct local peaks (07:00 and 19:00) with a clear valley in between -> 2 windows, capped at Normal (2)
        vv_dual = VvAiEngine(data_dir=tempfile.mkdtemp(), seed_demo=False)
        vv_dual.store["profile"][7] = 5.5
        for h in range(8, 19):
            vv_dual.store["profile"][h] = 0.4
        vv_dual.store["profile"][19] = 4.5
        res_dual = vv_dual.build_plan_and_evaluate(hw_cfg, {"hotwater_top": 50.0}, [], now_ts=now)
        planned_dual = [m for m in res_dual["mode_plan_168"][:24] if m > 0]
        self.assertEqual(len(planned_dual), 4)
        self.assertTrue(all(m == 2 for m in planned_dual))

    def test_v195_p1_rmu40_bad_port_vvai_price_fallback_and_unmeasured_dm_guard(self) -> None:
        import time
        from unittest import mock
        from backend.ha_client import HomeAssistantClient
        from backend.tz_util import local_dt

        # 1. P1 #1: apply_controls with non-numeric / bool RMU-40 UDP port must NOT crash cycle
        async def _run_ha() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://mock-ha"
            ha.token = "mock-token"
            ha.mode = "supervisor"

            cfg_rmu = copy.deepcopy(DEFAULT_CONFIG)
            cfg_rmu["operation_mode"] = "active"
            cfg_rmu["rmu40"] = {
                "enabled": True,
                "mode": "nibegw_udp",
                "s1_enabled": True,
                "s2_enabled": True,
                "s3_enabled": True,
                "nibegw_host": "192.168.1.50",
                "udp_port_s1": "not-a-port",
                "udp_port_s2": True,
                "udp_port_s3": 9999.5,
            }
            ev_rmu = {
                "combined": {"auto_heating_enabled": False, "allow_heating": True},
                "hotwater": {"enabled": False},
                "fan": {"enabled": False},
                "rmu40": {
                    "enabled": True,
                    "mode": "nibegw_udp",
                    "s1_enabled": True,
                    "s1_temp": 21.0,
                    "s2_enabled": True,
                    "s2_temp": 20.5,
                    "s3_enabled": True,
                    "s3_temp": 20.0,
                },
            }
            with mock.patch("socket.socket") as sock_cls:
                actions = await ha.apply_controls(cfg_rmu, ev_rmu)
                self.assertEqual(actions, [])
                sock_cls.assert_not_called()

            # P1 #3 provenance in read_telemetry:
            # A) mapped sensor.* that is unavailable must NOT fall back to degree_minutes_write
            # B) only degree_minutes_write (number.*) sets degree_minutes_is_measured=False
            async def fake_http_dm(method: str, path: str, payload=None):
                if path == "/states/sensor.nibe_dm_40018":
                    return {"entity_id": "sensor.nibe_dm_40018", "state": "unavailable", "attributes": {}}
                if path == "/states/number.nibe_dm_40940":
                    return {"entity_id": "number.nibe_dm_40940", "state": "120.0", "attributes": {}}
                return {}

            ha._http = fake_http_dm  # type: ignore[method-assign]
            tel_sensor_unavail, _ = await ha.read_telemetry({
                "entities": {
                    "degree_minutes": "sensor.nibe_dm_40018",
                    "degree_minutes_write": "number.nibe_dm_40940",
                },
                "safety": {},
            })
            self.assertIsNone(tel_sensor_unavail["degree_minutes"])
            self.assertFalse(tel_sensor_unavail["degree_minutes_is_measured"])

            tel_write_only, _ = await ha.read_telemetry({
                "entities": {
                    "degree_minutes": "",
                    "degree_minutes_write": "number.nibe_dm_40940",
                },
                "safety": {},
            })
            self.assertEqual(tel_write_only["degree_minutes"], 120.0)
            self.assertFalse(tel_write_only["degree_minutes_is_measured"])

            tel_write_mapped_as_dm, _ = await ha.read_telemetry({
                "entities": {
                    "degree_minutes": "number.nibe_dm_40940",
                    "degree_minutes_write": "number.nibe_dm_40940",
                },
                "safety": {},
            })
            self.assertEqual(tel_write_mapped_as_dm["degree_minutes"], 120.0)
            self.assertFalse(tel_write_mapped_as_dm["degree_minutes_is_measured"])

        asyncio.run(_run_ha())

        # 2. P1 #2: VV-AI unlearned weekday fallback respects spot price when vv_ai_use_price=True
        now = float(local_dt(time.time()).replace(hour=12, minute=0, second=0, microsecond=0).timestamp())
        eng_vv = ControlEngine(data_dir=tempfile.mkdtemp(), seed_demo=False)
        cfg_vv = copy.deepcopy(DEFAULT_CONFIG)
        cfg_vv["hotwater"]["enabled"] = True
        cfg_vv["hotwater"]["strategy"] = "vv_ai"
        cfg_vv["hotwater"]["vv_ai_use_price"] = True
        cfg_vv["price"]["enabled"] = True
        cfg_vv["price"]["pricing_mode"] = "fixed"
        cfg_vv["price"]["fixed_expensive_sek"] = 1.80
        cfg_vv["price"]["fixed_very_expensive_sek"] = 2.80

        exp_slots = [
            {"start_ts": now + h * 3600, "end_ts": now + (h + 1) * 3600, "price": 2.20}
            for h in range(24)
        ]
        res_exp = eng_vv.evaluate(cfg_vv, {"hotwater_top": 49.0}, [], exp_slots, now_ts=now)
        self.assertEqual(res_exp["hotwater"]["demand_mode"], "economy")
        self.assertFalse(res_exp["hotwater"]["block_hw"])
        self.assertEqual(res_exp["schedule"][0]["hw_mode"], "economy")

        vexp_slots = [
            {"start_ts": now + h * 3600, "end_ts": now + (h + 1) * 3600, "price": 3.50}
            for h in range(24)
        ]
        res_vexp = eng_vv.evaluate(cfg_vv, {"hotwater_top": 49.0}, [], vexp_slots, now_ts=now)
        self.assertEqual(res_vexp["hotwater"]["demand_mode"], "blocked")
        self.assertTrue(res_vexp["hotwater"]["block_hw"])
        self.assertEqual(res_vexp["schedule"][0]["hw_mode"], "blocked")

        # Comfort floor still overrides blocked/economy on unlearned weekday when hotwater_top < min_comfort_temp_c
        res_cold_hw = eng_vv.evaluate(cfg_vv, {"hotwater_top": 40.0}, [], vexp_slots, now_ts=now)
        self.assertEqual(res_cold_hw["hotwater"]["demand_mode"], "normal")
        self.assertFalse(res_cold_hw["hotwater"]["block_hw"])

        # Also when heating price steering (price.enabled=False) is OFF while vv_ai_use_price=True,
        # unlearned weekday fallback STILL follows spot price via prepared_slots!
        cfg_vv_heat_off = copy.deepcopy(cfg_vv)
        cfg_vv_heat_off["price"]["enabled"] = False
        res_vexp_heat_off = eng_vv.evaluate(cfg_vv_heat_off, {"hotwater_top": 49.0}, [], vexp_slots, now_ts=now)
        self.assertEqual(res_vexp_heat_off["hotwater"]["demand_mode"], "blocked")
        self.assertTrue(res_vexp_heat_off["hotwater"]["block_hw"])
        self.assertEqual(res_vexp_heat_off["schedule"][0]["hw_mode"], "blocked")

        # 3. P1 #3: Unmeasured DM fallback (degree_minutes_is_measured=False) must NOT trigger fast_start_dm,
        #           heater_guard DM floor, or indoor DM brake/reset
        eng_dm = ControlEngine(data_dir=tempfile.mkdtemp(), seed_demo=False)
        cfg_dm = copy.deepcopy(DEFAULT_CONFIG)
        cfg_dm["indoor"].update({
            "enabled": True,
            "target_s1": 21.0,
            "dm_brake_enabled": True,
            "dm_reset_enabled": True,
            "dm_slow_diff_c": 0.4,
            "dm_stop_diff_c": 0.8,
        })
        cfg_dm["price"].update({
            "enabled": True,
            "pricing_mode": "fixed",
            "fixed_very_cheap_sek": 0.30,
            "fixed_cheap_sek": 0.70,
            "fast_start_dm_enabled": True,
        })
        cfg_dm["safety"].update({
            "heater_guard_enabled": True,
            "heater_start_dm": -400.0,
            "heater_margin_dm": 90.0,
        })
        cheap_slots = [
            {"start_ts": now + h * 3600, "end_ts": now + (h + 1) * 3600, "price": 0.15}
            for h in range(14)
        ]
        tel_unmeasured_pos = {
            "outdoor_temp": 2.0,
            "indoor_temp_s1": 22.5,
            "degree_minutes": 40.0,
            "degree_minutes_is_measured": False,
            "dm_start_heating": -60.0,
            "heater_power": 0.0,
            "priority_mode": "heating",
        }
        ev_pos = eng_dm.evaluate(cfg_dm, tel_unmeasured_pos, [], cheap_slots, now_ts=now)
        self.assertEqual(ev_pos["indoor"]["dm_action"], "none")
        self.assertIsNone(ev_pos["price"]["dm_override"])
        self.assertIsNone(ev_pos["combined"]["dm_override"])

        tel_unmeasured_neg = {
            "outdoor_temp": 2.0,
            "indoor_temp_s1": 20.5,
            "degree_minutes": -500.0,
            "degree_minutes_is_measured": False,
            "heater_power": 0.0,
            "priority_mode": "heating",
        }
        ev_neg = eng_dm.evaluate(cfg_dm, tel_unmeasured_neg, [], cheap_slots, now_ts=now)
        self.assertFalse(ev_neg["combined"]["heater_guard_active"])

        # 4. HistoryStore.record_sample stores None for degree_minutes when degree_minutes_is_measured=False,
        #    and stores the measured value when degree_minutes_is_measured=True
        from backend.history_store import HistoryStore

        with tempfile.TemporaryDirectory() as hs_dir:
            hs = HistoryStore(data_dir=hs_dir)
            hs.record_sample(
                {"outdoor_temp": 1.0, "degree_minutes": -120.0, "degree_minutes_is_measured": False},
                {"combined": {}, "price": {}},
                min_interval_sec=0.0,
            )
            time.sleep(0.005)
            hs.record_sample(
                {"outdoor_temp": 1.0, "degree_minutes": -145.0, "degree_minutes_is_measured": True},
                {"combined": {}, "price": {}},
                min_interval_sec=0.0,
            )
            rows = hs.get_history(hours=2)
            self.assertEqual(len(rows), 2)
            self.assertIsNone(rows[0]["degree_minutes"])
            self.assertEqual(rows[1]["degree_minutes"], -145.0)

    def test_v195_partial_review_gaps_config_cache_unknown_and_400s(self) -> None:
        import time
        from backend.config_store import ConfigStore
        from backend.ha_client import HomeAssistantClient
        from backend.main import NibePilotApp, route_request

        # 1. Valid JSON config.json containing invalid field value triggers backup + reset to defaults
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "config.json"
            bad_valid_json = json.dumps({"operation_mode": "turbo"})
            cfg_path.write_text(bad_valid_json, encoding="utf-8")
            cs = ConfigStore(data_dir=tmpdir)
            self.assertIsNotNone(cs.corrupt_backup_path)
            self.assertTrue(Path(cs.corrupt_backup_path or "").exists())
            self.assertEqual(cs.get()["operation_mode"], "simulation")

        # 2. /api/config rejects unknown keys & newly bounded out-of-range fields with 400;
        #    routes reject non-positive query params, invalid /api/quick_modes, and invalid /api/discover with 400
        async def _run_http() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                await app.initialize()

                for bad_cfg in (
                    {"bogus_key": 1},
                    {"indoor": {"bogus_nested": 2}},
                    {"pump_settings": {"heat_curve_s1": 99}},
                    {"hotwater": {"shower_drop_c": 99}},
                    {"safety": {"vb_dt_warn_high": 0.1}},
                ):
                    res = await route_request(app, "POST", "/api/config", {}, json.dumps(bad_cfg).encode("utf-8"))
                    self.assertTrue(res.startswith(b"HTTP/1.1 400"), f"Expected 400 for {bad_cfg!r}, got {res[:60]!r}")

                for path, q in (
                    ("/api/state", {"hours": ["0"]}),
                    ("/api/history", {"hours": ["-5"]}),
                    ("/api/history/daily", {"days": ["0"]}),
                    ("/api/export/daily.csv", {"days": ["999999"]}),
                    ("/api/export/telemetry.csv", {"hours": ["0"]}),
                    ("/api/logs", {"limit": ["-1"]}),
                ):
                    res = await route_request(app, "GET", path, q, b"")
                    self.assertTrue(res.startswith(b"HTTP/1.1 400"), f"Expected 400 for {path} {q!r}")

                for ep, body_obj in (
                    ("/api/quick_modes", {"away_hw_mode": "bogus"}),
                    ("/api/quick_modes", {"away_curve_drop_k": True}),
                    ("/api/discover", {"connection_type": 123}),
                    ("/api/discover", {"connection_type": "invalid_conn"}),
                    ("/api/discover", {"pump_series": "x_series"}),
                ):
                    res = await route_request(app, "POST", ep, {}, json.dumps(body_obj).encode("utf-8"))
                    self.assertTrue(res.startswith(b"HTTP/1.1 400"), f"Expected 400 for {ep} {body_obj!r}")

            # 3. ha_client blocks "unknown" entities and evicts/re-fetches stale cache entries (>300s) fail-closed
            ha = HomeAssistantClient()
            ha.base_url = "http://supervisor/core/api"
            ha.token = "fake_token"
            ha.mode = "supervisor"
            calls = []

            async def fake_http(method: str, path: str, payload=None):
                calls.append((method, path, payload))
                if method == "GET" and path == "/states/number.unknown_ent":
                    return {"entity_id": "number.unknown_ent", "state": "unknown", "attributes": {"min": -5, "max": 5}}
                if method == "GET" and path == "/states/switch.unknown_ent":
                    return {"entity_id": "switch.unknown_ent", "state": "unknown", "attributes": {}}
                if method == "GET" and path == "/states/select.unknown_ent":
                    return {"entity_id": "select.unknown_ent", "state": "unknown", "attributes": {"options": ["normal", "economy"]}}
                if method == "GET" and path == "/states/number.stale_ent":
                    raise RuntimeError("HA transient error")
                return {}

            ha._http = fake_http  # type: ignore[method-assign]
            self.assertFalse(await ha._set_number_if_changed("number.unknown_ent", 1.0))
            self.assertFalse(await ha._trigger_entity_if_changed("switch.unknown_ent", True))
            self.assertFalse(await ha._select_option_fuzzy_if_changed("select.unknown_ent", "normal"))
            self.assertFalse(any(c[0] == "POST" for c in calls))

            # Seed stale cache (>300s old) -> must try refetch, fail closed, and evict stale cache entry
            calls.clear()
            ha._last_states_cache["number.stale_ent"] = {
                "entity_id": "number.stale_ent",
                "state": "0",
                "attributes": {"min": -5, "max": 5, "step": 1},
            }
            ha._cache_fetched_at["number.stale_ent"] = time.monotonic() - 400.0
            self.assertFalse(await ha._set_number_if_changed("number.stale_ent", 2.0))
            self.assertNotIn("number.stale_ent", ha._last_states_cache)
            self.assertFalse(any(c[0] == "POST" for c in calls))

            # list_entities() also populates _cache_fetched_at so entries from list_entities expire properly
            async def fake_http_states(method: str, path: str, payload=None, timeout: float = 8.0):
                if path == "/states":
                    return [{"entity_id": "number.listed_ent", "state": "0", "attributes": {"min": -5, "max": 5}}]
                if path == "/states/number.listed_ent":
                    raise RuntimeError("HA transient error")
                return {}

            ha._http = fake_http_states  # type: ignore[method-assign]
            await ha.list_entities()
            self.assertIn("number.listed_ent", ha._cache_fetched_at)
            ha._cache_fetched_at["number.listed_ent"] = time.monotonic() - 400.0
            self.assertFalse(await ha._set_number_if_changed("number.listed_ent", 2.0))
            self.assertNotIn("number.listed_ent", ha._last_states_cache)

            # 4. compressor_state = "unknown" / "unavailable" must fall back to compressor_freq > 5.0
            async def fake_http_cpr(method: str, path: str, payload=None):
                if path == "/states/sensor.cpr_st":
                    return {"entity_id": "sensor.cpr_st", "state": "unknown", "attributes": {}}
                if path == "/states/sensor.cpr_hz":
                    return {"entity_id": "sensor.cpr_hz", "state": "45.0", "attributes": {}}
                return {}

            ha._http = fake_http_cpr  # type: ignore[method-assign]
            tel_cpr, _ = await ha.read_telemetry({
                "entities": {"compressor_state": "sensor.cpr_st", "compressor_freq": "sensor.cpr_hz"},
                "safety": {},
            })
            self.assertTrue(tel_cpr["compressor_running"])

            # 5. _sync_pump_readbacks_into_config isolates out-of-range HA readbacks without crashing run_cycle
            with tempfile.TemporaryDirectory() as sync_dir:
                app_sync = NibePilotApp(data_dir=sync_dir)
                await app_sync.initialize()
                app_sync.ha.base_url = "http://mock-ha"
                app_sync.ha.token = "mock-token"
                cfg0 = app_sync.config_store.get()
                synced_cfg = app_sync._sync_pump_readbacks_into_config(
                    cfg0,
                    {"heat_curve_s1": 99.0, "stop_heating_outdoor_c": 18.0},
                )
                self.assertEqual(synced_cfg["pump_settings"]["heat_curve_s1"], cfg0["pump_settings"]["heat_curve_s1"])
                self.assertEqual(synced_cfg["pump_settings"]["stop_heating_outdoor_c"], 18.0)

        asyncio.run(_run_http())

    def test_v195_pump_profile_non_dict_returns_400_and_valid_dict_returns_200(self) -> None:
        from backend.config_store import ConfigStore, _normalize_pump_profile
        from backend.main import NibePilotApp, route_request

        # Direct unit checks: ConfigStore.update and _normalize_pump_profile reject non-dict pump_profile with ValueError
        for bad_prof in ("x", None, [], 123, True):
            with self.assertRaises(ValueError):
                _normalize_pump_profile({"pump_profile": bad_prof})

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                cs = ConfigStore(data_dir=tmpdir)
                for bad_prof in ("x", None, [], 123, True):
                    with self.assertRaises(ValueError):
                        cs.update({"pump_profile": bad_prof})

            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                await app.initialize()
                orig_profile = copy.deepcopy(app.config_store.get()["pump_profile"])

                bad_payloads = (
                    {"pump_profile": "x"},
                    {"pump_profile": None},
                    {"pump_profile": []},
                    {"pump_profile": 123},
                    {"pump_profile": True},
                    {"pump_profile": {"model_id": 123}},
                    {"indoor": "x"},
                )
                for payload in bad_payloads:
                    res = await route_request(
                        app,
                        "POST",
                        "/api/config",
                        {},
                        json.dumps(payload).encode("utf-8"),
                    )
                    self.assertTrue(
                        res.startswith(b"HTTP/1.1 400"),
                        f"Expected 400 for {payload!r}, got {res[:80]!r}",
                    )

                self.assertEqual(app.config_store.get()["pump_profile"], orig_profile)

                ok_payload = {"pump_profile": {"model_id": "s1255", "climate_systems": 2}}
                res_ok = await route_request(
                    app,
                    "POST",
                    "/api/config",
                    {},
                    json.dumps(ok_payload).encode("utf-8"),
                )
                self.assertTrue(res_ok.startswith(b"HTTP/1.1 200"), f"Expected 200, got {res_ok[:80]!r}")
                saved_prof = app.config_store.get()["pump_profile"]
                self.assertEqual(saved_prof["model_id"], "s1255")
                self.assertEqual(saved_prof["pump_series"], "s_series")
                self.assertEqual(saved_prof["climate_systems"], 2)

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
