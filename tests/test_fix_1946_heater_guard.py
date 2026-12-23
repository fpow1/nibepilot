"""v1.9.46 (#85): heater guard reads pump DM limits (47206/48072), rests above
additive outdoor stop temp (47376) with 24 h average, and adds 50 DM hysteresis
plus a buffer zone that blocks new boosts without immediately reverting raises.
"""

from __future__ import annotations

import copy
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import DEFAULT_CONFIG  # noqa: E402
from backend.engine.controller import ControlEngine  # noqa: E402
from backend.engine.explain import explain_cycle  # noqa: E402
from backend.entity_specs import (  # noqa: E402
    OPTIONAL_ENTITY_KEYS,
    entity_key_active,
    gate_context_from_config,
)
from backend.history_store import HistoryStore  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
BASE_TS = 1_797_900_000.0


def _cheap_slots(now: float) -> list:
    return [
        {"start_ts": now + h * 3600, "end_ts": now + (h + 1) * 3600, "price": 1.86 if h < 4 else 2.60}
        for h in range(16)
    ]


def _f750_cfg(from_pump: bool = True, start_dm: float = -400.0, margin_dm: float = 90.0) -> dict:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["location"]["time_zone"] = "Europe/Stockholm"
    cfg["operation_mode"] = "active"
    cfg["pump_profile"].update({
        "model_id": "f750",
        "pump_series": "f_series",
        "pump_type": "exhaust",
        "compressor_type": "inverter",
        "connection_type": "nibegw",
    })
    cfg["pump_settings"]["base_offset_s1"] = -1.0
    cfg["pump_settings"]["stop_additive_outdoor_c"] = 5.0  # must NEVER be used by guard
    cfg["price"].update({"enabled": True, "max_boost_offset": 2.0, "max_cut_offset": 2.0})
    cfg["indoor"].update({"enabled": False, "target_s1": 21.0})
    cfg["safety"].update({
        "heater_guard_enabled": True,
        "heater_start_from_pump": from_pump,
        "heater_start_dm": start_dm,
        "heater_margin_dm": margin_dm,
        "heater_guard_no_drop_below_c": -5.0,
        "heater_guard_block_price_drop": True,
    })
    return cfg


