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
            "Inne 21,3 °C, mål 21,0 °C. Kurvan ligger kvar på +1. "
            "Uträkningen ger +0,5, men skillnaden är för liten för att ändra. "
            "Elpriset är normalt, så ingen prisjustering nu.",
        )
        self.assertEqual(
            st["sv"]["hotwater"],
            "Varmvatten 54,6 °C. Elpriset styr laddningen tills duschinlärningen är klar om cirka 5 dagar. "
            "Priset är normalt, så läget är Normal.",
        )
        self.assertEqual(
            st["sv"]["details"],
            "Ute 3,9 °C · framledning 31,7 °C · gradminuter \u221266 · elpris 1,40 kr/kWh · bas +1,0 · inne \u22120,5 · duschinlärning 210/336 h",
        )
        self.assertEqual(st["en"]["headline"], "The pump is resting, the house is warm enough.")
        self.assertIn("Indoor 21.3 °C, target 21.0 °C.", st["en"]["why"])
        self.assertIn("The calculation gives +0.5, but the difference is too small to change.", st["en"]["why"])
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
            exp_sv = "+1" if cur == 1.0 else "0"
            self.assertIn(f"Kurvan ligger kvar på {exp_sv}.", st["sv"]["why"])
            self.assertIn("Uträkningen ger +0,5, men skillnaden är för liten för att ändra.", st["sv"]["why"])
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


if __name__ == "__main__":
    unittest.main()
