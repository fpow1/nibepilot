"""Regression tests for v1.9.29 VV-AI /data persistence across restarts and mid-shower HOT WATER switches."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.engine.controller import ControlEngine  # noqa: E402
from backend.engine.vv_ai import VvAiEngine, week_hour_index  # noqa: E402
from backend.main import NibePilotApp  # noqa: E402


class TestVvAiPersistenceV1929(unittest.TestCase):
    def test_production_startup_stores_config_history_and_vv_ai_in_same_data_dir(self) -> None:
        with tempfile.TemporaryDirectory() as env_dir:
            with patch.dict(os.environ, {"NIBEPILOT_DATA_DIR": env_dir}):
                app = NibePilotApp()
                resolved = Path(env_dir)
                self.assertEqual(app.config_store.path.parent, resolved)
                self.assertEqual(app.history_store.db_path.parent, resolved)
                self.assertEqual(app.engine.vv_ai.store_path.parent, resolved)
                self.assertIsNone(app.engine._owned_temp_data_dir)
                self.assertTrue((resolved / "vv_ai_profile.json").exists())

    def test_vv_ai_profile_persists_across_app_restart_with_default_data_dir(self) -> None:
        with tempfile.TemporaryDirectory() as env_dir:
            with patch.dict(os.environ, {"NIBEPILOT_DATA_DIR": env_dir}):
                app1 = NibePilotApp()
                # Reset demo profile if any and learn a real draw via observe_bt6
                app1.engine.vv_ai.reset_profile()
                hw_cfg = {"vv_ai_learning_enabled": True, "vv_ai_learning_rate": 10, "vv_ai_min_drop_c": 3.0}
                t0 = datetime(2026, 12, 13, 10, 0, tzinfo=timezone(timedelta(hours=1))).timestamp()
                samples = [
                    (0, 46.5, "HEAT"),
                    (120, 45.0, "HEAT"),
                    (240, 35.0, "HEAT"),
                    (360, 22.0, "HEAT"),
                    (480, 22.8, "HEAT"),
                ]
                for dt_s, bt6, prio in samples:
                    app1.engine.vv_ai.observe_bt6(hw_cfg, bt6, prio, t0 + dt_s)
                expected_idx = week_hour_index(t0)
                learned_val = app1.engine.vv_ai.store["profile"][expected_idx]
                self.assertGreater(learned_val, 2.0)

                # Simulate add-on restart / update: brand-new NibePilotApp() with data_dir=None
                app2 = NibePilotApp()
                self.assertAlmostEqual(app2.engine.vv_ai.store["profile"][expected_idx], learned_val, places=3)

    def test_control_engine_without_data_dir_or_env_still_isolates_temp_dir(self) -> None:
        env = {k: v for k, v in os.environ.items() if k != "NIBEPILOT_DATA_DIR"}
        with patch.dict(os.environ, env, clear=True):
            eng1 = ControlEngine(seed_demo=False)
            eng2 = ControlEngine(seed_demo=False)
            try:
                self.assertIsNotNone(eng1._owned_temp_data_dir)
                self.assertIsNotNone(eng2._owned_temp_data_dir)
                self.assertNotEqual(eng1.vv_ai.store_path, eng2.vv_ai.store_path)
            finally:
                for d in (eng1._owned_temp_data_dir, eng2._owned_temp_data_dir):
                    if d:
                        shutil.rmtree(d, ignore_errors=True)

    def test_mid_shower_hot_water_switch_captures_full_draw_across_poll_phases(self) -> None:
        tz = timezone(timedelta(hours=1))
        # Real F1245 Sunday 10:25-10:36 draw profile where priority switches to HOT WATER at 10:28:25
        timeline = [
            (datetime(2026, 12, 13, 10, 21, 25, tzinfo=tz).timestamp(), 46.0, "HEAT"),
            (datetime(2026, 12, 13, 10, 25, 58, tzinfo=tz).timestamp(), 45.3, "HEAT"),
            (datetime(2026, 12, 13, 10, 26, 34, tzinfo=tz).timestamp(), 44.9, "HEAT"),
            (datetime(2026, 12, 13, 10, 27, 58, tzinfo=tz).timestamp(), 42.1, "HEAT"),
            (datetime(2026, 12, 13, 10, 28, 25, tzinfo=tz).timestamp(), 42.1, "HOT WATER"),
            (datetime(2026, 12, 13, 10, 28, 34, tzinfo=tz).timestamp(), 39.7, "HOT WATER"),
            (datetime(2026, 12, 13, 10, 29, 15, tzinfo=tz).timestamp(), 35.9, "HOT WATER"),
            (datetime(2026, 12, 13, 10, 29, 52, tzinfo=tz).timestamp(), 32.2, "HOT WATER"),
            (datetime(2026, 12, 13, 10, 30, 34, tzinfo=tz).timestamp(), 28.1, "HOT WATER"),
            (datetime(2026, 12, 13, 10, 31, 49, tzinfo=tz).timestamp(), 22.6, "HOT WATER"),
            (datetime(2026, 12, 13, 10, 33, 12, tzinfo=tz).timestamp(), 19.6, "HOT WATER"),
            (datetime(2026, 12, 13, 10, 33, 51, tzinfo=tz).timestamp(), 19.4, "HOT WATER"),
            (datetime(2026, 12, 13, 10, 35, 9, tzinfo=tz).timestamp(), 20.2, "HOT WATER"),
        ]

        def state_at(ts: float):
            cur = timeline[0]
            for item in timeline:
                if item[0] <= ts:
                    cur = item
                else:
                    break
            return cur[1], cur[2]

        hw_cfg = {"vv_ai_learning_enabled": True, "vv_ai_learning_rate": 10, "vv_ai_min_drop_c": 3.0}
        start_ts = datetime(2026, 12, 13, 10, 20, 0, tzinfo=tz).timestamp()
        end_ts = datetime(2026, 12, 13, 10, 40, 0, tzinfo=tz).timestamp()

        for phase_offset in (0, 20, 40):
            with tempfile.TemporaryDirectory() as tmp:
                vv = VvAiEngine(data_dir=tmp, seed_demo=False)
                t = start_ts + phase_offset
                while t <= end_ts:
                    bt6, prio = state_at(t)
                    vv.observe_bt6(hw_cfg, bt6, prio, t)
                    t += 60.0
                last_drop = vv.store["meta"].get("last_drop_deg")
                self.assertIsNotNone(last_drop, f"phase +{phase_offset}s failed to record shower")
                self.assertGreater(last_drop, 20.0)
                self.assertTrue(any(v > 2.0 for v in vv.store["profile"]))

    def test_pure_hot_water_charging_plunge_without_prior_draw_is_still_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vv = VvAiEngine(data_dir=tmp, seed_demo=False)
            hw_cfg = {"vv_ai_learning_enabled": True, "vv_ai_learning_rate": 10, "vv_ai_min_drop_c": 3.0}
            t0 = datetime(2026, 12, 13, 11, 0, tzinfo=timezone(timedelta(hours=1))).timestamp()
            vv.observe_bt6(hw_cfg, 52.0, "HEAT", t0)
            vv.observe_bt6(hw_cfg, 34.0, "HOT WATER", t0 + 120)
            vv.observe_bt6(hw_cfg, 25.0, "HOT WATER", t0 + 240)
            vv.observe_bt6(hw_cfg, 53.0, "HEAT", t0 + 900)
            self.assertEqual(sum(vv.store["profile"]), 0.0)

    def test_small_pre_charging_dip_below_min_drop_does_not_learn(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vv = VvAiEngine(data_dir=tmp, seed_demo=False)
            hw_cfg = {"vv_ai_learning_enabled": True, "vv_ai_learning_rate": 10, "vv_ai_min_drop_c": 3.0}
            t0 = datetime(2026, 12, 13, 12, 0, tzinfo=timezone(timedelta(hours=1))).timestamp()
            vv.observe_bt6(hw_cfg, 46.0, "HEAT", t0)
            vv.observe_bt6(hw_cfg, 44.8, "HEAT", t0 + 120)  # 1.2 C dip starts event (< 3.0 C min_drop)
            vv.observe_bt6(hw_cfg, 45.6, "HOT WATER", t0 + 240)  # +0.8 C recovery closes event
            self.assertEqual(sum(vv.store["profile"]), 0.0)


if __name__ == "__main__":
    unittest.main()
