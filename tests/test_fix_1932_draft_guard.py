"""Regression tests for v1.9.32 optional indoor draft & open-window guard."""

from __future__ import annotations

import copy
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import DEFAULT_CONFIG, ConfigStore  # noqa: E402
from backend.engine.controller import ControlEngine  # noqa: E402
from backend.engine.explain import explain_cycle  # noqa: E402


class TestIndoorDraftGuardV1932(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = ControlEngine(seed_demo=False)
        self.t0 = 1_797_150_000.0

    def _cfg(self, *, enabled: bool = True, drop_c: float = 0.6, hold_min: float = 45.0) -> dict:
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["indoor"]["enabled"] = True
        cfg["indoor"]["target_s1"] = 21.0
        cfg["indoor"]["gain_s1"] = 2.0
        cfg["indoor"]["deadband_c"] = 0.2
        cfg["indoor"]["max_indoor_offset"] = 3.0
        cfg["indoor"]["draft_guard_enabled"] = enabled
        cfg["indoor"]["draft_drop_c"] = drop_c
        cfg["indoor"]["draft_hold_min"] = hold_min
        return cfg

    def _eval(self, cfg: dict, indoor_c: float, offset_sec: float, *, dm: float = -200.0) -> dict:
        tel = {
            "outdoor_temp": -7.5,
            "indoor_temp_s1": indoor_c,
            "degree_minutes": dm,
            "heater_power": 0.0,
        }
        return self.engine.evaluate(cfg, tel, [], [], now_ts=self.t0 + offset_sec)

    def test_default_off_does_not_freeze_rapid_drop(self) -> None:
        cfg = self._cfg(enabled=False)
        self.assertFalse(DEFAULT_CONFIG["indoor"]["draft_guard_enabled"])
        self._eval(cfg, 20.6, 0)
        res = self._eval(cfg, 19.4, 600)
        self.assertFalse(res["indoor"]["draft_guard_active"])
        self.assertIsNone(res["indoor"]["draft_guard_frozen_s1"])
        # Rolling 15-min mean of (20.6, 19.4) = 20.0 -> diff 1.0 * 2.0 = +2.0 K
        self.assertGreater(res["indoor"]["offset_s1"], 1.5)

    def test_rapid_drop_freezes_reference_and_protects_heater_guard(self) -> None:
        cfg = self._cfg(enabled=True, drop_c=0.6, hold_min=45.0)
        cfg["pump_settings"]["base_offset_s1"] = 1.0
        cfg["safety"]["heater_guard_enabled"] = True
        cfg["safety"]["heater_start_dm"] = -400.0
        cfg["safety"]["heater_margin_dm"] = 100.0
        cfg["safety"]["heater_guard_indoor_drop_c"] = 1.0

        # Baseline stable reading: 20.6 C (only 0.4 C below 21.0 -> heater guard holds back)
        self._eval(cfg, 20.6, 0, dm=-350.0)
        self._eval(cfg, 20.5, 600, dm=-350.0)

        # Sudden drop to 19.5 C in 20 minutes (like freezing Christmas tree / open patio door)
        res = self._eval(cfg, 19.5, 1200, dm=-350.0)
        ind = res["indoor"]
        self.assertTrue(ind["draft_guard_active"])
        self.assertEqual(ind["indoor_temp_s1"], 19.5)  # Real telemetry stays untouched
        self.assertEqual(ind["draft_guard_frozen_s1"], 20.6)
        self.assertEqual(ind["effective_indoor_temp_s1"], 20.6)
        self.assertEqual(ind["draft_guard_remaining_min"], 45)
        self.assertEqual(ind["offset_s1"], 0.8)  # (21.0 - 20.6) * 2.0, NOT (21.0 - 19.5) * 2.0
        # Heater guard uses effective temp (20.6 -> drop 0.4 < 1.0), so indoor boost stays blocked
        self.assertTrue(res["combined"]["heater_guard_active"])
        self.assertEqual(res["combined"]["offset_s1"], 1.0)

    def test_slow_genuine_cooling_does_not_trigger(self) -> None:
        cfg = self._cfg(enabled=True, drop_c=0.6, hold_min=45.0)
        # Drops 0.2 C per 30 min -> max 0.2 C within any 30-min rolling window
        for step, temp in enumerate((21.0, 20.8, 20.6, 20.4, 20.2, 20.0)):
            res = self._eval(cfg, temp, step * 1800)
            self.assertFalse(res["indoor"]["draft_guard_active"], f"step={step}, temp={temp}")

    def test_early_recovery_releases_guard(self) -> None:
        cfg = self._cfg(enabled=True, drop_c=0.6, hold_min=45.0)
        self._eval(cfg, 20.6, 0)
        res_hold = self._eval(cfg, 19.6, 600)
        self.assertTrue(res_hold["indoor"]["draft_guard_active"])
        # Window closed -> recovers within 0.2 C of 20.6 (20.4 C)
        res_rec = self._eval(cfg, 20.4, 1200)
        self.assertFalse(res_rec["indoor"]["draft_guard_active"])
        self.assertIsNone(res_rec["indoor"]["draft_guard_frozen_s1"])

    def test_timeout_releases_without_retrigger_loop(self) -> None:
        cfg = self._cfg(enabled=True, drop_c=0.6, hold_min=15.0)
        self._eval(cfg, 20.6, 0)
        res_start = self._eval(cfg, 19.6, 600)
        self.assertTrue(res_start["indoor"]["draft_guard_active"])
        self.assertEqual(res_start["indoor"]["draft_guard_remaining_min"], 15)

        # Still holding at 14 min after trigger
        res_mid = self._eval(cfg, 19.6, 600 + 14 * 60)
        self.assertTrue(res_mid["indoor"]["draft_guard_active"])
        self.assertEqual(res_mid["indoor"]["draft_guard_remaining_min"], 1)

        # Expired at 15 min -> releases AND next cycle at 16 min must NOT re-trigger on old 20.6 sample
        res_exp = self._eval(cfg, 19.6, 600 + 15 * 60)
        self.assertFalse(res_exp["indoor"]["draft_guard_active"])
        res_after = self._eval(cfg, 19.55, 600 + 16 * 60)
        self.assertFalse(res_after["indoor"]["draft_guard_active"])

    def test_emergency_release_on_deep_real_cold_and_cabin_support(self) -> None:
        cfg = self._cfg(enabled=True, drop_c=0.6, hold_min=60.0)
        self._eval(cfg, 20.5, 0)
        res_hold = self._eval(cfg, 19.5, 600)
        self.assertTrue(res_hold["indoor"]["draft_guard_active"])

        # Drops >= 3.0 C below target (21.0 - 3.0 = 18.0) -> emergency release immediately
        res_emerg = self._eval(cfg, 18.0, 900)
        self.assertFalse(res_emerg["indoor"]["draft_guard_active"])

        # Frost-free cabin (target 14.0 C): drop 13.5 -> 12.2 C still holds (above 11.0 and 10.0)
        cabin_eng = ControlEngine(seed_demo=False)
        cabin_cfg = self._cfg(enabled=True, drop_c=0.6, hold_min=45.0)
        cabin_cfg["indoor"]["target_s1"] = 14.0
        cabin_eng.evaluate(cabin_cfg, {"indoor_temp_s1": 13.5}, [], [], now_ts=self.t0)
        res_cab = cabin_eng.evaluate(cabin_cfg, {"indoor_temp_s1": 12.2}, [], [], now_ts=self.t0 + 600)
        self.assertTrue(res_cab["indoor"]["draft_guard_active"])
        # At <= 10.0 C absolute frost floor -> releases immediately even if target was low
        res_cab_frost = cabin_eng.evaluate(cabin_cfg, {"indoor_temp_s1": 10.0}, [], [], now_ts=self.t0 + 900)
        self.assertFalse(res_cab_frost["indoor"]["draft_guard_active"])

    def test_single_sample_upward_spike_ignored(self) -> None:
        cfg = self._cfg(enabled=True, drop_c=0.6, hold_min=45.0)
        self._eval(cfg, 20.5, 0)
        self._eval(cfg, 25.0, 300)  # Single upward sensor glitch (+4.5 C)
        res = self._eval(cfg, 20.5, 600)
        self.assertFalse(res["indoor"]["draft_guard_active"])

    def test_above_target_and_fireplace_freeze_cap(self) -> None:
        cfg = self._cfg(enabled=True, drop_c=0.6, hold_min=45.0)
        self._eval(cfg, 22.8, 0)
        # Drop from 22.8 to 21.5 still above target 21.0 -> should NOT trigger draft guard
        res_above = self._eval(cfg, 21.5, 600)
        self.assertFalse(res_above["indoor"]["draft_guard_active"])

        # Drop from 21.5 to 19.8 -> triggers, but frozen temp caps at target (21.0), never cooling
        res_cap = self._eval(cfg, 19.8, 900)
        self.assertTrue(res_cap["indoor"]["draft_guard_active"])
        self.assertEqual(res_cap["indoor"]["draft_guard_frozen_s1"], 21.0)
        self.assertEqual(res_cap["indoor"]["offset_s1"], 0.0)

    def test_same_timestamp_backwards_clock_and_disable_clear(self) -> None:
        cfg = self._cfg(enabled=True, drop_c=0.6, hold_min=45.0)
        self._eval(cfg, 20.6, 0)
        res1 = self._eval(cfg, 19.6, 600)
        res2 = self._eval(cfg, 19.6, 600)  # Same timestamp re-evaluation
        self.assertTrue(res1["indoor"]["draft_guard_active"])
        self.assertTrue(res2["indoor"]["draft_guard_active"])

        # Disabling clears state immediately
        cfg_off = self._cfg(enabled=False)
        res_off = self._eval(cfg_off, 19.6, 700)
        self.assertFalse(res_off["indoor"]["draft_guard_active"])

        # Backwards clock jump clears old history without crashing
        res_back = self._eval(cfg, 20.5, 100)
        self.assertFalse(res_back["indoor"]["draft_guard_active"])

    def test_explain_cycle_mentions_draft_guard(self) -> None:
        cfg = self._cfg(enabled=True, drop_c=0.6, hold_min=45.0)
        self._eval(cfg, 20.6, 0)
        ev = self._eval(cfg, 19.5, 600)
        tel = {"outdoor_temp": -7.5, "supply_temp_s1": 45.0, "degree_minutes": -300, "hotwater_top": 52.0}
        sv, en = explain_cycle("active", tel, ev, [])
        self.assertIn("Snabbt temperaturfall inne, troligen vädring", sv)
        self.assertIn("20,6 °C", sv)
        self.assertIn("Quick drop indoors, probably airing", en)
        self.assertIn("20.6 °C", en)

    def test_config_validation_for_draft_guard_fields(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            store = ConfigStore(data_dir=d)
            updated = store.update({
                "indoor": {
                    "draft_guard_enabled": True,
                    "draft_drop_c": 0.8,
                    "draft_hold_min": 60,
                }
            })
            self.assertTrue(updated["indoor"]["draft_guard_enabled"])
            self.assertEqual(updated["indoor"]["draft_drop_c"], 0.8)
            self.assertEqual(updated["indoor"]["draft_hold_min"], 60)

            for bad in (
                {"indoor": {"draft_guard_enabled": "yes"}},
                {"indoor": {"draft_drop_c": 0.1}},
                {"indoor": {"draft_drop_c": 3.5}},
                {"indoor": {"draft_drop_c": float("nan")}},
                {"indoor": {"draft_hold_min": 5}},
                {"indoor": {"draft_hold_min": 300}},
            ):
                with self.assertRaises(ValueError, msg=f"Should reject {bad}"):
                    store.update(bad)


if __name__ == "__main__":
    unittest.main()
