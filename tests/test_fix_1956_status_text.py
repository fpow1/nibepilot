"""v1.9.56 (Del A-D): plain-language status texts, hotwater line, chips, and HA sensor."""

from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.engine.explain import explain_cycle  # noqa: E402
from backend.engine.status_text import build_status, classify_safety_block  # noqa: E402
from backend.engine.vv_ai import VvAiEngine, iso_week_info, week_hour_index  # noqa: E402
from backend.ha_client import HomeAssistantClient  # noqa: E402

TZ = "Europe/Stockholm"
FIXED_TS = datetime(2026, 12, 23, 15, 0, tzinfo=ZoneInfo(TZ)).timestamp()


def _base_tel(**over):
    tel = {
        "outdoor_temp": 3.9,
        "supply_temp_s1": 31.7,
        "degree_minutes": -66.0,
        "degree_minutes_is_measured": True,
        "hotwater_top": 54.6,
        "compressor_freq": 0.0,
        "heater_power": 0.0,
        "priority_mode": "heating",
        "current_offset_s1": 1.0,
        "alarm_active": False,
        "defrosting": False,
    }
    tel.update(over)
    return tel


def _base_ev(**over):
    ev = {
        "timestamp": FIXED_TS,
        "mode": "active",
        "indoor": {
            "enabled": True,
            "indoor_temp_s1": 21.3,
            "effective_indoor_temp_s1": 21.3,
            "target_s1": 21.0,
            "deadband_c": 0.2,
            "offset_s1": -0.5,
        },
        "weather": {"enabled": False, "offset": 0.0},
        "price": {
            "enabled": True,
            "current_price": 1.40,
            "offset": 0.0,
            "level": "normal",
            "heat_level": "NORMAL",
            "hw_level": "NORMAL",
            "cold_damp_factor": 1.0,
        },
        "solar": {"enabled": False, "active": False},
        "away": {"active": False},
        "combined": {
            "auto_heating_enabled": True,
            "alarm_paused": False,
            "base_offset_s1": 1.0,
            "raw_s1": 0.5,
            "offset_s1": 1.0,
            "effective_offset_step_s1": 1.0,
            "price_applied": 0.0,
            "weather_applied": 0.0,
            "indoor_applied_s1": -0.5,
            "away_curve_adj": 0.0,
            "peak_curve_adj": 0.0,
            "limited": "",
            "systems": 1,
            "guard_rules": [],
            "governor_status": {"s1": "deadband"},
            "curve_blocked_zones": [],
        },
        "hotwater": {
            "enabled": True,
            "controllable": True,
            "demand_mode": "normal",
            "reason_key": "ai_learning_price",
            "reason_args": {
                "hw_level": "NORMAL",
                "mode": "normal",
                "has_price": True,
                "warmup_ready_ts": FIXED_TS + 5 * 86400,
                "learning_enabled": True,
                "observed_hours": 210,
                "required_observed_hours": 336,
            },
        },
        "vv_ai": {
            "learning_enabled": True,
            "warmup_complete": False,
            "observed_hours": 210,
            "required_observed_hours": 336,
            "warmup_ready_ts": FIXED_TS + 5 * 86400,
        },
    }
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(ev.get(k), dict):
            ev[k] = {**ev[k], **v}
        else:
            ev[k] = v
    return ev


def _ctx(**over):
    ctx = {
        "can_write": True,
        "control_beta": "",
        "wrote_physically": False,
        "has_price": True,
        "heat_stop_active": False,
        "block": None,
        "now_ts": FIXED_TS,
        "time_zone": TZ,
    }
    ctx.update(over)
    return ctx


