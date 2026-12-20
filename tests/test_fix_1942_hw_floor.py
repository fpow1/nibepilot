"""v1.9.42 (#68): hot water comfort floor hysteresis + hold/flip-flop guard."""

from __future__ import annotations

import copy
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import DEFAULT_CONFIG  # noqa: E402
from backend.engine.controller import ControlEngine  # noqa: E402

T0 = 1_766_000_000.0


def _cfg(floor: float = 36.0) -> dict:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["hotwater"].update(
        {
            "enabled": True,
            "strategy": "price_levels",
            "min_comfort_temp_c": floor,
            "emergency_lux_below_c": 30.0,
            "auto_luxury_enabled": True,
            "hw_mode_expensive": "economy",
        }
    )
    return cfg


class HwFloorTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.eng = ControlEngine(data_dir=self._tmp.name, seed_demo=False)
        self.cfg = _cfg()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _step(self, ts: float, bt7: float, level: str = "EXPENSIVE", **extra) -> dict:
        tel = {"hotwater_top": bt7}
        return self.eng._eval_hotwater(self.cfg, tel, {"hw_level": level}, {}, ts, extra.get("combined"), away_state={})

    def test_jitter_at_floor_does_not_flip(self) -> None:
        """droidgren 20 Dec: BT7 35.9 <-> 36.0 every few seconds at floor 36."""
        modes = []
        ts = T0
        # 30 min above the floor first, then 2 h of jitter at the floor.
        for _ in range(30):
            modes.append(self._step(ts, 36.6)["demand_mode"])
            ts += 60
        for i in range(120):
            modes.append(self._step(ts, 35.9 if i % 2 else 36.0)["demand_mode"])
            ts += 60
        changes = sum(1 for a, b in zip(modes, modes[1:]) if a != b)
        self.assertLessEqual(changes, 1, modes)
        self.assertEqual(modes[-1], "normal")  # floor reached: comfort wins once

    def test_release_needs_band_and_hold(self) -> None:
        ts = T0
        for _ in range(15):
            self._step(ts, 35.0)
            ts += 60
        self.assertEqual(self._step(ts, 35.0)["demand_mode"], "normal")
        # Only just above the floor: still Normal (release band 1 K).
        for _ in range(15):
            res = self._step(ts, 36.5)
            ts += 60
        self.assertEqual(res["demand_mode"], "normal")
        # Clearly above floor + 1 K for 10 min mean -> Economy.
        for _ in range(15):
            res = self._step(ts, 45.0)
            ts += 60
        self.assertEqual(res["demand_mode"], "economy")

    def test_price_change_not_delayed(self) -> None:
        """An expensive hour must still switch at once (no plain hold)."""
        ts = T0
        self.assertEqual(self._step(ts, 50.0, "NORMAL")["demand_mode"], "normal")
        self.assertEqual(self._step(ts + 60, 50.0, "EXPENSIVE")["demand_mode"], "economy")
        self.assertEqual(self._step(ts + 120, 50.0, "NORMAL")["demand_mode"], "normal")

    def test_flipflop_extends_hold(self) -> None:
        ts = T0
        self._step(ts, 50.0, "NORMAL")
        writes = 0
        last = "normal"
        held = False
        # Level alternates every 5 min for 3 h (a bug-like flip-flop).
        for i in range(180):
            level = "EXPENSIVE" if (i // 5) % 2 == 0 else "NORMAL"
            res = self._step(ts, 50.0, level)
            mode = res["demand_mode"]
            held = held or "fram och tillbaka" in res["reason_sv"]
            if mode != last:
                writes += 1
                last = mode
            ts += 60
        # Without the guard this is 36 changes; the 60-min hold caps it.
        self.assertTrue(held)
        self.assertLessEqual(writes, 12)

    def test_peak_shaving_not_held(self) -> None:
        ts = T0
        self._step(ts, 50.0, "NORMAL")
        res = self._step(ts + 60, 50.0, "NORMAL", combined={"peak_shaving_active": True})
        self.assertEqual(res["demand_mode"], "blocked")

    def test_emergency_lux_has_release_band(self) -> None:
        self.cfg["hotwater"]["emergency_lux_below_c"] = 38.0
        self.cfg["hotwater"]["min_comfort_temp_c"] = 30.0
        ts = T0
        lux = []
        for i in range(30):
            lux.append(self._step(ts, 37.9 if i % 2 else 38.1, "NORMAL")["trigger_temp_lux"])
            ts += 60
        # Triggers at 37.9 and stays on (no on/off per reading).
        first = lux.index(True)
        self.assertTrue(all(lux[first:]))
        res = self._step(ts, 40.5, "NORMAL")
        self.assertFalse(res["trigger_temp_lux"])


if __name__ == "__main__":
    unittest.main()
