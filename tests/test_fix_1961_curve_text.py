"""v1.9.61: the overview says where the curve is compared with the user's base, and why."""

from __future__ import annotations

import itertools
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "nibepilot"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from backend.engine.explain import explain_cycle_split  # noqa: E402
from backend.engine.status_text import build_status  # noqa: E402
from backend.engine.write_governor import OffsetGovernor  # noqa: E402
from test_fix_1956_status_text import _base_ev, _base_tel, _ctx  # noqa: E402

M = "\u2212"


def _why(cur=0.0, raw=0.4, base=1.0, new=None, t_in=21.3, t_now=None, comb=None, ctx=None, mode="active", **ev_over):
    ev = _base_ev(
        indoor={
            "effective_indoor_temp_s1": t_in,
            "indoor_temp_s1": t_in if t_now is None else t_now,
            **ev_over.pop("indoor", {}),
        },
        combined={
            "raw_s1": raw,
            "base_offset_s1": base,
            "offset_s1": cur if new is None else new,
            "indoor_applied_s1": round(raw - base, 2),
            "governor_status": {"s1": "steady"},
            **(comb or {}),
        },
        **ev_over,
    )
    return build_status(mode, _base_tel(current_offset_s1=cur), ev, _ctx(**(ctx or {})))


class TestCurveVersusBase(unittest.TestCase):
    def test_freddies_christmas_screenshot(self) -> None:
        st = _why(cur=0.0, raw=0.4, t_in=21.3, t_now=21.4)
        self.assertEqual(
            st["sv"]["why"],
            "Inne 21,3 °C i snitt (21,4 °C just nu), 0,3 °C över målet 21,0 °C. "
            "Därför är kurvan sänkt från ditt grundläge +1 till 0. "
            "Elpriset är normalt, så ingen prisjustering nu.",
        )
        self.assertEqual(
            st["en"]["why"],
            "Indoor 21.3 °C on average (21.4 °C right now), 0.3 °C above the target 21.0 °C. "
            "That is why the curve is lowered from your base setting +1 to 0. "
            "The price is normal, so no price adjustment now.",
        )
        self.assertTrue(st["sv"]["details"].endswith("uträknat +0,4 (för nära 0 för en ny ändring)"), st["sv"]["details"])

    def test_too_cold_raises(self) -> None:
        st = _why(cur=2.0, raw=1.8, t_in=20.6)
        self.assertIn("0,4 °C under målet 21,0 °C. Därför är kurvan höjd från ditt grundläge +1 till +2.", st["sv"]["why"])
        self.assertIn("0.4 °C below the target 21.0 °C. That is why the curve is raised", st["en"]["why"])

    def test_on_target_at_base(self) -> None:
        st = _why(cur=1.0, raw=1.0, t_in=21.0)
        self.assertIn("Inne 21,0 °C, precis på målet. Kurvan ligger på ditt grundläge +1.", st["sv"]["why"])
        self.assertNotIn("uträknat", st["sv"]["details"])

    def test_small_need_at_base_says_direction(self) -> None:
        self.assertIn("Skillnaden är för liten för att höja den.", _why(cur=1.0, raw=1.4, t_in=20.8)["sv"]["why"])
        self.assertIn("Skillnaden är för liten för att sänka den.", _why(cur=1.0, raw=0.6, t_in=21.2)["sv"]["why"])

    def test_indoor_is_not_blamed_for_a_price_change(self) -> None:
        price = {"heat_level": "VERY_CHEAP", "offset": 2.0}
        st = _why(cur=2.0, raw=2.4, price=price, comb={"indoor_applied_s1": -0.6, "price_applied": 2.0})
        self.assertIn("Kurvan är höjd från ditt grundläge +1 till +2.", st["sv"]["why"])
        self.assertIn("vilket drar kurvan uppåt", st["sv"]["why"])
        # Price is the larger of two pulls in the same direction.
        price = {"heat_level": "VERY_EXPENSIVE", "offset": -2.0}
        st = _why(cur=-2.0, raw=-1.6, price=price, comb={"indoor_applied_s1": -0.6, "price_applied": -2.0})
        self.assertNotIn("Därför", st["sv"]["why"])
        self.assertNotIn("That is why", st["en"]["why"])

    def test_limit_is_named_only_when_reached(self) -> None:
        st = _why(cur=-1.0, raw=-1.0, comb={"limited": "min"})
        self.assertIn(f"sänkt från ditt grundläge +1 till {M}1, det lägsta du tillåter.", st["sv"]["why"])
        st = _why(cur=0.0, raw=-0.5, comb={"limited": "min"})
        self.assertNotIn("lägsta", st["sv"]["why"])

    def test_base_between_pump_steps(self) -> None:
        st = _why(cur=0.0, raw=0.5, base=0.5, t_in=21.0)
        self.assertIn("Kurvan ligger på 0, pumpens närmaste steg till ditt grundläge +0,5.", st["sv"]["why"])

    def test_hold_and_pending_say_direction(self) -> None:
        hold = {"governor_status": {"s1": "hold"}, "governor_left_min": 40, "governor_waiting": 1.0}
        self.assertIn("Kurvan är 0. Den höjs till +1 tidigast om 40 min", _why(cur=0.0, raw=1.0, comb=hold)["sv"]["why"])
        st = _why(cur=1.0, new=0.0, raw=0.0)
        self.assertIn("Kurvan står på +1 och sänks till 0 så snart det går.", st["sv"]["why"])

    def test_written_change_toward_base(self) -> None:
        wrote = {"wrote_physically": True}
        st = _why(cur=0.0, new=1.0, raw=1.0, ctx=wrote)
        self.assertIn("Kurvan höjdes från 0 till ditt grundläge +1.", st["sv"]["why"])
        st = _why(cur=3.0, new=2.0, raw=2.0, ctx=wrote)
        self.assertIn("Kurvan sänktes från +3 till +2, men är fortfarande över ditt grundläge +1.", st["sv"]["why"])

    def test_real_governor_matrix_never_reads_backwards(self) -> None:
        """Every resting state the write governor can produce gets a text that matches the numbers."""
        rules = {"deadband_factor": 0.55, "hold_min": 60.0}
        checked = 0
        for base, cur, raw10, step in itertools.product((-1.0, 0.0, 0.5, 1.0), range(-4, 5), range(-40, 41, 3), (1.0, 0.5)):
            raw, cur = raw10 / 10.0, float(cur)
            gov = OffsetGovernor(None)
            res = gov.decide(1, raw, base, cur, step, 1_000_000.0, rules, {"price": 0.0, "away": 0.0, "peak": 0.0, "base": base, "solar": False}, False)
            if res["status"] not in ("steady", "deadband"):
                continue
            checked += 1
            st = _why(
                cur=cur, raw=raw, base=base, t_in=21.0 - (raw - base) / 2.0,
                comb={"governor_status": {"s1": res["status"]}, "effective_offset_step_s1": step},
            )
            sv, en = st["sv"]["why"], st["en"]["why"]
            msg = f"base={base} cur={cur} raw={raw} step={step}: {sv}"
            self.assertNotIn("Uträkningen", sv, msg)
            self.assertEqual("sänkt från" in sv, cur < base - 0.9 * step, msg)
            self.assertEqual("höjd från" in sv, cur > base + 0.9 * step, msg)
            self.assertEqual("lowered from" in en, "sänkt från" in sv, msg)
            self.assertEqual("raised from" in en, "höjd från" in sv, msg)
            if "Därför är kurvan sänkt" in sv:
                self.assertIn("över målet", sv, msg)
            if "Därför är kurvan höjd" in sv:
                self.assertIn("under målet", sv, msg)
        self.assertGreater(checked, 50)


