"""Core NibePilot optimization and safety engine.

Combines:
- Indoor temperature & Degree Minutes brake/reset
- Weather forecast proactive control (Temperature + Wind + Solar irradiance)
- NibePi Trading Electricity Price optimization (separate Heat & HW horizons, 15m/60m)
- Smart Auxiliary Heater Guard (Elpatronvakt)
- VV-AI (168h self-learning hot water profile + pre-peak price planner) AND 5-level HW modes
- Exhaust Air / FLM Ventilation control
"""

from __future__ import annotations

import json
import math
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from backend.engine.vv_ai import VvAiEngine
from backend.engine.write_governor import OffsetGovernor, resolve_rules
from backend.tz_util import local_dt
from backend.engine.ctl_common import (  # noqa: F401
    HW_MODE_TO_CODE,
    _clamp,
    _coerce_room_factor,
    _measured_degree_minutes,
    _room_sensor_use_enabled,
    _round_step,
    parse_local_return_ts,
    room_sensor_controls_heating,
)
from backend.engine.ctl_hotwater import HotwaterMixin
from backend.engine.ctl_diagnostics import DiagnosticsScheduleMixin
from backend.engine.ctl_price import PriceSolarMixin
from backend.entity_specs import can_control_hotwater


_DRAFT_WINDOW_SEC = 1800.0
_DRAFT_SPIKE_JUMP_C = 1.5
_DRAFT_RECOVERY_MARGIN_C = 0.2
_DRAFT_EMERGENCY_BELOW_TARGET_C = 3.0
_DRAFT_EMERGENCY_ABS_FLOOR_C = 10.0
# v1.9.65 (#115): how long a missing indoor sensor keeps its last average.
INDOOR_GAP_HOLD_SEC = 600.0
# v1.9.46 (#85) / v1.9.59 (Del M): hysteresis and outdoor margins for the heater guard.
HEATER_GUARD_HYSTERESIS_DM = 50.0
HEATER_GUARD_STOP_MARGIN_C = 1.0
HEATER_GUARD_OUTDOOR_HYSTERESIS_C = 1.0


def _finite_float(raw: Any) -> Optional[float]:
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _resolve_effective_target_s1(config: Dict[str, Any], telemetry: Dict[str, Any]) -> Tuple[float, str, str]:
    """v1.9.51 (#76): resolve climate system 1 target once per cycle without mutating config."""
    cfg_target = float((config.get("indoor") or {}).get("target_s1", 21.0))
    ext_eid = str((config.get("entities") or {}).get("indoor_target_s1") or "").strip()
    if not ext_eid:
        return cfg_target, "config", ""
    raw = telemetry.get("indoor_target_s1")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        f_val = float(raw)
        if math.isfinite(f_val) and 15.0 <= f_val <= 25.0:
            return round(f_val, 2), "ha", ext_eid
    return cfg_target, "config_fallback", ext_eid


