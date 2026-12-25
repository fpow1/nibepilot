"""v1.9.39: one decision point for automatic curve offset changes.

Before 1.9.39 the offset was protected by guards spread over four files
(hysteresis and a 30 min reversal hold in the controller, a minimum write
interval in the safety validator, step size and daily caps in the HA
client). None of them knew why a change was made, and the price control
moved the offset at every hourly level change, so the daily kelvin cap
was used up by ordinary price steering on normal days.

This module holds three parts:

* ``resolve_rules``: the rule set (hold time, hunting limit, price
  threshold, amplitude, compressor damping) from the pump type and the
  user's aggressiveness choice. Unknown or mismatched models always get
  the cautious rules.
* ``build_heat_plan``: an hourly price plan. Hours are compared with the
  median and the quartiles of their own day, so only clear peaks and
  valleys move the offset. Short runs are merged, and an extreme price
  spike may only lower the offset.
* ``OffsetGovernor``: per climate system it keeps the planned target and
  the history of planned changes. A new target is accepted only after the
  hold time (safety guards excepted); reversals without a changed planned
  reason are counted, and too many in the window freeze the offset on the
  user's base offset (the same outcome as the daily backstop) and raise a
  notice. State is persisted so
  a restart does not reset the timers.

The physical write gate (alarm, stale sensors, max 1 K per write, 10 min
between writes, read-back, foreign-change pause, bug backstop) stays in
the HA client and is used by every write path.
"""

from __future__ import annotations

import json
import logging
import math
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.engine.ctl_common import _round_step
from backend.tz_util import local_dt

logger = logging.getLogger("nibepilot.governor")

AGGRESSIVENESS = ("cautious", "normal", "active")

# One row per aggressiveness level. Values are NibePilot rules of thumb.
_RULES: Dict[str, Dict[str, Any]] = {
    "active": {
        "indoor_avg_min": 30.0,
        "hold_min": 45.0,
        "hunting_max_reversals": 5,
        "peak_threshold": 0.10,
        "moderate_amplitude": 1.0,
        "min_run_h": 2,
        "damping_over_baseline": 0.60,
    },
    "normal": {
        "indoor_avg_min": 45.0,
        "hold_min": 60.0,
        "hunting_max_reversals": 4,
        "peak_threshold": 0.15,
        "moderate_amplitude": 1.0,
        "min_run_h": 2,
        "damping_over_baseline": 0.40,
    },
    "cautious": {
        "indoor_avg_min": 60.0,
        "hold_min": 75.0,
        "hunting_max_reversals": 3,
        "peak_threshold": 0.20,
        "moderate_amplitude": 0.5,
        "min_run_h": 3,
        "damping_over_baseline": 0.30,
    },
}

HUNTING_WINDOW_H = 6.0
DAMPING_FACTOR = 0.5
DAMPING_HOURS = 8.0
DAMPING_MIN_DAY_FRACTION = 0.25
SPIKE_DEFAULT_SEK = 4.0
LEVEL_OFFSET_SHARE = {"CHEAP": 0.55, "EXPENSIVE": 0.6}


def resolve_rules(config: Dict[str, Any]) -> Dict[str, Any]:
    """Rule set for this pump. Unknown or mismatched models get the cautious rules."""
    from backend.pump_models import get_model_spec

    prof = config.get("pump_profile", {}) or {}
    model_id = str(prof.get("model_id") or "").strip().lower()
    spec = get_model_spec(model_id) if model_id else None
    cfg_type = str(prof.get("pump_type") or "").strip().lower()
    known = (
        bool(spec)
        and str(spec.get("group") or "") != "custom"
        and str(spec.get("pump_type") or "") == cfg_type
    )
    pump_type = cfg_type if known else "unknown"
    default_level = "active" if pump_type == "ground" else "cautious"
    chosen = str((config.get("price", {}) or {}).get("aggressiveness") or "auto").strip().lower()
    level = chosen if chosen in AGGRESSIVENESS else default_level
    rules = dict(_RULES[level])
    saf = config.get("safety", {}) or {}
    rules.update(
        {
            "pump_type": pump_type,
            "aggressiveness": level,
            "aggressiveness_setting": chosen if chosen in AGGRESSIVENESS else "auto",
            "deadband_factor": max(0.5, min(0.9, float(saf.get("deadband_factor", 0.55) or 0.55))),
            "hunting_window_h": HUNTING_WINDOW_H,
            "spike_sek": float((config.get("price", {}) or {}).get("spike_sek", SPIKE_DEFAULT_SEK) or SPIKE_DEFAULT_SEK),
        }
    )
    return rules