class TestOtherTexts(unittest.TestCase):
    def test_partial_move_toward_base_while_waiting(self) -> None:
        st = _why(cur=-2.0, new=-1.0, raw=-1.0)
        self.assertIn(f"höjs till {M}1 så snart det går, men är fortfarande under ditt grundläge +1.", st["sv"]["why"])

        hold = {"governor_status": {"s1": "hold"}, "governor_left_min": 40, "governor_waiting": 0.0}
        st = _why(cur=-1.0, raw=0.0, comb=hold)
        self.assertIn(f"Kurvan är {M}1, under ditt grundläge +1. Den höjs till 0 tidigast om 40 min", st["sv"]["why"])

    def test_watchdog_never_says_a_small_difference_or_a_coming_cut(self) -> None:
        for gov in ({"governor_status": {"s1": "steady"}},
                    {"governor_status": {"s1": "hold"}, "governor_left_min": 40, "governor_waiting": -1.0}):
            st = _why(cur=1.0, raw=-1.0, t_in=19.0, comb={"watchdog_active": True, **gov})
            self.assertIn("Kurvan ligger på ditt grundläge +1. Huset är för kallt", st["sv"]["why"])
            self.assertNotIn("uträknat", st["sv"]["details"])

    def test_frozen_names_base(self) -> None:
        st = _why(cur=1.0, raw=2.0, comb={"governor_status": {"s1": "frozen"}, "governor_left_min": 120})
        self.assertIn("Den hålls på ditt grundläge +1 i 2 h till.", st["sv"]["why"])

    def test_blocked_gives_no_reason_for_a_change(self) -> None:
        price = {"heat_level": "VERY_CHEAP", "offset": 2.0}
        blk = {"scope": "all", "code": "outdoor_stale", "args": {}}
        st = _why(cur=0.0, raw=3.0, price=price, comb={"price_applied": 2.0}, ctx={"block": blk})
        self.assertIn("Kurvan ligger kvar på 0, under ditt grundläge +1.", st["sv"]["why"])
        self.assertNotIn("drar kurvan", st["sv"]["why"])

    def test_away_draft_and_singular_hour(self) -> None:
        st = _why(cur=-1.0, raw=-1.0, t_in=20.0, indoor={"target_s1": 19.0}, away={"active": True})
        self.assertIn("1,0 °C över målet 19,0 °C. Därför är kurvan sänkt", st["sv"]["why"])
        self.assertIn("Bortaläge: huset hålls svalare.", st["sv"]["why"])
        st = _why(away={"active": True, "preheat_active": True, "hours_until_return": 1.2})
        self.assertIn("hemkomst om 1 timme.", st["sv"]["why"])
        st = _why(indoor={"draft_guard_active": True, "draft_guard_frozen_s1": 20.6, "draft_guard_remaining_min": 30})
        self.assertIn("räknar med 20,6 °C (mål 21,0 °C) i 30 min till.", st["sv"]["why"])

    def _hw(self, key, charging, mode="normal", **args):
        ev = _base_ev(hotwater={"enabled": True, "controllable": True, "demand_mode": mode, "reason_key": key, "reason_args": args})
        tel = _base_tel(compressor_freq=50.0, priority_mode="hot water" if charging else "heating")
        st = build_status("active", tel, ev, _ctx())
        return st["sv"]["hotwater"], st["en"]["hotwater"]

    def test_hot_water_text_matches_what_the_pump_does(self) -> None:
        for key in ("ai_rest", "ai_reached", "ai_closed"):
            self.assertIn("Pumpen laddar ändå just nu.", self._hw(key, True, "blocked")[0])
            self.assertNotIn("laddar ändå", self._hw(key, False, "blocked")[0])
        for key in ("ai_charge", "ai_floor", "lux_shower", "lux_low"):
            on, off = self._hw(key, True, target_temp_c=50), self._hw(key, False, target_temp_c=50)
            self.assertNotIn("ska laddas", on[0].lower())
            self.assertIn("ska laddas", off[0].lower())
            self.assertIn("will be charged", off[1].lower())

    def test_hot_water_floor_blames_price_only_when_expensive(self) -> None:
        self.assertIn("Elen är dyr, men vattnet", self._hw("floor", False, hw_level="EXPENSIVE")[0])
        self.assertIn("Vattnet är för svalt", self._hw("floor", False, hw_level="NORMAL")[0])

    def test_decision_log_says_direction_and_base(self) -> None:
        ev = _base_ev(combined={"base_offset_s1": 1.0, "offset_s1": 0.0, "raw_s1": 0.0})
        act = [{"target": "number.x", "key": "curve_offset_s1"}]
        sv, en, _, _ = explain_cycle_split("active", _base_tel(current_offset_s1=-1.0), ev, act)
        self.assertIn(f"Höjde kurvan från {M}1 till 0, men är fortfarande under ditt grundläge +1.", sv.replace("den är", "är"))
        self.assertIn(f"Raised the curve from {M}1 to 0", en)
        sv, _, _, _ = explain_cycle_split("simulation", _base_tel(current_offset_s1=1.0), ev)
        self.assertIn("Skulle sänka kurvan från +1 till 0.", sv)


if __name__ == "__main__":
    unittest.main()