class ControlEngine(HotwaterMixin, DiagnosticsScheduleMixin, PriceSolarMixin):
    """Deterministic + rolling-memory controller for Nibe heat pumps."""

    def __init__(self, data_dir: Optional[str] = None, seed_demo: bool = False) -> None:
        self._hw_history: List[Tuple[float, float]] = []
        self._rh_history: List[Tuple[float, float]] = []
        self._indoor_history: Dict[int, List[Tuple[float, float]]] = {}
        self._draft_history: Dict[int, List[Tuple[float, float]]] = {}
        self._draft_guard_state: Dict[int, Dict[str, Any]] = {}
        self._humidity_boost_until: float = 0.0
        # v1.9.42 (#68): hot water comfort floor latch, emergency-lux latch and
        # the hold/flip-flop guard for hot water mode changes.
        self._hw_floor_latched = False
        self._hw_emergency_latched = False
        self._hw_mode_last: Optional[str] = None
        self._hw_mode_since = 0.0
        self._hw_mode_reversals: List[float] = []
        self._hw_mode_last_dir = 0
        self._solar_active = False
        self._solar_above_since: Optional[float] = None
        self._solar_below_since: Optional[float] = None
        # v1.9.46 (#85) / v1.9.59 (Del M): heater guard hysteresis latches & ongoing boost memory.
        self._heater_guard_latched: bool = False
        self._heater_guard_prev_boost: bool = False
        self._heater_guard_outdoor_allow_latched: bool = False
        # P3-12 (review, v1.9.13) + v1.9.29: a ControlEngine without data_dir
        # and without NIBEPILOT_DATA_DIR isolates VV-AI into a fresh temp dir
        # so independent test runs never share /tmp/nibepilot_demo. When
        # NIBEPILOT_DATA_DIR is set (production via run.sh), respect it so the
        # learned profile always persists across restarts.
        self._owned_temp_data_dir: Optional[str] = None
        if data_dir is None:
            env_data_dir = os.environ.get("NIBEPILOT_DATA_DIR")
            if env_data_dir:
                data_dir = env_data_dir
            else:
                import tempfile

                self._owned_temp_data_dir = tempfile.mkdtemp(prefix="nibepilot_engine_")
                data_dir = self._owned_temp_data_dir
        self.vv_ai = VvAiEngine(data_dir=data_dir, seed_demo=seed_demo)
        # v1.9.64 (#112): pre-heat latch + learned pre-heat rate, persisted.
        self._preheat_path: Optional[str] = os.path.join(data_dir, "preheat_state.json") if data_dir else None
        self._preheat_latch: Optional[Dict[str, Any]] = None
        self._preheat_rates: Dict[str, List[float]] = {}
        self._load_preheat_state()
        # v1.9.39: one decision point for automatic curve offset changes.
        self.governor = OffsetGovernor(data_dir=data_dir)
        self._damping_active = False
        self._indoor_window_sec = 900.0
        self._last_guard_delta: Dict[int, float] = {}
        self._gov_mode: Optional[str] = None
        self._last_heat_plan: List[Dict[str, Any]] = []
        # v1.9.60 (#103): effective target S1 (incl. HA target & away drop) for price guards.
        self._eff_target_s1: Optional[float] = None
        self._eff_away_heating: bool = False

    def evaluate(
        self,
        config: Dict[str, Any],
        telemetry: Dict[str, Any],
        weather_forecast: List[Dict[str, Any]],
        price_slots: List[Dict[str, Any]],
        now_ts: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Compute all control decisions, VV-AI plan, diagnostics, and 36h schedule."""
        now = now_ts if now_ts is not None else datetime.now(timezone.utc).timestamp()

        rules = resolve_rules(config)
        # v1.9.39: only Skarp drift persists the governor; any mode change
        # starts again from the pump's real offset.
        op_mode = str(config.get("operation_mode", "simulation"))
        self.governor.persist = op_mode == "active"
        if op_mode != self._gov_mode:
            if op_mode == "active" and self._gov_mode is not None:
                self.governor.reload()
            self.governor.resync()
            self._heater_guard_latched = False
            self._heater_guard_prev_boost = False
            self._heater_guard_outdoor_allow_latched = False
            self._gov_mode = op_mode
        starts_sig = telemetry.get("_compressor_starts") if isinstance(telemetry.get("_compressor_starts"), dict) else {}
        self._damping_active = self.governor.update_damping(starts_sig, rules, now)
        self._indoor_window_sec = float(rules.get("indoor_avg_min", 15.0)) * 60.0
        eff_target_s1, target_s1_src, target_s1_eid = _resolve_effective_target_s1(config, telemetry)
        if target_s1_src == "ha":
            eval_cfg = {**config, "indoor": {**(config.get("indoor") or {}), "target_s1": eff_target_s1}}
        else:
            eval_cfg = config
        prepared_slots = self._prepare_price_slots(eval_cfg, price_slots)
        away_state = self._eval_away_state(eval_cfg, telemetry, now)
        indoor_res = self._eval_indoor(eval_cfg, telemetry, now, away_state=away_state)
        indoor_res["target_s1_source"] = target_s1_src
        indoor_res["target_s1_entity"] = target_s1_eid
        indoor_res["effective_target_s1"] = round(eff_target_s1, 2)
        # v1.9.44: the price ceiling reads the same indoor value the indoor
        # control used (averaged, held by the airing guard).
        self._eff_indoor_s1 = indoor_res.get("effective_indoor_temp_s1")
        # v1.9.60 (#103): price ceiling and floor read the same effective target
        # S1 as the indoor term (including HA target and away drop).
        eff_tg = indoor_res.get("target_s1")
        if eff_tg is None:
            ind_c = eval_cfg.get("indoor") or {}
            raw_tg = float(ind_c.get("target_s1", 21.0))
            away_drop = float(ind_c.get("away_drop_c", 2.0)) if away_state.get("effective_away_heating") else 0.0
            eff_tg = round(raw_tg - away_drop, 2)
        self._eff_target_s1 = float(eff_tg)
        self._eff_away_heating = bool(away_state.get("effective_away_heating", False))
        weather_res = self._eval_weather(eval_cfg, telemetry, weather_forecast, now)
        price_res = self._eval_price(eval_cfg, telemetry, prepared_slots, now)
        solar_res = self._eval_solar(eval_cfg, telemetry, now)
        combined = self._combine_and_guard(
            eval_cfg, telemetry, indoor_res, weather_res, price_res, now, solar_res, away_state=away_state
        )

        vv_ai_res = self.vv_ai.build_plan_and_evaluate(
            eval_cfg.get("hotwater", {}), telemetry, prepared_slots, now
        )
        hotwater_res = self._eval_hotwater(
            eval_cfg,
            telemetry,
            price_res,
            vv_ai_res,
            now,
            combined,
            away_state=away_state,
            prepared_slots=prepared_slots,
        )
        fan_res = self._eval_fan(eval_cfg, telemetry, now)
        diagnostics = self._eval_diagnostics(eval_cfg, telemetry)
        schedule = self._build_schedule(
            eval_cfg, telemetry, weather_forecast, prepared_slots, indoor_res, vv_ai_res, now
        )

        hw_ctrl = can_control_hotwater(eval_cfg)
        hotwater_res["controllable"] = hw_ctrl

        reasons_sv: List[str] = []
        reasons_en: List[str] = []
        for part in (indoor_res, weather_res, price_res, solar_res, away_state, combined, hotwater_res, fan_res):
            if part is hotwater_res and not hw_ctrl:
                if part.get("enabled"):
                    reasons_sv.append("Varmvatten: styrs av pumpen")
                    reasons_en.append("Hot water: controlled by the pump")
                continue
            if part.get("reason_sv"):
                reasons_sv.append(part["reason_sv"])
            if part.get("reason_en"):
                reasons_en.append(part["reason_en"])
        blocked_zones = combined.get("curve_blocked_zones") or []
        if blocked_zones:
            zones = ", ".join(f"S{idx}" for idx in blocked_zones)
            reasons_sv.append(f"Rumsgivaren styr {zones}, så kurvjusteringen skrivs inte dit")
            reasons_en.append(f"The room sensor controls {zones}, so the curve offset is not written there")

        return {
            "timestamp": now,
            "governor": {
                **self.governor.snapshot(now),
                "rules": {k: rules[k] for k in ("pump_type", "aggressiveness", "aggressiveness_setting", "hold_min", "hunting_max_reversals", "peak_threshold")},
                "compressor_starts": starts_sig or None,
                "trips": self.governor.pop_events(),
            },
            "mode": config.get("operation_mode", "simulation"),
            "away": away_state,
            "indoor": indoor_res,
            "weather": weather_res,
            "price": price_res,
            "solar": solar_res,
            "combined": combined,
            "hotwater": hotwater_res,
            "vv_ai": vv_ai_res,
            "fan": fan_res,
            "diagnostics": diagnostics,
            "schedule": schedule,
            "summary_sv": " • ".join(reasons_sv) if reasons_sv else "Normal drift utan kurvjustering.",
            "summary_en": " • ".join(reasons_en) if reasons_en else "Normal operation without curve adjustment.",
        }

    # ------------------------------------------------------------------
    # 0. Timed Away Mode & Smart Pre-heat Calculation
    # ------------------------------------------------------------------
    def _eval_away_state(self, config: Dict[str, Any], tel: Dict[str, Any], now_ts: float) -> Dict[str, Any]:
        qm = config.get("quick_modes", {})
        tz_name = config.get("location", {}).get("time_zone")
        manual_away = bool(qm.get("away_mode_enabled", False))
        ha_away = bool(tel.get("away_mode", False))
        raw_away = manual_away or ha_away
        return_at = str(qm.get("away_return_at") or "").strip()
        preheat_enabled = bool(qm.get("away_preheat_enabled", True))
        return_ts = parse_local_return_ts(return_at, tz_name) if return_at else None

        indoor_cfg = config.get("indoor", {})
        indoor_now: Optional[float] = None
        if indoor_cfg.get("enabled") and tel.get("indoor_temp_s1") is not None:
            indoor_now = float(tel["indoor_temp_s1"])
        outdoor = tel.get("outdoor_temp")
        est = self._preheat_estimate(config, indoor_now, outdoor)
        req_heat_h = est["hours"]
        req_hw_h = 3.0
        hours_left: Optional[float] = None
        phase = "off"
        effective_away_heating = False
        effective_away_hw = False
        preheat_heating = False
        preheat_hw = False
        auto_ended = False
        preheat_started_now = False
        reason_sv = ""
        reason_en = ""

        latch = self._preheat_latch
        # v1.9.64 (#112): a latch belongs to one return time; away off or a new
        # return time drops it.
        if latch is not None and (not raw_away or not preheat_enabled or return_ts is None or abs(float(latch.get("return_ts", 0.0)) - return_ts) > 1.0):
            latch = None
            self._set_preheat_latch(None)

        if raw_away:
            if return_ts is None:
                phase = "away"
                effective_away_heating = True
                effective_away_hw = True
            else:
                hours_left = (return_ts - now_ts) / 3600.0
                if hours_left <= 0.0:
                    phase = "returned"
                    auto_ended = True
                    self._finish_preheat(config, latch, indoor_now, return_ts, now_ts)
                    latch = None
                else:
                    if latch is not None and latch.get("heat_start_ts") is not None:
                        # Started pre-heat stays on until return; the estimate is frozen.
                        preheat_heating = True
                        req_heat_h = float(latch.get("req_heat_h", req_heat_h))
                    else:
                        preheat_heating = preheat_enabled and (hours_left <= req_heat_h)
                        if preheat_heating:
                            preheat_started_now = True
                            latch = {
                                "return_ts": return_ts,
                                "heat_start_ts": now_ts,
                                "req_heat_h": req_heat_h,
                                "start_indoor": indoor_now,
                                "start_outdoor": float(outdoor) if outdoor is not None else None,
                                "estimate_source": est["source"],
                            }
                            self._set_preheat_latch(latch)
                    preheat_hw = preheat_enabled and (hours_left <= req_hw_h)
                    effective_away_heating = not preheat_heating
                    effective_away_hw = not preheat_hw
                    phase = "preheat" if (preheat_heating or preheat_hw) else "away"
                    if phase == "preheat":
                        reason_sv = f"Bortaläge: förvärmer inför hemkomst om {hours_left:.1f} h"
                        reason_en = f"Away mode: pre-heating for return in {hours_left:.1f} h"

        return {
            "active": bool(raw_away and phase != "returned"),
            "phase": phase,
            "return_at": return_at,
            "return_ts": return_ts,
            "hours_until_return": round(hours_left, 1) if hours_left is not None else None,
            "preheat_enabled": preheat_enabled,
            "preheat_active": bool(preheat_heating or preheat_hw),
            "preheat_heating": preheat_heating,
            "preheat_hw": preheat_hw,
            "required_preheat_hours": req_heat_h,
            "preheat_started_now": preheat_started_now,
            "preheat_estimate_source": (latch or {}).get("estimate_source", est["source"]) if preheat_heating else est["source"],
            "preheat_learned_count": est["learned_count"],
            "preheat_rate_c_per_h": est["rate"],
            "preheat_start_ts": round(return_ts - req_heat_h * 3600.0, 1) if return_ts is not None else None,
            "effective_away_heating": effective_away_heating,
            "effective_away_hw": effective_away_hw,
            "auto_ended": auto_ended,
            "reason_sv": reason_sv,
            "reason_en": reason_en,
        }

    # v1.9.64 (#112): pre-heat estimate, latch and learned rate.
    @staticmethod
    def _preheat_band(outdoor: Any) -> str:
        if outdoor is None:
            return "mild"
        o = float(outdoor)
        if o <= -2.0:
            return "cold"
        if o <= 5.0:
            return "cool"
        return "mild"

    def _preheat_estimate(self, config: Dict[str, Any], indoor_now: Optional[float], outdoor: Any) -> Dict[str, Any]:
        qm = config.get("quick_modes", {})
        indoor_cfg = config.get("indoor", {})
        if indoor_now is not None:
            deficit_c = max(0.5, float(indoor_cfg.get("target_s1", 21.0)) - indoor_now)
        else:
            deficit_c = max(1.0, float(qm.get("away_curve_drop_k", 2.0)) * 0.8)
        rates = [r for r in self._preheat_rates.get(self._preheat_band(outdoor), []) if r > 0]
        if rates:
            srt = sorted(rates)
            mid = len(srt) // 2
            rate = srt[mid] if len(srt) % 2 else (srt[mid - 1] + srt[mid]) / 2.0
            hours = round(_clamp(deficit_c / rate + 1.0, 2.0, 36.0), 1)
            return {"hours": hours, "source": "learned", "learned_count": len(rates), "rate": round(rate, 3)}

        emitter = str(config.get("pump_profile", {}).get("emitter_type", "radiators")).lower()
        mass = str(config.get("house_profile", {}).get("thermal_mass", "normal")).lower()
        if emitter == "floor":
            hours_per_deg = 4.5 + (1.5 if mass == "heavy" else (-0.5 if mass == "light" else 0.0))
        elif emitter in ("combo", "both"):
            hours_per_deg = 3.0 + (1.0 if mass == "heavy" else (-0.5 if mass == "light" else 0.0))
        else:
            hours_per_deg = 2.0 + (0.75 if mass == "heavy" else (-0.4 if mass == "light" else 0.0))
        # An exhaust-air pump has much less spare output for a lift (#112).
        if str(config.get("pump_profile", {}).get("pump_type", "")).lower() == "exhaust":
            hours_per_deg *= 1.6

        if outdoor is not None and float(outdoor) <= -10.0:
            cold_mult = 1.45
        elif outdoor is not None and float(outdoor) <= -2.0:
            cold_mult = 1.25
        elif outdoor is not None and float(outdoor) <= 5.0:
            cold_mult = 1.10
        else:
            cold_mult = 1.0
        hours = round(_clamp(deficit_c * hours_per_deg * cold_mult + 1.0, 2.0, 36.0), 1)
        return {"hours": hours, "source": "rule", "learned_count": 0, "rate": None}

    def _finish_preheat(
        self,
        config: Dict[str, Any],
        latch: Optional[Dict[str, Any]],
        indoor_now: Optional[float],
        return_ts: float,
        now_ts: float,
    ) -> None:
        if latch is None:
            return
        self._set_preheat_latch(None)
        if str(config.get("operation_mode", "simulation")) != "active":
            return
        start_ts = latch.get("heat_start_ts")
        start_in = latch.get("start_indoor")
        if start_ts is None or start_in is None or indoor_now is None:
            return
        if now_ts - return_ts > 1800.0:
            return  # came back long after return (restart); indoor no longer tells the pre-heat outcome
        dur_h = (return_ts - float(start_ts)) / 3600.0
        rise = indoor_now - float(start_in)
        if dur_h < 2.0 or rise < 0.2:
            return
        band = self._preheat_band(latch.get("start_outdoor"))
        lst = list(self._preheat_rates.get(band, []))
        lst.append(round(rise / dur_h, 4))
        self._preheat_rates[band] = lst[-5:]
        self._save_preheat_state()

    def _set_preheat_latch(self, latch: Optional[Dict[str, Any]]) -> None:
        if latch == self._preheat_latch:
            return
        self._preheat_latch = latch
        self._save_preheat_state()

    def _load_preheat_state(self) -> None:
        if not self._preheat_path or not os.path.exists(self._preheat_path):
            return
        try:
            with open(self._preheat_path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            latch = raw.get("latch")
            self._preheat_latch = latch if isinstance(latch, dict) and "return_ts" in latch else None
            rates = raw.get("rates") or {}
            self._preheat_rates = {
                str(k): [float(x) for x in v if isinstance(x, (int, float)) and 0 < float(x) < 5][-5:]
                for k, v in rates.items()
                if isinstance(v, list)
            }
        except (OSError, ValueError, TypeError, AttributeError):
            self._preheat_latch = None
            self._preheat_rates = {}

    def _save_preheat_state(self) -> None:
        if not self._preheat_path:
            return
        try:
            tmp = self._preheat_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"latch": self._preheat_latch, "rates": self._preheat_rates}, fh)
            os.replace(tmp, self._preheat_path)
        except OSError:
            pass

    # ------------------------------------------------------------------
    # 1. Indoor temperature & Degree Minutes brake/reset
    # ------------------------------------------------------------------
    def _smooth_indoor(self, sys_idx: int, raw_val: Optional[float], now_ts: float, window_sec: Optional[float] = None) -> Optional[float]:
        """Rolling average of the indoor sensor (v1.9.39: 30/45/60 min by aggressiveness, was 15 min)
        so drafts and small swings do not move the indoor term back and forth."""
        if window_sec is None:
            window_sec = float(getattr(self, "_indoor_window_sec", 900.0))
        gaps = self.__dict__.setdefault("_indoor_gap_held", {})
        if raw_val is None:
            # v1.9.64+ (#115): a short sensor gap (HA restart) keeps the last
            # average instead of dropping the indoor term to 0 for a cycle.
            hist = self._indoor_history.get(sys_idx) or []
            if hist and 0.0 <= now_ts - hist[-1][0] <= INDOOR_GAP_HOLD_SEC:
                recent = [v for (t, v) in hist if hist[-1][0] - t <= window_sec]
                gaps[sys_idx] = round((now_ts - hist[-1][0]) / 60.0, 1)
                return round(sum(recent) / len(recent), 2)
            gaps.pop(sys_idx, None)
            return None
        gaps.pop(sys_idx, None)
        hist = self._indoor_history.setdefault(sys_idx, [])
        # A backwards clock jump starts over. The same timestamp is one sample, not a reset:
        # price guard reads the average again in the same cycle.
        if hist and now_ts < hist[-1][0]:
            hist = []
        hist = [(t, v) for (t, v) in hist if now_ts - t <= window_sec]
        if hist and now_ts == hist[-1][0]:
            hist[-1] = (now_ts, float(raw_val))
        else:
            hist.append((now_ts, float(raw_val)))
        self._indoor_history[sys_idx] = hist
        return round(sum(v for _, v in hist) / len(hist), 2)

    def _eval_draft_guard(
        self,
        sys_idx: int,
        raw_val: Optional[float],
        target: float,
        now_ts: float,
        enabled: bool,
        drop_threshold_c: float,
        hold_min: float,
    ) -> Tuple[Optional[float], Optional[Dict[str, Any]]]:
        """Freeze indoor reference briefly when sensor plunges from an open window or local cold shock."""
        if not enabled or raw_val is None:
            self._draft_guard_state.pop(sys_idx, None)
            return raw_val, None

        raw_f = float(raw_val)
        hist = self._draft_history.setdefault(sys_idx, [])
        if hist and now_ts < hist[-1][0]:
            hist = []
            self._draft_guard_state.pop(sys_idx, None)
        hist = [(t, v) for (t, v) in hist if now_ts - t <= _DRAFT_WINDOW_SEC]
        if hist and now_ts == hist[-1][0]:
            hist[-1] = (now_ts, raw_f)
        else:
            hist.append((now_ts, raw_f))
        self._draft_history[sys_idx] = hist

        # Fail-safe emergency release: never starve heating if room gets genuinely very cold.
        if raw_f <= float(target) - _DRAFT_EMERGENCY_BELOW_TARGET_C or raw_f <= _DRAFT_EMERGENCY_ABS_FLOOR_C:
            if sys_idx in self._draft_guard_state:
                self._draft_guard_state.pop(sys_idx, None)
                self._draft_history[sys_idx] = [(now_ts, raw_f)]
            return raw_f, None

        st = self._draft_guard_state.get(sys_idx)
        if st is not None:
            if raw_f >= st["frozen_temp"] - _DRAFT_RECOVERY_MARGIN_C - 1e-6:
                self._draft_guard_state.pop(sys_idx, None)
                self._draft_history[sys_idx] = [(now_ts, raw_f)]
                return raw_f, None
            if now_ts >= st["expires_ts"]:
                self._draft_guard_state.pop(sys_idx, None)
                # Reset history on timeout so a short hold time (< 30 min) does not re-trigger immediately.
                self._draft_history[sys_idx] = [(now_ts, raw_f)]
                return raw_f, None
            st["drop_c"] = round(max(float(st["drop_c"]), float(st["frozen_temp"]) - raw_f), 2)
            rem_min = max(1, int(math.ceil((float(st["expires_ts"]) - now_ts) / 60.0)))
            return float(st["frozen_temp"]), {
                "frozen_temp": float(st["frozen_temp"]),
                "remaining_min": rem_min,
                "drop_c": float(st["drop_c"]),
            }

        # Ignore drops that stay above target (e.g. airing out fireplace warmth).
        if raw_f >= float(target):
            return raw_f, None

        # Filter isolated single-sample upward sensor glitches from earlier points.
        earlier: List[float] = []
        n_hist = len(hist)
        for idx, (ts_item, val_item) in enumerate(hist[:-1]):
            if ts_item >= now_ts:
                continue
            if 0 < idx < n_hist - 1:
                prev_v = hist[idx - 1][1]
                next_v = hist[idx + 1][1]
                if val_item - prev_v > _DRAFT_SPIKE_JUMP_C and val_item - next_v > _DRAFT_SPIKE_JUMP_C:
                    continue
            earlier.append(val_item)

        if earlier:
            peak_val = max(earlier)
            drop = peak_val - raw_f
            if drop >= float(drop_threshold_c) - 1e-6:
                frozen = round(min(peak_val, float(target)), 2)
                if frozen > raw_f + 1e-6:
                    hold_sec = max(60.0, float(hold_min) * 60.0)
                    st = {
                        "frozen_temp": frozen,
                        "started_ts": now_ts,
                        "expires_ts": now_ts + hold_sec,
                        "drop_c": round(drop, 2),
                    }
                    self._draft_guard_state[sys_idx] = st
                    rem_min = max(1, int(math.ceil(float(hold_min))))
                    return frozen, {
                        "frozen_temp": frozen,
                        "remaining_min": rem_min,
                        "drop_c": float(st["drop_c"]),
                    }

        return raw_f, None

    def _eval_indoor(
        self,
        config: Dict[str, Any],
        tel: Dict[str, Any],
        now_ts: Optional[float] = None,
        away_state: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        cfg = config.get("indoor", {})
        if away_state is None:
            away_state = self._eval_away_state(
                config, tel, now_ts if now_ts is not None else datetime.now(timezone.utc).timestamp()
            )
        systems = max(1, min(4, int(config.get("pump_profile", {}).get("climate_systems", 1))))
        away = bool(away_state.get("effective_away_heating", False))
        away_drop = float(cfg.get("away_drop_c", 2.0)) if away else 0.0
        target_s1 = float(cfg.get("target_s1", 21.0)) - away_drop
        target_s2 = float(cfg.get("target_s2", 20.5)) - away_drop
        target_s3 = float(cfg.get("target_s3", 20.0)) - away_drop
        target_s4 = float(cfg.get("target_s4", 20.0)) - away_drop
        in_s1 = tel.get("indoor_temp_s1")
        dev_pct = (
            round(((float(in_s1) - target_s1) / max(1.0, abs(target_s1))) * 100.0, 1)
            if in_s1 is not None
            else None
        )

        if not cfg.get("enabled", True):
            self._draft_guard_state.clear()
            return {
                "enabled": False,
                "indoor_temp_s1": float(in_s1) if in_s1 is not None else None,
                "effective_indoor_temp_s1": float(in_s1) if in_s1 is not None else None,
                "target_s1": round(target_s1, 2),
                "target_s2": round(target_s2, 2),
                "target_s3": round(target_s3, 2),
                "target_s4": round(target_s4, 2),
                "deviation_pct": dev_pct,
                "offset_s1": 0.0,
                "offset_s2": 0.0,
                "offset_s3": 0.0,
                "offset_s4": 0.0,
                "dm_override": None,
                "dm_action": "none",
                "draft_guard_active": False,
                "draft_guard_frozen_s1": None,
                "draft_guard_remaining_min": None,
                "draft_guard_drop_c": None,
                "reason_sv": "",
                "reason_en": "",
            }

        deadband = float(cfg.get("deadband_c", 0.2))
        max_off = float(cfg.get("max_indoor_offset", 3.0))
        draft_enabled = bool(cfg.get("draft_guard_enabled", False))
        draft_drop_c = float(cfg.get("draft_drop_c", 0.6))
        draft_hold_min = float(cfg.get("draft_hold_min", 45.0))

        dm_cur = _measured_degree_minutes(tel)
        targets = {1: target_s1, 2: target_s2, 3: target_s3, 4: target_s4}
        offsets = {1: 0.0, 2: 0.0, 3: 0.0, 4: 0.0}
        notes_sv: List[str] = []
        notes_en: List[str] = []

        if away:
            notes_sv.append(f"Bortaläge aktivt (-{away_drop:.1f}°C)")
            notes_en.append(f"Away mode active (-{away_drop:.1f}°C)")

        now_val = now_ts if now_ts is not None else datetime.now(timezone.utc).timestamp()
        effective_in: Dict[int, Optional[float]] = {}
        draft_infos: Dict[int, Optional[Dict[str, Any]]] = {}
        for idx in range(1, systems + 1):
            raw_in = tel.get(f"indoor_temp_s{idx}")
            smooth_val = self._smooth_indoor(idx, raw_in, now_val)
            draft_eff, draft_info = self._eval_draft_guard(
                idx, raw_in, targets[idx], now_val, draft_enabled, draft_drop_c, draft_hold_min
            )
            in_val = draft_eff if draft_info is not None else smooth_val
            effective_in[idx] = in_val
            gap_min = (getattr(self, "_indoor_gap_held", {}) or {}).get(idx) if raw_in is None else None
            if gap_min is not None and in_val is not None:
                sys_tag = "" if systems == 1 and idx == 1 else f" S{idx}"
                notes_sv.append(f"Innegivaren{sys_tag} saknas sedan {gap_min:.0f} min: håller senaste värdet {float(in_val):.1f}°C (högst 10 min)")
                notes_en.append(f"Indoor sensor{sys_tag} missing for {gap_min:.0f} min: holding last value {float(in_val):.1f}°C (max 10 min)")
            draft_infos[idx] = draft_info
            if draft_info is not None:
                sys_tag = "" if systems == 1 and idx == 1 else f" S{idx}"
                notes_sv.append(
                    f"Vädringsskydd{sys_tag} aktivt (fall -{draft_info['drop_c']:.1f}°C → "
                    f"håller {draft_info['frozen_temp']:.1f}°C, {draft_info['remaining_min']} min kvar)"
                )
                notes_en.append(
                    f"Draft guard{sys_tag} active (drop -{draft_info['drop_c']:.1f}°C → "
                    f"holding {draft_info['frozen_temp']:.1f}°C, {draft_info['remaining_min']} min left)"
                )
            if in_val is not None:
                t_val = targets[idx]
                diff = t_val - float(in_val)
                if abs(diff) > deadband:
                    off_v = _clamp(diff * float(cfg.get(f"gain_s{idx}", 2.0)), -max_off, max_off)
                    offsets[idx] = off_v
                    if idx == 1:
                        notes_sv.append(f"Inne S1 {float(in_val):.1f}°C (mål {t_val:.1f}°C → {off_v:+.1f})")
                        notes_en.append(f"Indoor S1 {float(in_val):.1f}°C (target {t_val:.1f}°C → {off_v:+.1f})")
                    else:
                        notes_sv.append(f"Inne S{idx} {float(in_val):.1f}°C ({off_v:+.1f})")
                        notes_en.append(f"Indoor S{idx} {float(in_val):.1f}°C ({off_v:+.1f})")

        offset_s1 = offsets[1]
        offset_s2 = offsets[2]
        offset_s3 = offsets[3]
        offset_s4 = offsets[4]

        dm_override: Optional[float] = None
        dm_action = "none"
        prio_l = str(tel.get("priority_mode", "")).strip().lower()
        is_hw_prio = "hot" in prio_l or "varm" in prio_l or prio_l == "20"
        smooth_s1 = effective_in.get(1)
        if smooth_s1 is not None and dm_cur is not None and not is_hw_prio:
            overheat = float(smooth_s1) - target_s1
            cur_dm_val = float(dm_cur)
            dm_start = float(cfg.get("dm_slow_target", -60.0))
            stop_target = float(cfg.get("dm_stop_target", 100.0))
            if cfg.get("dm_reset_enabled", False) and overheat >= float(cfg.get("dm_stop_diff_c", 0.8)) and cur_dm_val < 50.0:
                dm_override = stop_target
                dm_action = "reset_stop"
                notes_sv.append(f"GM-stopp till +{stop_target:.0f} (övertemp +{overheat:.1f}°C)")
                notes_en.append(f"DM stop to +{stop_target:.0f} (overheat +{overheat:.1f}°C)")
            elif cfg.get("dm_brake_enabled", False) and overheat >= float(cfg.get("dm_slow_diff_c", 0.4)):
                # P2-11 (v1.9.13): the old condition also tested
                # cur_dm < (dm_start + dm_reset_value) = -260, which is
                # always implied by cur_dm < dm_start - 15 = -75 — dead
                # logic that never decided anything. The brake now uses
                # the single intended threshold: DM more than 15 below
                # the slow target. (indoor.dm_reset_value stays in the
                # config schema for compatibility but is no longer read
                # by the brake logic.)
                if cur_dm_val < dm_start - 15.0:
                    dm_override = dm_start
                    dm_action = "brake"
                    notes_sv.append(f"GM-broms till {dm_start:.0f} (övertemp +{overheat:.1f}°C)")
                    notes_en.append(f"DM brake to {dm_start:.0f} (overheat +{overheat:.1f}°C)")

        draft_active_info = draft_infos.get(1) or next((d for d in draft_infos.values() if d is not None), None)
        eff_s1 = effective_in.get(1)
        return {
            "enabled": True,
            "indoor_temp_s1": float(in_s1) if in_s1 is not None else None,
            "effective_indoor_temp_s1": round(float(eff_s1), 2) if eff_s1 is not None else (float(in_s1) if in_s1 is not None else None),
            "target_s1": round(target_s1, 2),
            "target_s2": round(target_s2, 2),
            "target_s3": round(target_s3, 2),
            "target_s4": round(target_s4, 2),
            "deadband_c": deadband,
            "deviation_pct": dev_pct,
            "offset_s1": round(offset_s1, 2),
            "offset_s2": round(offset_s2, 2),
            "offset_s3": round(offset_s3, 2),
            "offset_s4": round(offset_s4, 2),
            "dm_override": dm_override,
            "dm_action": dm_action,
            "draft_guard_active": any(v is not None for v in draft_infos.values()),
            "draft_guard_frozen_s1": draft_infos[1]["frozen_temp"] if draft_infos.get(1) else None,
            "draft_guard_remaining_min": draft_active_info["remaining_min"] if draft_active_info else None,
            "draft_guard_drop_c": draft_active_info["drop_c"] if draft_active_info else None,
            "reason_sv": ", ".join(notes_sv),
            "reason_en": ", ".join(notes_en),
        }

    # ------------------------------------------------------------------
    # 2. Weather forecast proactive control (Exact NibePi curve physics + Wind Chill + Sun)
    # ------------------------------------------------------------------
    def _eval_weather(
        self,
        config: Dict[str, Any],
        tel: Dict[str, Any],
        forecast: List[Dict[str, Any]],
        now_ts: float,
    ) -> Dict[str, Any]:
        cfg = config.get("weather", {})
        if not forecast:
            return {
                "enabled": bool(cfg.get("enabled", False)),
                "offset": 0.0,
                "temp_component": 0.0,
                "wind_component": 0.0,
                "sun_component": 0.0,
                "forecast_temp": None,
                "forecast_wind": None,
                "forecast_solar_wm2": None,
                "reason_sv": "",
                "reason_en": "",
            }

        lookahead_sec = max(1, int(cfg.get("lookahead_hours", 6))) * 3600
        target_ts = now_ts + lookahead_sec
        future_pts = [p for p in forecast if float(p.get("ts", 0)) >= now_ts - 1800] or forecast

        now_fc_pt = min(future_pts, key=lambda p: abs(float(p.get("ts", now_ts)) - now_ts))
        horizon_pt = min(future_pts, key=lambda p: abs(float(p.get("ts", target_ts)) - target_ts))
        near_pts = [p for p in future_pts if float(p.get("ts", now_ts)) <= now_ts + 3 * 3600] or [horizon_pt]

        f_temp_raw = horizon_pt.get("temp")
        fc_now_temp = now_fc_pt.get("temp")
        out_now = tel.get("outdoor_temp", f_temp_raw)

        # NibePi local sensor bias calibration (`forecast_adjust` from lib/weather.js line 263)
        f_temp = f_temp_raw
        if (
            cfg.get("forecast_adjust", True)
            and f_temp_raw is not None
            and fc_now_temp is not None
            and out_now is not None
        ):
            f_temp = float(out_now) - float(fc_now_temp) + float(f_temp_raw)

        # Nibe exact heat-curve slope conversion (`(heatcurve * 1.2 / 10) / ((heatcurve / 10) + 1)`)
        heatcurve = float(tel.get("heat_curve_s1") or cfg.get("heat_curve_fallback", 7.0))
        heatcurve = max(1.0, heatcurve)
        nibe_curve_ratio = ((heatcurve * 1.2 / 10.0) / ((heatcurve / 10.0) + 1.0)) * float(
            cfg.get("temp_factor", 1.0)
        )

        avg_wind = sum(float(p.get("wind_ms", 0.0) or 0.0) for p in near_pts) / len(near_pts)
        horizon_wind = float(horizon_pt.get("wind_ms", avg_wind) or 0.0)
        avg_solar = sum(float(p.get("solar_wm2", 0.0) or 0.0) for p in near_pts) / len(near_pts)

        display_temp = f_temp_raw if f_temp_raw is not None else f_temp

        # v1.9.23: with the module off the forecast is still shown (the
        # entity is mapped), but it never changes the offset.
        if not cfg.get("enabled", False):
            return {
                "enabled": False,
                "offset": 0.0,
                "temp_component": 0.0,
                "wind_component": 0.0,
                "sun_component": 0.0,
                "forecast_temp": round(float(display_temp), 1) if display_temp is not None else None,
                "forecast_temp_calibrated": round(float(f_temp), 1) if f_temp is not None else None,
                "forecast_wind": round(horizon_wind, 1),
                "forecast_solar_wm2": round(avg_solar, 0),
                "reason_sv": "",
                "reason_en": "",
            }

        temp_comp = 0.0
        wind_comp = 0.0
        sun_comp = 0.0
        notes_sv: List[str] = []
        notes_en: List[str] = []

        if f_temp is not None and out_now is not None:
            temp_drop = float(out_now) - float(f_temp)
            temp_comp = temp_drop * nibe_curve_ratio
            if abs(temp_comp) >= 0.25:
                shown_t = float(display_temp if display_temp is not None else f_temp)
                notes_sv.append(f"Prognos {shown_t:.1f}°C om {int(cfg.get('lookahead_hours', 6))}h ({temp_comp:+.1f})")
                notes_en.append(f"Forecast {shown_t:.1f}°C in {int(cfg.get('lookahead_hours', 6))}h ({temp_comp:+.1f})")

        # NibePi Wind Chill (`13.12 + 0.6215*T - 13.956*v^0.16 + 0.48669*T*v^0.16` from lib/weather.js line 86)
        # Smooth linear ramp across [wind_threshold_ms, wind_threshold_ms + 4 m/s] to avoid abrupt step jumps.
        ref_t = float(f_temp) if f_temp is not None else (float(out_now) if out_now is not None else 0.0)
        wind_thresh = max(2.0, float(cfg.get("wind_threshold_ms", 5.0)))
        if (
            cfg.get("wind_enabled", False)
            and horizon_wind > wind_thresh
            and ref_t <= float(cfg.get("wind_max_outdoor_c", 10.0))
        ):
            v_pow = math.pow(horizon_wind, 0.16)
            feel_t = 13.12 + (0.6215 * ref_t) - (13.956 * v_pow) + (0.48669 * ref_t * v_pow)
            wind_ramp = _clamp((horizon_wind - wind_thresh) / 4.0, 0.0, 1.0)
            chill_deg = max(0.0, ref_t - feel_t) * wind_ramp * float(cfg.get("wind_factor", 1.0))
            wind_comp = chill_deg * nibe_curve_ratio
            if wind_comp >= 0.2:
                notes_sv.append(f"Vind {horizon_wind:.1f} m/s köldeffekt {feel_t:.1f}°C ({wind_comp:+.1f})")
                notes_en.append(f"Wind {horizon_wind:.1f} m/s chill {feel_t:.1f}°C ({wind_comp:+.1f})")

        if cfg.get("sun_enabled", False):
            s_thresh = float(cfg.get("solar_threshold_wm2", 180.0))
            if avg_solar >= s_thresh:
                raw_sun = -((avg_solar - s_thresh) * float(cfg.get("sun_factor", 0.006)) + 0.4)
                sun_comp = max(-float(cfg.get("max_sun_reduction", 2.5)), raw_sun)
                notes_sv.append(f"Sol {avg_solar:.0f} W/m² ({sun_comp:+.1f})")
                notes_en.append(f"Sun {avg_solar:.0f} W/m² ({sun_comp:+.1f})")

        max_w = float(cfg.get("max_weather_offset", 3.0))
        total_w = _clamp(temp_comp + wind_comp + sun_comp, -max_w, max_w)

        return {
            "enabled": True,
            "offset": round(total_w, 2),
            "temp_component": round(temp_comp, 2),
            "wind_component": round(wind_comp, 2),
            "sun_component": round(sun_comp, 2),
            "forecast_temp": round(float(display_temp), 1) if display_temp is not None else None,
            "forecast_temp_calibrated": round(float(f_temp), 1) if f_temp is not None else None,
            "forecast_wind": round(horizon_wind, 1),
            "forecast_solar_wm2": round(avg_solar, 0),
            "lookahead_hours": max(1, int(cfg.get("lookahead_hours", 6))),
            "reason_sv": ", ".join(notes_sv),
            "reason_en": ", ".join(notes_en),
        }

    # ------------------------------------------------------------------
    # 4. Combine offsets + Smart Auxiliary Heater Guard (Elpatronvakt)
    # ------------------------------------------------------------------
    def _combine_and_guard(
        self,
        config: Dict[str, Any],
        tel: Dict[str, Any],
        indoor_res: Dict[str, Any],
        weather_res: Dict[str, Any],
        price_res: Dict[str, Any],
        now_ts: Optional[float] = None,
        solar_res: Optional[Dict[str, Any]] = None,
        away_state: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        saf = config.get("safety", {})
        ps = config.get("pump_settings", {})
        qm = config.get("quick_modes", {})
        systems = int(config.get("pump_profile", {}).get("climate_systems", 1))
        base_s1 = float(ps.get("base_offset_s1", 0.0))
        base_s2 = float(ps.get("base_offset_s2", 0.0))
        min_off = max(-10.0, base_s1 + float(saf.get("min_total_offset", -4.0)))
        max_off = min(10.0, base_s1 + float(saf.get("max_total_offset", 4.0)))
        cfg_step = max(0.1, float(saf.get("offset_step", 1.0)))

        def _eff_step(sys_idx: int) -> float:
            hw_s = tel.get(f"curve_offset_step_s{sys_idx}")
            try:
                hw_f = float(hw_s) if hw_s is not None else 0.0
            except (TypeError, ValueError):
                hw_f = 0.0
            return max(cfg_step, hw_f) if (math.isfinite(hw_f) and hw_f > 0.0) else cfg_step

        if away_state is None:
            away_state = self._eval_away_state(
                config, tel, now_ts if now_ts is not None else datetime.now(timezone.utc).timestamp()
            )
        away_mode = bool(away_state.get("effective_away_heating", False))
        away_any = bool(away_state.get("active", False))
        preheat_heating = bool(away_state.get("preheat_heating", False))

        w_off = float(weather_res.get("offset", 0.0))
        p_off = float(price_res.get("offset", 0.0))
        in_s1_off = float(indoor_res.get("offset_s1", 0.0))
        in_s2_off = float(indoor_res.get("offset_s2", 0.0))
        in_s3_off = float(indoor_res.get("offset_s3", 0.0))
        in_s4_off = float(indoor_res.get("offset_s4", 0.0))
        guard_active = False
        # v1.9.39: guard_changed is True only when a heater-guard rule
        # actually moved an input (rules A-D). Rule E (aux heater running)
        # only adds visibility and must not count as a safety bypass of the
        # write governor's hold time.
        guard_changed = False
        indoor_guard_held = False
        pre_guard = {"p": p_off, "w": w_off, 1: in_s1_off, 2: in_s2_off, 3: in_s3_off, 4: in_s4_off}
        guard_sv = ""
        guard_en = ""
        guard_rules: List[str] = []
        solar = solar_res if solar_res is not None else {}
        heater_blocks_solar = False

        # Check summer heating stop indicator (outdoor threshold)
        outdoor = tel.get("outdoor_temp")
        stop_heat_c = float(ps.get("stop_heating_outdoor_c", 17.0))
        heating_stopped_by_outdoor = outdoor is not None and float(outdoor) >= stop_heat_c

        heater_guard_info: Dict[str, Any] = {
            "enabled": False,
            "resting": False,
            "start_dm": None,
            "start_source": "config",
            "margin_dm": None,
            "floor_dm": None,
            "release_dm": None,
            "pump_start_dm": None,
            "summary_sv": "",
            "summary_en": "",
        }
        if not saf.get("heater_guard_enabled", False):
            self._heater_guard_latched = False
            self._heater_guard_prev_boost = False
            self._heater_guard_outdoor_allow_latched = False
        else:
            dm = _measured_degree_minutes(tel)
            heater_kw = float(tel.get("heater_power") or 0.0)
            allow_below = float(saf.get("allow_heater_below_outdoor_c", -20.0))
            indoor_drop_limit = float(saf.get("heater_guard_indoor_drop_c", 1.0))
            margin_dm = float(saf.get("heater_margin_dm", 90.0))
            cfg_start_dm = float(saf.get("heater_start_dm", -400.0))
            use_pump_start = bool(saf.get("heater_start_from_pump", True))

            # v1.9.46 (#85): read addition start = 47206 - 48072 when both are
            # present and reasonable (F-series NibeGW). Otherwise keep config.
            raw_47206 = _finite_float(tel.get("dm_start_heating"))
            raw_48072 = _finite_float(tel.get("dm_diff_start_additive"))
            pump_start_dm: Optional[float] = None
            if (
                raw_47206 is not None
                and raw_48072 is not None
                and -1000.0 <= raw_47206 <= 0.0
                and 10.0 <= raw_48072 <= 2000.0
            ):
                cand_start = raw_47206 - raw_48072
                if -3000.0 <= cand_start <= -20.0:
                    pump_start_dm = round(cand_start, 1)

            if use_pump_start and pump_start_dm is not None:
                eff_start_dm = pump_start_dm
                start_source = "pump"
            else:
                eff_start_dm = cfg_start_dm
                start_source = "config"

            dm_floor = eff_start_dm + margin_dm
            dm_release = dm_floor + HEATER_GUARD_HYSTERESIS_DM
            block_drop = bool(saf.get("heater_guard_block_price_drop", True))
            no_drop_below = float(saf.get("heater_guard_no_drop_below_c", -5.0))

            # Only the pump's actually read 47376 value may rest the guard —
            # never the default from pump_settings — and only when both current
            # outdoor temp and 24 h mean sit >= 1 C above it.
            stop_add_pump = _finite_float(tel.get("stop_additive_outdoor_c"))
            outdoor_f = _finite_float(outdoor)
            outdoor_avg_24h = _finite_float(tel.get("_outdoor_avg_24h"))
            pump_blocks_additive = (
                heater_kw <= 0.1
                and stop_add_pump is not None
                and -30.0 <= stop_add_pump <= 30.0
                and outdoor_f is not None
                and outdoor_avg_24h is not None
                and outdoor_f >= stop_add_pump + HEATER_GUARD_STOP_MARGIN_C
                and outdoor_avg_24h >= stop_add_pump + HEATER_GUARD_STOP_MARGIN_C
            )

            if dm is None or pump_blocks_additive:
                self._heater_guard_latched = False
            elif float(dm) <= dm_floor:
                self._heater_guard_latched = True
            elif float(dm) > dm_release:
                self._heater_guard_latched = False

            near_heater = (not pump_blocks_additive and self._heater_guard_latched) or heater_kw > 0.1
            in_buffer_zone = (
                not near_heater
                and not pump_blocks_additive
                and dm is not None
                and dm_floor < float(dm) <= dm_release
            )
            too_cold_for_drop = outdoor_f is not None and outdoor_f <= no_drop_below
            # Surplus electricity is still a poor reason to pull in the immersion heater.
            heater_blocks_solar = near_heater

            if pump_blocks_additive:
                hg_sum_sv = (
                    f"Elpatronvakt vilar: ute {outdoor_f:.1f} °C (24h {outdoor_avg_24h:.1f} °C), "
                    f"pumpen spärrar tillsats över {stop_add_pump:.1f} °C"
                )
                hg_sum_en = (
                    f"Heater guard resting: outdoor {outdoor_f:.1f} °C (24h {outdoor_avg_24h:.1f} °C), "
                    f"pump blocks addition above {stop_add_pump:.1f} °C"
                )
            else:
                src_sv = "från pumpen" if start_source == "pump" else "inställt"
                src_en = "from pump" if start_source == "pump" else "configured"
                hg_sum_sv = (
                    f"Elpatronvakt: spärr vid GM {dm_floor:.0f} "
                    f"(tillsats {eff_start_dm:.0f} {src_sv} + marginal {margin_dm:.0f})"
                )
                hg_sum_en = (
                    f"Heater guard: blocks at DM {dm_floor:.0f} "
                    f"(addition {eff_start_dm:.0f} {src_en} + margin {margin_dm:.0f})"
                )
            heater_guard_info = {
                "enabled": True,
                "resting": bool(pump_blocks_additive),
                "latched": bool(self._heater_guard_latched),
                "buffer_zone": bool(in_buffer_zone),
                "start_dm": eff_start_dm,
                "start_source": start_source,
                "pump_start_dm": pump_start_dm,
                "margin_dm": margin_dm,
                "floor_dm": dm_floor,
                "release_dm": dm_release,
                "stop_additive_outdoor_c": stop_add_pump,
                "outdoor_avg_24h": outdoor_avg_24h,
                "summary_sv": hg_sum_sv,
                "summary_en": hg_sum_en,
            }

            in_temp_s1 = (
                indoor_res.get("effective_indoor_temp_s1")
                if indoor_res.get("effective_indoor_temp_s1") is not None
                else indoor_res.get("indoor_temp_s1")
            )
            target_s1 = indoor_res.get("target_s1")
            has_indoor_guard = bool(indoor_res.get("enabled")) and in_temp_s1 is not None and target_s1 is not None
            indoor_drop_c = (float(target_s1) - float(in_temp_s1)) if has_indoor_guard else None
            indoor_needs_heater = indoor_drop_c is not None and indoor_drop_c >= indoor_drop_limit - 1e-6
            # v1.9.59 (Del M): outdoor limit applies with an indoor sensor too (Rule C only),
            # with 1 °C hysteresis so the curve does not hunt around allow_heater_below_outdoor_c.
            if outdoor_f is None:
                self._heater_guard_outdoor_allow_latched = False
            elif outdoor_f <= allow_below + 1e-6:
                self._heater_guard_outdoor_allow_latched = True
            elif outdoor_f > allow_below + HEATER_GUARD_OUTDOOR_HYSTERESIS_C + 1e-6:
                self._heater_guard_outdoor_allow_latched = False
            outdoor_allows_heater = self._heater_guard_outdoor_allow_latched
            allow_indoor_near_heater = indoor_needs_heater or outdoor_allows_heater
            heater_guard_info["outdoor_allows_heater"] = bool(outdoor_allows_heater)

            if heater_kw > 0.1 and dm is not None and float(dm) <= dm_floor:
                near_sv = f"elpatron {heater_kw:.1f} kW, GM {float(dm):.0f} ≤ {dm_floor:.0f}"
                near_en = f"aux heater {heater_kw:.1f} kW, DM {float(dm):.0f} ≤ {dm_floor:.0f}"
            elif heater_kw > 0.1:
                near_sv = f"elpatron {heater_kw:.1f} kW aktiv"
                near_en = f"aux heater {heater_kw:.1f} kW active"
            else:
                near_sv = f"GM {float(dm) if dm is not None else 0:.0f} nära tillsats {dm_floor:.0f}"
                near_en = f"DM {float(dm) if dm is not None else 0:.0f} near aux {dm_floor:.0f}"

            guard_notes_sv: List[str] = []
            guard_notes_en: List[str] = []

            # Rule A: dampen speculative price boosts in deep cold before near_heater is reached.
            if not near_heater and outdoor_f is not None and outdoor_f < no_drop_below and p_off > 0:
                boost_damp = max(0.0, 1.0 - (no_drop_below - outdoor_f) * 0.12)
                damped_p = round(p_off * boost_damp, 2)
                if damped_p < p_off - 0.01:
                    guard_active = True
                    p_off = damped_p
                    guard_rules.append("boost_damped")
                    guard_notes_sv.append(f"ute {outdoor_f:.1f} °C → dämpar prishöjning till {p_off:+.1f} K")
                    guard_notes_en.append(f"outdoor {outdoor_f:.1f} °C → damping price boost to {p_off:+.1f} K")

            # Buffer zone (2c): block a NEW price/weather boost without reverting
            # an ongoing boost until dm_floor is actually reached.
            if in_buffer_zone and (p_off > 0 or w_off > 0) and not self._heater_guard_prev_boost:
                guard_active = True
                p_off = min(0.0, p_off)
                w_off = min(0.0, w_off)
                guard_rules.append("buffer")
                guard_notes_sv.append(
                    f"GM {float(dm):.0f} i mellanzon ({dm_floor:.0f}..{dm_release:.0f}) → ingen ny pris-/väderhöjning"
                )
                guard_notes_en.append(
                    f"DM {float(dm):.0f} in buffer zone ({dm_floor:.0f}..{dm_release:.0f}) → no new price/weather boost"
                )

            # Rule B: always block speculative price/weather boosts near aux heater regardless of outdoor temp.
            if near_heater and (p_off > 0 or w_off > 0):
                guard_active = True
                p_off = min(0.0, p_off)
                w_off = min(0.0, w_off)
                guard_rules.append("boost_blocked")
                guard_notes_sv.append(f"{near_sv} → spärrar pris-/väderhöjning")
                guard_notes_en.append(f"{near_en} → blocking price/weather boost")

            # Rule C: hold back small indoor boosts near aux heater while inside allowed indoor drop
            # and above the outdoor limit (with 1 °C hysteresis).
            if near_heater:
                has_pos_indoor = any(v > 0 for v in (in_s1_off, in_s2_off, in_s3_off, in_s4_off))
                if not allow_indoor_near_heater:
                    held_any = False
                    if in_s1_off > 0:
                        in_s1_off = 0.0
                        held_any = True
                    if in_s2_off > 0:
                        in_s2_off = 0.0
                        held_any = True
                    if in_s3_off > 0:
                        in_s3_off = 0.0
                        held_any = True
                    if in_s4_off > 0:
                        in_s4_off = 0.0
                        held_any = True
                    if held_any:
                        indoor_guard_held = True
                        guard_active = True
                        guard_rules.append("indoor_held")
                        if has_indoor_guard:
                            guard_notes_sv.append(
                                f"{near_sv} → håller tillbaka inne-höjning ({float(in_temp_s1):.1f} °C inom {indoor_drop_limit:.1f} °C från mål {float(target_s1):.1f} °C)"
                            )
                            guard_notes_en.append(
                                f"{near_en} → holding indoor boost ({float(in_temp_s1):.1f} °C within {indoor_drop_limit:.1f} °C of target {float(target_s1):.1f} °C)"
                            )
                        else:
                            guard_notes_sv.append(f"{near_sv} → håller tillbaka inne-höjning")
                            guard_notes_en.append(f"{near_en} → holding indoor boost")
                elif has_pos_indoor:
                    guard_rules.append("indoor_allowed")

            # Rule D: block price cuts when cold or near aux heater (never from buffer zone alone).
            if block_drop and (near_heater or too_cold_for_drop) and p_off < 0:
                guard_active = True
                p_off = 0.0
                if too_cold_for_drop and not near_heater:
                    guard_rules.append("cut_blocked_cold")
                    guard_notes_sv.append(f"ute {outdoor_f:.1f} °C ≤ {no_drop_below:.0f} °C → spärrar prissänkning")
                    guard_notes_en.append(f"outdoor {outdoor_f:.1f} °C ≤ {no_drop_below:.0f} °C → blocking price cut")
                else:
                    guard_rules.append("cut_blocked_heater")
                    guard_notes_sv.append(f"{near_sv} → pausar prissänkning")
                    guard_notes_en.append(f"{near_en} → pausing price cut")

            self._heater_guard_prev_boost = (p_off > 0 or w_off > 0)

            guard_changed = (p_off, w_off, in_s1_off, in_s2_off, in_s3_off, in_s4_off) != (
                pre_guard["p"], pre_guard["w"], pre_guard[1], pre_guard[2], pre_guard[3], pre_guard[4]
            )

            # Rule E: keep visibility active whenever the aux heater is running.
            if heater_kw > 0.1 and not guard_active:
                guard_active = True
                guard_rules.append("watching")
                guard_notes_sv.append(f"{near_sv} → bevakar (extra kurvhöjning spärrad)")
                guard_notes_en.append(f"{near_en} → guarding (extra boost blocked)")

            if guard_notes_sv:
                guard_sv = f"Elpatronvakt aktiv ({' • '.join(guard_notes_sv)})"
                guard_en = f"Heater guard active ({' • '.join(guard_notes_en)})"

        has_auto_mod = (
            bool(indoor_res.get("enabled"))
            or bool(weather_res.get("enabled"))
            or bool(price_res.get("enabled"))
        )
        away_curve_adj = 0.0
        if away_mode and not bool(indoor_res.get("enabled")):
            away_drop_k = float(qm.get("away_curve_drop_k", 2.0))
            if away_drop_k > 0:
                away_curve_adj = -away_drop_k
                has_auto_mod = True
                if not guard_sv:
                    guard_sv = f"Bortaläge aktivt (−{away_drop_k:.1f} K)"
                    guard_en = f"Away mode active (−{away_drop_k:.1f} K)"
        elif preheat_heating:
            has_auto_mod = True
            if not bool(indoor_res.get("enabled")):
                hours_left_ret = float(away_state.get("hours_until_return") or 0.0)
                req_h_ret = float(away_state.get("required_preheat_hours") or 4.0)
                price_lvl = str(price_res.get("heat_level", "NORMAL"))
                hold_for_cheaper = price_lvl in ("EXPENSIVE", "VERY_EXPENSIVE") and hours_left_ret > max(2.0, req_h_ret * 0.5)
                if not hold_for_cheaper and not heater_blocks_solar:
                    away_curve_adj = 1.0
                    if not guard_sv:
                        guard_sv = "Bortaläge: förvärmning (+1.0 K inför hemkomst)"
                        guard_en = "Away mode: pre-heating (+1.0 K before return)"

        # Solar surplus. Marginal kWh is export revenue, so a spot-price cut is paused.
        # The boost is the larger of the price boost and the surplus boost, never the sum.
        solar_active = bool(solar.get("active"))
        solar_boost_k = float(solar.get("boost_k") or 0.0)
        if solar_active and not away_mode:
            p_off = max(0.0, p_off)
            applied = 0.0
            if not heater_blocks_solar and solar_boost_k > 0:
                p_off = max(p_off, solar_boost_k)
                applied = solar_boost_k
            solar["boost_applied"] = applied
            has_auto_mod = True
            export_w = solar.get("export_w")
            export_txt = f"{float(export_w):.0f} W" if export_w is not None else "export"
            if heater_blocks_solar:
                solar["reason_sv"] = f"Solöverskott {export_txt} → prissänkning pausad, kurvhöjning blockerad av elpatronvakten"
                solar["reason_en"] = f"Solar surplus {export_txt} → price cut paused, curve boost blocked by the heater guard"
            else:
                solar["reason_sv"] = f"Solöverskott {export_txt} → kurva +{applied:.1f} K, prissänkning pausad"
                solar["reason_en"] = f"Solar surplus {export_txt} → curve +{applied:.1f} K, price cut paused"

        # Peak Shaving / Effektvakt (Tibber Pulse, HomeWizard P1, Shelly 3EM)
        pr_cfg = config.get("price", {})
        peak_shaving_active = False
        peak_curve_adj = 0.0
        house_kw = tel.get("house_power_kw")
        pump_kw = tel.get("pump_power_kw")
        if pr_cfg.get("peak_shaving_enabled", False) and house_kw is not None:
            limit_kw = float(pr_cfg.get("peak_limit_kw", 6.0))
            p_start = int(pr_cfg.get("peak_start_hour", 7))
            p_end = int(pr_cfg.get("peak_end_hour", 21))
            p_wk_only = bool(pr_cfg.get("peak_weekdays_only", False))
            tz_name = config.get("location", {}).get("time_zone")
            dt_now = local_dt(now_ts if now_ts is not None else datetime.now(timezone.utc).timestamp(), tz_name)
            in_p_days = (not p_wk_only) or (dt_now.weekday() < 5)
            in_p_hours = (p_start <= dt_now.hour < p_end) if p_start < p_end else (dt_now.hour >= p_start or dt_now.hour < p_end)
            if in_p_days and in_p_hours and float(house_kw) >= limit_kw:
                peak_shaving_active = True
                has_auto_mod = True
                p_off = min(0.0, p_off)
                w_off = min(0.0, w_off)
                peak_curve_adj = -abs(float(pr_cfg.get("peak_curve_drop_k", 2.0)))
                if pump_kw is not None:
                    if float(pump_kw) < 0.25:
                        guard_sv = f"⚡ Effektvakt aktiv (Hus {float(house_kw):.1f} kW ≥ tak {limit_kw:.1f} kW · Pump {float(pump_kw):.1f} kW — hindrar pumpstart → kurva {peak_curve_adj:+.1f} K)"
                        guard_en = f"⚡ Peak shaving active (House {float(house_kw):.1f} kW ≥ cap {limit_kw:.1f} kW · Pump {float(pump_kw):.1f} kW — preventing start → curve {peak_curve_adj:+.1f} K)"
                    else:
                        guard_sv = f"⚡ Effektvakt aktiv (Hus {float(house_kw):.1f} kW ≥ tak {limit_kw:.1f} kW · Pump {float(pump_kw):.1f} kW → kurva {peak_curve_adj:+.1f} K)"
                        guard_en = f"⚡ Peak shaving active (House {float(house_kw):.1f} kW ≥ cap {limit_kw:.1f} kW · Pump {float(pump_kw):.1f} kW → curve {peak_curve_adj:+.1f} K)"
                else:
                    guard_sv = f"⚡ Effektvakt aktiv ({float(house_kw):.1f} kW ≥ tak {limit_kw:.1f} kW → kurva {peak_curve_adj:+.1f} K)"
                    guard_en = f"⚡ Peak shaving active ({float(house_kw):.1f} kW ≥ cap {limit_kw:.1f} kW → curve {peak_curve_adj:+.1f} K)"

        hw_enabled = bool(config.get("hotwater", {}).get("enabled", False))
        solar_hw_lift = (
            solar_active
            and bool(solar.get("charge_hotwater", True))
            and hw_enabled
            and not away_mode
            and not peak_shaving_active
        )
        if peak_shaving_active:
            solar["boost_applied"] = 0.0
            solar["reason_sv"] = ""
            solar["reason_en"] = ""

        # v1.9.39: every automatic offset target goes through the governor
        # (dead band, hold time, hunting guard). Safety guards may skip the
        # hold time; a price spike or a plain return to base may not.
        eval_now = now_ts if now_ts is not None else datetime.now(timezone.utc).timestamp()
        rules = resolve_rules(config)
        tz_gov = config.get("location", {}).get("time_zone")
        indoor_cfg = config.get("indoor", {}) or {}
        gov_status: Dict[str, Any] = {}
        gov_left_min: Dict[str, Any] = {}
        gov_waiting: Dict[str, Any] = {}
        gov_notes_sv: List[str] = []
        gov_notes_en: List[str] = []

        def _indoor_deficit(sys_idx: int) -> float:
            if not indoor_cfg.get("enabled"):
                return 0.0
            # Same indoor value the indoor control uses (averaged, and held by
            # the airing guard), so an open window never counts as a cold house.
            if indoor_res.get("draft_guard_active") and (
                sys_idx != 1 or indoor_res.get("draft_guard_frozen_s1") is not None
            ):
                return 0.0
            t_in = indoor_res.get(f"effective_indoor_temp_s{sys_idx}")
            if t_in is None:
                t_in = tel.get(f"indoor_temp_s{sys_idx}")
            if t_in is None:
                return 0.0
            return float(indoor_cfg.get(f"target_s{sys_idx}", indoor_cfg.get("target_s1", 21.0))) - float(t_in)

        def _guard_moves_target(sys_idx: int, raw: float, base: float, lo: float, hi: float, z_step: float) -> bool:
            """True only when the heater guard changes this system's rounded
            target AND that change is new since the last cycle. A guard that
            merely watches (rule E), or keeps the same adjustment for hours,
            does not let unrelated changes skip the hold time."""
            delta = 0.0
            if guard_changed:
                unguarded = _clamp(
                    base + pre_guard[sys_idx] + pre_guard["w"] + pre_guard["p"] + away_curve_adj + peak_curve_adj, lo, hi
                )
                delta = _round_step(raw, z_step) - _round_step(unguarded, z_step)
            prev = self._last_guard_delta.get(sys_idx, 0.0)
            self._last_guard_delta[sys_idx] = delta
            return abs(delta) > 1e-6 and abs(delta - prev) > 1e-6

        def _hysteresis(sys_idx: int, raw: float, base: float, indoor_off: float, lo: float, hi: float) -> float:
            z_step = _eff_step(sys_idx)
            if not has_auto_mod:
                return _round_step(raw, z_step)
            cur = tel.get(f"current_offset_s{sys_idx}")
            cur_f = float(cur) if cur is not None else None
            cand = _round_step(raw, z_step)
            heater_urgent = _guard_moves_target(sys_idx, raw, base, lo, hi, z_step)
            safety_guard = bool(heater_urgent or peak_shaving_active or price_res.get("indoor_floor_blocked"))
            cold_house = _indoor_deficit(sys_idx) >= 1.0 and cur_f is not None and cand > cur_f
            sig = {
                "price": round(p_off, 2),
                "weather": round(w_off, 2),
                "indoor": round(indoor_off, 2),
                "away": round(away_curve_adj, 2),
                "away_active": bool(away_state.get("effective_away_heating", False)),
                "peak": round(peak_curve_adj, 2),
                "solar": bool(solar_active),
                "base": round(base, 2),
                "guard": safety_guard or cold_house,
            }
            res = self.governor.decide(
                sys_idx, raw, base, cur_f, z_step, eval_now, rules, sig, safety_guard or cold_house, tz_gov
            )
            gov_status[f"s{sys_idx}"] = res["status"]
            gov_left_min[f"s{sys_idx}"] = res.get("left_min")
            gov_waiting[f"s{sys_idx}"] = res.get("waiting")
            if res.get("reason_sv"):
                gov_notes_sv.append(res["reason_sv"])
                gov_notes_en.append(res["reason_en"])
            return float(res["value"])

        sum_s1 = base_s1 + in_s1_off + w_off + p_off + away_curve_adj + peak_curve_adj
        limited_s1 = "min" if sum_s1 < min_off - 1e-6 else ("max" if sum_s1 > max_off + 1e-6 else "")
        raw_s1 = _clamp(sum_s1, min_off, max_off)
        final_s1 = _hysteresis(1, raw_s1, base_s1, in_s1_off, min_off, max_off)

        min_rel = float(saf.get("min_total_offset", -4.0))
        max_rel = float(saf.get("max_total_offset", 4.0))

        raw_s2 = _clamp(base_s2 + in_s2_off + w_off + p_off + away_curve_adj + peak_curve_adj, max(-10.0, base_s2 + min_rel), min(10.0, base_s2 + max_rel))
        final_s2 = _hysteresis(2, raw_s2, base_s2, in_s2_off, max(-10.0, base_s2 + min_rel), min(10.0, base_s2 + max_rel)) if systems >= 2 else None
        base_s3 = float(ps.get("base_offset_s3", 0.0))
        raw_s3 = _clamp(base_s3 + in_s3_off + w_off + p_off + away_curve_adj + peak_curve_adj, max(-10.0, base_s3 + min_rel), min(10.0, base_s3 + max_rel))
        final_s3 = _hysteresis(3, raw_s3, base_s3, in_s3_off, max(-10.0, base_s3 + min_rel), min(10.0, base_s3 + max_rel)) if systems >= 3 else None
        base_s4 = float(ps.get("base_offset_s4", 0.0))
        raw_s4 = _clamp(base_s4 + in_s4_off + w_off + p_off + away_curve_adj + peak_curve_adj, max(-10.0, base_s4 + min_rel), min(10.0, base_s4 + max_rel))
        final_s4 = _hysteresis(4, raw_s4, base_s4, in_s4_off, max(-10.0, base_s4 + min_rel), min(10.0, base_s4 + max_rel)) if systems >= 4 else None

        dm_override_final = (
            indoor_res.get("dm_override")
            if indoor_res.get("dm_override") is not None
            else price_res.get("dm_override")
        )
        heating_stopped = heating_stopped_by_outdoor
        # v1.9.22: the separate summer mode is gone. In the recommended
        # Auto operating mode the pump stops heating itself at its stop
        # temperature, and Allow heating (47371) only acted in Manual.
        if heating_stopped_by_outdoor and not guard_sv:
            guard_sv = f"Sommarstopp aktivt (Ute {float(outdoor):.1f}°C ≥ stoppgräns {stop_heat_c:.1f}°C)"
            guard_en = f"Summer heating stop active (Outdoor {float(outdoor):.1f}°C ≥ stop {stop_heat_c:.1f}°C)"

        alarm_paused = False
        if tel.get("alarm_active"):
            alarm_paused = True
            # P3-10 (documented, deliberate, v1.9.13): resetting the
            # offsets to base here is cosmetic only — SafetyValidator
            # blocks ALL writes while an alarm is active, so the pump
            # never receives this reset. The UI still shows the safe
            # base values during the alarm pause.
            final_s1 = base_s1
            if systems >= 2:
                final_s2 = base_s2
            if systems >= 3:
                final_s3 = base_s3
            if systems >= 4:
                final_s4 = base_s4
            dm_override_final = None
            atext = str(tel.get("alarm_text") or tel.get("alarm_code") or "Larm")
            aeid = str(tel.get("alarm_entity") or "").strip()
            detail = f"{atext}, {aeid}" if aeid else atext
            guard_sv = f"Säkerhetspaus p.g.a. Nibe-larm ({detail}) — automatisk styrning pausad"
            guard_en = f"Safety pause due to Nibe alarm ({detail}) — automatic writes paused"

        return {
            "auto_heating_enabled": has_auto_mod,
            "alarm_paused": alarm_paused,
            "base_offset_s1": base_s1,
            "base_offset_s2": base_s2,
            "base_offset_s3": base_s3,
            "base_offset_s4": base_s4,
            "raw_s1": round(raw_s1, 2),
            "effective_offset_step_s1": _eff_step(1),
            "offset_s1": final_s1,
            "offset_s2": final_s2,
            "offset_s3": final_s3,
            "offset_s4": final_s4,
            "heating_stopped": heating_stopped,
            "away_mode_active": away_any,
            "away_preheat_active": bool(away_state.get("preheat_active", False)),
            "heater_guard_active": guard_active,
            "heater_guard_indoor_blocked": indoor_guard_held,
            "heater_guard": heater_guard_info,
            "guard_rules": guard_rules,
            "away_curve_adj": round(away_curve_adj, 2),
            "peak_curve_adj": round(peak_curve_adj, 2),
            "peak_limit_kw": float(pr_cfg.get("peak_limit_kw", 6.0)),
            "price_applied": round(p_off, 2),
            "weather_applied": round(w_off, 2),
            "indoor_applied_s1": round(in_s1_off, 2),
            "limited": limited_s1,
            "systems": systems,
            "peak_shaving_active": peak_shaving_active,
            "solar_active": solar_active,
            "solar_hw_lift": solar_hw_lift,
            "curve_blocked_zones": [
                idx
                for idx in range(1, max(1, min(4, systems)) + 1)
                if room_sensor_controls_heating(
                    tel.get(f"room_sensor_use_s{idx}"),
                    tel.get(f"room_sensor_factor_s{idx}"),
                )
            ],
            "house_power_kw": house_kw,
            "pump_power_kw": pump_kw,
            "other_house_kw": round(max(0.0, float(house_kw) - float(pump_kw)), 2) if (house_kw is not None and pump_kw is not None) else None,
            "dm_override": dm_override_final,
            "governor_status": gov_status,
            "governor_left_min": gov_left_min.get("s1"),
            "governor_waiting": gov_waiting.get("s1"),
            "governor_note_sv": " • ".join(gov_notes_sv),
            "governor_note_en": " • ".join(gov_notes_en),
            "reason_sv": " • ".join(x for x in (guard_sv, " • ".join(gov_notes_sv)) if x),
            "reason_en": " • ".join(x for x in (guard_en, " • ".join(gov_notes_en)) if x),
        }
