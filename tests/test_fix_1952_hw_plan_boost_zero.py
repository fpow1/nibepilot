"""v1.9.52: 8a) Hot water follows the same hourly price plan as heating.
8b) max_boost_offset = 0 disables price boost in all pricing modes while cuts and HW still work."""

from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import DEFAULT_CONFIG  # noqa: E402
from backend.engine.controller import ControlEngine  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
DAY0 = 1_765_666_800.0


def _cfg(mode: str = "trading", hourly_plan: bool = True, max_boost: float = 2.0, max_cut: float = 2.0) -> dict:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["pump_profile"].update({"model_id": "f1245", "pump_type": "ground", "pump_series": "f_series"})
    cfg["location"]["time_zone"] = "Europe/Stockholm"
    cfg["indoor"]["enabled"] = False
    cfg["weather"]["enabled"] = False
    cfg["price"].update({
        "enabled": True,
        "pricing_mode": mode,
        "hourly_plan_enabled": hourly_plan,
        "window_hours": 14,
        "window_hours_hw": 4,
        "max_boost_offset": max_boost,
        "max_cut_offset": max_cut,
        "min_spread_sek": 0.25,
        "fixed_very_cheap_sek": 0.5,
        "fixed_cheap_sek": 0.9,
        "fixed_expensive_sek": 1.8,
        "fixed_very_expensive_sek": 2.8,
        "spike_sek": 4.0,
        "extra_fee_sek_kwh": 0.0,
        "include_vat": False,
    })
    cfg["hotwater"].update({"enabled": True, "strategy": "price_levels", "min_comfort_temp_c": 42.0})
    return cfg


def _slots(prices: list, start: float = DAY0) -> list:
    return [
        {"start_ts": start + h * 3600.0, "end_ts": start + (h + 1) * 3600.0, "price": p}
        for h, p in enumerate(prices)
    ]


class TestHwPricePlanAndBoostZero(unittest.TestCase):
    def test_hw_level_matches_heat_level_in_hourly_plan(self) -> None:
        # 24h series with a spike and varied hours where window_hours=14 vs window_hours_hw=4
        # disagree in the old relative classifier.
        prices = [
            1.0, 1.0, 1.1, 1.2, 1.3, 1.5,
            2.0, 2.2, 1.8, 1.5, 1.4, 1.5,
            1.6, 1.7, 1.8, 1.9, 2.5, 4.5,
            2.6, 2.1, 1.6, 1.2, 1.0, 0.9,
        ]
        cfg = _cfg(mode="trading", hourly_plan=True)
        eng = ControlEngine(seed_demo=False)
        prepared = eng._prepare_price_slots(cfg, _slots(prices))
        self.assertEqual(len(prepared), 24)
        for idx, item in enumerate(prepared):
            self.assertEqual(
                item["hw_level"],
                item["heat_level"],
                f"hour {idx}: hw_level={item['hw_level']} != heat_level={item['heat_level']}",
            )

        # Damping and cautious pace affect heat offset only, NOT hw_level.
        cfg_caut = _cfg(mode="trading", hourly_plan=True)
        cfg_caut["price"]["aggressiveness"] = "cautious"
        eng_damped = ControlEngine(seed_demo=False)
        eng_damped._damping_active = True
        prep_d = eng_damped._prepare_price_slots(cfg_caut, _slots(prices))
        for item in prep_d:
            self.assertEqual(item["hw_level"], item["heat_level"])

        # Spike hour maps both heat_level and hw_level to VERY_EXPENSIVE.
        spike_item = prep_d[17]
        self.assertTrue(spike_item["plan_spike"])
        self.assertEqual(spike_item["heat_level"], "VERY_EXPENSIVE")
        self.assertEqual(spike_item["hw_level"], "VERY_EXPENSIVE")

        # Fixed and hybrid modes keep their own threshold logic (no hourly plan).
        for pmode in ("fixed", "hybrid"):
            cfg_m = _cfg(mode=pmode, hourly_plan=True)
            eng_m = ControlEngine(seed_demo=False)
            eng_m._prepare_price_slots(cfg_m, _slots(prices))
            self.assertEqual(eng_m._last_heat_plan, [])

    def test_max_boost_zero_never_raises_curve_in_any_pricing_mode(self) -> None:
        # Default must stay 2.0.
        self.assertEqual(DEFAULT_CONFIG["price"]["max_boost_offset"], 2.0)

        prices = [0.2] * 5 + [1.2] * 12 + [3.5] * 7
        slots = _slots(prices)
        for pmode, hourly in (("trading", True), ("trading", False), ("fixed", False), ("hybrid", False)):
            cfg = _cfg(mode=pmode, hourly_plan=hourly, max_boost=0.0, max_cut=2.0)
            cfg["price"]["window_hours_hw"] = 10
            eng = ControlEngine(seed_demo=False)
            # Cheap hour (idx 1)
            res_cheap = eng.evaluate(
                cfg,
                {"outdoor_temp": 2.0, "hotwater_top": 50.0, "current_offset_s1": 0.0},
                [],
                slots,
                now_ts=DAY0 + 3600 + 600,
            )
            self.assertEqual(
                res_cheap["price"]["offset"],
                0.0,
                f"{pmode} hourly={hourly}: cheap hour raised curve to {res_cheap['price']['offset']}",
            )
            # HW price_levels still recognizes cheap hour (normal or luxury, not blocked/economy).
            self.assertIn(res_cheap["hotwater"]["demand_mode"], ("normal", "luxury"), f"{pmode} hourly={hourly}")

            # Expensive hour (idx 20)
            res_exp = eng.evaluate(
                cfg,
                {"outdoor_temp": 2.0, "hotwater_top": 50.0, "current_offset_s1": 0.0},
                [],
                slots,
                now_ts=DAY0 + 20 * 3600 + 600,
            )
            self.assertLess(
                res_exp["price"]["offset"],
                0.0,
                f"{pmode} hourly={hourly}: expensive hour failed to cut curve",
            )
            # HW price_levels still reacts to expensive hour (economy or blocked).
            self.assertIn(res_exp["hotwater"]["demand_mode"], ("economy", "blocked"), f"{pmode} hourly={hourly}")

    def test_ui_desc_max_boost_and_hw_window_note(self) -> None:
        i18n = (REPO_ROOT / "nibepilot" / "frontend" / "i18n.js").read_text(encoding="utf-8")
        forms = (REPO_ROOT / "nibepilot" / "frontend" / "js" / "forms.js").read_text(encoding="utf-8")

        self.assertEqual(i18n.count("desc_window_hw_plan_active:"), 2)
        self.assertIn("desc_window_hw_plan_active", forms)
        self.assertIn("0 för att stänga av", i18n)
        self.assertIn("set to 0 to turn it off", i18n)


if __name__ == "__main__":
    unittest.main()