# ----------------------------------------------------------------------
# Compressor-start damping
# ----------------------------------------------------------------------
def compressor_starts_signal(days: List[Dict[str, Any]], today: str, day_fraction: float) -> Dict[str, Any]:
    """Rolling 24 h start count and the pump's own baseline.

    ``days`` are per-day deltas from HistoryStore.compressor_days(), oldest
    first. The baseline is the mean of the last 7-14 full days. The last
    24 h are today's starts plus the matching share of yesterday's.
    """
    full = [d for d in days if d.get("day") != today and d.get("starts") is not None]
    base_rows = full[-14:]
    if len(base_rows) < 7:
        return {"baseline": None, "last_24h": None, "days": len(base_rows)}
    baseline = sum(float(d["starts"]) for d in base_rows) / len(base_rows)
    today_row = next((d for d in days if d.get("day") == today), None)
    if today_row is None or today_row.get("starts") is None or day_fraction < DAMPING_MIN_DAY_FRACTION:
        return {"baseline": round(baseline, 1), "last_24h": None, "days": len(base_rows)}
    yesterday = float(full[-1]["starts"]) if full else 0.0
    frac = max(0.0, min(1.0, float(day_fraction)))
    last_24h = float(today_row["starts"]) + yesterday * (1.0 - frac)
    return {"baseline": round(baseline, 1), "last_24h": round(last_24h, 1), "days": len(base_rows)}


