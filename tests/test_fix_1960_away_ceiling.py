"""v1.9.60 Del A (#103) and Del B (#97): away ceiling/floor and away-off urgency."""

from __future__ import annotations

import asyncio
import copy
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import DEFAULT_CONFIG  # noqa: E402
from backend.engine.controller import ControlEngine  # noqa: E402
from backend.engine.ctl_price import CEILING_RELEASE_C  # noqa: E402
from backend.engine.write_governor import OffsetGovernor  # noqa: E402
from backend.main import NibePilotApp  # noqa: E402

NOW = 1_797_890_000.0
BASE_HR = (int(NOW) // 3600) * 3600


def _cheap_slots():
    prices = [0.5] * 6 + [2.4] * 18
    return [
        {"start_ts": float(BASE_HR + h * 3600), "end_ts": float(BASE_HR + (h + 1) * 3600), "price": p}
        for h, p in enumerate(prices)
    ]


def _expensive_slots():
    prices = [2.6] * 6 + [0.4] * 18
    return [
        {"start_ts": float(BASE_HR + h * 3600), "end_ts": float(BASE_HR + (h + 1) * 3600), "price": p}
        for h, p in enumerate(prices)
    ]


def _cfg(
    *,
    away: bool = False,
    away_drop: float = 2.0,
    target: float = 21.0,
    indoor: bool = True,
    ceiling: float = 0.5,
    floor_on: bool = False,
    return_at: str = "",
    preheat: bool = False,
) -> dict:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["operation_mode"] = "active"
    cfg["location"]["time_zone"] = "Europe/Stockholm"
    cfg["pump_profile"].update({"model_id": "f750", "pump_type": "exhaust", "pump_series": "f_series", "connection_type": "nibegw"})
    cfg["price"].update({
        "enabled": True,
        "max_boost_offset": 2.0,
        "max_cut_offset": 2.0,
        "max_indoor_guard_enabled": True,
        "max_indoor_offset_c": ceiling,
        "min_indoor_guard_enabled": floor_on,
        "min_indoor_offset_c": -0.5,
        "aggressiveness": "cautious",
    })
    cfg["indoor"].update({"enabled": indoor, "target_s1": target, "away_drop_c": away_drop})
    cfg["quick_modes"].update({
        "away_mode_enabled": away,
        "away_return_at": return_at,
        "away_preheat_enabled": preheat,
        "away_curve_drop_k": away_drop,
    })
    return cfg


def _tel(indoor: float = 20.1, cur_off: float = -3.0, outdoor: float = 2.0, ext_target: float | None = None) -> dict:
    t = {
        "indoor_temp_s1": indoor,
        "supply_temp_s1": 34.0,
        "calc_supply_s1": 40.0,
        "return_temp": 30.0,
        "outdoor_temp": outdoor,
        "degree_minutes": -50.0,
        "curve_s1": 8.0,
        "current_offset_s1": cur_off,
    }
    if ext_target is not None:
        t["indoor_target_s1"] = ext_target
    return t


class TestAwayCeilingAndFloor1960(unittest.TestCase):
    def test_1_away_on_blocks_price_boost_at_away_ceiling(self) -> None:
        eng = ControlEngine()
        res = eng.evaluate(_cfg(away=True, away_drop=2.0, target=21.0), _tel(indoor=20.1), [], _cheap_slots(), now_ts=float(BASE_HR + 600))
        p = res["price"]
        self.assertTrue(p["indoor_ceiling_blocked"])
        self.assertEqual(p["offset"], 0.0)
        self.assertEqual(p["ceiling_limit_c"], 19.5)
        self.assertIn("bortaläge 19.0 + 0.5", p["reason_sv"])
        self.assertIn("away 19.0 + 0.5", p["reason_en"])

    def test_2_same_without_away_not_blocked(self) -> None:
        eng = ControlEngine()
        res = eng.evaluate(_cfg(away=False, away_drop=2.0, target=21.0), _tel(indoor=20.1), [], _cheap_slots(), now_ts=float(BASE_HR + 600))
        p = res["price"]
        self.assertFalse(p["indoor_ceiling_blocked"])
        self.assertGreater(p["offset"], 0.0)
        self.assertEqual(p["ceiling_limit_c"], 21.5)

    def test_3_ha_external_target_plus_away_drop(self) -> None:
        cfg = _cfg(away=True, away_drop=2.0, target=21.0)
        cfg["entities"]["indoor_target_s1"] = "number.room_target"
        eng = ControlEngine()
        res = eng.evaluate(cfg, _tel(indoor=18.6, ext_target=20.0), [], _cheap_slots(), now_ts=float(BASE_HR + 600))
        p = res["price"]
        self.assertEqual(p["ceiling_limit_c"], 18.5)
        self.assertTrue(p["indoor_ceiling_blocked"])
        self.assertEqual(p["offset"], 0.0)

    def test_4_floor_follows_away_target(self) -> None:
        eng_away = ControlEngine()
        p_away = eng_away.evaluate(
            _cfg(away=True, away_drop=2.0, target=21.0, floor_on=True),
            _tel(indoor=18.4),
            [],
            _expensive_slots(),
            now_ts=float(BASE_HR + 600),
        )["price"]
        self.assertTrue(p_away["indoor_floor_blocked"])
        self.assertEqual(p_away["offset"], 0.0)
        self.assertIn("golv 18.5", p_away["reason_sv"])

        eng_home = ControlEngine()
        p_home = eng_home.evaluate(
            _cfg(away=False, away_drop=2.0, target=21.0, floor_on=True),
            _tel(indoor=20.4),
            [],
            _expensive_slots(),
            now_ts=float(BASE_HR + 600),
        )["price"]
        self.assertTrue(p_home["indoor_floor_blocked"])
        self.assertIn("golv 20.5", p_home["reason_sv"])

    def test_5_away_off_while_latched_releases_via_normal_hysteresis(self) -> None:
        eng = ControlEngine()
        ts = float(BASE_HR + 600)
        p1 = eng.evaluate(_cfg(away=True, target=21.0, away_drop=2.0), _tel(indoor=21.3), [], _cheap_slots(), now_ts=ts)["price"]
        self.assertTrue(p1["indoor_ceiling_blocked"])
        # Turn away off; indoor is 21.3 which is between 21.5 - 0.3 (21.2) and 21.5 -> stays latched.
        p2 = eng.evaluate(_cfg(away=False, target=21.0, away_drop=2.0), _tel(indoor=21.3), [], _cheap_slots(), now_ts=ts + 3600)["price"]
        self.assertEqual(p2["ceiling_limit_c"], 21.5)
        self.assertTrue(p2["indoor_ceiling_blocked"])
        # Drop strictly below 21.5 - CEILING_RELEASE_C (21.2) after previous sample leaves the 60 min mean.
        below = 21.5 - CEILING_RELEASE_C - 0.1
        p3 = eng.evaluate(_cfg(away=False, target=21.0, away_drop=2.0), _tel(indoor=below), [], _cheap_slots(), now_ts=ts + 7201)["price"]
        self.assertFalse(p3["indoor_ceiling_blocked"])
        self.assertGreater(p3["offset"], 0.0)

    def test_6_direct_eval_price_without_eff_target_falls_back(self) -> None:
        eng = ControlEngine()
        eng._eff_target_s1 = None
        prepared = eng._prepare_price_slots(_cfg(away=True, target=21.0), _cheap_slots())
        p = eng._eval_price(_cfg(away=True, target=21.0), _tel(indoor=20.1), prepared, float(BASE_HR + 600))
        self.assertFalse(p["indoor_ceiling_blocked"])
        self.assertEqual(p["ceiling_limit_c"], 21.5)

    def test_7_preheat_with_ceiling_enabled(self) -> None:
        # Return in 2 hours triggers preheat (effective_away_heating=False -> normal target 21.0, ceiling 21.5).
        ret_dt = datetime.fromtimestamp(BASE_HR + 600 + 2 * 3600, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M")
        eng = ControlEngine()
        res_on = eng.evaluate(
            _cfg(away=True, away_drop=2.0, target=21.0, indoor=True, return_at=ret_dt, preheat=True),
            _tel(indoor=20.0),
            [],
            _cheap_slots(),
            now_ts=float(BASE_HR + 600),
        )
        self.assertTrue(res_on["away"]["preheat_heating"])
        self.assertFalse(res_on["away"]["effective_away_heating"])
        self.assertEqual(res_on["price"]["ceiling_limit_c"], 21.5)
        self.assertFalse(res_on["price"]["indoor_ceiling_blocked"])

        eng2 = ControlEngine()
        res_off = eng2.evaluate(
            _cfg(away=True, away_drop=2.0, target=21.0, indoor=False, return_at=ret_dt, preheat=True),
            _tel(indoor=20.0),
            [],
            _cheap_slots(),
            now_ts=float(BASE_HR + 600),
        )
        self.assertTrue(res_off["away"]["preheat_heating"])
        self.assertEqual(res_off["combined"]["away_curve_adj"], 1.0)


class TestAwayOffUrgency1960(unittest.TestCase):
    def _gov(self, tmpdir: str) -> OffsetGovernor:
        return OffsetGovernor(data_dir=tmpdir)

    def _sig(self, *, away_active: bool, indoor: float = 0.0, price: float = 0.0, base: float = 0.0) -> dict:
        return {
            "price": price,
            "weather": 0.0,
            "indoor": indoor,
            "away": 0.0,
            "away_active": away_active,
            "peak": 0.0,
            "solar": False,
            "base": base,
            "guard": False,
        }

    def test_1_away_off_after_15s_skips_hold_time(self) -> None:
        rules = {"hold_min": 75.0, "deadband_factor": 0.55, "hunting_window_h": 6.0, "hunting_max_reversals": 3}
        with tempfile.TemporaryDirectory() as d:
            gov = self._gov(d)
            t0 = 1_797_900_000.0
            # Baseline at 0 with away off.
            gov.decide(1, 0.0, 0.0, 0.0, 1.0, t0, rules, self._sig(away_active=False), False, "Europe/Stockholm")
            # Away on -> curve drops to -3 urgently.
            r_on = gov.decide(1, -3.0, 0.0, 0.0, 1.0, t0 + 10, rules, self._sig(away_active=True, indoor=-3.0), False, "Europe/Stockholm")
            self.assertEqual(r_on["status"], "urgent")
            self.assertEqual(r_on["value"], -3.0)
            self.assertEqual(gov.systems["s1"]["history"][-1]["reason"], "away")
            # Away off 15 seconds later -> skips 75 min hold time!
            r_off = gov.decide(1, 0.0, 0.0, -3.0, 1.0, t0 + 25, rules, self._sig(away_active=False, indoor=0.0), False, "Europe/Stockholm")
            self.assertEqual(r_off["status"], "urgent")
            self.assertEqual(r_off["value"], 0.0)
            self.assertEqual(gov.systems["s1"]["history"][-1]["reason"], "away")

    def test_2_step_cap_still_enforced_in_ha_client(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            Path(d, "config.json").write_text(json.dumps(_cfg(away=True, target=21.0)), encoding="utf-8")
            app = NibePilotApp(data_dir=d)
            eid = "number.f750_offset_47011"
            app.ha._last_states_cache[eid] = {"entity_id": eid, "state": "-3", "attributes": {"min": -10, "max": 10, "step": 1}}
            cfg = _cfg(away=False, target=21.0)
            cfg["safety"]["max_offset_change_per_write"] = 1.0
            val, blk = app.ha.final_curve_target(eid, 0.0, cfg)
            self.assertIsNone(blk)
            self.assertEqual(val, -2.0)

    def test_3_unchanged_away_still_obeys_hold_time(self) -> None:
        rules = {"hold_min": 75.0, "deadband_factor": 0.55, "hunting_window_h": 6.0, "hunting_max_reversals": 3}
        with tempfile.TemporaryDirectory() as d:
            gov = self._gov(d)
            t0 = 1_797_900_000.0
            gov.decide(1, -2.0, 0.0, -1.0, 1.0, t0, rules, self._sig(away_active=False, indoor=-2.0), False, "Europe/Stockholm")
            r = gov.decide(1, 0.0, 0.0, -2.0, 1.0, t0 + 15, rules, self._sig(away_active=False, indoor=0.0), False, "Europe/Stockholm")
            self.assertEqual(r["status"], "hold")
            self.assertEqual(r["value"], -2.0)

    def test_4_hunting_guard_counts_away_reversal_as_explained(self) -> None:
        rules = {"hold_min": 75.0, "deadband_factor": 0.55, "hunting_window_h": 6.0, "hunting_max_reversals": 3}
        with tempfile.TemporaryDirectory() as d:
            gov = self._gov(d)
            t0 = 1_797_900_000.0
            gov.decide(1, -1.0, 0.0, 0.0, 1.0, t0, rules, self._sig(away_active=False, indoor=-1.0), False, "Europe/Stockholm")
            gov.decide(1, -3.0, 0.0, -1.0, 1.0, t0 + 10, rules, self._sig(away_active=True, indoor=-3.0), False, "Europe/Stockholm")
            gov.decide(1, 0.0, 0.0, -3.0, 1.0, t0 + 25, rules, self._sig(away_active=False, indoor=0.0), False, "Europe/Stockholm")
            snap = gov.snapshot(t0 + 30)
            self.assertEqual(snap["systems"]["s1"]["unexplained_24h"], 0)
            self.assertFalse(snap["systems"]["s1"]["frozen_until"])

    def test_5_away_off_logs_decision_message(self) -> None:
        async def _run() -> None:
            now_iso = (datetime.now(timezone.utc) - timedelta(seconds=30)).isoformat()
            with tempfile.TemporaryDirectory() as d:
                cfg = _cfg(away=True, target=21.0)
                cfg["operation_mode"] = "simulation"
                cfg["entities"].update({
                    "outdoor_temp": "sensor.bt1",
                    "indoor_temp_s1": "sensor.bt50",
                    "curve_offset_s1": "number.offset_47011",
                    "alarm_number": "sensor.alarm_45001",
                })
                Path(d, "config.json").write_text(json.dumps(cfg), encoding="utf-8")
                app = NibePilotApp(data_dir=d)
                tel = {
                    "outdoor_temp": 2.0,
                    "indoor_temp_s1": 20.5,
                    "current_offset_s1": -3.0,
                    "supply_temp_s1": 34.0,
                    "calc_supply_s1": 36.0,
                    "degree_minutes": -60.0,
                    "alarm_active": False,
                    "last_updated": now_iso,
                }
                with patch.object(app.ha, "read_telemetry", return_value=(tel, {})):
                    await app.run_cycle()
                    app.config_store.update({"quick_modes": {"away_mode_enabled": False}})
                    await app.run_cycle()
                    await app.run_cycle()
                logs = app.history_store.get_logs(limit=50)
                hits = [x for x in logs if "utan hålltid" in str(x.get("msg_sv") or "")]
                self.assertEqual(len(hits), 1)
                self.assertIn("without hold time", str(hits[0].get("msg_en") or ""))

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
