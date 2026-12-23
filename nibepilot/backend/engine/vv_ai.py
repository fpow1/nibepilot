"""NibePilot VV-AI (Hot Water Learning & Price-Aware Pre-Peak Planner).

Ported directly from `fnordpojk/node-red-contrib-nibepi/lib/vvai.js`:
- 168-hour weekly consumption profile (Monday 00:00 = 0 .. Sunday 23:00 = 167)
- Smart BT6 draw detector:
  * Ignores BT6 plunge during active HW charging (`prio == 20 / hotwater`) + 10 min settle
  * Closes & evaluates any ongoing draw right before charging begins
  * Filters out tank standby cooling via drop rate (`>= 1.2 °C/h`), rebases slow drift (`< 0.9 °C/h`)
  * Credits the hour in the draw where the steepest °C drop actually occurred
- Exponential learning (`learning_rate` 1-10%) + daily decay on unseen hours per elapsed weekday
- Daily planner (02:00 -> 02:00) detecting 1 or 2 usage peaks (>= 6h apart), classifying
  Small (Economy), Medium (Normal), or Heavy (Luxury) days, and selecting the 2 cheapest
  consecutive electricity hours inside the pre-peak search window (`price_window_hours`, default 7h)
- Priority 1 minimum comfort floor (`BT7 < min_temp_c` -> heat immediately to `min_temp_c + 4°C`)
"""

from __future__ import annotations

import json
import math
import os
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.tz_util import local_dt


VV_DRAW_START_DELTA = 1.0          # °C drop below peak to open a draw event
VV_DRAW_IDLE_CLOSE_SEC = 15 * 60   # 15 min without new low closes event
VV_DRAW_RECOVER_DELTA = 0.5        # +0.5 °C recovery above trough closes event
VV_DRAW_MIN_RATE_C_PER_H = 1.2     # Separates real draws from ~0.5 °C/h tank standby loss
VV_DRAW_REBASE_RATE_C_PER_H = 0.9  # Rebase threshold for slow cooling
VV_DRAW_REBASE_SEC = 30 * 60       # 30 min slow drift rebases peak
VV_CHARGE_SETTLE_SEC = 10 * 60     # 10 min settle after HW charging ends
VV_DRAW_TRAIL_SEC = 60 * 60        # 60 min trailing rate check
VV_DRAW_MAX_SEC = 360 * 60         # 6h max event safety cap


def vv_wrap(idx: int) -> int:
    return ((idx % 168) + 168) % 168


def week_hour_index(ts: float, tz_name: Optional[str] = None) -> int:
    dt = local_dt(ts, tz_name)
    # Monday = 0 .. Sunday = 6
    return dt.weekday() * 24 + dt.hour


def local_date_key(ts: float, tz_name: Optional[str] = None) -> str:
    dt = local_dt(ts, tz_name)
    return dt.strftime("%Y-%m-%d")


def iso_week_info(ts: float, tz_name: Optional[str] = None) -> Tuple[int, str]:
    dt = local_dt(ts, tz_name)
    iso_week = int(dt.isocalendar()[1])
    return iso_week, ("even" if iso_week % 2 == 0 else "odd")