# ----------------------------------------------------------------------
# Hourly price plan
# ----------------------------------------------------------------------
def _percentile(sorted_vals: List[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = (len(sorted_vals) - 1) * pct
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


def _hourly(prepared_slots: List[Dict[str, Any]]) -> List[Tuple[float, float]]:
    buckets: Dict[int, List[float]] = {}
    for s in prepared_slots:
        key = int(float(s.get("start_ts", 0.0)) // 3600)
        buckets.setdefault(key, []).append(float(s.get("adj_price", s.get("price", 0.0))))
    return [(float(k * 3600), sum(v) / len(v)) for k, v in sorted(buckets.items())]


PLAN_WINDOW_H = 24
PLAN_MIN_REF_H = 12


def build_heat_plan(
    prepared_slots: List[Dict[str, Any]],
    tz_name: Optional[str],
    price_cfg: Dict[str, Any],
    rules: Dict[str, Any],
    damping_active: bool = False,
) -> List[Dict[str, Any]]:
    """One entry per hour: start_ts, price, level, offset, spike, median.

    An hour is a valley when it lies in the cheapest quarter of the known
    prices within 24 h on each side and at least ``peak_threshold`` under
    their median; a peak the same way upwards. The deepest tenth gets the
    full offset. A window with a small spread gives no changes at all. Prices are skewed, so medians and
    percentiles are used, not mean and standard deviation.
    """
    hours = _hourly(prepared_slots)
    if not hours:
        return []
    max_boost = float(price_cfg.get("max_boost_offset", 2.0))
    max_cut = float(price_cfg.get("max_cut_offset", 2.5))
    min_spread = float(price_cfg.get("min_spread_sek", 0.25))
    thr = float(rules.get("peak_threshold", 0.15))
    moderate = float(rules.get("moderate_amplitude", 1.0))
    spike_sek = float(rules.get("spike_sek", SPIKE_DEFAULT_SEK))
    min_run = int(rules.get("min_run_h", 1))

    levels: List[str] = []
    meta: List[Dict[str, float]] = []
    # v1.9.41: every hour is compared with the known prices within
    # ``PLAN_WINDOW_H`` hours on each side, not with its calendar day. A
    # calendar day made a Sunday night at 1.75 kr "very cheap" (Sunday
    # afternoon is dear) right after a Saturday evening at 1.65 kr was
    # "very expensive" (Saturday night was cheap): heat was cut in the
    # cheaper hours and added in the dearer ones across midnight.
    for idx, (ts, price) in enumerate(hours):
        ref = [p for t, p in hours if abs(t - ts) <= PLAN_WINDOW_H * 3600]
        if len(ref) < PLAN_MIN_REF_H:
            levels.append("NORMAL")
            meta.append({"median": round(_percentile(sorted(ref), 0.5), 3), "p25": 0.0, "p75": 0.0})
            continue
        ref_sorted = sorted(ref)
        med = _percentile(ref_sorted, 0.5)
        p10, p25 = _percentile(ref_sorted, 0.10), _percentile(ref_sorted, 0.25)
        p75, p90 = _percentile(ref_sorted, 0.75), _percentile(ref_sorted, 0.90)
        min_dev = max(thr * abs(med), 0.05)
        level = "NORMAL"
        spread_ok = (ref_sorted[-1] - ref_sorted[0]) > min_spread
        # A spike must stand out from its own day: a flat expensive day
        # (every hour >= spike_sek, no spread) is not a spike.
        if price >= spike_sek and spread_ok and price - med >= min_dev:
            level = "SPIKE"
        elif spread_ok:
            if price <= p25 and med - price >= min_dev:
                level = "VERY_CHEAP" if price <= p10 else "CHEAP"
            elif price >= p75 and price - med >= min_dev:
                level = "VERY_EXPENSIVE" if price >= p90 else "EXPENSIVE"
        levels.append(level)
        meta.append({"median": round(med, 3), "p25": round(p25, 3), "p75": round(p75, 3)})

    def _sign(lvl: str) -> int:
        if lvl in ("VERY_CHEAP", "CHEAP"):
            return 1
        if lvl in ("VERY_EXPENSIVE", "EXPENSIVE", "SPIKE"):
            return -1
        return 0

    # A single hour between two hours of the same direction joins them
    # (one dear hour inside a cheap night gives no cut and no extra pair of
    # changes). Spikes are never merged away.
    for i in range(1, len(levels) - 1):
        if levels[i] == "SPIKE":
            continue
        left, right = levels[i - 1], levels[i + 1]
        if _sign(left) != 0 and _sign(left) == _sign(right) and _sign(levels[i]) != _sign(left):
            levels[i] = left if left != "SPIKE" else "VERY_EXPENSIVE"

    # Runs shorter than the minimum run go back to neutral: a one-hour dip
    # does not pay for two changes in a heavy house. A run keeps one level
    # all through (its deepest), so it is one change in and one change out.
    # A spike is the exception: it may lower on its own, never raise.
    i = 0
    while i < len(levels):
        j = i
        while j + 1 < len(levels) and _sign(levels[j + 1]) == _sign(levels[i]):
            j += 1
        run = levels[i : j + 1]
        sign = _sign(levels[i])
        if sign != 0 and "SPIKE" not in run:
            if (j - i + 1) < min_run:
                run_level = "NORMAL"
            elif sign > 0:
                run_level = "VERY_CHEAP" if "VERY_CHEAP" in run else "CHEAP"
            else:
                run_level = "VERY_EXPENSIVE" if "VERY_EXPENSIVE" in run else "EXPENSIVE"
            for k in range(i, j + 1):
                levels[k] = run_level
        elif sign != 0:
            for k in range(i, j + 1):
                if levels[k] != "SPIKE":
                    levels[k] = "VERY_EXPENSIVE"
        i = j + 1

    amp = DAMPING_FACTOR if damping_active else 1.0
    plan: List[Dict[str, Any]] = []
    for idx, (ts, price) in enumerate(hours):
        lvl = levels[idx]
        if lvl == "SPIKE":
            off = -max_cut  # a spike may only lower, never raise, and is not damped
        elif lvl == "VERY_CHEAP":
            off = max_boost * amp
        elif lvl == "CHEAP":
            off = max_boost * LEVEL_OFFSET_SHARE["CHEAP"] * moderate * amp
        elif lvl == "EXPENSIVE":
            off = -max_cut * LEVEL_OFFSET_SHARE["EXPENSIVE"] * moderate * amp
        elif lvl == "VERY_EXPENSIVE":
            off = -max_cut * amp
        else:
            off = 0.0
        plan.append(
            {
                "start_ts": ts,
                "end_ts": ts + 3600.0,
                "price": round(price, 3),
                "level": lvl,
                "heat_level": "VERY_EXPENSIVE" if lvl == "SPIKE" else lvl,
                "spike": lvl == "SPIKE",
                "offset": round(off, 2),
                **meta[idx],
            }
        )
    return plan


def plan_entry_at(plan: List[Dict[str, Any]], now_ts: float) -> Optional[Dict[str, Any]]:
    for entry in plan:
        if entry["start_ts"] <= now_ts < entry["end_ts"]:
            return entry
    return None


def count_planned_changes(plan: List[Dict[str, Any]], from_ts: float, hours: float = 24.0) -> int:
    """Number of offset changes the price plan makes in the coming hours (for the UI)."""
    vals = [e["offset"] for e in plan if from_ts - 3600 < e["start_ts"] < from_ts + hours * 3600]
    return sum(1 for a, b in zip(vals, vals[1:]) if abs(a - b) > 0.05)


# ----------------------------------------------------------------------
# Governor
# ----------------------------------------------------------------------
class OffsetGovernor:
    """Planned-target bookkeeping per climate system (S1..S4)."""

    STATE_FILE = "offset_governor.json"
    MAX_HISTORY = 64

    def __init__(self, data_dir: Optional[str] = None) -> None:
        self._path: Optional[Path] = Path(data_dir) / self.STATE_FILE if data_dir else None
        # Only Skarp drift persists state; simulation and pause evaluate
        # without writing, so their targets must not survive into control.
        self.persist = True
        self._load()

    def _reset_state(self) -> None:
        self.systems: Dict[str, Dict[str, Any]] = {}
        self.damping_until: float = 0.0
        self.counters: Dict[str, Any] = {"day": "", "changes": {}, "kelvin": {}, "skipped": {}, "gate": {}, "reversals": 0, "unexplained": 0}
        self._last_gate: Optional[Tuple[str, Optional[float]]] = None
        self.events: List[Dict[str, Any]] = []
        # Systems re-synced to the pump's real offset in this process
        # (restart failsafe, mode change, foreign change, cap fallback).
        self._synced: set = set()
        self._last_skip: Dict[str, Tuple[str, float]] = {}

    def reload(self) -> None:
        """Reload persisted state from disk starting from an empty state."""
        self._load()

    # -- persistence ---------------------------------------------------
    def _load(self) -> None:
        self._reset_state()
        if not self._path or not self._path.is_file():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.warning("Kunde inte läsa %s (%s), börjar om", self._path, exc)
            return
        if not isinstance(raw, dict):
            logger.warning("Ogiltigt innehåll i %s (inte ett objekt), börjar om", self._path)
            return
        # Every field is checked: a bad value is dropped (back to its default)
        # instead of crashing the add-on at start.
        systems = raw.get("systems")
        if isinstance(systems, dict):
            for k, v in systems.items():
                clean = _clean_system(v)
                if clean is not None:
                    self.systems[str(k)] = clean
        self.damping_until = _num(raw.get("damping_until"), 0.0)
        counters = raw.get("counters")
        if isinstance(counters, dict):
            if isinstance(counters.get("day"), str):
                self.counters["day"] = counters["day"]
            for grp in ("changes", "kelvin", "skipped", "gate"):
                bucket = counters.get(grp)
                if isinstance(bucket, dict):
                    self.counters[grp] = {
                        str(k): _num(v, 0.0) for k, v in bucket.items() if _num(v, None) is not None
                    }
            for fld in ("reversals", "unexplained"):
                self.counters[fld] = int(_num(counters.get(fld), 0.0))

    def _save(self) -> None:
        if not self._path or not self.persist:
            return
        data = {"systems": self.systems, "damping_until": self.damping_until, "counters": self.counters}
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_name(f"{self._path.name}.tmp.{os.getpid()}")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self._path)
        except OSError as exc:
            logger.warning("Kunde inte spara %s: %s", self._path, exc)

    # -- counters --------------------------------------------------------
    def _day(self, now_ts: float, tz_name: Optional[str]) -> None:
        day = local_dt(now_ts, tz_name).strftime("%Y-%m-%d")
        if self.counters.get("day") != day:
            self.counters = {"day": day, "changes": {}, "kelvin": {}, "skipped": {}, "gate": {}, "reversals": 0, "unexplained": 0}
            self._last_gate = None
            self._last_skip = {}

    def _count(self, group: str, key: str) -> None:
        bucket = self.counters.setdefault(group, {})
        bucket[key] = int(bucket.get(key, 0)) + 1

    def note_gate(self, reason: str, target: Optional[float], now_ts: float, tz: Optional[str] = None) -> None:
        """Count a planned change that the physical write gate held back.

        reason: interval, alarm, stale_sensor, cap, paused or blocked. Counted
        once per (reason, target) episode, not once per cycle, so a target
        that waits ten one-minute cycles for the write interval counts once.
        """
        self._day(now_ts, tz)
        key = (str(reason), round(float(target), 2) if target is not None else None)
        if self._last_gate == key:
            return
        self._last_gate = key
        self._count("gate", str(reason))
        self._save()

    def _skip(self, sys_key: str, reason: str, cand: float) -> None:
        """Count a held-back target once per (reason, target) episode."""
        key = (reason, round(float(cand), 2))
        if self._last_skip.get(sys_key) == key:
            return
        self._last_skip[sys_key] = key
        self._count("skipped", reason)
        self._save()

    def resync(self) -> None:
        """Next decision per system starts from the pump's real offset."""
        self._synced = set()
        self._last_skip = {}

    def sync(self, sys_idx: int, value: Optional[float], now_ts: float) -> None:
        """The pump was set outside the governor (cap fallback, foreign
        change): take its value as the target and restart the hold time."""
        st = self.systems.get(f"s{sys_idx}")
        if st is None or value is None:
            return
        st.update(target=float(value), since=float(now_ts))
        self._synced.add(f"s{sys_idx}")
        self._last_skip = {}
        self._save()

    def clear_gate(self) -> None:
        """The pump reached the target: the next hold-back is a new episode."""
        self._last_gate = None

    # -- compressor damping ---------------------------------------------
    def update_damping(self, signal: Dict[str, Any], rules: Dict[str, Any], now_ts: float) -> bool:
        """Start (or extend) the damping period when starts run well over baseline."""
        base, last = signal.get("baseline"), signal.get("last_24h")
        if base is not None and last is not None and float(base) > 0:
            limit = float(base) * (1.0 + float(rules.get("damping_over_baseline", 0.4)))
            if float(last) > limit and now_ts >= self.damping_until:
                self.damping_until = now_ts + DAMPING_HOURS * 3600.0
                self._save()
        return now_ts < self.damping_until

    # -- main decision ---------------------------------------------------
    def decide(
        self,
        sys_idx: int,
        raw: float,
        base: float,
        current: Optional[float],
        step: float,
        now_ts: float,
        rules: Dict[str, Any],
        signature: Dict[str, Any],
        urgent: bool,
        tz_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Return {'value', 'status', 'reason_sv', 'reason_en', 'trip'} for one system.

        status: 'steady' (no change wanted), 'deadband', 'hold', 'changed',
        'urgent', 'frozen', 'hunting'.
        """
        self._day(now_ts, tz_name)
        key = f"s{sys_idx}"
        st = self.systems.get(key)
        cand = _round_step(raw, step)
        away_active = bool(signature.get("away_active", False))
        if st is None:
            start = _round_step(float(current), step) if current is not None else cand
            st = {
                "target": start,
                "since": 0.0,
                "sig": signature,
                "frozen_until": 0.0,
                "frozen_value": None,
                "history": [],
                "base": base,
                "away_active": away_active,
            }
            self.systems[key] = st
        elif key not in self._synced and current is not None:
            # First decision in this process (restart, mode change): the
            # restart failsafe or simulation may have left the pump elsewhere.
            st["target"] = _round_step(float(current), step)
        self._synced.add(key)
        target = float(st["target"])
        out: Dict[str, Any] = {
            "value": target,
            "status": "steady",
            "reason_sv": "",
            "reason_en": "",
            "trip": None,
            "left_min": None,
            "waiting": None,
        }

        # A base offset changed by the user is a planned change of its own.
        base_changed = abs(float(st.get("base", base)) - base) > 0.05
        safety_urgent = bool(urgent)
        if base_changed:
            urgent = True
            safety_urgent = True
        st["base"] = base
        # v1.9.60 (#97): toggling away mode on/off skips the hold time just
        # like a changed base offset, without weakening hunting-guard freezes.
        prev_away = st.get("away_active")
        away_changed = isinstance(prev_away, bool) and (prev_away != away_active)
        if away_changed:
            urgent = True
        st["away_active"] = away_active
        frozen = now_ts < float(st.get("frozen_until") or 0.0)
        if frozen and base_changed:
            # The freeze holds the base offset: follow the new base, keep the freeze.
            st["frozen_value"] = float(_round_step(base, step))
            st.update(target=st["frozen_value"], since=now_ts)
            self._last_skip.pop(key, None)
            self._save()
            out = {"value": st["frozen_value"], "status": "frozen", "trip": None,
                   "left_min": max(1, int(round(max(0.0, (float(st["frozen_until"]) - now_ts) / 60.0)))),
                   "waiting": cand if cand != st["frozen_value"] else None,
                   "reason_sv": f"Pendlingsvakt: S{sys_idx} följer ny grundförskjutning {st['frozen_value']:+g} K",
                   "reason_en": f"Hunting guard: S{sys_idx} follows the new base offset {st['frozen_value']:+g} K"}
            return out
        if frozen and safety_urgent:
            # A safety guard takes over: end the freeze so the next cycle does
            # not undo the guard's value. Hold time applies again from here.
            st.update(frozen_until=0.0, frozen_value=None)

        if now_ts < float(st.get("frozen_until") or 0.0) and not safety_urgent:
            fv = st.get("frozen_value")
            out.update(value=float(fv) if fv is not None else target, status="frozen")
            left = max(0.0, (float(st["frozen_until"]) - now_ts) / 60.0)
            out["left_min"] = max(1, int(round(left)))
            out["waiting"] = cand if cand != out["value"] else None
            out["reason_sv"] = f"Pendlingsvakt: S{sys_idx} hålls på {out['value']:+g} K i {left:.0f} min till"
            out["reason_en"] = f"Hunting guard: S{sys_idx} held at {out['value']:+g} K for {left:.0f} more min"
            if away_changed:
                self._save()
            if cand != out["value"]:
                self._skip(key, "frozen", cand)
            return out

        if abs(raw - target) <= float(rules.get("deadband_factor", 0.55)) * step + 1e-9 or cand == target:
            if away_changed:
                self._save()
            if cand != target:
                self._skip(key, "deadband", cand)
                out["status"] = "deadband"
                out["waiting"] = cand
            return out

        hold_s = float(rules.get("hold_min", 60.0)) * 60.0
        since = float(st.get("since") or 0.0)
        if not urgent and since > 0 and (now_ts - since) < hold_s:
            left = (hold_s - (now_ts - since)) / 60.0
            out["status"] = "hold"
            out["left_min"] = max(1, int(round(left)))
            out["waiting"] = cand
            out["reason_sv"] = f"Hålltid: nästa ändring av S{sys_idx} tidigast om {left:.0f} min ({cand:+g} K väntar)"
            out["reason_en"] = f"Hold time: next change of S{sys_idx} in {left:.0f} min at the earliest ({cand:+g} K waiting)"
            self._skip(key, "hold", cand)
            return out

        direction = 1 if cand > target else -1
        history: List[Dict[str, Any]] = [h for h in st.get("history", []) if now_ts - float(h["ts"]) < 24 * 3600]
        prev = history[-1] if history else None
        reversal = bool(prev) and int(prev["dir"]) == -direction
        explained = True
        if reversal:
            # A safety-driven change, and the move back after it, are never
            # hunting: the guard (aux heater, peak, indoor floor, cold house)
            # is a reason in its own right.
            explained = (
                bool(urgent)
                or bool(prev.get("urgent"))
                or _planned_inputs(prev.get("sig") or {}) != _planned_inputs(signature)
            )
            self.counters["reversals"] = int(self.counters.get("reversals", 0)) + 1
            if not explained:
                self.counters["unexplained"] = int(self.counters.get("unexplained", 0)) + 1
        entry = {
            "ts": now_ts,
            "from": target,
            "to": cand,
            "dir": direction,
            "reversal": reversal,
            "explained": explained,
            "urgent": bool(urgent),
            "reason": signature.get("reason") or _change_reason(st.get("sig") or {}, signature, urgent),
            "sig": signature,
        }
        history.append(entry)
        st["history"] = history[-self.MAX_HISTORY :]
        st["sig"] = signature
        self._count("changes", entry["reason"])
        kel = self.counters.setdefault("kelvin", {})
        kel[entry["reason"]] = round(float(kel.get(entry["reason"], 0.0)) + abs(float(cand) - float(target)), 2)

        window_s = float(rules.get("hunting_window_h", HUNTING_WINDOW_H)) * 3600.0
        in_window = [h for h in st["history"] if now_ts - float(h["ts"]) < window_s]
        unexplained = sum(1 for h in in_window if h["reversal"] and not h["explained"])
        if not urgent and unexplained > int(rules.get("hunting_max_reversals", 4)):
            stable = float(base)
            st.update(target=stable, since=now_ts, frozen_until=now_ts + window_s, frozen_value=stable)
            self._last_skip.pop(key, None)
            trip = {
                "system": sys_idx,
                "value": stable,
                "reversals": unexplained,
                "window_h": window_s / 3600.0,
                "until_ts": now_ts + window_s,
            }
            self.events.append(trip)
            self._count("skipped", "hunting")
            self._save()
            out.update(
                value=stable,
                status="hunting",
                trip=trip,
                left_min=max(1, int(round(window_s / 60.0))),
                waiting=cand,
            )
            out["reason_sv"] = (
                f"Pendlingsvakt: {unexplained} riktningsbyten utan ändrat skäl på {window_s / 3600:.0f} h → "
                f"S{sys_idx} fryst på {stable:+g} K i {window_s / 3600:.0f} h"
            )
            out["reason_en"] = (
                f"Hunting guard: {unexplained} reversals without a changed reason in {window_s / 3600:.0f} h → "
                f"S{sys_idx} frozen at {stable:+g} K for {window_s / 3600:.0f} h"
            )
            return out

        st.update(target=cand, since=now_ts)
        self._last_skip.pop(key, None)
        self._save()
        out.update(value=cand, status="urgent" if urgent else "changed")
        return out

    def snapshot(self, now_ts: float) -> Dict[str, Any]:
        systems = {}
        for key, st in self.systems.items():
            hist = [h for h in st.get("history", []) if now_ts - float(h["ts"]) < 24 * 3600]
            systems[key] = {
                "target": st.get("target"),
                "since": st.get("since"),
                "frozen_until": st.get("frozen_until") if now_ts < float(st.get("frozen_until") or 0.0) else None,
                "changes_24h": len(hist),
                "reversals_24h": sum(1 for h in hist if h.get("reversal")),
                "unexplained_24h": sum(1 for h in hist if h.get("reversal") and not h.get("explained")),
            }
        return {
            "systems": systems,
            "damping_active": now_ts < self.damping_until,
            "damping_until": self.damping_until if now_ts < self.damping_until else None,
            "today": dict(self.counters),
        }

    def pop_events(self) -> List[Dict[str, Any]]:
        ev, self.events = self.events, []
        return ev


def _num(v: Any, default: Optional[float]) -> Optional[float]:
    """A finite float from a JSON value, else default (bools are not numbers)."""
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        return default
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return f if math.isfinite(f) else default


_SIG_NUM_KEYS = ("price", "weather", "indoor", "away", "peak", "base")


def _clean_sig(v: Any) -> Dict[str, Any]:
    """Validate a saved decision signature: numbers finite, flags real bools."""
    if not isinstance(v, dict):
        return {}
    out: Dict[str, Any] = {}
    for k in _SIG_NUM_KEYS:
        f = _num(v.get(k), None)
        if f is not None:
            out[k] = f
    for k in ("solar", "guard", "away_active"):
        if isinstance(v.get(k), bool):
            out[k] = v[k]
    if isinstance(v.get("reason"), str):
        out["reason"] = v["reason"]
    return out


_REQUIRED_SIG_NUM_KEYS = ("price", "away", "peak", "base")
_OPTIONAL_SIG_NUM_KEYS = ("weather", "indoor")


def _clean_history_entry(h: Any) -> Optional[Dict[str, Any]]:
    """Validate one saved history entry; None skips damaged rows so missing
    fields never default to 0 and make an unexplained reversal look explained."""
    if not isinstance(h, dict):
        return None
    ts, frm, to, d = _num(h.get("ts"), None), _num(h.get("from"), None), _num(h.get("to"), None), _num(h.get("dir"), None)
    if None in (ts, frm, to, d) or d not in (-1, 1):
        return None
    if not all(isinstance(h.get(k), bool) for k in ("reversal", "explained", "urgent")):
        return None
    raw_sig = h.get("sig")
    if not isinstance(raw_sig, dict):
        return None
    if any(_num(raw_sig.get(k), None) is None for k in _REQUIRED_SIG_NUM_KEYS):
        return None
    if not isinstance(raw_sig.get("solar"), bool):
        return None
    for k in _OPTIONAL_SIG_NUM_KEYS:
        if k in raw_sig and _num(raw_sig.get(k), None) is None:
            return None
    if "guard" in raw_sig and not isinstance(raw_sig.get("guard"), bool):
        return None
    if "away_active" in raw_sig and not isinstance(raw_sig.get("away_active"), bool):
        return None
    if "reason" in raw_sig and not isinstance(raw_sig.get("reason"), str):
        return None
    return {
        "ts": ts,
        "from": frm,
        "to": to,
        "dir": int(d),
        "reversal": h["reversal"],
        "explained": h["explained"],
        "urgent": h["urgent"],
        "reason": str(h.get("reason") or "other"),
        "sig": _clean_sig(raw_sig),
    }


def _clean_system(v: Any) -> Optional[Dict[str, Any]]:
    """Validate one saved climate-system state; None drops it (fresh start)."""
    if not isinstance(v, dict):
        return None
    target = _num(v.get("target"), None)
    if target is None:
        return None
    out: Dict[str, Any] = {
        "target": target,
        "since": _num(v.get("since"), 0.0),
        "sig": _clean_sig(v.get("sig")),
        "frozen_until": _num(v.get("frozen_until"), 0.0),
        "frozen_value": _num(v.get("frozen_value"), None),
        "history": [],
    }
    base = _num(v.get("base"), None)
    if base is not None:
        out["base"] = base
    if isinstance(v.get("away_active"), bool):
        out["away_active"] = v["away_active"]
    hist = v.get("history")
    if isinstance(hist, list):
        for h in hist:
            entry = _clean_history_entry(h)
            if entry is not None:
                out["history"].append(entry)
    return out


def _change_reason(prev: Dict[str, Any], sig: Dict[str, Any], urgent: bool) -> str:
    """Which input moved the target: safety, base, price, away, peak, solar, indoor or weather."""
    if urgent and sig.get("guard"):
        return "safety"
    deltas = {
        k: abs(float(sig.get(k) or 0.0) - float(prev.get(k) or 0.0))
        for k in ("base", "price", "away", "peak", "indoor", "weather")
    }
    if bool(sig.get("solar")) != bool(prev.get("solar")):
        return "solar"
    for k in ("base", "price", "away", "peak"):
        if deltas[k] > 0.05:
            return k
        if k == "base" and bool(sig.get("away_active", False)) != bool(prev.get("away_active", False)):
            return "away"
    if deltas["indoor"] >= deltas["weather"] and deltas["indoor"] > 0.0:
        return "indoor"
    if deltas["weather"] > 0.0:
        return "weather"
    return "other"


def _planned_inputs(sig: Dict[str, Any]) -> Tuple[Any, ...]:
    """The planned part of a decision's inputs. Indoor and weather terms move
    continuously, so a reversal driven only by them is unexplained."""
    return (
        round(float(sig.get("price") or 0.0), 2),
        round(float(sig.get("away") or 0.0), 2),
        round(float(sig.get("peak") or 0.0), 2),
        bool(sig.get("solar")),
        round(float(sig.get("base") or 0.0), 2),
        bool(sig.get("away_active", False)),
    )
