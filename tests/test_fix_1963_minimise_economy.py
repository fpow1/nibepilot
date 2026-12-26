"""v1.9.63 (#107): Minimise also writes Economy when period 47134 is writable.

droidgren's F750: the comfort floor set NORMAL, Minimise then wrote only
period 0, and the leftover NORMAL made the pump charge a full tank while away.
"""

from __future__ import annotations

import asyncio
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import DEFAULT_CONFIG  # noqa: E402
from backend.ha_client import HomeAssistantClient  # noqa: E402

PERIOD = "number.period_hw_47134"
MODE = "select.hot_water_comfort_mode_47041"


def _cfg() -> dict:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["operation_mode"] = "active"
    cfg["pump_profile"].update({"model_id": "f750", "pump_series": "f_series", "connection_type": "nibegw"})
    cfg["entities"].update({"hotwater_period": PERIOD, "hotwater_demand_mode": MODE})
    cfg["pump_backup_snapshot"] = {"hotwater_period": 30.0, "hotwater_demand_mode": "NORMAL"}
    return cfg


class MinimiseEconomyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = _cfg()
        self.writes: list = []
        self.ha = HomeAssistantClient()
        self.ha.base_url = "http://fake-ha/api"
        self.ha.token = "tok"
        self.ha.mode = "supervisor"

        async def fake_http(method, path, payload=None, timeout=8.0):
            if method == "POST" and "/services/" in path:
                val = payload.get("option", payload.get("value"))
                self.writes.append((payload["entity_id"], val))
            return {}

        self.ha._http = fake_http  # type: ignore[method-assign]

    def _pump(self, mode: str, period: str) -> None:
        self.ha._last_states_cache[MODE] = {
            "entity_id": MODE,
            "state": mode,
            "attributes": {"options": ["ECONOMY", "NORMAL", "LUXURY"]},
        }
        self.ha._last_states_cache[PERIOD] = {
            "entity_id": PERIOD,
            "state": period,
            "attributes": {"min": 0, "max": 60, "step": 1},
        }
        self.ha._pending_verify.clear()
        self.writes.clear()

    def _apply(self, demand: str, strategy: str = "price_levels") -> list:
        hw = {"enabled": True, "strategy": strategy, "demand_mode": demand, "block_hw": demand == "blocked"}
        ev = {"combined": {"auto_heating_enabled": False}, "hotwater": hw, "fan": {}}
        asyncio.run(self.ha.apply_controls(self.cfg, ev))
        return list(self.writes)

    def test_economy_is_restored_after_comfort_floor(self) -> None:
        self._pump("ECONOMY", "0")
        self.ha._hw_period_forced_off = True
        self.assertCountEqual(self._apply("normal"), [(PERIOD, 30.0), (MODE, "NORMAL")])
        self._pump("NORMAL", "30")
        self.assertCountEqual(self._apply("blocked"), [(PERIOD, 0.0), (MODE, "ECONOMY")])

    def test_leftover_mode_is_fixed_when_period_is_already_zero(self) -> None:
        # State after a restart: period 0 since before, mode still NORMAL/LUXURY.
        for strategy in ("price_levels", "vv_ai"):
            for left in ("NORMAL", "LUXURY"):
                with self.subTest(strategy=strategy, left=left):
                    self._pump(left, "0")
                    self.assertEqual(self._apply("blocked", strategy), [(MODE, "ECONOMY")])

    def test_nothing_is_written_when_already_minimised(self) -> None:
        self._pump("ECONOMY", "0")
        self.assertEqual(self._apply("blocked"), [])

    def test_no_backup_still_writes_economy_only(self) -> None:
        self.cfg["pump_backup_snapshot"] = {}
        self._pump("NORMAL", "30")
        self.assertEqual(self._apply("blocked"), [(MODE, "ECONOMY")])


if __name__ == "__main__":
    unittest.main()