class TestStatusTextExactAndMatrix(unittest.TestCase):
    def test_freddies_screenshot_exact_sv_and_en(self) -> None:
        st = build_status("active", _base_tel(), _base_ev(), _ctx())
        self.assertEqual(st["key"], "idle_warm")
        self.assertEqual(st["sv"]["headline"], "Pumpen vilar, huset är varmt nog.")
        self.assertEqual(st["sv"]["mode_note"], "")
        self.assertEqual(
            st["sv"]["why"],
            "Inne 21,3 °C, 0,3 °C över målet 21,0 °C. Kurvan ligger kvar på ditt grundläge +1. "
            "Skillnaden är för liten för att sänka den. "
            "Elpriset är normalt, så ingen prisjustering nu.",
        )
        self.assertEqual(
            st["sv"]["hotwater"],
            "Varmvatten 54,6 °C. Elpriset styr laddningen tills duschinlärningen är klar om cirka 5 dagar. "
            "Priset är normalt, så läget är Normal.",
        )
        self.assertEqual(
            st["sv"]["details"],
            "Ute 3,9 °C · framledning 31,7 °C · gradminuter \u221266 · elpris 1,40 kr/kWh · bas +1,0 · inne \u22120,5 · duschinlärning 210/336 h · uträknat +0,5 (för nära +1 för en ny ändring)",
        )
        self.assertEqual(st["en"]["headline"], "The pump is resting, the house is warm enough.")
        self.assertIn("Indoor 21.3 °C, 0.3 °C above the target 21.0 °C.", st["en"]["why"])
        self.assertIn("The curve stays at your base setting +1. The difference is too small to lower it.", st["en"]["why"])
        self.assertIn("about 5 days", st["en"]["hotwater"])
        self.assertIn("Outdoor 3.9 °C · supply 31.7 °C", st["en"]["details"])

    def test_all_b1_headline_keys_sv_and_en(self) -> None:
        cases = [
            ("no_eval", _base_tel(), _base_ev(evaluation_failed=True), _ctx()),
            ("no_data", {}, _base_ev(), _ctx()),
            ("alarm", _base_tel(alarm_active=True, alarm_text="Lågtryck"), _base_ev(), _ctx()),
            ("heat_stop", _base_tel(), _base_ev(), _ctx(heat_stop_active=True)),
            ("defrost", _base_tel(defrosting=True), _base_ev(), _ctx()),
            ("hw", _base_tel(compressor_freq=55.0, priority_mode="20"), _base_ev(), _ctx()),
            ("hw_aux", _base_tel(compressor_freq=55.0, priority_mode="20", heater_power=3.0), _base_ev(), _ctx()),
            ("pool", _base_tel(compressor_freq=55.0, priority_mode="40"), _base_ev(), _ctx()),
            ("cool", _base_tel(compressor_freq=55.0, priority_mode="60"), _base_ev(), _ctx()),
            ("heat_aux", _base_tel(compressor_freq=55.0, priority_mode="heating", heater_power=3.0), _base_ev(), _ctx()),
            ("heat", _base_tel(compressor_freq=55.0, priority_mode="heating"), _base_ev(), _ctx()),
            ("aux_only", _base_tel(compressor_freq=0.0, heater_power=3.0), _base_ev(), _ctx()),
            ("idle_summer", _base_tel(compressor_freq=0.0), _base_ev(combined={**_base_ev()["combined"], "heating_stopped": True}), _ctx()),
            ("idle_warm", _base_tel(compressor_freq=0.0), _base_ev(), _ctx()),
            ("idle_cool", _base_tel(compressor_freq=0.0), _base_ev(indoor={**_base_ev()["indoor"], "effective_indoor_temp_s1": 20.5, "indoor_temp_s1": 20.5}), _ctx()),
            ("idle", _base_tel(compressor_freq=0.0), _base_ev(indoor={"enabled": False}), _ctx()),
            ("unknown", _base_tel(compressor_freq=None, compressor_running=True), _base_ev(), _ctx()),
        ]
        for exp_key, tel, ev, ctx in cases:
            st = build_status("active", tel, ev, ctx)
            self.assertEqual(st["key"], exp_key, f"Mismatch for {exp_key}")
            for lang in ("sv", "en"):
                self.assertTrue(st[lang]["headline"], f"Empty {lang} headline for {exp_key}")

    def test_freq_zero_with_heating_priority_is_idle_not_heating(self) -> None:
        tel = _base_tel(compressor_freq=0.0, compressor_running=True, priority_mode="heating")
        st = build_status("active", tel, _base_ev(indoor={"enabled": False}), _ctx())
        self.assertEqual(st["key"], "idle")
        self.assertIn("vilar", st["sv"]["headline"])
        self.assertNotIn("värmer", st["sv"]["headline"])

    def test_missing_indoor_temp_never_claims_warm_enough(self) -> None:
        ev = _base_ev(indoor={"enabled": True, "indoor_temp_s1": None, "effective_indoor_temp_s1": None, "target_s1": 21.0})
        st = build_status("active", _base_tel(compressor_freq=0.0), ev, _ctx())
        self.assertEqual(st["key"], "idle")
        self.assertNotIn("varmt nog", st["sv"]["headline"])
        self.assertNotIn("warm enough", st["en"]["headline"])
        self.assertIn("Innegivaren svarar inte", st["sv"]["why"])

    def test_all_b3_block_codes_and_scopes(self) -> None:
        all_codes = ("alarm", "alarm_grace", "alarm_unknown", "external", "series", "profile", "outdoor_missing", "outdoor_stale", "offset_unreadable")
        curve_codes = ("foreign", "verify", "write_failed", "cap_base", "cap_stuck", "smart_price", "step")
        for code in all_codes:
            blk = {"scope": "all", "code": code, "args": {"zone": 1}}
            st = build_status("active", _base_tel(), _base_ev(), _ctx(block=blk))
            self.assertTrue(st["sv"]["why"])
            self.assertTrue(st["en"]["why"])
            self.assertIn("Pumpen sköter varmvattnet själv just nu.", st["sv"]["hotwater"])
            self.assertIn("The pump is handling hot water itself right now.", st["en"]["hotwater"])
        for code in curve_codes:
            blk = {"scope": "curve", "code": code, "args": {"minutes": 30, "value": 1.0, "step": 1.0, "limit": 0.5}}
            st = build_status("active", _base_tel(), _base_ev(), _ctx(block=blk))
            self.assertTrue(st["sv"]["why"])
            self.assertTrue(st["en"]["why"])
            # scope="curve" must keep normal hot-water control text!
            self.assertIn("Elpriset styr laddningen", st["sv"]["hotwater"])

    def test_all_b4_hotwater_keys_and_no_forbidden_tokens(self) -> None:
        hw_keys = [
            ("off", {}),
            ("ai_learning_price", {"hw_level": "NORMAL", "mode": "normal", "warmup_ready_ts": FIXED_TS + 3 * 86400, "learning_enabled": True}),
            ("ai_learning_normal", {"warmup_ready_ts": FIXED_TS + 12 * 3600, "learning_enabled": True}),
            ("ai_no_day_price", {"hw_level": "CHEAP", "mode": "normal"}),
            ("ai_no_day_normal", {}),
            ("ai_charge", {"target_temp_c": 52}),
            ("ai_reached", {"target_temp_c": 52}),
            ("ai_closed", {}),
            ("ai_rest", {"min_temp_c": 42}),
            ("ai_floor", {"min_temp_c": 42, "target_temp_c": 46}),
            ("price", {"hw_level": "EXPENSIVE", "mode": "economy"}),
            ("price_no_data", {"mode": "normal"}),
            ("price_full", {"temp_c": 54.0, "norm_stop_c": 52.0}),
            ("floor", {"release_c": 43.0}),
            ("lux_shower", {"drop_c": 7.0}),
            ("lux_low", {"temp_c": 36.0}),
            ("solar", {"mode": "normal"}),
            ("away_eco", {}),
            ("away_stop", {}),
            ("peak", {}),
            ("hold", {"mode": "normal", "left_min": 35}),
        ]
        for rk, rargs in hw_keys:
            ev = _base_ev(hotwater={**_base_ev()["hotwater"], "reason_key": rk, "reason_args": rargs, "demand_mode": rargs.get("mode", "normal")})
            st = build_status("active", _base_tel(), ev, _ctx())
            for lang in ("sv", "en"):
                hw_txt = st[lang]["hotwater"]
                self.assertTrue(hw_txt, f"Empty {lang} hotwater for {rk}")
                for bad in ("NORMAL", "VERY_CHEAP", "CHEAP", "EXPENSIVE", "VERY_EXPENSIVE", "blocked", "None", "nan", "Normal (", "..", "  "):
                    self.assertNotIn(bad, hw_txt, f"Forbidden {bad!r} in {lang} hotwater for {rk}: {hw_txt}")

    def test_price_hw_mode_matrix_clean(self) -> None:
        forbidden = ("NORMAL", "VERY_CHEAP", "CHEAP", "EXPENSIVE", "VERY_EXPENSIVE", "blocked", "None", "nan", "Normal (", "..", "  ")
        for op_mode in ("active", "simulation", "paused"):
            for lvl in ("VERY_CHEAP", "CHEAP", "NORMAL", "EXPENSIVE", "VERY_EXPENSIVE"):
                for hw_mode in ("blocked", "economy", "normal", "luxury"):
                    ev = _base_ev(
                        price={**_base_ev()["price"], "heat_level": lvl, "hw_level": lvl},
                        hotwater={
                            **_base_ev()["hotwater"],
                            "demand_mode": hw_mode,
                            "reason_key": "price",
                            "reason_args": {"hw_level": lvl, "mode": hw_mode},
                        },
                    )
                    st = build_status(op_mode, _base_tel(), ev, _ctx())
                    for lang in ("sv", "en"):
                        full = " ".join(v for v in st[lang].values() if v)
                        for bad in forbidden:
                            self.assertNotIn(bad, full, f"Found {bad!r} for {op_mode}/{lvl}/{hw_mode}/{lang}: {full}")

    def test_half_degree_deadband_never_says_rounded(self) -> None:
        for cur in (1.0, 0.0):
            ev = _base_ev(combined={**_base_ev()["combined"], "raw_s1": 0.5, "offset_s1": cur})
            st = build_status("active", _base_tel(current_offset_s1=cur), ev, _ctx())
            exp_sv = (
                "Kurvan ligger kvar på ditt grundläge +1. Skillnaden är för liten för att sänka den."
                if cur == 1.0
                else "Därför är kurvan sänkt från ditt grundläge +1 till 0."
            )
            self.assertIn(exp_sv, st["sv"]["why"])
            self.assertNotIn("avrundas", st["sv"]["why"].lower())
            self.assertNotIn("rounded", st["en"]["why"].lower())

    def test_paused_never_says_would_change_or_controls(self) -> None:
        ev = _base_ev(combined={**_base_ev()["combined"], "offset_s1": 2.0})
        st = build_status("paused", _base_tel(current_offset_s1=1.0), ev, _ctx())
        self.assertIn("NibePilot är pausad", st["sv"]["mode_note"])
        self.assertNotIn("NibePilot styr", st["sv"]["headline"] + st["sv"]["mode_note"])
        log_sv, log_en = explain_cycle("paused", _base_tel(current_offset_s1=1.0), ev)
        self.assertNotIn("skulle ändra", log_sv.lower())
        self.assertNotIn("would change", log_en.lower())
        self.assertIn("pausad", log_sv.lower())

    def test_uncontrollable_hotwater_never_claims_control(self) -> None:
        ev = _base_ev(hotwater={**_base_ev()["hotwater"], "controllable": False, "demand_mode": "normal", "reason_key": "ai_charge"})
        st = build_status("active", _base_tel(), ev, _ctx(can_write=True, control_beta="s_modbus"))
        self.assertIn("Pumpen sköter varmvattnet själv. NibePilot kan inte styra det på den här anslutningen.", st["sv"]["hotwater"])
        self.assertNotIn("Laddas till", st["sv"]["hotwater"])
        self.assertNotIn("Charging to", st["en"]["hotwater"])

    def test_explain_cycle_reports_hw_only_write(self) -> None:
        ev = _base_ev(hotwater={**_base_ev()["hotwater"], "demand_mode": "economy", "reason_key": "price", "reason_args": {"hw_level": "EXPENSIVE", "mode": "economy"}})
        sv, en = explain_cycle("active", _base_tel(), ev, actions=[{"target": "select.hw_mode_47041", "value": "economy"}])
        self.assertTrue(sv.startswith("Ändrade varmvattnet till Ekonomi."))
        self.assertTrue(en.startswith("Changed hot water to Economy."))

    def test_warmup_ready_ts_handles_53_week_year_and_disabled_learning(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            eng = VvAiEngine(data_dir=d, seed_demo=False)
            # Mark all odd hours observed, leave even hour 0 (Monday 00:00) missing.
            eng.store["observed_odd"] = [True] * 168
            eng.store["observed_even"] = [True] * 168
            eng.store["observed_even"][0] = False
            # Start in week 52 (2026-12-23, even). Week 53 (2026-12-28) is odd,
            # week 1 (2027-01-04) is odd, so next even Monday 00:00 is week 2 (2027-01-11)!
            ready_ts = eng._compute_warmup_ready_ts({"vv_ai_learning_enabled": True}, FIXED_TS, cycle_weeks=2, tz_name=TZ)
            self.assertIsNotNone(ready_ts)
            wk, parity = iso_week_info(ready_ts, TZ)
            self.assertEqual((wk, parity), (2, "even"))
            self.assertEqual(week_hour_index(ready_ts, TZ), 0)

            # Disabled learning returns None and text has no time estimate.
            self.assertIsNone(eng._compute_warmup_ready_ts({"vv_ai_learning_enabled": False}, FIXED_TS, cycle_weeks=2, tz_name=TZ))
            ev_off = _base_ev(
                hotwater={
                    **_base_ev()["hotwater"],
                    "reason_key": "ai_learning_price",
                    "reason_args": {"hw_level": "NORMAL", "mode": "normal", "warmup_ready_ts": None, "learning_enabled": False},
                },
                vv_ai={**_base_ev()["vv_ai"], "learning_enabled": False, "warmup_ready_ts": None},
            )
            st_off = build_status("active", _base_tel(), ev_off, _ctx())
            self.assertIn("Duschinlärningen är avstängd, så elpriset styr laddningen.", st_off["sv"]["hotwater"])
            self.assertNotIn("cirka", st_off["sv"]["hotwater"])

    def test_post_guard_values_sum_to_raw_s1(self) -> None:
        from backend.engine.controller import ControlEngine
        with tempfile.TemporaryDirectory() as d:
            eng = ControlEngine(data_dir=d, seed_demo=False)
            cfg = {
                "operation_mode": "active",
                "pump_profile": {"climate_systems": 1, "pump_type": "ground"},
                "pump_settings": {"base_offset_s1": 1.0},
                "safety": {
                    "min_total_offset": -4.0,
                    "max_total_offset": 4.0,
                    "heater_guard_enabled": True,
                    "heater_start_dm": -400.0,
                    "heater_margin_dm": 90.0,
                    "heater_start_from_pump": False,
                },
                "indoor": {"enabled": True},
                "weather": {"enabled": False},
                "price": {"enabled": True},
                "hotwater": {"enabled": False},
            }
            tel = _base_tel(degree_minutes=-350.0, outdoor_temp=0.0)
            comb = eng._combine_and_guard(
                cfg,
                tel,
                {"enabled": True, "offset_s1": -0.5, "effective_indoor_temp_s1": 21.3, "target_s1": 21.0},
                {"enabled": False, "offset": 0.0},
                {"enabled": True, "offset": 2.0, "heat_level": "VERY_CHEAP"},
                now_ts=FIXED_TS,
            )
            # Heater guard zeroes the +2.0 price boost.
            self.assertEqual(comb["price_applied"], 0.0)
            self.assertIn("boost_blocked", comb["guard_rules"])
            total = comb["base_offset_s1"] + comb["indoor_applied_s1"] + comb["weather_applied"] + comb["price_applied"] + comb["away_curve_adj"] + comb["peak_curve_adj"]
            self.assertAlmostEqual(total, comb["raw_s1"], places=2)

    def test_classify_safety_block_and_ha_sensor_attrs(self) -> None:
        cfg = {"operation_mode": "active", "safety": {"external_controller_active": True}}
        blk = classify_safety_block(cfg, _base_tel(), _base_ev())
        self.assertEqual(blk, {"scope": "all", "code": "external", "args": {}})

        # Publish status sensors preserves state & exposes headline/details attributes.
        ha = HomeAssistantClient()
        ha.token, ha.base_url = "tok", "http://mock/api"
        posted = []

        async def fake_http(method, path, payload=None):
            posted.append((path, payload))
            return {}

        ha._http = fake_http  # type: ignore[method-assign]
        ev = _base_ev()
        ev["status"] = build_status("active", _base_tel(), ev, _ctx())
        p_cfg = {
            "operation_mode": "active",
            "pump_profile": {"model_id": "f1245", "pump_series": "f_series", "connection_type": "nibegw"},
            "ha_publish": {"enabled": True, "entity_prefix": "nibepilot"},
            "entities": {"hotwater_demand_mode": "select.hw_mode"},
        }
        asyncio.run(ha.publish_status_sensors(p_cfg, ev))
        st_post = next(p[1] for p in posted if p[0] == "/states/sensor.nibepilot_status")
        self.assertEqual(st_post["state"], "active")
        self.assertEqual(st_post["attributes"]["headline_sv"], "Pumpen vilar, huset är varmt nog.")
        self.assertIn("Varmvatten 54,6 °C.", st_post["attributes"]["summary_sv"])
        self.assertIn("Ute 3,9 °C", st_post["attributes"]["details_sv"])


class TestPr99ReviewFixes(unittest.TestCase):
    def test_direction_vs_cause_matrix_never_contradicts(self) -> None:
        # (cause_name, expected_pull_dir (+1 up, -1 down), ev_override, tel_override)
        causes = [
            ("very_cheap", 1, {"price": {"heat_level": "VERY_CHEAP", "offset": 2.0}}, {}),
            ("cheap", 1, {"price": {"heat_level": "CHEAP", "offset": 1.0}}, {}),
            ("expensive", -1, {"price": {"heat_level": "EXPENSIVE", "offset": -1.0}}, {}),
            ("very_expensive", -1, {"price": {"heat_level": "VERY_EXPENSIVE", "offset": -2.0}}, {}),
            ("spike", -1, {"price": {"heat_level": "VERY_EXPENSIVE", "offset": -2.0, "spike": True}}, {}),
            (
                "cold_damp",
                -1,
                {"price": {"heat_level": "EXPENSIVE", "offset": -0.5, "cold_damp_factor": 0.5}},
                {},
            ),
            (
                "weather_colder",
                1,
                {
                    "price": {"enabled": False},
                    "weather": {"enabled": True, "offset": 1.0, "temp_component": 1.0, "forecast_temp": -5.0, "lookahead_hours": 6},
                    "combined": {"weather_applied": 1.0},
                },
                {},
            ),
            (
                "weather_warmer",
                -1,
                {
                    "price": {"enabled": False},
                    "weather": {"enabled": True, "offset": -1.0, "temp_component": -1.0, "forecast_temp": 8.0, "lookahead_hours": 6},
                    "combined": {"weather_applied": -1.0},
                },
                {},
            ),
            (
                "weather_wind",
                1,
                {
                    "price": {"enabled": False},
                    "weather": {"enabled": True, "offset": 1.0, "wind_component": 1.0, "forecast_wind": 10.0},
                    "combined": {"weather_applied": 1.0},
                },
                {},
            ),
            (
                "weather_sun",
                -1,
                {
                    "price": {"enabled": False},
                    "weather": {"enabled": True, "offset": -1.0, "sun_component": -1.0},
                    "combined": {"weather_applied": -1.0},
                },
                {},
            ),
            (
                "solar_export",
                1,
                {
                    "price": {"enabled": False},
                    "solar": {"enabled": True, "active": True, "export_w": 2500, "boost_applied": 1.0},
                },
                {},
            ),
            (
                "peak_shaving",
                -1,
                {
                    "price": {"enabled": False},
                    "combined": {"peak_shaving_active": True, "peak_limit_kw": 8.0},
                },
                {"house_power_kw": 10.2},
            ),
        ]
        # Scenarios: (label, op_mode, can_write, wrote, cur, new, block, expected_curve_dir)
        scenarios = [
            ("active_up", "active", True, True, 0.0, 1.0, None, 1),
            ("active_down", "active", True, True, 0.0, -1.0, None, -1),
            ("active_steady", "active", True, False, 0.0, 0.0, None, 0),
            ("simulation", "simulation", True, False, 0.0, 1.0, None, 0),
            ("paused", "paused", True, False, 0.0, -1.0, None, 0),
            ("monitor", "active", False, False, 0.0, 1.0, None, 0),
            ("blocked", "active", True, False, 0.0, -1.0, {"scope": "curve", "code": "foreign", "args": {"minutes": 45}}, 0),
        ]
        raise_claims_sv = ("så kurvan höjs", "höjs i förväg")
        lower_claims_sv = ("så kurvan sänks", "sänks i förväg", "Kurvan sänks för att hålla nere")
        raise_claims_en = ("so the curve is raised", "raised in advance")
        lower_claims_en = ("so the curve is lowered", "lowered in advance", "The curve is lowered to keep power down")

        for c_name, pull_dir, ev_ov, tel_ov in causes:
            for s_name, op_mode, can_write, wrote, cur, new, blk, curve_dir in scenarios:
                with self.subTest(cause=c_name, scenario=s_name):
                    ev = _base_ev(**ev_ov)
                    comb = dict(ev["combined"])
                    comb["offset_s1"] = new
                    if "price" in ev_ov and "offset" in ev_ov["price"]:
                        comb["price_applied"] = ev_ov["price"]["offset"]
                    if blk is not None:
                        ev["write_block"] = blk
                    ev["combined"] = comb
                    tel = _base_tel(current_offset_s1=cur, **tel_ov)
                    ctx = _ctx(can_write=can_write, wrote_physically=wrote, block=blk)
                    st = build_status(op_mode, tel, ev, ctx)
                    acts = [{"target": "number.offset_47011", "value": str(new), "key": "curve_offset_s1"}] if (wrote and op_mode == "active" and can_write) else None
                    log_sv, log_en = explain_cycle(op_mode if can_write else "simulation", tel, ev, acts)

                    # Strip the curve-change lead when checking cause wording claims.
                    for txt_sv in (st["sv"]["why"], log_sv):
                        if curve_dir <= 0:
                            for bad in raise_claims_sv:
                                self.assertNotIn(bad, txt_sv, f"Contradiction SV ({c_name}/{s_name}): {txt_sv}")
                        if curve_dir >= 0:
                            for bad in lower_claims_sv:
                                self.assertNotIn(bad, txt_sv, f"Contradiction SV ({c_name}/{s_name}): {txt_sv}")
                        if curve_dir == pull_dir and c_name == "cold_damp":
                            self.assertIn("så kurvan sänks mindre än vanligt.", txt_sv)
                        if curve_dir != pull_dir and c_name == "cold_damp" and s_name != "blocked":
                            self.assertIn("så priset drar ner kurvan mindre än vanligt.", txt_sv)
                    for txt_en in (st["en"]["why"], log_en):
                        if curve_dir <= 0:
                            for bad in raise_claims_en:
                                self.assertNotIn(bad, txt_en, f"Contradiction EN ({c_name}/{s_name}): {txt_en}")
                        if curve_dir >= 0:
                            for bad in lower_claims_en:
                                self.assertNotIn(bad, txt_en, f"Contradiction EN ({c_name}/{s_name}): {txt_en}")
                        if curve_dir == pull_dir and c_name == "cold_damp":
                            self.assertIn("so the curve is lowered less than usual.", txt_en)
                        if curve_dir != pull_dir and c_name == "cold_damp" and s_name != "blocked":
                            self.assertIn("so the price pulls the curve down less than usual.", txt_en)

        # Explicit counter-examples from review
        ev_ex1 = _base_ev(
            price={"heat_level": "VERY_EXPENSIVE", "offset": -2.0},
            combined={"offset_s1": -1.0, "raw_s1": -1.0, "price_applied": -2.0},
        )
        st_ex1 = build_status("active", _base_tel(current_offset_s1=-2.0), ev_ex1, _ctx(wrote_physically=True))
        self.assertIn("Kurvan höjdes från \u22122 till \u22121, men är fortfarande under ditt grundläge +1.", st_ex1["sv"]["why"])
        self.assertIn("Elen är mycket dyr nu, vilket drar kurvan nedåt.", st_ex1["sv"]["why"])

        ev_ex2 = _base_ev(
            price={"enabled": False},
            weather={"enabled": True, "offset": 1.0, "temp_component": 1.0, "forecast_temp": -4.0, "lookahead_hours": 6},
            combined={"offset_s1": -1.0, "raw_s1": -1.0, "weather_applied": 1.0},
        )
        st_ex2 = build_status("active", _base_tel(current_offset_s1=0.0), ev_ex2, _ctx(wrote_physically=True))
        self.assertIn("Kurvan sänktes från 0 till \u22121.", st_ex2["sv"]["why"])
        self.assertIn("Det blir kallare (\u22124 °C om 6 h), vilket drar kurvan uppåt.", st_ex2["sv"]["why"])

    def test_explain_cycle_action_keys_and_hw_precedence(self) -> None:
        ev = _base_ev(
            combined={"offset_s1": 2.0, "base_offset_s1": 1.0},
            hotwater={"enabled": True, "demand_mode": "economy", "reason_key": "price", "reason_args": {"hw_level": "EXPENSIVE", "mode": "economy"}},
        )
        tel = _base_tel(current_offset_s1=1.0)

        # 1. Swedish entity name with key AND without key (even though cur != new!)
        for act in (
            {"target": "select.nibe_varmvattenlage", "value": "economy", "key": "hotwater_demand_mode"},
            {"target": "select.nibe_varmvattenlage", "value": "economy"},
        ):
            sv, en = explain_cycle("active", tel, ev, actions=[act])
            self.assertTrue(sv.startswith("Ändrade varmvattnet till Ekonomi."), sv)
            self.assertTrue(en.startswith("Changed hot water to Economy."), en)
            self.assertNotIn("Höjde kurvan", sv)
            self.assertNotIn("Uppdaterade inställningen", sv)

        # 2. Temporary luxury with key AND without key
        for act in (
            {"target": "switch.temporary_lux_48132", "value": "on", "key": "hotwater_temp_lux"},
            {"target": "switch.temporary_lux_48132", "value": "on"},
        ):
            sv, en = explain_cycle("active", tel, ev, actions=[act])
            self.assertTrue(sv.startswith("Ändrade varmvattnet till tillfällig lyx."), sv)
            self.assertTrue(en.startswith("Changed hot water to temporary luxury."), en)

        # 3. Curve blocked (foreign change) + HW written -> HW leads AND curve block mentioned
        ev_blk = {**ev, "write_block": {"scope": "curve", "code": "foreign", "args": {"minutes": 45}}}
        sv_blk, en_blk = explain_cycle(
            "active",
            tel,
            ev_blk,
            actions=[{"target": "select.nibe_varmvattenlage", "value": "economy", "key": "hotwater_demand_mode"}],
        )
        self.assertTrue(sv_blk.startswith("Ändrade varmvattnet till Ekonomi."), sv_blk)
        self.assertIn("Kurvan ändrades utanför NibePilot", sv_blk)
        self.assertTrue(en_blk.startswith("Changed hot water to Economy."), en_blk)
        self.assertIn("The curve was changed outside NibePilot", en_blk)

        # 4. Curve + HW written together -> mentions both
        sv_both, en_both = explain_cycle(
            "active",
            tel,
            ev,
            actions=[
                {"target": "number.offset_47011", "value": "2.0", "key": "curve_offset_s1"},
                {"target": "select.nibe_varmvattenlage", "value": "economy", "key": "hotwater_demand_mode"},
            ],
        )
        self.assertIn("Höjde kurvan från +1 till +2.", sv_both)
        self.assertIn("Ändrade varmvattnet till Ekonomi.", sv_both)
        self.assertIn("Raised the curve from +1 to +2.", en_both)
        self.assertIn("Changed hot water to Economy.", en_both)

        # 5. Other action has descriptive name
        sv_dm, en_dm = explain_cycle(
            "active",
            tel,
            ev,
            actions=[{"target": "number.reg_43005", "value": "-100", "key": "degree_minutes_write"}],
        )
        self.assertTrue(sv_dm.startswith("Uppdaterade gradminuterna i pumpen."), sv_dm)
        self.assertTrue(en_dm.startswith("Updated degree minutes in the pump."), en_dm)

    def test_apply_controls_and_cap_fallback_emit_action_keys(self) -> None:
        from backend.ha_common import nibe_write_context

        ha = HomeAssistantClient()
        ha.token, ha.base_url, ha.mode = "tok", "http://mock/api", "supervisor"
        eid = "number.offset_47011"
        ha._last_states_cache[eid] = {"entity_id": eid, "state": "1", "attributes": {"min": -10, "max": 10, "step": 1}}

        async def fake_http(method, path, payload=None):
            return {}

        ha._http = fake_http  # type: ignore[method-assign]
        cfg = {
            "operation_mode": "active",
            "location": {"time_zone": TZ},
            "pump_profile": {"model_id": "f1245", "pump_series": "f_series", "connection_type": "nibegw", "climate_systems": 1},
            "pump_settings": {"base_offset_s1": 0.0},
            "entities": {"curve_offset_s1": eid},
        }
        ev = {"combined": {"auto_heating_enabled": True, "offset_s1": 2.0}, "hotwater": {}, "fan": {}}
        actions = asyncio.run(ha.apply_controls(cfg, ev))
        self.assertEqual(actions, [{"target": eid, "value": "2.0", "key": "curve_offset_s1"}])

        ha._last_states_cache[eid]["state"] = "2"
        with nibe_write_context("curve_offset_s1", cfg):
            fb = asyncio.run(ha.cap_fallback_to_base(eid, "curve_offset_s1", cfg, "cap"))
        self.assertEqual(fb, {"target": eid, "value": "0.0", "key": "curve_offset_s1"})

    def test_frontend_curve_now_reads_telemetry_not_target(self) -> None:
        app_js = (Path(__file__).resolve().parent.parent / "nibepilot/frontend/app.js").read_text(encoding="utf-8")
        # safetyLiveStrip "Kurvan nu" must read tel.current_offset_s1 with "–" fallback, never combRes.offset_s1
        self.assertIn("const curOffS1 =", app_js)
        self.assertIn("tel.current_offset_s1", app_js)
        strip_idx = app_js.index('renderStrip("safetyLiveStrip"')
        strip_block = app_js[strip_idx : strip_idx + 220]
        self.assertIn("lbl_total_offset", strip_block)
        self.assertIn("curOffS1Val", strip_block)
        self.assertNotIn("combRes.offset_s1", strip_block)
        # Overview "Kurvan nu" chip must also use tel.current_offset_s1 with "–" fallback when missing
        self.assertIn('const curveNowTxt = hasActualOff ? fmtChip(actualOff, true, true) : "\\u2013";', app_js)


if __name__ == "__main__":
    unittest.main()