class VvAiEngine:
    """Persistent 168-hour hot water learning & pre-peak price optimizer."""

    def __init__(self, data_dir: Optional[str] = None, seed_demo: bool = False) -> None:
        default_dir = "/data" if os.path.isdir("/data") and os.access("/data", os.W_OK) else "/tmp/nibepilot_demo"
        base_dir = Path(data_dir or os.environ.get("NIBEPILOT_DATA_DIR", default_dir))
        base_dir.mkdir(parents=True, exist_ok=True)
        self.store_path = base_dir / "vv_ai_profile.json"
        self._lock = threading.RLock()

        # Runtime BT6 event tracker state
        self._last_bt6: Optional[float] = None
        self._in_event: bool = False
        self._event_start_ts: Optional[float] = None
        self._event_peak: Optional[float] = None
        self._event_peak_ts: Optional[float] = None
        self._event_trough: Optional[float] = None
        self._event_trough_ts: Optional[float] = None
        self._event_hour_deg: Dict[int, Dict[str, float]] = {}
        self._event_history: List[Tuple[float, float]] = []
        self._charge_active: bool = False
        self._charge_settle_until: float = 0.0

        self.store = self._load_store(seed_demo=seed_demo)

    def _load_store(self, seed_demo: bool = False) -> Dict[str, Any]:
        if self.store_path.exists():
            try:
                parsed = json.loads(self.store_path.read_text(encoding="utf-8"))
                if isinstance(parsed.get("profile"), list) and len(parsed["profile"]) == 168:
                    for p_key in ("profile_even", "profile_odd"):
                        if not isinstance(parsed.get(p_key), list) or len(parsed[p_key]) != 168:
                            parsed[p_key] = [0.0] * 168
                    for o_key in ("observed_168", "observed_even", "observed_odd"):
                        if not isinstance(parsed.get(o_key), list) or len(parsed[o_key]) != 168:
                            parsed[o_key] = [False] * 168
                        else:
                            parsed[o_key] = [bool(x) for x in parsed[o_key]]
                    parsed.setdefault("temp_plan", [0.0] * 168)
                    parsed.setdefault("mode_plan", [0] * 168)
                    parsed.setdefault("meta", {})
                    return parsed
            except Exception:
                pass

        profile = [0.0] * 168
        profile_even = [0.0] * 168
        profile_odd = [0.0] * 168
        observed_flag = bool(seed_demo)
        if seed_demo:
            # Seed a realistic family pattern (weekday morning showers 07:00 + evening 20:00, weekend 09:00 + 19:00)
            for day in range(7):
                base = day * 24
                if day < 5:
                    profile[base + 7] = 5.4
                    profile[base + 20] = 4.2
                    profile_even[base + 7] = 5.4
                    profile_even[base + 20] = 4.2
                    profile_odd[base + 7] = 4.2
                else:
                    profile[base + 9] = 6.8
                    profile[base + 19] = 4.6
                    profile_even[base + 9] = 6.8
                    profile_even[base + 19] = 4.6
                    profile_odd[base + 9] = 4.8

        fresh = {
            "profile": profile,
            "profile_even": profile_even,
            "profile_odd": profile_odd,
            "observed_168": [observed_flag] * 168,
            "observed_even": [observed_flag] * 168,
            "observed_odd": [observed_flag] * 168,
            "temp_plan": [0.0] * 168,
            "mode_plan": [0] * 168,
            "meta": {
                "seen_today_key": local_date_key(time.time()),
                "seen_today": [False] * 168,
                "closed_until_ts": 0.0,
                "min_active": False,
                "min_target": None,
            },
        }
        self._save_store_obj(fresh)
        return fresh

    def _save_store_obj(self, obj: Dict[str, Any]) -> None:
        tmp = self.store_path.with_suffix(".tmp")
        persist = {
            "profile": obj["profile"],
            "profile_even": obj.get("profile_even", [0.0] * 168),
            "profile_odd": obj.get("profile_odd", [0.0] * 168),
            "observed_168": obj.get("observed_168", [False] * 168),
            "observed_even": obj.get("observed_even", [False] * 168),
            "observed_odd": obj.get("observed_odd", [False] * 168),
            "temp_plan": obj.get("temp_plan", [0.0] * 168),
            "mode_plan": obj.get("mode_plan", [0] * 168),
            "meta": {
                k: v
                for k, v in obj.get("meta", {}).items()
                if k
                in (
                    "seen_today_key",
                    "seen_today",
                    "last_learn_ts",
                    "last_drop_deg",
                    "last_index",
                    "last_decay_key",
                    "closed_until_ts",
                    "min_active",
                    "min_target",
                )
            },
        }
        tmp.write_text(json.dumps(persist, indent=2), encoding="utf-8")
        tmp.replace(self.store_path)

    def reset_profile(self) -> None:
        with self._lock:
            self.store["profile"] = [0.0] * 168
            self.store["profile_even"] = [0.0] * 168
            self.store["profile_odd"] = [0.0] * 168
            self.store["observed_168"] = [False] * 168
            self.store["observed_even"] = [False] * 168
            self.store["observed_odd"] = [False] * 168
            self.store["temp_plan"] = [0.0] * 168
            self.store["mode_plan"] = [0] * 168
            self.store["meta"]["closed_until_ts"] = 0.0
            self.store["meta"]["min_active"] = False
            self.store["meta"]["min_target"] = None
            self._save_store_obj(self.store)

    # ------------------------------------------------------------------
    # Daily decay & exponential learning
    # ------------------------------------------------------------------
    def _alpha(self, hw_cfg: Dict[str, Any]) -> float:
        rate = float(hw_cfg.get("vv_ai_learning_rate", 10.0))
        return max(0.01, min(0.10, rate / 100.0))

    def _apply_daily_decay_if_needed(self, hw_cfg: Dict[str, Any], now_ts: float) -> None:
        meta = self.store.setdefault("meta", {})
        new_key = local_date_key(now_ts)
        old_key = meta.get("seen_today_key")
        if not old_key:
            meta["seen_today_key"] = new_key
            meta["seen_today"] = [False] * 168
            return
        if old_key == new_key:
            if not isinstance(meta.get("seen_today"), list) or len(meta["seen_today"]) != 168:
                meta["seen_today"] = [False] * 168
            return

        decay_factor = 1.0 - self._alpha(hw_cfg)
        seen_old = meta.get("seen_today") if isinstance(meta.get("seen_today"), list) else [False] * 168

        try:
            old_dt = datetime.strptime(old_key, "%Y-%m-%d")
            new_dt = datetime.strptime(new_key, "%Y-%m-%d")
            old_parity = "even" if int(old_dt.isocalendar()[1]) % 2 == 0 else "odd"
            # 1) Decay finished day's 24 slots if unseen (1w and matching parity 2w profile)
            self._decay_weekday(self.store["profile"], old_dt.weekday(), seen_old, decay_factor)
            self._decay_weekday(self.store[f"profile_{old_parity}"], old_dt.weekday(), seen_old, decay_factor)
            # 2) Decay any skipped offline days
            cur = old_dt + timedelta(days=1)
            guard = 0
            while cur < new_dt and guard < 32:
                cur_parity = "even" if int(cur.isocalendar()[1]) % 2 == 0 else "odd"
                self._decay_weekday(self.store["profile"], cur.weekday(), [False] * 168, decay_factor)
                self._decay_weekday(self.store[f"profile_{cur_parity}"], cur.weekday(), [False] * 168, decay_factor)
                cur += timedelta(days=1)
                guard += 1
        except Exception:
            for i in range(168):
                if not seen_old[i]:
                    self.store["profile"][i] = round(float(self.store["profile"][i]) * decay_factor, 3)

        meta["seen_today_key"] = new_key
        meta["seen_today"] = [False] * 168
        meta["last_decay_key"] = new_key
        self._save_store_obj(self.store)

    def _decay_weekday(self, target_profile: List[float], weekday: int, seen: List[bool], factor: float) -> None:
        start = weekday * 24
        for i in range(start, start + 24):
            if not seen[i]:
                target_profile[i] = round(float(target_profile[i]) * factor, 3)

    def _register_draw(self, hw_cfg: Dict[str, Any], drop_deg: float, learn_ts: float) -> None:
        if not math.isfinite(drop_deg) or drop_deg <= 0.1:
            return
        idx = week_hour_index(learn_ts)
        _, parity = iso_week_info(learn_ts)
        self._apply_daily_decay_if_needed(hw_cfg, learn_ts)
        meta = self.store["meta"]
        meta["seen_today"][idx] = True
        alpha = self._alpha(hw_cfg)
        for p_key in ("profile", f"profile_{parity}"):
            old_val = float(self.store[p_key][idx] or 0.0)
            blended = old_val * (1.0 - alpha) + drop_deg * alpha
            self.store[p_key][idx] = round(blended, 3)
        meta["last_learn_ts"] = learn_ts
        meta["last_drop_deg"] = round(drop_deg, 2)
        meta["last_index"] = idx
        self._save_store_obj(self.store)

    # ------------------------------------------------------------------
    # BT6 Draw Event State Machine
    # ------------------------------------------------------------------
    def _steepest_hour_ts(self, fallback_ts: float) -> float:
        best_ts: Optional[float] = None
        best_deg = -1.0
        for slot in self._event_hour_deg.values():
            if slot["deg"] > best_deg:
                best_deg = slot["deg"]
                best_ts = slot["ts"]
        return best_ts if best_ts is not None else fallback_ts

    def _close_draw_event(self, hw_cfg: Dict[str, Any], current_bt6: float, now_ts: float) -> None:
        if self._event_peak is None or self._event_trough is None:
            return
        span = self._event_peak - self._event_trough
        ref_ts = self._event_peak_ts or self._event_start_ts or now_ts
        fall_h = max(1e-6, (now_ts - ref_ts) / 3600.0)
        rate = span / fall_h if now_ts > ref_ts else 999.0
        min_drop = max(0.5, float(hw_cfg.get("vv_ai_min_drop_c", 3.0)))

        if rate >= VV_DRAW_MIN_RATE_C_PER_H and span >= min_drop:
            learn_ts = self._steepest_hour_ts(self._event_trough_ts or now_ts)
            self._register_draw(hw_cfg, span, learn_ts)

        self._in_event = False
        self._event_start_ts = None
        self._event_trough = None
        self._event_trough_ts = None
        self._event_hour_deg = {}
        self._event_history = []
        self._event_peak = current_bt6
        self._event_peak_ts = now_ts

    def observe_bt6(
        self,
        hw_cfg: Dict[str, Any],
        bt6: Optional[float],
        priority_mode: str,
        now_ts: float,
    ) -> None:
        if not hw_cfg.get("vv_ai_learning_enabled", True) or bt6 is None:
            return

        cur_idx = week_hour_index(now_ts)
        _, parity = iso_week_info(now_ts)
        obs_changed = False
        if not self.store["observed_168"][cur_idx]:
            self.store["observed_168"][cur_idx] = True
            obs_changed = True
        obs_p_key = f"observed_{parity}"
        if not self.store[obs_p_key][cur_idx]:
            self.store[obs_p_key][cur_idx] = True
            obs_changed = True
        if obs_changed:
            self._save_store_obj(self.store)

        prio_s = str(priority_mode or "").lower()
        vv_charging = prio_s == "20" or "hot" in prio_s or "varm" in prio_s

        if vv_charging or self._charge_settle_until > now_ts:
            if vv_charging:
                self._charge_active = True
                self._charge_settle_until = now_ts + VV_CHARGE_SETTLE_SEC
                if self._in_event:
                    # Keep tracking an already-started draw until BT6 turns upward
                    # or hits idle timeout so an early switch to HOT WATER does
                    # not cut off or drop the real shower measurement.
                    cur = float(bt6)
                    if self._event_trough is None or cur < self._event_trough:
                        self._event_trough = cur
                        self._event_trough_ts = now_ts
                    if self._last_bt6 is not None and cur < self._last_bt6:
                        h_idx = week_hour_index(now_ts)
                        slot = self._event_hour_deg.get(h_idx, {"deg": 0.0, "ts": now_ts})
                        slot["deg"] += self._last_bt6 - cur
                        self._event_hour_deg[h_idx] = slot
                    since_low = now_ts - (self._event_trough_ts or self._event_start_ts or now_ts)
                    trough = self._event_trough if self._event_trough is not None else cur
                    recovered = (cur - trough) >= VV_DRAW_RECOVER_DELTA
                    too_long = (now_ts - (self._event_start_ts or now_ts)) >= VV_DRAW_MAX_SEC
                    if recovered or since_low >= VV_DRAW_IDLE_CLOSE_SEC or too_long:
                        self._close_draw_event(hw_cfg, cur, now_ts)
                        self._event_peak = None
                        self._event_peak_ts = None
                        self._last_bt6 = None
                    else:
                        self._last_bt6 = cur
                    return
            elif self._in_event:
                self._close_draw_event(hw_cfg, float(bt6), now_ts)
            self._in_event = False
            self._event_start_ts = None
            self._event_trough = None
            self._event_trough_ts = None
            self._event_hour_deg = {}
            self._event_peak = None
            self._event_peak_ts = None
            self._last_bt6 = None
            return

        cur = float(bt6)
        self._charge_active = False

        if self._last_bt6 is None or self._event_peak is None:
            self._last_bt6 = cur
            self._event_peak = cur
            self._event_peak_ts = now_ts
            self._in_event = False
            return

        if not self._in_event:
            if cur >= self._event_peak:
                self._event_peak = cur
                self._event_peak_ts = now_ts
            elif (
                self._event_peak_ts is not None
                and (now_ts - self._event_peak_ts) >= VV_DRAW_REBASE_SEC
                and ((self._event_peak - cur) / ((now_ts - self._event_peak_ts) / 3600.0)) < VV_DRAW_REBASE_RATE_C_PER_H
            ):
                self._event_peak = cur
                self._event_peak_ts = now_ts

            if (self._event_peak - cur) >= VV_DRAW_START_DELTA:
                self._in_event = True
                self._event_start_ts = now_ts
                self._event_trough = cur
                self._event_trough_ts = now_ts
                h_idx = week_hour_index(now_ts)
                self._event_hour_deg = {h_idx: {"deg": self._event_peak - cur, "ts": now_ts}}
                self._event_history = [(now_ts, cur)]
            self._last_bt6 = cur
            return

        # Inside an active draw event
        if self._event_trough is None or cur < self._event_trough:
            self._event_trough = cur
            self._event_trough_ts = now_ts

        if cur < self._last_bt6:
            h_idx = week_hour_index(now_ts)
            slot = self._event_hour_deg.get(h_idx, {"deg": 0.0, "ts": now_ts})
            slot["deg"] += self._last_bt6 - cur
            self._event_hour_deg[h_idx] = slot

        ref_ts = self._event_peak_ts or self._event_start_ts or now_ts
        span_now = self._event_peak - (self._event_trough if self._event_trough is not None else cur)
        rate = span_now / max(1e-6, (now_ts - ref_ts) / 3600.0) if now_ts > ref_ts else 999.0

        since_low = now_ts - (self._event_trough_ts or self._event_start_ts or now_ts)
        recovered = (cur - (self._event_trough if self._event_trough is not None else cur)) >= VV_DRAW_RECOVER_DELTA
        too_long = (now_ts - (self._event_start_ts or now_ts)) >= VV_DRAW_MAX_SEC

        self._event_history.append((now_ts, cur))
        while len(self._event_history) > 1 and self._event_history[1][0] <= now_ts - VV_DRAW_TRAIL_SEC:
            self._event_history.pop(0)

        draw_over = False
        oldest_ts, oldest_v = self._event_history[0]
        if (now_ts - (self._event_start_ts or now_ts)) >= VV_DRAW_TRAIL_SEC and oldest_ts <= now_ts - VV_DRAW_TRAIL_SEC:
            trail_rate = (oldest_v - cur) / max(1e-6, (now_ts - oldest_ts) / 3600.0)
            draw_over = trail_rate < VV_DRAW_REBASE_RATE_C_PER_H

        if not recovered and (now_ts - (self._event_start_ts or now_ts)) >= VV_DRAW_REBASE_SEC and rate < VV_DRAW_REBASE_RATE_C_PER_H:
            self._event_start_ts = now_ts
            self._event_peak = cur
            self._event_peak_ts = now_ts
            self._event_trough = cur
            self._event_trough_ts = now_ts
            self._event_hour_deg = {}
            self._event_history = [(now_ts, cur)]
        elif recovered or since_low >= VV_DRAW_IDLE_CLOSE_SEC or too_long or draw_over:
            self._close_draw_event(hw_cfg, cur, now_ts)

        self._last_bt6 = cur

    # ------------------------------------------------------------------
    # Weekly Plan Builder & Real-time Tick Decision
    # ------------------------------------------------------------------
    def _build_hourly_price_map_168(self, price_slots: List[Dict[str, Any]], now_ts: float) -> List[Optional[float]]:
        """Map upcoming 48h electricity prices onto 0..167 hour-of-week buckets."""
        buckets: Dict[int, List[float]] = {}
        for s in price_slots:
            st = float(s.get("start_ts", 0))
            if st < now_ts - 12 * 3600 or st > now_ts + 48 * 3600:
                continue
            idx = week_hour_index(st)
            buckets.setdefault(idx, []).append(float(s.get("adj_price", s.get("price", 0.0))))
        out: List[Optional[float]] = [None] * 168
        for idx, vals in buckets.items():
            out[idx] = sum(vals) / len(vals)
        return out

    @staticmethod
    def _plan_heat_allowed(blocks: List[Dict[str, Any]], hour_idx: int) -> bool:
        if not blocks:
            return True
        allowed = False
        for b in blocks:
            if vv_wrap(hour_idx - b["start"]) >= b["len"]:
                continue
            if b["cheap_start"] is None:
                return True
            cheap_len = min(int(b.get("cheap_len", 2)), int(b["len"]))
            if any(hour_idx == vv_wrap(b["cheap_start"] + k) for k in range(cheap_len)):
                allowed = True
                continue
            if cheap_len >= 2:
                second = vv_wrap(b["cheap_start"] + 1)
                until_peak = vv_wrap(b["peak"] - hour_idx)
                if until_peak in (1, 2) and until_peak < vv_wrap(b["peak"] - second):
                    allowed = True
        return allowed

    @staticmethod
    def _cheap_heat_mask(blocks: List[Dict[str, Any]]) -> List[bool]:
        mask = [False] * 168
        for b in blocks:
            cs = b.get("cheap_start")
            if cs is not None:
                cheap_len = min(int(b.get("cheap_len", 2)), int(b["len"]))
                for k in range(cheap_len):
                    mask[vv_wrap(cs + k)] = True
        return mask

    def _compute_warmup_ready_ts(
        self,
        hw_cfg: Dict[str, Any],
        now_ts: float,
        cycle_weeks: int,
        tz_name: Optional[str] = None,
    ) -> Optional[float]:
        """Step forward hour by hour to find when all missing observed hours are covered (A4).

        Respects ISO week parity (including 53-week years where week 53 and week 1 are both odd).
        Returns None when learning is off, already complete, or not reached within 35 days.
        """
        if not bool(hw_cfg.get("vv_ai_learning_enabled", True)):
            return None
        if cycle_weeks == 2:
            missing_even = {i for i in range(168) if not self.store["observed_even"][i]}
            missing_odd = {i for i in range(168) if not self.store["observed_odd"][i]}
            if not missing_even and not missing_odd:
                return None
            ts = math.floor(float(now_ts) / 3600.0) * 3600.0
            for _ in range(35 * 24):
                idx = week_hour_index(ts, tz_name)
                _, parity = iso_week_info(ts, tz_name)
                if parity == "even":
                    missing_even.discard(idx)
                else:
                    missing_odd.discard(idx)
                if not missing_even and not missing_odd:
                    return ts
                ts += 3600.0
            return None
        missing_168 = {i for i in range(168) if not self.store["observed_168"][i]}
        if not missing_168:
            return None
        ts = math.floor(float(now_ts) / 3600.0) * 3600.0
        for _ in range(35 * 24):
            missing_168.discard(week_hour_index(ts, tz_name))
            if not missing_168:
                return ts
            ts += 3600.0
        return None

    def build_plan_and_evaluate(
        self,
        hw_cfg: Dict[str, Any],
        telemetry: Dict[str, Any],
        price_slots: List[Dict[str, Any]],
        now_ts: float,
    ) -> Dict[str, Any]:
        with self._lock:
            self._apply_daily_decay_if_needed(hw_cfg, now_ts)
            bt6 = telemetry.get("hotwater_charging")
            bt7 = telemetry.get("hotwater_top")
            if bt6 is None:
                bt6 = bt7
            self.observe_bt6(hw_cfg, bt6, str(telemetry.get("priority_mode", "heating")), now_ts)

            cycle_weeks = 2 if int(hw_cfg.get("vv_ai_cycle_weeks", 1)) >= 2 else 1
            active_iso_week, active_parity = iso_week_info(now_ts)
            active_profile_key = f"profile_{active_parity}" if cycle_weeks == 2 else "profile"
            profile = [max(0.0, float(v)) for v in self.store[active_profile_key]]

            observed_168_cnt = sum(1 for x in self.store["observed_168"] if x)
            observed_even_cnt = sum(1 for x in self.store["observed_even"] if x)
            observed_odd_cnt = sum(1 for x in self.store["observed_odd"] if x)
            observed_hours = (observed_even_cnt + observed_odd_cnt) if cycle_weeks == 2 else observed_168_cnt
            required_observed_hours = 336 if cycle_weeks == 2 else 168
            warmup_complete = observed_hours >= required_observed_hours
            learning_enabled = bool(hw_cfg.get("vv_ai_learning_enabled", True))
            warmup_ready_ts = (
                None if warmup_complete else self._compute_warmup_ready_ts(hw_cfg, now_ts, cycle_weeks)
            )
            learned_draw_hours = sum(1 for v in profile if v > 0.2)

            price_by_idx = self._build_hourly_price_map_168(price_slots, now_ts)

            small_thr = float(hw_cfg.get("vv_ai_day_small_c", 1.0))
            med_thr = max(small_thr + 0.5, float(hw_cfg.get("vv_ai_day_medium_c", 3.0)))
            large_thr = max(med_thr + 0.5, float(hw_cfg.get("vv_ai_day_large_c", 6.0)))
            peak_thr = float(hw_cfg.get("vv_ai_peak_threshold_c", 3.0))

            eco_stop = float(telemetry.get("hw_stop_eco") or hw_cfg.get("stop_temp_eco_c", 48.0))
            norm_stop = float(telemetry.get("hw_stop_normal") or hw_cfg.get("stop_temp_normal_c", 52.0))
            lux_stop = float(telemetry.get("hw_stop_lux") or hw_cfg.get("stop_temp_lux_c", 58.0))

            use_price = bool(hw_cfg.get("vv_ai_use_price", True))
            price_win_h = max(2, min(24, int(hw_cfg.get("vv_ai_price_window_hours", 7))))
            preheat_h = max(1, min(12, int(hw_cfg.get("vv_ai_preheat_hours", 1))))

            day_sum = [0.0] * 7
            for i in range(168):
                v = profile[i]
                hour = i % 24
                day_raw = i // 24
                day = ((day_raw + 6) % 7) if hour < 2 else day_raw
                day_sum[day] += v

            temp_plan = [0.0] * 168
            mode_plan = [0] * 168  # 0=Blocked/Idle, 1=Eco, 2=Normal, 3=Luxury
            heat_blocks: List[Dict[str, Any]] = []
            day_has_plan = [False] * 7

            for day in range(7):
                total_d = day_sum[day]
                if total_d < small_thr:
                    continue
                day_mode = 1 if total_d < med_thr else (2 if total_d < large_thr else 3)
                base = day * 24

                max_v = 0.0
                main_h = -1
                candidates: List[Tuple[int, float]] = []
                for h in range(2, 26):
                    v = profile[vv_wrap(base + h)]
                    if v > max_v:
                        max_v = v
                        main_h = h
                    if v >= peak_thr:
                        candidates.append((h, v))

                if main_h < 0:
                    continue
                day_has_plan[day] = True

                second_h = -1
                second_v = -1.0
                for ch, cv in candidates:
                    if ch != main_h and abs(ch - main_h) >= 6 and cv > second_v:
                        prev_v = profile[vv_wrap(base + ch - 1)]
                        next_v = profile[vv_wrap(base + ch + 1)]
                        if not (cv >= prev_v and cv >= next_v and (cv > prev_v or cv > next_v)):
                            continue
                        lo = min(main_h, ch)
                        hi = max(main_h, ch)
                        valley_v = min(profile[vv_wrap(base + h)] for h in range(lo + 1, hi))
                        if valley_v <= min(max_v, cv) * 0.5 and valley_v < peak_thr:
                            second_v = cv
                            second_h = ch

                if second_h >= 0 and day_mode == 3:
                    day_mode = 2  # Two daily charge cycles -> cap at Normal instead of Luxury

                peaks = sorted([main_h, second_h]) if second_h >= 0 else [main_h]
                for ph_hour in peaks:
                    peak_slot = base + ph_hour
                    min_heat_len = max(1, preheat_h)
                    start_slot = peak_slot - min_heat_len

                    if use_price:
                        lookback = max(min_heat_len, price_win_h)
                        best_start: Optional[int] = None
                        best_sum = float("inf")
                        for s in range(peak_slot - lookback, peak_slot - min_heat_len + 1):
                            vals = [price_by_idx[vv_wrap(s + k)] for k in range(min_heat_len)]
                            if any(v is None for v in vals):
                                continue
                            s_sum = sum(float(v) for v in vals if v is not None)
                            if s_sum < best_sum or (abs(s_sum - best_sum) < 1e-6 and (best_start is None or s > best_start)):
                                best_sum = s_sum
                                best_start = s
                        if best_start is not None:
                            start_slot = best_start

                    end_slot = start_slot + min_heat_len
                    stop_t = eco_stop if day_mode == 1 else (norm_stop if day_mode == 2 else lux_stop)
                    for h in range(start_slot, end_slot):
                        idx = vv_wrap(h)
                        mode_plan[idx] = day_mode
                        temp_plan[idx] = stop_t

                    cheap_start: Optional[int] = None
                    if min_heat_len == 1:
                        if price_by_idx[vv_wrap(start_slot)] is not None:
                            cheap_start = start_slot
                    else:
                        from_slot = max(start_slot, peak_slot - max(2, price_win_h))
                        best_pair = float("inf")
                        for s in range(from_slot, end_slot - 1):
                            p1 = price_by_idx[vv_wrap(s)]
                            p2 = price_by_idx[vv_wrap(s + 1)]
                            if p1 is None or p2 is None:
                                continue
                            if (p1 + p2) < best_pair or (abs((p1 + p2) - best_pair) < 1e-6 and (cheap_start is None or s > cheap_start)):
                                best_pair = p1 + p2
                                cheap_start = s

                    heat_blocks.append({
                        "start": vv_wrap(start_slot),
                        "len": min_heat_len,
                        "peak": vv_wrap(peak_slot),
                        "cheap_start": vv_wrap(cheap_start) if cheap_start is not None else None,
                        "cheap_len": 1 if min_heat_len == 1 else 2,
                    })

            self.store["temp_plan"] = temp_plan
            self.store["mode_plan"] = mode_plan
            cheap_mask = self._cheap_heat_mask(heat_blocks)

            # Evaluate current hour decision (per VV-AI 02:00..02:00 weekday)
            cur_idx = week_hour_index(now_ts)
            cur_day = ((cur_idx // 24 + 6) % 7) if (cur_idx % 24) < 2 else (cur_idx // 24)
            effective_day_has_plan = day_has_plan if warmup_complete else [False] * 7
            has_learned_plan = bool(effective_day_has_plan[cur_day])
            cur_plan_mode = mode_plan[cur_idx]
            cur_plan_temp = temp_plan[cur_idx]
            min_temp_c = float(hw_cfg.get("min_comfort_temp_c", 42.0))
            meta = self.store["meta"]

            want_heat = False
            target_temp: Optional[float] = None
            active_mode_name = "blocked"  # "blocked", "economy", "normal", "luxury"
            reason_sv = ""
            reason_en = ""
            reason_key = ""
            reason_args: Dict[str, Any] = {}

            bt7_val = float(bt7) if bt7 is not None else None

            # Priority 1: Minimum comfort floor failsafe (BT7 < min_temp -> heat to min_temp + 4°C)
            min_active = bool(meta.get("min_active", False))
            min_target = meta.get("min_target")
            prev_min_active = min_active
            prev_min_target = min_target
            if bt7_val is not None:
                if not min_active and bt7_val < min_temp_c:
                    min_target = min(lux_stop, min_temp_c + 4.0)
                    min_active = True
                if min_active and min_target is not None:
                    if bt7_val < float(min_target):
                        want_heat = True
                        target_temp = float(min_target)
                        active_mode_name = "normal"
                        reason_sv = f"VV-AI Komfortgolv aktivt (BT7 {bt7_val:.1f}°C → värmer till {target_temp:.0f}°C)"
                        reason_en = f"VV-AI Comfort floor active (BT7 {bt7_val:.1f}°C → heating to {target_temp:.0f}°C)"
                        reason_key = "ai_floor"
                        reason_args = {"min_temp_c": min_temp_c, "target_temp_c": target_temp}
                    else:
                        min_active = False
                        min_target = None
                meta["min_active"] = min_active
                meta["min_target"] = min_target
                if min_active != prev_min_active or min_target != prev_min_target:
                    self._save_store_obj(self.store)

            # Priority 2: Planned VV-AI pre-peak window (price-gated if use_price is enabled)
            allowed_this_hour = self._plan_heat_allowed(heat_blocks, cur_idx) if use_price else True
            closed_until = float(meta.get("closed_until_ts") or 0.0)

            if not want_heat and warmup_complete and cur_plan_mode > 0 and cur_plan_temp > 0 and allowed_this_hour:
                mode_map = {1: "economy", 2: "normal", 3: "luxury"}
                planned_mode_name = mode_map.get(cur_plan_mode, "normal")
                if now_ts >= closed_until:
                    target_temp = cur_plan_temp
                    if bt7_val is None or bt7_val < target_temp:
                        want_heat = True
                        active_mode_name = planned_mode_name
                        mode_sv = {"economy": "Ekonomi", "normal": "Normal", "luxury": "Lyx"}[active_mode_name]
                        reason_sv = f"VV-AI Planerad laddning före duschtopp ({mode_sv} → {target_temp:.0f}°C)"
                        reason_en = f"VV-AI Planned pre-peak charge ({active_mode_name.capitalize()} → {target_temp:.0f}°C)"
                        reason_key = "ai_charge"
                        reason_args = {"target_temp_c": target_temp, "mode": active_mode_name}
                    else:
                        # Target reached: close remainder of this planned window & pause HW immediately
                        active_mode_name = "blocked"
                        rest = 0
                        while rest < 23 and mode_plan[vv_wrap(cur_idx + rest + 1)] > 0:
                            rest += 1
                        hour_start = int(now_ts // 3600) * 3600
                        new_closed = float(hour_start + (rest + 1) * 3600)
                        if abs(new_closed - closed_until) > 1.0:
                            meta["closed_until_ts"] = new_closed
                            self._save_store_obj(self.store)
                        else:
                            meta["closed_until_ts"] = new_closed
                        reason_sv = f"VV-AI Måltemp uppnådd ({bt7_val:.1f}°C ≥ {target_temp:.0f}°C) – vilar till nästa peak"
                        reason_en = f"VV-AI Target reached ({bt7_val:.1f}°C ≥ {target_temp:.0f}°C) – resting until next peak"
                        reason_key = "ai_reached"
                        reason_args = {"target_temp_c": target_temp}
                else:
                    active_mode_name = "blocked"
                    reason_sv = "VV-AI Fönster redan färdigladdat – vilar"
                    reason_en = "VV-AI Window already charged – resting"
                    reason_key = "ai_closed"
                    reason_args = {}
            elif not want_heat:
                if not warmup_complete:
                    active_mode_name = "normal"
                    reason_sv = f"VV-AI samlar in data ({observed_hours}/{required_observed_hours} h) – kör Normalläge tills cykeln är klar"
                    reason_en = f"VV-AI collecting data ({observed_hours}/{required_observed_hours} h) – running Normal mode until full cycle learned"
                    reason_key = "ai_learning_normal"
                    reason_args = {
                        "observed_hours": observed_hours,
                        "required_observed_hours": required_observed_hours,
                        "warmup_ready_ts": warmup_ready_ts,
                        "learning_enabled": learning_enabled,
                    }
                elif not has_learned_plan:
                    active_mode_name = "normal"
                    reason_sv = "VV-AI saknar inlärd profil för denna veckodag – kör Nibes vanliga Normalläge"
                    reason_en = "VV-AI has no learned profile for this weekday yet – running Nibe Normal mode fallback"
                    reason_key = "ai_no_day_normal"
                    reason_args = {}
                else:
                    reason_sv = f"VV-AI Vilar (inväntar planerat billigt fönster, golv {min_temp_c:.0f}°C)"
                    reason_en = f"VV-AI Resting (awaiting planned cheap window, floor {min_temp_c:.0f}°C)"
                    reason_key = "ai_rest"
                    reason_args = {"min_temp_c": min_temp_c}

            # Build 168h weekly chart data for frontend
            valid_prices = [float(p) for p in price_by_idx if p is not None]
            p_min = min(valid_prices) if valid_prices else 0.0
            p_max = max(valid_prices) if valid_prices else 0.0
            weekly_chart = []
            for i in range(168):
                m = mode_plan[i]
                p_val = price_by_idx[i]
                rel_p = (
                    round((float(p_val) - p_min) / max(1e-6, p_max - p_min), 3)
                    if (p_val is not None and p_max > p_min)
                    else (0.5 if p_val is not None else None)
                )
                weekly_chart.append({
                    "hour_of_week": i,
                    "profile_drop_c": round(profile[i], 2),
                    "mode": m,  # 0=Blocked, 1=Eco, 2=Normal, 3=Lux
                    "plan_temp_c": round(temp_plan[i], 1) if m > 0 else 0.0,
                    "cheap_selected": bool(cheap_mask[i] and m > 0),
                    "price": round(p_val, 3) if p_val is not None else None,
                    "rel_price": rel_p,
                })

            active_obs_key = f"observed_{active_parity}" if cycle_weeks == 2 else "observed_168"
            active_observed = [bool(x) for x in self.store[active_obs_key]]
            other_week: Optional[Dict[str, Any]] = None
            if cycle_weeks == 2:
                other_parity = "odd" if active_parity == "even" else "even"
                prev_wk, prev_parity = iso_week_info(now_ts - 7 * 86400.0)
                if prev_parity == other_parity:
                    other_iso_week = prev_wk
                    is_prev_week = True
                else:
                    other_iso_week, _ = iso_week_info(now_ts - 14 * 86400.0)
                    is_prev_week = False
                other_week = {
                    "parity": other_parity,
                    "iso_week": other_iso_week,
                    "is_prev_week": is_prev_week,
                    "profile_drop_c": [round(max(0.0, float(v)), 2) for v in self.store[f"profile_{other_parity}"]],
                    "observed": [bool(x) for x in self.store[f"observed_{other_parity}"]],
                }

            out: Dict[str, Any] = {
                "want_heat": want_heat,
                "demand_mode": active_mode_name,
                "has_learned_plan": has_learned_plan,
                "day_has_plan_7": effective_day_has_plan,
                "cycle_weeks": cycle_weeks,
                "active_week_parity": active_parity,
                "active_iso_week": active_iso_week,
                "observed_hours": observed_hours,
                "required_observed_hours": required_observed_hours,
                "observed_even_hours": observed_even_cnt,
                "observed_odd_hours": observed_odd_cnt,
                "observed_168": active_observed,
                "warmup_complete": warmup_complete,
                "warmup_ready_ts": warmup_ready_ts,
                "learning_enabled": learning_enabled,
                "learned_draw_hours": learned_draw_hours,
                "target_temp_c": target_temp,
                "current_hour_of_week": cur_idx,
                "mode_plan_168": mode_plan,
                "temp_plan_168": temp_plan,
                "cheap_mask_168": cheap_mask,
                "profile_168": profile,
                "weekly_chart": weekly_chart,
                "reason_key": reason_key,
                "reason_args": reason_args,
                "reason_sv": reason_sv,
                "reason_en": reason_en,
            }
            if other_week is not None:
                out["other_week"] = other_week
            return out