class TestHeaterGuard1946(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = ControlEngine(seed_demo=False)
        self.slots = _cheap_slots(BASE_TS)

    def test_2a_pump_limits_47206_minus_48072_prevent_false_block_on_f750(self) -> None:
        cfg = _f750_cfg(from_pump=True, start_dm=-400.0, margin_dm=90.0)
        tel = {
            "outdoor_temp": 3.9,
            "degree_minutes": -310.0,
            "dm_start_heating": -120.0,
            "dm_diff_start_additive": 1000.0,
            "heater_power": 0.0,
        }
        res = self.engine.evaluate(cfg, tel, [], self.slots, now_ts=BASE_TS + 60)
        comb = res["combined"]
        hg = comb["heater_guard"]
        self.assertEqual(hg["start_dm"], -1120.0)
        self.assertEqual(hg["start_source"], "pump")
        self.assertEqual(hg["floor_dm"], -1030.0)
        self.assertFalse(comb["heater_guard_active"])
        self.assertGreater(comb["offset_s1"], -1.0)
        self.assertIn("-1030", hg["summary_sv"])
        self.assertIn("-1120", hg["summary_sv"])
        self.assertIn("från pumpen", hg["summary_sv"])
        self.assertIn("from pump", hg["summary_en"])

    def test_2a_missing_or_unreasonable_pump_values_or_disabled_fallback_to_config(self) -> None:
        cases = [
            ({"dm_start_heating": -120.0}, True),
            ({"dm_diff_start_additive": 1000.0}, True),
            ({"dm_start_heating": 50.0, "dm_diff_start_additive": 1000.0}, True),
            ({"dm_start_heating": -1200.0, "dm_diff_start_additive": 1000.0}, True),
            ({"dm_start_heating": -120.0, "dm_diff_start_additive": 5.0}, True),
            ({"dm_start_heating": -120.0, "dm_diff_start_additive": 2500.0}, True),
            ({"dm_start_heating": -120.0, "dm_diff_start_additive": 1000.0}, False),
        ]
        for extra, from_pump in cases:
            eng = ControlEngine(seed_demo=False)
            cfg = _f750_cfg(from_pump=from_pump, start_dm=-400.0, margin_dm=90.0)
            tel = {"outdoor_temp": 3.9, "degree_minutes": -310.0, "heater_power": 0.0, **extra}
            hg = eng.evaluate(cfg, tel, [], self.slots, now_ts=BASE_TS + 60)["combined"]["heater_guard"]
            self.assertEqual(hg["start_dm"], -400.0, f"case={extra}, from_pump={from_pump}")
            self.assertEqual(hg["start_source"], "config")
            self.assertEqual(hg["floor_dm"], -310.0)

    def test_2a_gates_f750_f370_and_s_series(self) -> None:
        self.assertIn("dm_diff_start_additive", OPTIONAL_ENTITY_KEYS)
        cfg_f750 = _f750_cfg()
        ctx_f750 = gate_context_from_config(cfg_f750)
        self.assertTrue(entity_key_active("dm_start_heating", ctx_f750))
        self.assertTrue(entity_key_active("dm_diff_start_additive", ctx_f750))

        cfg_off = copy.deepcopy(cfg_f750)
        cfg_off["safety"]["heater_guard_enabled"] = False
        ctx_off = gate_context_from_config(cfg_off)
        self.assertFalse(entity_key_active("dm_start_heating", ctx_off))
        self.assertFalse(entity_key_active("dm_diff_start_additive", ctx_off))

        cfg_s = copy.deepcopy(cfg_f750)
        cfg_s["pump_profile"].update({"model_id": "s1255", "pump_series": "s_series", "connection_type": "modbus_tcp"})
        ctx_s = gate_context_from_config(cfg_s)
        self.assertFalse(entity_key_active("dm_diff_start_additive", ctx_s))

        # F370 without 48072 falls back safely to config
        cfg_f370 = copy.deepcopy(cfg_f750)
        cfg_f370["pump_profile"].update({"model_id": "f370"})
        tel = {"outdoor_temp": 2.0, "degree_minutes": -310.0, "dm_start_heating": -60.0, "heater_power": 0.0}
        hg = self.engine.evaluate(cfg_f370, tel, [], self.slots, now_ts=BASE_TS + 60)["combined"]["heater_guard"]
        self.assertEqual(hg["start_source"], "config")
        self.assertEqual(hg["floor_dm"], -310.0)

    def test_2b_rests_only_when_both_current_and_24h_avg_above_pump_stop(self) -> None:
        cfg = _f750_cfg(from_pump=True, start_dm=-400.0, margin_dm=90.0)
        # Resting: outdoor 3.9 >= 1.0 + 1.0 AND 24h avg 3.5 >= 2.0
        tel_rest = {
            "outdoor_temp": 3.9,
            "_outdoor_avg_24h": 3.5,
            "stop_additive_outdoor_c": 1.0,
            "degree_minutes": -310.0,
            "heater_power": 0.0,
        }
        res_rest = self.engine.evaluate(cfg, tel_rest, [], self.slots, now_ts=BASE_TS + 60)
        self.assertTrue(res_rest["combined"]["heater_guard"]["resting"])
        self.assertFalse(res_rest["combined"]["heater_guard_active"])
        self.assertGreater(res_rest["combined"]["offset_s1"], -1.0)
        self.assertIn("vilar", res_rest["combined"]["heater_guard"]["summary_sv"])
        self.assertIn("resting", res_rest["combined"]["heater_guard"]["summary_en"])

        # Current above, 24h avg below -> guard stays active!
        eng2 = ControlEngine(seed_demo=False)
        tel_avg_low = dict(tel_rest, _outdoor_avg_24h=1.5)
        res_avg_low = eng2.evaluate(cfg, tel_avg_low, [], self.slots, now_ts=BASE_TS + 60)
        self.assertFalse(res_avg_low["combined"]["heater_guard"]["resting"])
        self.assertTrue(res_avg_low["combined"]["heater_guard_active"])

        # Missing 24h avg -> guard stays active!
        eng3 = ControlEngine(seed_demo=False)
        tel_no_avg = {k: v for k, v in tel_rest.items() if k != "_outdoor_avg_24h"}
        res_no_avg = eng3.evaluate(cfg, tel_no_avg, [], self.slots, now_ts=BASE_TS + 60)
        self.assertFalse(res_no_avg["combined"]["heater_guard"]["resting"])
        self.assertTrue(res_no_avg["combined"]["heater_guard_active"])

        # Missing telemetry stop_additive_outdoor_c -> NEVER uses pump_settings default!
        eng4 = ControlEngine(seed_demo=False)
        tel_no_stop = {
            "outdoor_temp": 10.0,
            "_outdoor_avg_24h": 10.0,
            "degree_minutes": -310.0,
            "heater_power": 0.0,
        }
        res_no_stop = eng4.evaluate(cfg, tel_no_stop, [], self.slots, now_ts=BASE_TS + 60)
        self.assertFalse(res_no_stop["combined"]["heater_guard"]["resting"])
        self.assertTrue(res_no_stop["combined"]["heater_guard_active"])

        # Aux heater running despite warm outdoor -> guard ALWAYS active!
        eng5 = ControlEngine(seed_demo=False)
        tel_on = dict(tel_rest, heater_power=3.0)
        res_on = eng5.evaluate(cfg, tel_on, [], self.slots, now_ts=BASE_TS + 60)
        self.assertFalse(res_on["combined"]["heater_guard"]["resting"])
        self.assertTrue(res_on["combined"]["heater_guard_active"])

    def test_2b_cold_rule_a_and_no_drop_below_still_apply_when_pump_blocks_additive(self) -> None:
        cfg = _f750_cfg(from_pump=False, start_dm=-400.0, margin_dm=90.0)
        cfg["safety"]["heater_guard_no_drop_below_c"] = -5.0
        # Strange pump stop temp -15 while outdoor is -10 (24h avg -10) -> Rule A still damps boost
        tel = {
            "outdoor_temp": -10.0,
            "_outdoor_avg_24h": -10.0,
            "stop_additive_outdoor_c": -15.0,
            "degree_minutes": -310.0,
            "heater_power": 0.0,
        }
        res = self.engine.evaluate(cfg, tel, [], self.slots, now_ts=BASE_TS + 60)
        self.assertTrue(res["combined"]["heater_guard_active"])
        self.assertLess(res["combined"]["raw_s1"], -1.0 + res["price"]["offset"])

    def test_2c_hysteresis_and_buffer_zone_behavior(self) -> None:
        cfg = _f750_cfg(from_pump=False, start_dm=-400.0, margin_dm=90.0)
        # Floor = -310, Release = -260

        # 1) Droidgren's 02:30 at GM -310: no raise at all (blocked from start)
        eng1 = ControlEngine(seed_demo=False)
        tel = {"outdoor_temp": 3.9, "degree_minutes": -310.0, "heater_power": 0.0, "current_offset_s1": -1.0}
        res = eng1.evaluate(cfg, tel, [], self.slots, now_ts=BASE_TS + 60)
        self.assertTrue(res["combined"]["heater_guard_active"])
        self.assertEqual(res["combined"]["offset_s1"], -1.0)

        # Still latched inside buffer zone (-280 <= -260)
        tel2 = dict(tel, degree_minutes=-280.0)
        res2 = eng1.evaluate(cfg, tel2, [], self.slots, now_ts=BASE_TS + 120)
        self.assertTrue(res2["combined"]["heater_guard_active"])
        self.assertEqual(res2["combined"]["offset_s1"], -1.0)

        # Releases above -260 (-259)
        tel3 = dict(tel, degree_minutes=-259.0)
        res3 = eng1.evaluate(cfg, tel3, [], self.slots, now_ts=BASE_TS + 180)
        self.assertFalse(res3["combined"]["heater_guard_active"])
        self.assertGreater(res3["combined"]["offset_s1"], -1.0)

        # 2) New boost cannot start inside buffer zone (-280) when not previously boosting
        eng2 = ControlEngine(seed_demo=False)
        res_buf_new = eng2.evaluate(cfg, dict(tel, degree_minutes=-280.0), [], self.slots, now_ts=BASE_TS + 60)
        self.assertTrue(res_buf_new["combined"]["heater_guard_active"])
        self.assertEqual(res_buf_new["combined"]["offset_s1"], -1.0)

        # 3) Ongoing boost (started at -200) continues inside buffer zone (-280) until floor (-310)
        eng3 = ControlEngine(seed_demo=False)
        res_start = eng3.evaluate(cfg, dict(tel, degree_minutes=-200.0), [], self.slots, now_ts=BASE_TS + 60)
        self.assertGreater(res_start["combined"]["offset_s1"], -1.0)
        res_cont = eng3.evaluate(cfg, dict(tel, degree_minutes=-280.0), [], self.slots, now_ts=BASE_TS + 120)
        self.assertGreater(res_cont["combined"]["offset_s1"], -1.0)
        self.assertFalse(res_cont["combined"]["heater_guard_active"])

        # 4) Buffer zone alone does NOT pause a price cut
        eng4 = ControlEngine(seed_demo=False)
        exp_slots = [
            {"start_ts": BASE_TS + h * 3600, "end_ts": BASE_TS + (h + 1) * 3600, "price": 4.0 if h < 4 else 1.2}
            for h in range(16)
        ]
        res_cut = eng4.evaluate(cfg, dict(tel, degree_minutes=-280.0), [], exp_slots, now_ts=BASE_TS + 60)
        self.assertLess(res_cut["price"]["offset"], 0.0)
        self.assertLess(res_cut["combined"]["raw_s1"], -1.0)

        # 5) Mode switch resets latch
        cfg_sim = copy.deepcopy(cfg)
        cfg_sim["operation_mode"] = "simulation"
        res_sim = eng1.evaluate(cfg_sim, dict(tel, degree_minutes=-310.0), [], self.slots, now_ts=BASE_TS + 240)
        self.assertTrue(res_sim["combined"]["heater_guard_active"])
        cfg_act = copy.deepcopy(cfg)
        cfg_act["operation_mode"] = "active"
        eng1.evaluate(cfg_act, dict(tel, degree_minutes=-280.0), [], self.slots, now_ts=BASE_TS + 300)
        # Should have been reset on mode switch (buffer zone blocks new boost, NOT latched for Rule D)
        self.assertFalse(eng1._heater_guard_latched)

    def test_2d_history_outdoor_avg_24h_and_explain(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            hs = HistoryStore(data_dir=tmpdir)
            self.assertIsNone(hs.outdoor_avg_24h(now_ts=BASE_TS))
            # Single sample -> insufficient coverage -> None
            with hs._conn_ctx() as conn:
                conn.execute("INSERT INTO telemetry (ts, outdoor_temp) VALUES (?, ?)", (BASE_TS - 1800, 4.0))
                conn.commit()
            self.assertIsNone(hs.outdoor_avg_24h(now_ts=BASE_TS))

        # Long outage: 12 hours covered, 12 hours missing -> None
        with tempfile.TemporaryDirectory() as tmpdir:
            hs = HistoryStore(data_dir=tmpdir)
            with hs._conn_ctx() as conn:
                for h in range(12):
                    conn.execute("INSERT INTO telemetry (ts, outdoor_temp) VALUES (?, ?)", (BASE_TS - (h + 0.5) * 3600, 3.0))
                conn.commit()
            self.assertIsNone(hs.outdoor_avg_24h(now_ts=BASE_TS))

        # 19 of 24 hours covered (5h outage) -> None
        with tempfile.TemporaryDirectory() as tmpdir:
            hs = HistoryStore(data_dir=tmpdir)
            with hs._conn_ctx() as conn:
                for h in range(19):
                    conn.execute("INSERT INTO telemetry (ts, outdoor_temp) VALUES (?, ?)", (BASE_TS - (h + 0.5) * 3600, 3.0))
                conn.commit()
            self.assertIsNone(hs.outdoor_avg_24h(now_ts=BASE_TS))

        # 20 of 24 hours covered -> valid hourly-bucketed mean
        with tempfile.TemporaryDirectory() as tmpdir:
            hs = HistoryStore(data_dir=tmpdir)
            with hs._conn_ctx() as conn:
                for h in range(20):
                    val = 2.0 if h < 10 else 4.0
                    conn.execute("INSERT INTO telemetry (ts, outdoor_temp) VALUES (?, ?)", (BASE_TS - (h + 0.5) * 3600, val))
                # Extra dense sampling inside one bucket must not skew the 24h mean
                for m in range(1, 6):
                    conn.execute("INSERT INTO telemetry (ts, outdoor_temp) VALUES (?, ?)", (BASE_TS - 1800 + m * 60, 2.0))
                conn.commit()
            self.assertAlmostEqual(hs.outdoor_avg_24h(now_ts=BASE_TS), 3.0, places=2)

        # All 24 hours covered (row >24h old ignored) -> valid mean
        with tempfile.TemporaryDirectory() as tmpdir:
            hs = HistoryStore(data_dir=tmpdir)
            with hs._conn_ctx() as conn:
                for h in range(24):
                    val = 2.0 if h < 12 else 4.0
                    conn.execute("INSERT INTO telemetry (ts, outdoor_temp) VALUES (?, ?)", (BASE_TS - (h + 0.5) * 3600, val))
                conn.execute("INSERT INTO telemetry (ts, outdoor_temp) VALUES (?, ?)", (BASE_TS - 90000, -10.0))
                conn.commit()
            self.assertAlmostEqual(hs.outdoor_avg_24h(now_ts=BASE_TS), 3.0, places=2)

        cfg = _f750_cfg(from_pump=False, start_dm=-400.0, margin_dm=90.0)
        tel = {"outdoor_temp": 3.9, "degree_minutes": -310.0, "heater_power": 0.0, "current_offset_s1": -1.0}
        ev = self.engine.evaluate(cfg, tel, [], self.slots, now_ts=BASE_TS + 60)
        sv, en = explain_cycle("active", tel, ev, [])
        self.assertIn("Elpatronen är nära att starta", sv)
        self.assertIn("gradminuter \u2212310", sv)
        self.assertIn("electric heater is close to starting", en)
        self.assertIn("degree minutes \u2212310", en)


if __name__ == "__main__":
    unittest.main()
