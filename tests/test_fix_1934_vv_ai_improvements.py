"""Regression tests for v1.9.34 VV-AI improvements, 2-week cycles, warmup gate, and Lux/Period HW fixes."""

from __future__ import annotations

import asyncio
import copy
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import DEFAULT_CONFIG, validate_config_patch  # noqa: E402
from backend.engine.controller import ControlEngine  # noqa: E402
from backend.engine.vv_ai import VvAiEngine, iso_week_info, week_hour_index  # noqa: E402
from backend.ha_client import HomeAssistantClient  # noqa: E402
from backend.ha_common import nibe_write_context  # noqa: E402


class TestVvAiImprovementsV1934(unittest.TestCase):
    def test_default_preheat_is_1h_and_config_validation_rules(self) -> None:
        self.assertEqual(DEFAULT_CONFIG["hotwater"]["vv_ai_preheat_hours"], 1)
        self.assertEqual(DEFAULT_CONFIG["hotwater"]["vv_ai_cycle_weeks"], 1)
        self.assertTrue(DEFAULT_CONFIG["hotwater"]["vv_ai_require_full_cycle"])

        merged_2w = copy.deepcopy(DEFAULT_CONFIG)
        merged_2w["hotwater"]["vv_ai_cycle_weeks"] = 2
        merged_2w["hotwater"]["vv_ai_require_full_cycle"] = False
        validate_config_patch(
            {"hotwater": {"vv_ai_cycle_weeks": 2, "vv_ai_require_full_cycle": False}},
            merged_2w,
            reject_unknown=True,
        )

        bad = copy.deepcopy(DEFAULT_CONFIG)
        bad["hotwater"]["vv_ai_cycle_weeks"] = 3
        with self.assertRaises(ValueError):
            validate_config_patch({"hotwater": {"vv_ai_cycle_weeks": 3}}, bad, reject_unknown=True)

    def test_target_reached_closes_period_hw_immediately_and_persists_across_restart(self) -> None:
        tz = timezone(timedelta(hours=1))
        # Monday 2026-12-14 (ISO week 51, odd): learned shower peak at 20:00
        # 2h preheat window -> 18:00 and 19:00 planned
        t_1815 = datetime(2026, 12, 14, 18, 15, tzinfo=tz).timestamp()
        t_1825 = datetime(2026, 12, 14, 18, 25, tzinfo=tz).timestamp()
        t_1912 = datetime(2026, 12, 14, 19, 12, tzinfo=tz).timestamp()

        with tempfile.TemporaryDirectory() as tmp:
            eng = ControlEngine(data_dir=tmp, seed_demo=False)
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["hotwater"].update(
                {
                    "enabled": True,
                    "strategy": "vv_ai",
                    "vv_ai_use_price": False,
                    "vv_ai_preheat_hours": 2,
                    "stop_temp_normal_c": 50.0,
                }
            )
            peak_idx = week_hour_index(datetime(2026, 12, 14, 20, 0, tzinfo=tz).timestamp())
            eng.vv_ai.store["profile"][peak_idx] = 4.2
            eng.vv_ai.store["observed_168"] = [True] * 168

            # 18:15: BT7 46 C < 50 C -> charges in Normal, WITHOUT Temporary Lux
            res1 = eng.evaluate(cfg, {"hotwater_top": 46.0, "hw_stop_normal": 50.0}, [], [], now_ts=t_1815)
            self.assertTrue(res1["vv_ai"]["want_heat"])
            self.assertEqual(res1["hotwater"]["demand_mode"], "normal")
            self.assertFalse(res1["hotwater"]["block_hw"])
            self.assertFalse(res1["hotwater"]["trigger_temp_lux"])

            # 18:25: BT7 hits 50.2 C -> Period HW MUST be closed (blocked) immediately!
            res2 = eng.evaluate(cfg, {"hotwater_top": 50.2, "hw_stop_normal": 50.0}, [], [], now_ts=t_1825)
            self.assertFalse(res2["vv_ai"]["want_heat"])
            self.assertEqual(res2["vv_ai"]["demand_mode"], "blocked")
            self.assertEqual(res2["hotwater"]["demand_mode"], "blocked")
            self.assertTrue(res2["hotwater"]["block_hw"])
            self.assertFalse(res2["hotwater"]["trigger_temp_lux"])

            # Restart engine from disk and evaluate at 19:12 with BT7 cooled to 49.0 C:
            # window must remain closed until 20:00 (no 19:12 top-up!)
            eng_restarted = ControlEngine(data_dir=tmp, seed_demo=False)
            res3 = eng_restarted.evaluate(cfg, {"hotwater_top": 49.0, "hw_stop_normal": 50.0}, [], [], now_ts=t_1912)
            self.assertFalse(res3["vv_ai"]["want_heat"])
            self.assertEqual(res3["hotwater"]["demand_mode"], "blocked")
            self.assertTrue(res3["hotwater"]["block_hw"])

    def test_no_temporary_lux_for_comfort_floor_eco_or_normal_only_luxury(self) -> None:
        tz = timezone(timedelta(hours=1))
        t_charge = datetime(2026, 12, 14, 18, 10, tzinfo=tz).timestamp()
        peak_idx = week_hour_index(datetime(2026, 12, 14, 20, 0, tzinfo=tz).timestamp())

        for case_name, day_drop, bt7, expect_mode, expect_lux in [
            ("comfort_floor", 0.0, 41.5, "normal", False),
            ("economy", 1.5, 45.0, "economy", False),
            ("normal", 4.0, 47.0, "normal", False),
            ("luxury", 8.0, 50.0, "luxury", True),
        ]:
            with self.subTest(case=case_name):
                with tempfile.TemporaryDirectory() as tmp:
                    eng = ControlEngine(data_dir=tmp, seed_demo=False)
                    cfg = copy.deepcopy(DEFAULT_CONFIG)
                    cfg["hotwater"].update(
                        {
                            "enabled": True,
                            "strategy": "vv_ai",
                            "vv_ai_use_price": False,
                            "vv_ai_preheat_hours": 2,
                            "min_comfort_temp_c": 42.0,
                        }
                    )
                    if day_drop > 0:
                        eng.vv_ai.store["profile"][peak_idx] = day_drop
                    else:
                        eng.vv_ai.store["profile"][(peak_idx - 12) % 168] = 4.0
                    eng.vv_ai.store["observed_168"] = [True] * 168

                    res = eng.evaluate(cfg, {"hotwater_top": bt7}, [], [], now_ts=t_charge)
                    self.assertTrue(res["vv_ai"]["want_heat"])
                    self.assertEqual(res["hotwater"]["demand_mode"], expect_mode)
                    self.assertEqual(res["hotwater"]["trigger_temp_lux"], expect_lux)
                    self.assertFalse(res["hotwater"]["block_hw"])

    def test_ha_writes_prefers_one_time_increase_over_3h(self) -> None:
        async def _run() -> None:
            ha = HomeAssistantClient()
            ha._last_states_cache["select.temporary_lux_48132"] = {
                "entity_id": "select.temporary_lux_48132",
                "state": "OFF",
                "attributes": {"options": ["OFF", "3H", "6H", "12H", "ONE TIME INCREASE"]},
            }
            chosen = []

            async def fake_http(method: str, path: str, payload=None):
                if path == "/services/select/select_option":
                    chosen.append(payload["option"])
                    ha._last_states_cache[payload["entity_id"]]["state"] = payload["option"]
                return {}

            ha._http = fake_http  # type: ignore[method-assign]
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["pump_profile"].update({"model_id": "f1245", "pump_series": "f_series", "connection_type": "nibegw"})
            with nibe_write_context("hotwater_temp_lux", cfg):
                ok = await ha._select_option_fuzzy_if_changed("select.temporary_lux_48132", "one_time")
            self.assertTrue(ok)
            self.assertEqual(chosen, ["ONE TIME INCREASE"])

        asyncio.run(_run())

    def test_1h_preheat_selects_only_single_cheapest_hour(self) -> None:
        tz = timezone(timedelta(hours=1))
        t_13 = datetime(2026, 12, 14, 13, 0, tzinfo=tz).timestamp()
        t_18 = datetime(2026, 12, 14, 18, 0, tzinfo=tz).timestamp()
        t_19 = datetime(2026, 12, 14, 19, 0, tzinfo=tz).timestamp()
        t_20 = datetime(2026, 12, 14, 20, 0, tzinfo=tz).timestamp()

        with tempfile.TemporaryDirectory() as tmp:
            eng = ControlEngine(data_dir=tmp, seed_demo=False)
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["hotwater"].update(
                {
                    "enabled": True,
                    "strategy": "vv_ai",
                    "vv_ai_use_price": True,
                    "vv_ai_preheat_hours": 1,
                    "vv_ai_price_window_hours": 7,
                }
            )
            peak_idx = week_hour_index(t_20)
            eng.vv_ai.store["profile"][peak_idx] = 4.5
            eng.vv_ai.store["observed_168"] = [True] * 168

            # 18:00 is 4.50 kr/kWh, 19:00 is 3.89 kr/kWh; earlier hours 5.00 kr/kWh
            slots = []
            for h in range(13, 21):
                st = datetime(2026, 12, 14, h, 0, tzinfo=tz).timestamp()
                price = 3.89 if h == 19 else (4.50 if h == 18 else 5.00)
                slots.append({"start_ts": st, "end_ts": st + 3600, "price": price})

            res_18 = eng.evaluate(cfg, {"hotwater_top": 46.0}, [], slots, now_ts=t_18)
            idx_18 = week_hour_index(t_18)
            idx_19 = week_hour_index(t_19)
            self.assertFalse(res_18["vv_ai"]["cheap_mask_168"][idx_18])
            self.assertTrue(res_18["vv_ai"]["cheap_mask_168"][idx_19])
            self.assertEqual(sum(1 for b in res_18["vv_ai"]["cheap_mask_168"] if b), 1)
            self.assertEqual(res_18["hotwater"]["demand_mode"], "blocked")
            self.assertTrue(res_18["hotwater"]["block_hw"])

            res_19 = eng.evaluate(cfg, {"hotwater_top": 46.0}, [], slots, now_ts=t_19)
            self.assertTrue(res_19["vv_ai"]["want_heat"])
            self.assertEqual(res_19["hotwater"]["demand_mode"], "normal")
            self.assertFalse(res_19["hotwater"]["block_hw"])

            # Verify 36h schedule evaluated at 13:00 also marks ONLY 19:00 active and 18:00 blocked
            res_13 = eng.evaluate(cfg, {"hotwater_top": 46.0}, [], slots, now_ts=t_13)
            sched_by_ts = {int(s["ts"]): s for s in res_13["schedule"]}
            self.assertEqual(sched_by_ts[int(t_18)]["hw_mode"], "blocked")
            self.assertEqual(sched_by_ts[int(t_19)]["hw_mode"], "normal")

    def test_warmup_gate_and_parallel_background_learning_under_price_levels(self) -> None:
        tz = timezone(timedelta(hours=1))
        t0 = datetime(2026, 12, 14, 10, 0, tzinfo=tz).timestamp()

        slots = [
            {
                "start_ts": t0 + h * 3600,
                "end_ts": t0 + (h + 1) * 3600,
                "price": 3.50 if h == 0 else (0.20 + 0.1 * (h % 5)),
            }
            for h in range(24)
        ]

        with tempfile.TemporaryDirectory() as tmp:
            eng = ControlEngine(data_dir=tmp, seed_demo=False)
            # Run with strategy="price_levels" AND vv_ai_learning_enabled=True in 2-week mode
            cfg_pl = copy.deepcopy(DEFAULT_CONFIG)
            cfg_pl["hotwater"].update(
                {
                    "enabled": True,
                    "strategy": "price_levels",
                    "vv_ai_learning_enabled": True,
                    "vv_ai_use_price": True,
                    "vv_ai_cycle_weeks": 2,
                    "hw_mode_very_expensive": "economy",
                }
            )
            # Observe a real BT6 shower draw while price_levels is controlling hot water
            eng.evaluate(cfg_pl, {"hotwater_top": 51.0, "hotwater_charging": 50.0, "priority_mode": "HEAT"}, [], slots, now_ts=t0)
            eng.evaluate(cfg_pl, {"hotwater_top": 50.5, "hotwater_charging": 44.0, "priority_mode": "HEAT"}, [], slots, now_ts=t0 + 180)
            eng.evaluate(cfg_pl, {"hotwater_top": 50.0, "hotwater_charging": 38.0, "priority_mode": "HEAT"}, [], slots, now_ts=t0 + 360)
            res_pl = eng.evaluate(cfg_pl, {"hotwater_top": 50.0, "hotwater_charging": 39.2, "priority_mode": "HEAT"}, [], slots, now_ts=t0 + 540)

            self.assertGreater(sum(res_pl["vv_ai"]["profile_168"]), 0.5)
            self.assertEqual(res_pl["vv_ai"]["observed_hours"], 1)
            self.assertEqual(res_pl["vv_ai"]["required_observed_hours"], 336)
            self.assertFalse(res_pl["vv_ai"]["warmup_complete"])

            # Switch to VV-AI before 336h are observed -> falls back to price levels in both realtime & schedule
            cfg_vv = copy.deepcopy(cfg_pl)
            cfg_vv["hotwater"]["strategy"] = "vv_ai"
            t_later = t0 + 7200  # 12:00 (after shower hour, while profile now has peak at 10:00)
            res_warm = eng.evaluate(cfg_vv, {"hotwater_top": 49.0, "hotwater_charging": 47.0}, [], slots, now_ts=t_later)
            self.assertFalse(res_warm["vv_ai"]["warmup_complete"])
            self.assertFalse(res_warm["vv_ai"]["has_learned_plan"])
            # 36h schedule must also use price levels, not block during warmup
            self.assertTrue(any(s["hw_mode"] != "blocked" for s in res_warm["schedule"]))

            # Once all 336h (168 even + 168 odd) are observed, VV-AI activates cleanly
            eng.vv_ai.store["observed_even"] = [True] * 168
            eng.vv_ai.store["observed_odd"] = [True] * 168
            res_ready = eng.evaluate(cfg_vv, {"hotwater_top": 49.0, "hotwater_charging": 47.0}, [], slots, now_ts=t_later)
            self.assertTrue(res_ready["vv_ai"]["warmup_complete"])
            self.assertTrue(res_ready["vv_ai"]["has_learned_plan"])
            self.assertEqual(res_ready["hotwater"]["demand_mode"], "blocked")

            # Also verify vv_ai_require_full_cycle=False activates immediately with learned weekday
            eng.vv_ai.store["observed_even"] = [False] * 168
            cfg_no_wait = copy.deepcopy(cfg_vv)
            cfg_no_wait["hotwater"]["vv_ai_require_full_cycle"] = False
            res_imm = eng.evaluate(cfg_no_wait, {"hotwater_top": 49.0, "hotwater_charging": 47.0}, [], slots, now_ts=t_later)
            self.assertTrue(res_imm["vv_ai"]["warmup_complete"])
            self.assertTrue(res_imm["vv_ai"]["has_learned_plan"])

    def test_biweekly_odd_even_profiles_isolated_from_draws_and_decay(self) -> None:
        tz = timezone(timedelta(hours=1))
        # Week 50 (even): 2026-12-07..13, Week 51 (odd): 2026-12-14..20
        t_even_mon = datetime(2026, 12, 7, 19, 0, tzinfo=tz).timestamp()
        t_odd_mon = datetime(2026, 12, 14, 19, 0, tzinfo=tz).timestamp()
        t_odd_wed = datetime(2026, 12, 16, 19, 0, tzinfo=tz).timestamp()

        self.assertEqual(iso_week_info(t_even_mon)[1], "even")
        self.assertEqual(iso_week_info(t_odd_mon)[1], "odd")

        with tempfile.TemporaryDirectory() as tmp:
            vv = VvAiEngine(data_dir=tmp, seed_demo=False)
            hw_cfg = copy.deepcopy(DEFAULT_CONFIG["hotwater"])
            hw_cfg.update(
                {
                    "enabled": True,
                    "vv_ai_learning_enabled": True,
                    "vv_ai_cycle_weeks": 2,
                    "vv_ai_use_price": False,
                    "vv_ai_require_full_cycle": True,
                }
            )
            # Record large shower in EVEN week 50 on Monday 19:00
            vv.observe_bt6(hw_cfg, 52.0, "HEAT", t_even_mon)
            vv.observe_bt6(hw_cfg, 44.0, "HEAT", t_even_mon + 180)
            vv.observe_bt6(hw_cfg, 38.0, "HEAT", t_even_mon + 420)
            vv.observe_bt6(hw_cfg, 39.0, "HEAT", t_even_mon + 600)

            idx_mon_19 = week_hour_index(t_even_mon)
            even_val_before_odd = vv.store["profile_even"][idx_mon_19]
            self.assertGreater(even_val_before_odd, 1.0)
            self.assertEqual(vv.store["profile_odd"][idx_mon_19], 0.0)

            # Advance across odd-week days (Monday -> Wednesday of Week 51);
            # odd-week daily decay MUST NOT decay profile_even!
            vv.build_plan_and_evaluate(hw_cfg, {"hotwater_top": 49.0}, [], t_odd_mon)
            vv.build_plan_and_evaluate(hw_cfg, {"hotwater_top": 49.0}, [], t_odd_wed)
            self.assertEqual(vv.store["profile_even"][idx_mon_19], even_val_before_odd)

            # Complete observation masks and compare plans on even week vs odd week Monday 18:10
            vv.store["observed_even"] = [True] * 168
            vv.store["observed_odd"] = [True] * 168
            t_even_1810 = datetime(2026, 12, 7, 18, 10, tzinfo=tz).timestamp()
            t_odd_1810 = datetime(2026, 12, 14, 18, 10, tzinfo=tz).timestamp()

            res_even = vv.build_plan_and_evaluate(hw_cfg, {"hotwater_top": 46.0}, [], t_even_1810)
            res_odd = vv.build_plan_and_evaluate(hw_cfg, {"hotwater_top": 46.0}, [], t_odd_1810)

            self.assertEqual(res_even["active_week_parity"], "even")
            self.assertTrue(res_even["has_learned_plan"])
            self.assertTrue(res_even["want_heat"])

            self.assertEqual(res_odd["active_week_parity"], "odd")
            self.assertFalse(res_odd["has_learned_plan"])
            self.assertFalse(res_odd["want_heat"])
            self.assertEqual(res_odd["demand_mode"], "normal")

    def test_load_legacy_vv_ai_json_backfills_biweekly_and_observed_arrays(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "vv_ai_profile.json"
            legacy = {"profile": [0.0] * 168, "temp_plan": [0.0] * 168, "mode_plan": [0] * 168, "meta": {}}
            legacy["profile"][7] = 5.0
            path.write_text(json.dumps(legacy), encoding="utf-8")

            vv = VvAiEngine(data_dir=tmp, seed_demo=False)
            self.assertEqual(vv.store["profile"][7], 5.0)
            self.assertEqual(len(vv.store["profile_even"]), 168)
            self.assertEqual(len(vv.store["profile_odd"]), 168)
            self.assertEqual(len(vv.store["observed_168"]), 168)
            self.assertFalse(any(vv.store["observed_168"]))


if __name__ == "__main__":
    unittest.main()
