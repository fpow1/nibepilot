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

import math
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from backend.engine.price_trading import classify_price_levels
from backend.engine.vv_ai import VvAiEngine, week_hour_index
from backend.entity_specs import resolve_mapping_profile
from backend.pump_models import model_supports_rmu40
from backend.tz_util import get_tzinfo, local_dt


HW_MODE_TO_CODE = {
    "blocked": 0,
    "economy": 1,
    "normal": 2,
    "luxury": 3,
}


def _round_step(value: float, step: float) -> float:
    if step <= 0:
        return round(value, 2)
    rounded = round(value / step) * step
    if abs(rounded) < 1e-9:
        return 0.0
    return round(rounded, 2)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _measured_degree_minutes(tel: Dict[str, Any]) -> Optional[float]:
    if not tel.get("degree_minutes_is_measured", True):
        return None
    val = tel.get("degree_minutes")
    return float(val) if val is not None else None


def parse_local_return_ts(raw_val: Any, tz_name: Optional[str] = None) -> Optional[float]:
    """Parse an ISO local datetime string (from `<input type='datetime-local'>`) into UTC epoch seconds."""
    text = str(raw_val or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=get_tzinfo(tz_name))
    return dt.timestamp()


def _coerce_room_factor(raw: Any) -> Optional[float]:
    """Room-sensor factor is 0–6. Some integrations publish the raw Modbus value (20 = 2.0)."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        value = float(raw)
    else:
        text = str(raw).strip().lower()
        if text in ("", "unknown", "unavailable", "none", "null"):
            return None
        try:
            value = float(text.replace(",", "."))
        except ValueError:
            return None
    if math.isnan(value) or math.isinf(value):
        return None
    if value > 6.0:
        value = value / 10.0
    return value


def _room_sensor_use_enabled(raw: Any) -> Optional[bool]:
    """True when the pump setting says the room sensor may control the zone."""
    if raw is None or isinstance(raw, bool):
        return True if raw else (False if raw is False else None)
    text = str(raw).strip().lower()
    if text in ("", "unknown", "unavailable", "none", "null"):
        return None
    try:
        value = float(text.replace(",", "."))
    except ValueError:
        value = None
    if value is not None:
        if value <= 0:
            return False
        if abs(value - 1.0) < 0.01:
            return True
        return None
    if any(word in text for word in ("värme", "varme", "heat")):
        return True
    if text in ("off", "från", "fran", "false", "no", "nej") or "cool" in text or "kyla" in text:
        return False
    if text in ("on", "true", "yes", "ja"):
        return True
    return None


def room_sensor_controls_heating(use_raw: Any, factor: Any) -> bool:
    """The pump's own room sensor will cancel an external curve offset on this zone.

    Use-room-sensor off wins even if a factor is stored. Factor 0 means the sensor
    is connected but does not move the supply temperature.
    """
    use_on = _room_sensor_use_enabled(use_raw)
    fac = _coerce_room_factor(factor)
    if use_on is False:
        return False
    if use_on is True:
        return True if fac is None else fac > 0.05
    return fac is not None and fac > 0.05


class ControlEngine:
    """Deterministic + rolling-memory controller for Nibe heat pumps."""

    def __init__(self, data_dir: Optional[str] = None, seed_demo: bool = False) -> None:
        self._hw_history: List[Tuple[float, float]] = []
        self._rh_history: List[Tuple[float, float]] = []
        self._indoor_history: Dict[int, List[Tuple[float, float]]] = {}
        self._humidity_boost_until: float = 0.0
        self._solar_active = False
        self._solar_above_since: Optional[float] = None
        self._solar_below_since: Optional[float] = None
        # P3-12 (review, v1.9.13): a ControlEngine without data_dir used
        # to share the VV-AI store /tmp/nibepilot_demo/vv_ai_profile.json
        # across processes/runs, so schema results could flip between
        # test runs depending on what an earlier run had learned. Give
        # such an engine its own fresh temp dir instead. Production is
        # unaffected: NibePilotApp always passes its data_dir, so the
        # real store still persists across restarts.
        self._owned_temp_data_dir: Optional[str] = None
        if data_dir is None:
            import tempfile

            self._owned_temp_data_dir = tempfile.mkdtemp(prefix="nibepilot_engine_")
            data_dir = self._owned_temp_data_dir
        self.vv_ai = VvAiEngine(data_dir=data_dir, seed_demo=seed_demo)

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

        prepared_slots = self._prepare_price_slots(config, price_slots)
        away_state = self._eval_away_state(config, telemetry, now)
        indoor_res = self._eval_indoor(config, telemetry, now, away_state=away_state)
        weather_res = self._eval_weather(config, telemetry, weather_forecast, now)
        price_res = self._eval_price(config, telemetry, prepared_slots, now)
        solar_res = self._eval_solar(config, telemetry, now)
        combined = self._combine_and_guard(
            config, telemetry, indoor_res, weather_res, price_res, now, solar_res, away_state=away_state
        )

        vv_ai_res = self.vv_ai.build_plan_and_evaluate(
            config.get("hotwater", {}), telemetry, prepared_slots, now
        )
        hotwater_res = self._eval_hotwater(
            config,
            telemetry,
            price_res,
            vv_ai_res,
            now,
            combined,
            away_state=away_state,
            prepared_slots=prepared_slots,
        )
        fan_res = self._eval_fan(config, telemetry, now)
        rmu40_res = self._eval_rmu40(config, telemetry)
        diagnostics = self._eval_diagnostics(config, telemetry)
        schedule = self._build_schedule(
            config, telemetry, weather_forecast, prepared_slots, indoor_res, vv_ai_res, now
        )

        reasons_sv: List[str] = []
        reasons_en: List[str] = []
        for part in (indoor_res, weather_res, price_res, solar_res, away_state, combined, hotwater_res, fan_res):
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
            "rmu40": rmu40_res,
            "diagnostics": diagnostics,
            "schedule": schedule,
            "summary_sv": " • ".join(reasons_sv) if reasons_sv else "Normal drift utan kurvjustering.",
            "summary_en": " • ".join(reasons_en) if reasons_en else "Normal operation without curve adjustment.",
        }

    # ------------------------------------------------------------------
    # Price slot preparation with NibePi trading levels (Heat & HW horizons)
    # ------------------------------------------------------------------
    def _prepare_price_slots(
        self, config: Dict[str, Any], price_slots: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        if not price_slots:
            return []
        cfg = config.get("price", {})
        extra_fee = float(cfg.get("extra_fee_sek_kwh", 0.0))
        vat_mult = 1.25 if cfg.get("include_vat", False) else 1.0
        min_spread = float(cfg.get("min_spread_sek", 0.25))
        heat_win = float(cfg.get("window_hours", 14))
        hw_win = float(cfg.get("window_hours_hw", 7))
        tz_name = config.get("location", {}).get("time_zone")

        grid_on = bool(cfg.get("grid_tariff_enabled", False))
        grid_high_fee = float(cfg.get("grid_high_fee_sek_kwh", 0.45))
        grid_start_h = int(cfg.get("grid_high_start_hour", 6))
        grid_end_h = int(cfg.get("grid_high_end_hour", 22))
        grid_wk_only = bool(cfg.get("grid_high_weekdays_only", True))

        enriched: List[Dict[str, Any]] = []
        for s in price_slots:
            raw_p = float(s.get("price", 0.0))
            grid_extra = 0.0
            if grid_on and grid_high_fee > 0:
                dt_l = local_dt(float(s.get("start_ts", 0)), tz_name)
                in_days = (not grid_wk_only) or (dt_l.weekday() < 5)
                in_hours = (
                    (grid_start_h <= dt_l.hour < grid_end_h)
                    if grid_start_h < grid_end_h
                    else (dt_l.hour >= grid_start_h or dt_l.hour < grid_end_h)
                )
                if in_days and in_hours:
                    grid_extra = grid_high_fee
            adj_p = round((raw_p + extra_fee + grid_extra) * vat_mult, 4)
            enriched.append({**s, "adj_price": adj_p, "grid_high_tariff": grid_extra > 0})

        heat_levels = classify_price_levels(enriched, window_hours=heat_win, min_spread_sek=min_spread)
        hw_levels = (
            classify_price_levels(enriched, window_hours=hw_win, min_spread_sek=min_spread)
            if abs(hw_win - heat_win) > 0.2
            else heat_levels
        )

        pricing_mode = str(cfg.get("pricing_mode", "trading")).lower()
        f_vcheap = float(cfg.get("fixed_very_cheap_sek", 0.30))
        f_cheap = float(cfg.get("fixed_cheap_sek", 0.70))
        f_exp = float(cfg.get("fixed_expensive_sek", 1.80))
        f_vexp = float(cfg.get("fixed_very_expensive_sek", 2.80))

        def _fixed_lvl(p_val: float) -> str:
            if p_val <= f_vcheap:
                return "VERY_CHEAP"
            if p_val <= f_cheap:
                return "CHEAP"
            if p_val >= f_vexp:
                return "VERY_EXPENSIVE"
            if p_val >= f_exp:
                return "EXPENSIVE"
            return "NORMAL"

        for idx, item in enumerate(enriched):
            hl = heat_levels[idx] if idx < len(heat_levels) else "NORMAL"
            wl = hw_levels[idx] if idx < len(hw_levels) else "NORMAL"
            ap = float(item["adj_price"])
            if pricing_mode == "fixed":
                fl = _fixed_lvl(ap)
                hl, wl = fl, fl
            elif pricing_mode == "hybrid":
                fl = _fixed_lvl(ap)
                if fl != "NORMAL":
                    hl, wl = fl, fl
            item["heat_level"] = hl
            item["hw_level"] = wl
        return enriched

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

        emitter = str(config.get("pump_profile", {}).get("emitter_type", "radiators")).lower()
        mass = str(config.get("house_profile", {}).get("thermal_mass", "normal")).lower()
        if emitter == "floor":
            hours_per_deg = 4.5 + (1.5 if mass == "heavy" else (-0.5 if mass == "light" else 0.0))
        elif emitter in ("combo", "both"):
            hours_per_deg = 3.0 + (1.0 if mass == "heavy" else (-0.5 if mass == "light" else 0.0))
        else:
            hours_per_deg = 2.0 + (0.75 if mass == "heavy" else (-0.4 if mass == "light" else 0.0))

        indoor_cfg = config.get("indoor", {})
        if indoor_cfg.get("enabled") and tel.get("indoor_temp_s1") is not None:
            deficit_c = max(0.5, float(indoor_cfg.get("target_s1", 21.0)) - float(tel["indoor_temp_s1"]))
        else:
            deficit_c = max(1.0, float(qm.get("away_curve_drop_k", 2.0)) * 0.8)

        outdoor = tel.get("outdoor_temp")
        if outdoor is not None and float(outdoor) <= -10.0:
            cold_mult = 1.45
        elif outdoor is not None and float(outdoor) <= -2.0:
            cold_mult = 1.25
        elif outdoor is not None and float(outdoor) <= 5.0:
            cold_mult = 1.10
        else:
            cold_mult = 1.0

        req_heat_h = round(_clamp(deficit_c * hours_per_deg * cold_mult + 1.0, 2.0, 36.0), 1)
        req_hw_h = 3.0
        hours_left: Optional[float] = None
        phase = "off"
        effective_away_heating = False
        effective_away_hw = False
        preheat_heating = False
        preheat_hw = False
        auto_ended = False
        reason_sv = ""
        reason_en = ""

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
                else:
                    preheat_heating = preheat_enabled and (hours_left <= req_heat_h)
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
            "preheat_start_ts": round(return_ts - req_heat_h * 3600.0, 1) if return_ts is not None else None,
            "effective_away_heating": effective_away_heating,
            "effective_away_hw": effective_away_hw,
            "auto_ended": auto_ended,
            "reason_sv": reason_sv,
            "reason_en": reason_en,
        }

    # ------------------------------------------------------------------
    # 1. Indoor temperature & Degree Minutes brake/reset
    # ------------------------------------------------------------------
    def _smooth_indoor(self, sys_idx: int, raw_val: Optional[float], now_ts: float, window_sec: float = 900.0) -> Optional[float]:
        """15-minute rolling average to prevent door-open drafts from causing On/Off short-cycling."""
        if raw_val is None:
            return None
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
            return {
                "enabled": False,
                "indoor_temp_s1": float(in_s1) if in_s1 is not None else None,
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
                "reason_sv": "",
                "reason_en": "",
            }

        deadband = float(cfg.get("deadband_c", 0.2))
        max_off = float(cfg.get("max_indoor_offset", 3.0))

        dm_cur = _measured_degree_minutes(tel)
        targets = {1: target_s1, 2: target_s2, 3: target_s3, 4: target_s4}
        offsets = {1: 0.0, 2: 0.0, 3: 0.0, 4: 0.0}
        notes_sv: List[str] = []
        notes_en: List[str] = []

        if away:
            notes_sv.append(f"Bortaläge aktivt (-{away_drop:.1f}°C)")
            notes_en.append(f"Away mode active (-{away_drop:.1f}°C)")

        now_val = now_ts if now_ts is not None else datetime.now(timezone.utc).timestamp()
        smoothed_in: Dict[int, Optional[float]] = {}
        for idx in range(1, systems + 1):
            raw_in = tel.get(f"indoor_temp_s{idx}")
            in_val = self._smooth_indoor(idx, raw_in, now_val)
            smoothed_in[idx] = in_val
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
        smooth_s1 = smoothed_in.get(1)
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

        return {
            "enabled": True,
            "indoor_temp_s1": float(in_s1) if in_s1 is not None else None,
            "target_s1": round(target_s1, 2),
            "target_s2": round(target_s2, 2),
            "target_s3": round(target_s3, 2),
            "target_s4": round(target_s4, 2),
            "deviation_pct": dev_pct,
            "offset_s1": round(offset_s1, 2),
            "offset_s2": round(offset_s2, 2),
            "offset_s3": round(offset_s3, 2),
            "offset_s4": round(offset_s4, 2),
            "dm_override": dm_override,
            "dm_action": dm_action,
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
        if not cfg.get("enabled", False) or not forecast:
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

        temp_comp = 0.0
        wind_comp = 0.0
        sun_comp = 0.0
        notes_sv: List[str] = []
        notes_en: List[str] = []

        if f_temp is not None and out_now is not None:
            temp_drop = float(out_now) - float(f_temp)
            temp_comp = temp_drop * nibe_curve_ratio
            if abs(temp_comp) >= 0.25:
                notes_sv.append(f"Prognos {float(f_temp):.1f}°C om {int(cfg.get('lookahead_hours', 6))}h ({temp_comp:+.1f})")
                notes_en.append(f"Forecast {float(f_temp):.1f}°C in {int(cfg.get('lookahead_hours', 6))}h ({temp_comp:+.1f})")

        # NibePi Wind Chill (`13.12 + 0.6215*T - 13.956*v^0.16 + 0.48669*T*v^0.16` from lib/weather.js line 86)
        ref_t = float(f_temp) if f_temp is not None else (float(out_now) if out_now is not None else 0.0)
        if (
            cfg.get("wind_enabled", False)
            and horizon_wind >= max(2.0, float(cfg.get("wind_threshold_ms", 5.0)))
            and ref_t <= float(cfg.get("wind_max_outdoor_c", 10.0))
        ):
            v_pow = math.pow(horizon_wind, 0.16)
            feel_t = 13.12 + (0.6215 * ref_t) - (13.956 * v_pow) + (0.48669 * ref_t * v_pow)
            chill_deg = max(0.0, ref_t - feel_t) * float(cfg.get("wind_factor", 1.0))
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
            "forecast_temp": round(float(f_temp), 1) if f_temp is not None else None,
            "forecast_wind": round(horizon_wind, 1),
            "forecast_solar_wm2": round(avg_solar, 0),
            "reason_sv": ", ".join(notes_sv),
            "reason_en": ", ".join(notes_en),
        }

    # ------------------------------------------------------------------
    # 3. Electricity price optimization (5 Trading Levels + 15m/60m)
    # ------------------------------------------------------------------
    def _heat_offset_for_level(self, cfg: Dict[str, Any], heat_level: str) -> float:
        max_boost = float(cfg.get("max_boost_offset", 2.0))
        max_cut = float(cfg.get("max_cut_offset", 2.5))
        if heat_level == "VERY_CHEAP":
            return max_boost
        if heat_level == "CHEAP":
            return round(max_boost * 0.55, 2)
        if heat_level == "EXPENSIVE":
            return -round(max_cut * 0.6, 2)
        if heat_level == "VERY_EXPENSIVE":
            return -max_cut
        return 0.0

    def _eval_price(
        self,
        config: Dict[str, Any],
        tel: Dict[str, Any],
        prepared_slots: List[Dict[str, Any]],
        now_ts: float,
    ) -> Dict[str, Any]:
        cfg = config.get("price", {})
        if not cfg.get("enabled", True) or not prepared_slots:
            return {
                "enabled": bool(cfg.get("enabled", True)),
                "offset": 0.0,
                "current_price": None,
                "avg_price": None,
                "min_price": None,
                "max_price": None,
                "spread": 0.0,
                "level": "normal",
                "heat_level": "NORMAL",
                "hw_level": "NORMAL",
                "is_cheapest_hw_slot": False,
                "is_peak_slot": False,
                "indoor_floor_blocked": False,
                "cold_damp_factor": 1.0,
                "dm_override": None,
                "reason_sv": "",
                "reason_en": "",
            }

        active = None
        for s in prepared_slots:
            st = float(s.get("start_ts", 0))
            et = float(s.get("end_ts", st + 3600))
            if st <= now_ts < et:
                active = s
                break
        if active is None:
            latest_end = max(float(s.get("end_ts", float(s.get("start_ts", 0)) + 3600)) for s in prepared_slots)
            earliest_start = min(float(s.get("start_ts", 0)) for s in prepared_slots)
            # If electricity prices are expired (>1h past last slot) or >24h in future, fall back to neutral 0.0
            if now_ts > latest_end + 3600.0 or now_ts < earliest_start - 86400.0:
                return {
                    "enabled": True,
                    "offset": 0.0,
                    "current_price": None,
                    "avg_price": None,
                    "min_price": None,
                    "max_price": None,
                    "spread": 0.0,
                    "level": "normal",
                    "heat_level": "NORMAL",
                    "hw_level": "NORMAL",
                    "is_cheapest_hw_slot": False,
                    "is_peak_slot": False,
                    "indoor_floor_blocked": False,
                    "cold_damp_factor": 1.0,
                    "dm_override": None,
                    "reason_sv": "Utgångna elpriser — återgår säkert till grundkurva (0.0)",
                    "reason_en": "Expired electricity prices — safely returning to base curve (0.0)",
                }
            active = min(prepared_slots, key=lambda s: abs(float(s.get("start_ts", 0)) - now_ts))

        all_p = [float(s["adj_price"]) for s in prepared_slots]
        cur_p = float(active["adj_price"])
        min_p = min(all_p)
        max_p = max(all_p)
        avg_p = sum(all_p) / len(all_p)
        spread = max_p - min_p
        min_spread = float(cfg.get("min_spread_sek", 0.25))

        heat_level = str(active.get("heat_level", "NORMAL"))
        hw_level = str(active.get("hw_level", "NORMAL"))
        offset = self._heat_offset_for_level(cfg, heat_level)

        ui_level_map = {
            "VERY_CHEAP": "cheap",
            "CHEAP": "cheap",
            "NORMAL": "normal",
            "EXPENSIVE": "expensive",
            "VERY_EXPENSIVE": "expensive",
        }
        level_sv_map = {
            "VERY_CHEAP": "Mycket lågt elpris",
            "CHEAP": "Lågt elpris",
            "NORMAL": "Normalt elpris",
            "EXPENSIVE": "Högt elpris",
            "VERY_EXPENSIVE": "Pristopp",
        }
        level_en_map = {
            "VERY_CHEAP": "Very cheap electricity",
            "CHEAP": "Cheap electricity",
            "NORMAL": "Normal electricity price",
            "EXPENSIVE": "Expensive electricity",
            "VERY_EXPENSIVE": "Price peak",
        }

        indoor_floor_blocked = False
        dm_override: Optional[float] = None
        extra_notes_sv: List[str] = []
        extra_notes_en: List[str] = []
        cold_damp_factor = 1.0

        pricing_mode = str(cfg.get("pricing_mode", "trading")).lower()
        if pricing_mode == "trading" and spread <= min_spread:
            offset = 0.0
            reason_sv = f"Elpris {cur_p:.2f} kr/kWh (låg spridning {spread:.2f} kr → neutral)"
            reason_en = f"Price {cur_p:.2f} SEK/kWh (low spread {spread:.2f} → neutral)"
            ui_level = "flat"
        else:
            # 1. NibePi indoor comfort floor guard during expensive electricity (lib/price.js lines 114 & 225)
            if cfg.get("min_indoor_guard_enabled", False) and heat_level in ("EXPENSIVE", "VERY_EXPENSIVE") and offset < 0:
                in_s1 = self._smooth_indoor(1, tel.get("indoor_temp_s1"), now_ts)
                target_s1 = float(config.get("indoor", {}).get("target_s1", 21.0))
                floor_c = target_s1 + float(cfg.get("min_indoor_offset_c", -0.5))
                if in_s1 is not None and float(in_s1) <= floor_c:
                    offset = 0.0
                    indoor_floor_blocked = True
                    extra_notes_sv.append(f"innetemp {float(in_s1):.1f}°C ≤ golv {floor_c:.1f}°C → spärrar prissänkning")
                    extra_notes_en.append(f"indoor {float(in_s1):.1f}°C ≤ floor {floor_c:.1f}°C → cut blocked")

            # P1-5 (v1.9.13): COP/outdoor weighting of price cuts. A heat
            # pump's COP falls as outdoor temperature falls, so a -2.5 K
            # price cut in deep cold buys little and can drive the house
            # into aux-heater territory before any guard reacts. Dampen
            # negative price offsets when it is cold: full cut above
            # -5 °C, 60 % at -10 °C, 20 % at -15 °C and below (so a
            # -2.5 K cut is at most -0.5 K in deep cold). Boosts (cheap
            # hours) are NOT damped — cheap heat is still useful heat.
            # The heater guard itself (heater_guard_enabled) stays
            # opt-in on purpose: its DM thresholds are pump-specific,
            # so silently enabling it could block legitimate heating;
            # the cold damping above applies always, guard or not.
            out_now = tel.get("outdoor_temp")
            if out_now is not None and offset < 0:
                out_f = float(out_now)
                # P3-8 (review): at exactly -5.0 °C the factor is 1.0
                # (no damping), so no note — only damp (and note it)
                # when the factor actually drops below 1.0.
                if out_f < -5.0:
                    cold_damp_factor = max(0.2, 1.0 - (-5.0 - out_f) * 0.08)
                    offset = round(offset * cold_damp_factor, 2)
                    extra_notes_sv.append(
                        f"kalldämpning ute {out_f:.0f}°C → prissänkning {offset:+.1f} K"
                    )
                    extra_notes_en.append(
                        f"cold damping outdoor {out_f:.0f}°C → price cut {offset:+.1f} K"
                    )

            # 2. NibePi fast-start degree minutes in cheap hours (lib/price.js lines 192-195 & 210-213)
            prio_l = str(tel.get("priority_mode", "")).strip().lower()
            hw_charging = "hot" in prio_l or "varm" in prio_l or prio_l == "20"
            if (
                cfg.get("fast_start_dm_enabled", False)
                and not hw_charging
                and heat_level in ("VERY_CHEAP", "CHEAP")
                and offset > 0
            ):
                dm_cur = _measured_degree_minutes(tel)
                raw_start = tel.get("dm_start_heating")
                fallback_dm_start = min(-10.0, float(config.get("indoor", {}).get("dm_slow_target", -60.0)))
                if raw_start is not None and -1000.0 <= float(raw_start) <= -10.0:
                    dm_start = float(raw_start)
                else:
                    dm_start = fallback_dm_start
                if dm_cur is not None and float(dm_cur) > 0.0 and float(dm_cur) > (dm_start + 25.0):
                    dm_override = dm_start + 25.0
                    extra_notes_sv.append(f"snabbstart GM → {dm_override:.0f}")
                    extra_notes_en.append(f"fast-start DM → {dm_override:.0f}")

            ui_level = ui_level_map.get(heat_level, "normal")
            act_sv = f" → kurva {offset:+.1f}" if offset != 0 else ""
            act_en = f" → curve {offset:+.1f}" if offset != 0 else ""
            reason_sv = f"{level_sv_map[heat_level]} {cur_p:.2f} kr/kWh (snitt {avg_p:.2f}{act_sv})"
            reason_en = f"{level_en_map[heat_level]} {cur_p:.2f} (avg {avg_p:.2f}{act_en})"
            if extra_notes_sv:
                reason_sv += " • " + ", ".join(extra_notes_sv)
                reason_en += " • " + ", ".join(extra_notes_en)

        return {
            "enabled": True,
            "offset": round(offset, 2),
            "current_price": round(cur_p, 3),
            "avg_price": round(avg_p, 3),
            "min_price": round(min_p, 3),
            "max_price": round(max_p, 3),
            "spread": round(spread, 3),
            "level": ui_level,
            "heat_level": heat_level,
            "hw_level": hw_level,
            "is_cheapest_hw_slot": hw_level in ("VERY_CHEAP", "CHEAP"),
            "is_peak_slot": hw_level in ("EXPENSIVE", "VERY_EXPENSIVE"),
            "indoor_floor_blocked": indoor_floor_blocked,
            "cold_damp_factor": round(cold_damp_factor, 2),
            "dm_override": dm_override,
            "reason_sv": reason_sv,
            "reason_en": reason_en,
        }

    # ------------------------------------------------------------------
    # 3b. Solar surplus from the grid meter (negative power = export)
    # ------------------------------------------------------------------
    def _eval_solar(self, config: Dict[str, Any], tel: Dict[str, Any], now_ts: float) -> Dict[str, Any]:
        """Latch export that stays above a threshold, so a passing cloud does not hunt the curve.

        The signal is the house meter, not the inverter. Positive house power is import.
        Negative house power is electricity leaving the building, which is the surplus.
        """
        cfg = config.get("solar") or {}
        enabled = bool(cfg.get("enabled", False))
        boost_k = max(0.0, float(cfg.get("boost_k", 1.0)))
        charge_hw = bool(cfg.get("charge_hotwater", True))
        if not enabled:
            self._solar_active = False
            self._solar_above_since = None
            self._solar_below_since = None
            return {
                "enabled": False,
                "active": False,
                "export_w": None,
                "phase": "off",
                "boost_k": boost_k,
                "charge_hotwater": charge_hw,
                "boost_applied": 0.0,
                "reason_sv": "",
                "reason_en": "",
            }

        start_w = max(100.0, float(cfg.get("start_w", 1000.0)))
        release_w = float(cfg.get("release_w", 300.0))
        if release_w >= start_w:
            release_w = round(start_w * 0.3, 0)
        release_w = max(0.0, release_w)
        hold_on = max(0.0, float(cfg.get("hold_on_min", 10))) * 60.0
        hold_off = max(0.0, float(cfg.get("hold_off_min", 10))) * 60.0

        house_kw = tel.get("house_power_kw")
        pump_kw = tel.get("pump_power_kw")
        if house_kw is None:
            export_w: Optional[float] = None
            sample_w = 0.0
        else:
            export_w = round(max(0.0, -float(house_kw) * 1000.0), 0)
            sample_w = export_w

        if self._solar_above_since is not None and now_ts < self._solar_above_since:
            self._solar_above_since = now_ts
        if self._solar_below_since is not None and now_ts < self._solar_below_since:
            self._solar_below_since = now_ts

        # Anti-ping-pong: once solar boost turns the heat pump on, pump_kw absorbs part of
        # the export. Stay latched if (-house_kw + pump_kw) covers start_w and grid import stays <= release_w.
        self_consumed_latch = False
        if self._solar_active and house_kw is not None and pump_kw is not None and float(pump_kw) >= 0.25:
            grid_import_w = max(0.0, float(house_kw) * 1000.0)
            solar_covered_w = max(0.0, (-float(house_kw) + float(pump_kw)) * 1000.0)
            if solar_covered_w >= start_w and grid_import_w <= release_w:
                self_consumed_latch = True

        if sample_w >= start_w:
            self._solar_below_since = None
            if self._solar_above_since is None:
                self._solar_above_since = now_ts
            if not self._solar_active and (now_ts - self._solar_above_since) >= hold_on:
                self._solar_active = True
        elif self._solar_active and (sample_w > release_w or self_consumed_latch):
            # Between release and start (or pump consuming its own solar share): stay latched.
            self._solar_above_since = None
            self._solar_below_since = None
        else:
            self._solar_above_since = None
            if self._solar_active:
                if self._solar_below_since is None:
                    self._solar_below_since = now_ts
                if (now_ts - self._solar_below_since) >= hold_off:
                    self._solar_active = False
                    self._solar_below_since = None
            else:
                self._solar_below_since = None

        if house_kw is None:
            phase = "releasing" if self._solar_active else "no_sensor"
        elif self._solar_active and (sample_w >= start_w or self_consumed_latch):
            phase = "active"
        elif self._solar_active:
            phase = "releasing"
        elif sample_w >= start_w:
            phase = "arming"
        else:
            phase = "idle"

        return {
            "enabled": True,
            "active": self._solar_active,
            "export_w": export_w,
            "pump_power_w": round(float(pump_kw) * 1000.0, 0) if pump_kw is not None else None,
            "phase": phase,
            "boost_k": boost_k,
            "charge_hotwater": charge_hw,
            "boost_applied": 0.0,
            "reason_sv": "",
            "reason_en": "",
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
        step = float(saf.get("offset_step", 1.0))

        if away_state is None:
            away_state = self._eval_away_state(
                config, tel, now_ts if now_ts is not None else datetime.now(timezone.utc).timestamp()
            )
        summer_mode = bool(qm.get("summer_mode_enabled", False))
        away_mode = bool(away_state.get("effective_away_heating", False))
        away_any = bool(away_state.get("active", False))
        preheat_heating = bool(away_state.get("preheat_heating", False))

        w_off = float(weather_res.get("offset", 0.0))
        p_off = float(price_res.get("offset", 0.0))
        guard_active = False
        guard_sv = ""
        guard_en = ""
        solar = solar_res if solar_res is not None else {}
        heater_blocks_solar = False

        # Check summer heating stop indicator (outdoor threshold OR manual Sommarläge)
        outdoor = tel.get("outdoor_temp")
        stop_heat_c = float(ps.get("stop_heating_outdoor_c", 17.0))
        heating_stopped_by_outdoor = outdoor is not None and float(outdoor) >= stop_heat_c

        if saf.get("heater_guard_enabled", False):
            dm = _measured_degree_minutes(tel)
            heater_kw = float(tel.get("heater_power") or 0.0)
            allow_below = float(saf.get("allow_heater_below_outdoor_c", -10.0))
            dm_floor = float(saf.get("heater_start_dm", -400.0)) + float(saf.get("heater_margin_dm", 90.0))
            block_drop = bool(saf.get("heater_guard_block_price_drop", True))
            no_drop_below = float(saf.get("heater_guard_no_drop_below_c", -5.0))

            not_extreme_cold = outdoor is None or float(outdoor) > allow_below
            near_heater = (dm is not None and float(dm) <= dm_floor) or heater_kw > 0.1
            too_cold_for_drop = outdoor is not None and float(outdoor) <= no_drop_below
            # Surplus electricity is still a poor reason to pull in the immersion heater.
            heater_blocks_solar = near_heater

            if not_extreme_cold and near_heater and (p_off > 0 or w_off > 0):
                guard_active = True
                p_off = min(0.0, p_off)
                w_off = min(0.0, w_off)
                guard_sv = f"Elpatronvakt aktiv (GM {float(dm) if dm is not None else 0:.0f} nära tillsatsgräns {dm_floor:.0f} → spärrar kurvhöjning)"
                guard_en = f"Heater guard active (DM {float(dm) if dm is not None else 0:.0f} near backup threshold {dm_floor:.0f} → boost blocked)"

            if block_drop and (near_heater or too_cold_for_drop) and p_off < 0:
                guard_active = True
                p_off = 0.0
                if too_cold_for_drop and not near_heater:
                    guard_sv = f"Elpatronvakt aktiv (ute {float(outdoor):.1f} °C ≤ {no_drop_below:.0f} °C → spärrar prissänkning för att undvika tillsats)"
                    guard_en = f"Heater guard active (outdoor {float(outdoor):.1f} °C ≤ {no_drop_below:.0f} °C → price drop blocked to avoid aux heater)"
                else:
                    guard_sv = f"Elpatronvakt aktiv (GM {float(dm) if dm is not None else 0:.0f} nära tillsatsgräns {dm_floor:.0f} → pausar prissänkning)"
                    guard_en = f"Heater guard active (DM {float(dm) if dm is not None else 0:.0f} near backup threshold {dm_floor:.0f} → price drop paused)"

        has_auto_mod = (
            bool(indoor_res.get("enabled"))
            or bool(weather_res.get("enabled"))
            or bool(price_res.get("enabled"))
        )
        away_curve_adj = 0.0
        if away_mode and not summer_mode and not bool(indoor_res.get("enabled")):
            away_drop_k = float(qm.get("away_curve_drop_k", 2.0))
            if away_drop_k > 0:
                away_curve_adj = -away_drop_k
                has_auto_mod = True
                if not guard_sv:
                    guard_sv = f"Bortaläge aktivt (−{away_drop_k:.1f} K)"
                    guard_en = f"Away mode active (−{away_drop_k:.1f} K)"
        elif preheat_heating and not summer_mode:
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
        if solar_active and not summer_mode and not away_mode:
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
        if pr_cfg.get("peak_shaving_enabled", False) and house_kw is not None and not summer_mode:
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

        raw_s1 = _clamp(base_s1 + float(indoor_res.get("offset_s1", 0.0)) + w_off + p_off + away_curve_adj + peak_curve_adj, min_off, max_off)
        cur_s1 = tel.get("current_offset_s1")
        # Apply tighter 0.55-step hysteresis only when automatic modulation is active,
        # and ALWAYS release immediately when raw_s1 returns to base_s1 (never get stuck at +/-1!)
        returning_to_base = abs(raw_s1 - base_s1) < 0.05
        if has_auto_mod and not returning_to_base and step >= 1.0 and cur_s1 is not None and abs(raw_s1 - float(cur_s1)) <= 0.55:
            final_s1 = _round_step(float(cur_s1), step)
        else:
            final_s1 = _round_step(raw_s1, step)

        min_rel = float(saf.get("min_total_offset", -4.0))
        max_rel = float(saf.get("max_total_offset", 4.0))
        # P2-12 (v1.9.13): the 0.55 K hysteresis used to apply to S1 only;
        # S2–S4 were rounded straight to the step and could jump ±4 K in
        # one cycle. Apply the same hysteresis per system, using that
        # system's current offset and its own return-to-base release.
        def _hysteresis(sys_idx: int, raw: float, base: float) -> float:
            cur = tel.get(f"current_offset_s{sys_idx}")
            if (
                has_auto_mod
                and abs(raw - base) >= 0.05
                and step >= 1.0
                and cur is not None
                and abs(raw - float(cur)) <= 0.55
            ):
                return _round_step(float(cur), step)
            return _round_step(raw, step)

        raw_s2 = _clamp(base_s2 + float(indoor_res.get("offset_s2", 0.0)) + w_off + p_off + away_curve_adj + peak_curve_adj, max(-10.0, base_s2 + min_rel), min(10.0, base_s2 + max_rel))
        final_s2 = _hysteresis(2, raw_s2, base_s2) if systems >= 2 else None
        base_s3 = float(ps.get("base_offset_s3", 0.0))
        raw_s3 = _clamp(base_s3 + float(indoor_res.get("offset_s3", 0.0)) + w_off + p_off + away_curve_adj + peak_curve_adj, max(-10.0, base_s3 + min_rel), min(10.0, base_s3 + max_rel))
        final_s3 = _hysteresis(3, raw_s3, base_s3) if systems >= 3 else None
        base_s4 = float(ps.get("base_offset_s4", 0.0))
        raw_s4 = _clamp(base_s4 + float(indoor_res.get("offset_s4", 0.0)) + w_off + p_off + away_curve_adj + peak_curve_adj, max(-10.0, base_s4 + min_rel), min(10.0, base_s4 + max_rel))
        final_s4 = _hysteresis(4, raw_s4, base_s4) if systems >= 4 else None

        dm_override_final = (
            indoor_res.get("dm_override")
            if indoor_res.get("dm_override") is not None
            else price_res.get("dm_override")
        )
        heating_stopped = heating_stopped_by_outdoor
        if summer_mode:
            heating_stopped = True
            # P3-11 (documented, deliberate, v1.9.13): dm_override 100 is
            # the intended summer value — it stops heating by pushing
            # degree minutes far above any start threshold.
            dm_override_final = 100.0
            final_s1 = _round_step(min_off, step) if has_auto_mod else base_s1
            guard_sv = "Sommarläge aktivt – Endast varmvatten (värme stoppad)"
            guard_en = "Summer mode active – Hot water only (heating stopped)"
        elif heating_stopped_by_outdoor and not guard_sv:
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
            "auto_heating_enabled": has_auto_mod or summer_mode,
            "alarm_paused": alarm_paused,
            "base_offset_s1": base_s1,
            "base_offset_s2": base_s2,
            "base_offset_s3": base_s3,
            "base_offset_s4": base_s4,
            "raw_s1": round(raw_s1, 2),
            "offset_s1": final_s1,
            "offset_s2": final_s2,
            "offset_s3": final_s3,
            "offset_s4": final_s4,
            "heating_stopped": heating_stopped,
            "summer_mode_active": summer_mode,
            "away_mode_active": away_any,
            "away_preheat_active": bool(away_state.get("preheat_active", False)),
            "allow_heating": not summer_mode,
            "heater_guard_active": guard_active,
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
            "reason_sv": guard_sv,
            "reason_en": guard_en,
        }

    # ------------------------------------------------------------------
    # 5. Smart Hot Water (VV-AI 168h OR 5-Level Price Modes + Shower Auto-Lux)
    # ------------------------------------------------------------------
    def _hw_mode_from_price_level(self, hw_cfg: Dict[str, Any], hw_level: str) -> str:
        mapping = {
            "VERY_CHEAP": str(hw_cfg.get("hw_mode_very_cheap", "luxury")),
            "CHEAP": str(hw_cfg.get("hw_mode_cheap", "normal")),
            "NORMAL": str(hw_cfg.get("hw_mode_normal", "normal")),
            "EXPENSIVE": str(hw_cfg.get("hw_mode_expensive", "economy")),
            "VERY_EXPENSIVE": str(hw_cfg.get("hw_mode_very_expensive", "blocked")),
        }
        return mapping.get(hw_level, "normal")

    def _eval_hotwater(
        self,
        config: Dict[str, Any],
        tel: Dict[str, Any],
        price_res: Dict[str, Any],
        vv_ai_res: Dict[str, Any],
        now_ts: float,
        combined_res: Optional[Dict[str, Any]] = None,
        away_state: Optional[Dict[str, Any]] = None,
        prepared_slots: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        cfg = config.get("hotwater", {})
        if not cfg.get("enabled", True):
            return {
                "enabled": False,
                "strategy": cfg.get("strategy", "vv_ai"),
                "demand_mode": "normal",
                "mode_code": 2,
                "trigger_temp_lux": False,
                "block_hw": False,
                "target_temp_c": None,
                "reason_sv": "",
                "reason_en": "",
            }

        hw_top = tel.get("hotwater_top")
        hw_chg = tel.get("hotwater_charging")
        hw_temp = hw_top if hw_top is not None else hw_chg

        window_sec = max(2, int(cfg.get("shower_window_min", 10))) * 60
        if hw_temp is not None:
            self._hw_history.append((now_ts, float(hw_temp)))
            self._hw_history = [(t, v) for (t, v) in self._hw_history if now_ts - t <= max(window_sec, 1800)]

        strategy = str(cfg.get("strategy", "vv_ai"))
        demand_mode = "normal"
        temp_lux = False
        block_hw = False
        target_temp_c: Optional[float] = None
        reason_sv = ""
        reason_en = ""

        # 1. Immediate Shower Auto-Luxury / Emergency low-temp trigger (overrides everything)
        if cfg.get("auto_luxury_enabled", True) and hw_temp is not None:
            cur_hw = float(hw_temp)
            recent = [v for (t, v) in self._hw_history if now_ts - t <= window_sec]
            drop = (max(recent) - cur_hw) if recent else 0.0
            if drop >= float(cfg.get("shower_drop_c", 6.0)):
                temp_lux = True
                demand_mode = "luxury"
                reason_sv = f"VV Auto-Lyx aktiverad (snabbt tapp -{drop:.1f}°C)"
                reason_en = f"HW Auto-Luxury triggered (rapid drop -{drop:.1f}°C)"
            elif cur_hw <= float(cfg.get("emergency_lux_below_c", 38.0)):
                temp_lux = True
                demand_mode = "luxury"
                reason_sv = f"VV Auto-Lyx (låg temp {cur_hw:.1f}°C)"
                reason_en = f"HW Auto-Luxury (low temp {cur_hw:.1f}°C)"

        # 2. VV-AI 168h Learning + Pre-Peak Price Strategy
        if not temp_lux and strategy == "vv_ai":
            fallback_hw_level: Optional[str] = None
            if (
                not vv_ai_res.get("has_learned_plan", True)
                and not vv_ai_res.get("want_heat", False)
                and bool(cfg.get("vv_ai_use_price", True))
            ):
                if price_res.get("current_price") is not None:
                    fallback_hw_level = str(price_res.get("hw_level", "NORMAL"))
                elif prepared_slots:
                    active_slot = None
                    for s in prepared_slots:
                        st = float(s.get("start_ts", 0))
                        et = float(s.get("end_ts", st + 3600))
                        if st <= now_ts < et:
                            active_slot = s
                            break
                    if active_slot is None:
                        latest_end = max(
                            float(s.get("end_ts", float(s.get("start_ts", 0)) + 3600))
                            for s in prepared_slots
                        )
                        earliest_start = min(float(s.get("start_ts", 0)) for s in prepared_slots)
                        if now_ts <= latest_end + 3600.0 and now_ts >= earliest_start - 86400.0:
                            active_slot = min(
                                prepared_slots,
                                key=lambda s: abs(float(s.get("start_ts", 0)) - now_ts),
                            )
                    if active_slot is not None:
                        fallback_hw_level = str(active_slot.get("hw_level", "NORMAL"))

            if fallback_hw_level is not None:
                hw_level = fallback_hw_level
                chosen = self._hw_mode_from_price_level(cfg, hw_level)
                min_comfort = float(cfg.get("min_comfort_temp_c", 42.0))
                if chosen in ("blocked", "economy") and hw_temp is not None and float(hw_temp) < min_comfort:
                    demand_mode = "normal"
                    block_hw = False
                    temp_lux = False
                    reason_sv = f"VV-AI saknar profil – komfortvakt behåller Normal ({float(hw_temp):.1f}°C < {min_comfort:.0f}°C)"
                    reason_en = f"VV-AI unlearned weekday – comfort guard keeps Normal ({float(hw_temp):.1f}°C < {min_comfort:.0f}°C)"
                else:
                    demand_mode = chosen
                    block_hw = chosen == "blocked"
                    temp_lux = False
                    sv_names = {"blocked": "Stopp/Blockerad", "economy": "Ekonomi", "normal": "Normal", "luxury": "Lyx"}
                    reason_sv = f"VV-AI saknar profil för dagen – prisstyrd fallback: {sv_names.get(chosen, chosen)} ({hw_level})"
                    reason_en = f"VV-AI unlearned weekday – price-aware fallback: {chosen.capitalize()} ({hw_level})"
            else:
                demand_mode = vv_ai_res.get("demand_mode", "blocked")
                temp_lux = bool(vv_ai_res.get("want_heat", False))
                block_hw = demand_mode == "blocked" and not temp_lux
                target_temp_c = vv_ai_res.get("target_temp_c")
                reason_sv = vv_ai_res.get("reason_sv", "")
                reason_en = vv_ai_res.get("reason_en", "")

        # 3. NibePi 5-Level Electricity Price Mode Strategy (Economy / Normal / Luxury / Blocked)
        elif not temp_lux:
            hw_level = str(price_res.get("hw_level", "NORMAL"))
            chosen = self._hw_mode_from_price_level(cfg, hw_level)
            min_comfort = float(cfg.get("min_comfort_temp_c", 42.0))

            if chosen in ("blocked", "economy") and hw_temp is not None and float(hw_temp) < min_comfort:
                demand_mode = "normal"
                reason_sv = f"VV Komfortvakt behåller Normal ({float(hw_temp):.1f}°C < {min_comfort:.0f}°C)"
                reason_en = f"HW Comfort guard keeps Normal ({float(hw_temp):.1f}°C < {min_comfort:.0f}°C)"
            else:
                demand_mode = chosen
                block_hw = chosen == "blocked"
                temp_lux = chosen == "luxury"
                sv_names = {"blocked": "Stopp/Blockerad", "economy": "Ekonomi", "normal": "Normal", "luxury": "Lyx"}
                reason_sv = f"VV Prisläge: {sv_names.get(demand_mode, demand_mode)} ({hw_level})"
                reason_en = f"HW Price mode: {demand_mode.capitalize()} ({hw_level})"

        # One comfort step on confirmed export. Temporary lux stays untouched, so the
        # immersion heater is not pulsed. Away mode and peak shaving below still win.
        if combined_res and combined_res.get("solar_hw_lift") and not temp_lux:
            lifted = {"blocked": "economy", "economy": "normal", "normal": "luxury"}.get(demand_mode)
            if lifted and lifted != demand_mode:
                demand_mode = lifted
                block_hw = False
                sv_names = {"blocked": "Stopp/Blockerad", "economy": "Ekonomi", "normal": "Normal", "luxury": "Lyx"}
                reason_sv = f"VV solöverskott: {sv_names.get(demand_mode, demand_mode)}"
                reason_en = f"HW solar surplus: {demand_mode.capitalize()}"

        # Away mode HW cap (respects min_comfort_temp_c guard if tank gets cold and stops during return preheat)
        qm = config.get("quick_modes", {})
        if away_state is None:
            away_state = self._eval_away_state(config, tel, now_ts)
        away_active = bool(away_state.get("effective_away_hw", False))
        away_hw = str(qm.get("away_hw_mode", "economy"))
        min_comfort = float(cfg.get("min_comfort_temp_c", 42.0))
        if away_active and not temp_lux and away_hw in ("economy", "blocked"):
            below_comfort = hw_temp is not None and float(hw_temp) < min_comfort
            if not below_comfort:
                if away_hw == "blocked":
                    demand_mode = "blocked"
                    block_hw = True
                    temp_lux = False
                    reason_sv = "VV Bortaläge: Stopp/Blockerad"
                    reason_en = "HW Away mode: Blocked"
                elif away_hw == "economy" and demand_mode in ("normal", "luxury"):
                    demand_mode = "economy"
                    block_hw = False
                    temp_lux = False
                    reason_sv = "VV Bortaläge: Ekonomi"
                    reason_en = "HW Away mode: Economy"

        # Peak Shaving HW pause (unless tank is in emergency low-temp)
        if (
            combined_res
            and combined_res.get("peak_shaving_active")
            and bool(config.get("price", {}).get("peak_pause_hw", True))
            and not (hw_temp is not None and float(hw_temp) <= float(cfg.get("emergency_lux_below_c", 38.0)))
        ):
            demand_mode = "blocked"
            block_hw = True
            temp_lux = False
            reason_sv = "⚡ VV pausat av Effektvakt"
            reason_en = "⚡ HW paused by Peak Shaving"

        return {
            "enabled": True,
            "strategy": strategy,
            "demand_mode": demand_mode,
            "mode_code": HW_MODE_TO_CODE.get(demand_mode, 2),
            "trigger_temp_lux": temp_lux,
            "block_hw": block_hw,
            "target_temp_c": target_temp_c,
            "reason_sv": reason_sv,
            "reason_en": reason_en,
        }

    # ------------------------------------------------------------------
    # 6. Exhaust Air / FLM Fan control
    # ------------------------------------------------------------------
    def _eval_fan(self, config: Dict[str, Any], tel: Dict[str, Any], now_ts: float) -> Dict[str, Any]:
        profile = config.get("pump_profile", {})
        has_vent = profile.get("pump_type") == "exhaust" or bool(profile.get("has_flm", False))
        cfg = config.get("fan", {})

        if not has_vent or not cfg.get("enabled", True):
            return {
                "applicable": has_vent,
                "enabled": bool(cfg.get("enabled", True)) and has_vent,
                "target_speed": cfg.get("normal_speed", "normal"),
                "reason_sv": "",
                "reason_en": "",
            }

        unverified_keys = set(tel.get("_unverified_entity_keys") or ())
        if "fan_speed_mode" in unverified_keys:
            return {
                "applicable": True,
                "enabled": False,
                "target_speed": cfg.get("normal_speed", "normal"),
                "reason_sv": "Fläktstyrning inaktiverad: overifierad entitet för vald anslutningsprofil.",
                "reason_en": "Fan control disabled: entity unverified for selected connection profile.",
            }

        co2 = tel.get("co2_ppm")
        rh = tel.get("humidity_rh")
        cpr = tel.get("compressor_freq")
        outdoor = tel.get("outdoor_temp")

        if rh is not None:
            self._rh_history.append((now_ts, float(rh)))
            self._rh_history = [(t, v) for (t, v) in self._rh_history if now_ts - t <= 900]

        speed = str(cfg.get("normal_speed", "normal"))
        reason_sv = ""
        reason_en = ""

        if cfg.get("humidity_enabled", True) and rh is not None:
            rh_val = float(rh)
            rh_min_recent = min((v for _, v in self._rh_history), default=rh_val)
            rh_spike = rh_val - rh_min_recent
            if rh_val >= float(cfg.get("humidity_high_rh", 68)) or rh_spike >= float(cfg.get("humidity_spike_rh", 8.0)):
                self._humidity_boost_until = now_ts + float(cfg.get("humidity_hold_min", 20)) * 60

            if now_ts < self._humidity_boost_until:
                speed = "speed_4"
                reason_sv = f"Fläkt Boost (fukt {rh_val:.0f}% RH)"
                reason_en = f"Fan Boost (humidity {rh_val:.0f}% RH)"

        if speed == cfg.get("normal_speed", "normal") and cfg.get("co2_enabled", True) and co2 is not None:
            co2_val = float(co2)
            if co2_val >= float(cfg.get("co2_high_ppm", 1100)):
                speed = "speed_4"
                reason_sv = f"Fläkt Hög (CO₂ {co2_val:.0f} ppm)"
                reason_en = f"Fan High (CO₂ {co2_val:.0f} ppm)"
            elif co2_val >= float(cfg.get("co2_med_ppm", 800)):
                speed = "speed_3"
                reason_sv = f"Fläkt Förhöjd (CO₂ {co2_val:.0f} ppm)"
                reason_en = f"Fan Elevated (CO₂ {co2_val:.0f} ppm)"

        if (
            speed == cfg.get("normal_speed", "normal")
            and cfg.get("low_cpr_enabled", True)
            and profile.get("compressor_type") == "inverter"
        ):
            if (
                cpr is not None
                and outdoor is not None
                and float(cpr) < float(cfg.get("low_cpr_freq_hz", 35.0))
                and float(outdoor) <= float(cfg.get("cold_outdoor_limit_c", -5.0))
            ):
                speed = "speed_1"
                reason_sv = f"Fläkt Låg (utetemp {float(outdoor):.1f}°C & låg kompressorfart)"
                reason_en = f"Fan Low (outdoor {float(outdoor):.1f}°C & low compressor speed)"

        return {
            "applicable": True,
            "enabled": True,
            "target_speed": speed,
            "reason_sv": reason_sv,
            "reason_en": reason_en,
        }

    # ------------------------------------------------------------------
    # 6b. Virtual RMU-40 Room Sensor Mirror (Optional)
    # ------------------------------------------------------------------
    def _eval_rmu40(self, config: Dict[str, Any], tel: Dict[str, Any]) -> Dict[str, Any]:
        rmu = config.get("rmu40", {})
        profile = config.get("pump_profile", {})
        systems = max(1, min(4, int(profile.get("climate_systems", 1))))
        supported = model_supports_rmu40(profile)
        enabled = bool(rmu.get("enabled", False)) and supported
        out: Dict[str, Any] = {
            "enabled": enabled,
            "supported": supported,
            "mode": str(rmu.get("mode", "ha_register")),
            "systems": systems,
        }
        unverified_keys = set(tel.get("_unverified_entity_keys") or ())
        mode_str = str(rmu.get("mode", "ha_register"))
        for idx in (1, 2, 3, 4):
            key_blocked = mode_str != "nibegw_udp" and f"rmu40_sensor_s{idx}" in unverified_keys
            s_en = enabled and (idx <= systems) and bool(rmu.get(f"s{idx}_enabled", False)) and not key_blocked
            t_val = tel.get(f"indoor_temp_s{idx}")
            out[f"s{idx}_enabled"] = s_en
            out[f"s{idx}_temp"] = round(float(t_val), 1) if t_val is not None else None
            out[f"s{idx}_status"] = (
                "unverified"
                if key_blocked
                else (("ok" if t_val is not None else "missing") if s_en else "off")
            )
        return out

    # ------------------------------------------------------------------
    # 7. Delta-T & Health diagnostics
    # ------------------------------------------------------------------
    def _eval_diagnostics(self, config: Dict[str, Any], tel: Dict[str, Any]) -> Dict[str, Any]:
        saf = config.get("safety", {})
        pump_type = config.get("pump_profile", {}).get("pump_type", "ground")

        sup = tel.get("supply_temp_s1")
        ret = tel.get("return_temp")
        br_in = tel.get("brine_in")
        br_out = tel.get("brine_out")
        exh = tel.get("exhaust_temp")
        ext = tel.get("extract_temp")
        cpr_hz = float(tel.get("compressor_freq") or 0.0)
        is_running = bool(tel.get("compressor_running")) or cpr_hz > 15.0

        vb_dt = round(float(sup) - float(ret), 1) if (sup is not None and ret is not None) else None
        kb_dt = round(float(br_in) - float(br_out), 1) if (br_in is not None and br_out is not None) else None
        br_in_2 = tel.get("brine_in_2")
        br_out_2 = tel.get("brine_out_2")
        kb_dt_2 = round(float(br_in_2) - float(br_out_2), 1) if (br_in_2 is not None and br_out_2 is not None) else None
        air_dt = round(float(exh) - float(ext), 1) if (exh is not None and ext is not None) else None

        alerts: List[Dict[str, str]] = []
        blocked_zones = [
            idx
            for idx in range(1, max(1, min(4, int(config.get("pump_profile", {}).get("climate_systems", 1)))) + 1)
            if room_sensor_controls_heating(
                tel.get(f"room_sensor_use_s{idx}"),
                tel.get(f"room_sensor_factor_s{idx}"),
            )
        ]
        if blocked_zones:
            zones = ", ".join(f"S{idx}" for idx in blocked_zones)
            alerts.append({
                "level": "warning",
                "sv": f"Rumsgivaren styr {zones}. Kurvjusteringen skrivs inte dit, för pumpen tar tillbaka den.",
                "en": f"The room sensor controls {zones}. The curve offset is not written there, because the pump cancels it.",
            })

        if tel.get("alarm_unknown"):
            alerts.append({
                "level": "warning",
                "sv": "Larmstatus är okänd. Skrivningar är pausade tills larmgivaren svarar.",
                "en": "Alarm status is unknown. Writes are paused until the alarm sensor responds.",
            })

        if tel.get("alarm_active"):
            atext = str(tel.get("alarm_text") or tel.get("alarm_code") or "Aktivt larm")
            aeid = str(tel.get("alarm_entity") or "").strip()
            asrc = f" ({aeid})" if aeid else ""
            alerts.append({
                "level": "danger",
                "sv": f"🚨 AKTIVT NIBE-LARM{asrc}: {atext} — Kontrollera värmepumpen omgående!",
                "en": f"🚨 ACTIVE NIBE ALARM{asrc}: {atext} — Check the heat pump immediately!",
            })
        elif tel.get("alarm_acknowledged"):
            atext = str(tel.get("acknowledged_alarm_text") or tel.get("acknowledged_alarm_code") or "Larm")
            aeid = str(tel.get("alarm_entity") or "").strip()
            asrc = f" ({aeid})" if aeid else ""
            alerts.append({
                "level": "info",
                "sv": f"ℹ️ Nibe-larm kvitterat{asrc}: {atext} — styrningen fortsätter. Nya larmkoder pausar fortfarande driften.",
                "en": f"ℹ️ Nibe alarm acknowledged{asrc}: {atext} — control continues. Any new alarm code will still pause writes.",
            })
        ha_err = tel.get("_ha_error")
        if ha_err:
            alerts.append({
                "level": "warning",
                "sv": f"Home Assistant API-varning: {ha_err}",
                "en": f"Home Assistant API warning: {ha_err}",
            })
        missing = tel.get("_missing_entities") or []
        if missing:
            sample = ", ".join(str(m) for m in missing[:3])
            alerts.append({
                "level": "warning",
                "sv": f"Saknade eller otillgängliga HA-entiteter ({len(missing)} st): {sample}",
                "en": f"Missing or unavailable HA entities ({len(missing)}): {sample}",
            })
        stale = tel.get("_stale_entities") or []
        if stale:
            sample_st = ", ".join(str(s) for s in stale[:3])
            alerts.append({
                "level": "warning",
                "sv": f"Fryst/gammal givare upptäckt ({len(stale)} st): {sample_st} — modulen återgår säkert till 0.0.",
                "en": f"Stale/frozen sensor detected ({len(stale)}): {sample_st} — module safely reverted to 0.0.",
            })
        bad_rg = tel.get("_misconfigured_room_guard_entities") or []
        if bad_rg:
            sample_rg = ", ".join(str(x) for x in bad_rg[:3])
            alerts.append({
                "level": "warning",
                "sv": f"Rumsgivare ({sample_rg}) ligger i fältet för Nibe-register 47394/47402 och ignoreras automatiskt. Rensa fältet under System & Entiteter.",
                "en": f"Temperature sensor ({sample_rg}) is mapped to Nibe room-sensor setting 47394/47402 and is ignored. Clear that field under System & Entities.",
            })
        bad_ents = tel.get("_misconfigured_entities") or []
        if bad_ents:
            sample_be = ", ".join(str(x) for x in bad_ents[:3])
            alerts.append({
                "level": "warning",
                "sv": f"Felaktig eller overifierad entitetsmappning ignoreras ({len(bad_ents)} st): {sample_be}",
                "en": f"Invalid or incompatible entity mapping ignored ({len(bad_ents)}): {sample_be}",
            })
        mp = resolve_mapping_profile(config)
        if not mp.get("verified") or tel.get("_profile_unverified"):
            reason = str(mp.get("reason") or "unknown")
            if reason == "unknown_pump_series":
                alerts.append({
                    "level": "warning",
                    "sv": "Pumpserien är okänd för vald lokal anslutningsprofil (välj F- eller S-serie eller konkret modell) — mappningar är overifierade och pumpstyrning/skrivningar är inaktiverade.",
                    "en": "Pump series is unknown for the selected local connection profile (select F- or S-series or a concrete model) — mappings are unverified and pump writes are safely disabled.",
                })
            else:
                alerts.append({
                    "level": "warning",
                    "sv": f"Anslutningsprofilen är okänd eller passar inte vald pumpserie ({reason}) — mappningar är overifierade och pumpstyrning/skrivningar är inaktiverade.",
                    "en": f"Connection profile is unknown or incompatible with the selected pump series ({reason}) — mappings are unverified and pump writes are safely disabled.",
                })
        unverified = tel.get("_unverified_entities") or []
        if unverified and mp.get("verified"):
            sample_uv = ", ".join(str(x) for x in unverified[:3])
            alerts.append({
                "level": "warning",
                "sv": f"Entitetsmappning passar inte vald anslutningsprofil och inaktiveras ({len(unverified)} st): {sample_uv}",
                "en": f"Entity mapping does not fit the selected connection profile and is disabled ({len(unverified)}): {sample_uv}",
            })
        cfg_warns = tel.get("_config_warnings") or []
        if cfg_warns:
            sample_cw = "; ".join(str(w) for w in cfg_warns[:2])
            alerts.append({
                "level": "warning",
                "sv": f"Konfigurationsvarning vid inläsning ({len(cfg_warns)} st): {sample_cw}",
                "en": f"Configuration warning on load ({len(cfg_warns)}): {sample_cw}",
            })

        if is_running and vb_dt is not None:
            if vb_dt > float(saf.get("vb_dt_warn_high", 10.0)):
                alerts.append({
                    "level": "warning",
                    "sv": f"Högt ΔT värmebärare just nu ({vb_dt:.1f} K, ögonblicksvärde) – kontrollera GP1 cirkulationsflöde/smutsfilter om det kvarstår efter uppstart.",
                    "en": f"High heating medium ΔT right now ({vb_dt:.1f} K, live snapshot) – check GP1 circulation flow/strainer if it persists past startup.",
                })
            elif vb_dt < float(saf.get("vb_dt_warn_low", 2.5)):
                alerts.append({
                    "level": "info",
                    "sv": f"Lågt ΔT värmebärare just nu ({vb_dt:.1f} K, ögonblicksvärde).",
                    "en": f"Low heating medium ΔT right now ({vb_dt:.1f} K, live snapshot).",
                })

        if pump_type == "ground" and is_running and kb_dt is not None:
            if kb_dt > float(saf.get("kb_dt_warn_high", 5.5)):
                alerts.append({
                    "level": "warning",
                    "sv": f"Högt ΔT köldbärare just nu ({kb_dt:.1f} K, ögonblicksvärde) – kontrollera GP2 KB-pumphastighet/kollektorflöde om det kvarstår.",
                    "en": f"High brine ΔT right now ({kb_dt:.1f} K, live snapshot) – check GP2 brine pump speed/collector flow if it persists.",
                })

        return {
            "vb_delta_t": vb_dt,
            "kb_delta_t": kb_dt,
            "kb_delta_t_2": kb_dt_2,
            "air_delta_t": air_dt,
            "alerts": alerts,
        }

    # ------------------------------------------------------------------
    # 8. Forward 36h schedule with BOTH Heat Curve AND Hot Water Modes!
    # ------------------------------------------------------------------
    def _build_schedule(
        self,
        config: Dict[str, Any],
        tel: Dict[str, Any],
        forecast: List[Dict[str, Any]],
        prepared_slots: List[Dict[str, Any]],
        indoor_res: Dict[str, Any],
        vv_ai_res: Dict[str, Any],
        now_ts: float,
    ) -> List[Dict[str, Any]]:
        saf = config.get("safety", {})
        ps = config.get("pump_settings", {})
        hw_cfg = config.get("hotwater", {})
        p_cfg = config.get("price", {})
        base_s1 = float(ps.get("base_offset_s1", 0.0))
        min_off = max(-10.0, base_s1 + float(saf.get("min_total_offset", -4.0)))
        max_off = min(10.0, base_s1 + float(saf.get("max_total_offset", 4.0)))
        step = float(saf.get("offset_step", 1.0))
        in_off = float(indoor_res.get("offset_s1", 0.0))
        strategy = str(hw_cfg.get("strategy", "vv_ai"))

        mode_plan_168 = vv_ai_res.get("mode_plan_168", [0] * 168)
        temp_plan_168 = vv_ai_res.get("temp_plan_168", [0.0] * 168)
        cheap_mask_168 = vv_ai_res.get("cheap_mask_168", [False] * 168)
        profile_168 = vv_ai_res.get("profile_168", [0.0] * 168)
        day_has_plan_7 = vv_ai_res.get("day_has_plan_7")
        has_learned_vv_plan = bool(vv_ai_res.get("has_learned_plan", True))
        use_vv_price = bool(hw_cfg.get("vv_ai_use_price", True))

        has_real_prices = bool(prepared_slots)
        future_slots = [
            s
            for s in prepared_slots
            if float(s.get("end_ts", 0)) >= now_ts - 3600
            and float(s.get("start_ts", 0)) < now_ts + 36 * 3600
        ][:160]
        if not future_slots and forecast:
            future_slots = [
                {
                    "start_ts": p["ts"],
                    "end_ts": float(p["ts"]) + 3600,
                    "adj_price": 0.85,
                    # P3-12 (v1.9.13): fabricated fallback price — flag it
                    # so the frontend can mark the hour as price-unknown
                    # instead of planning on an invented 0.85 kr/kWh.
                    "price_unknown": True,
                    "heat_level": "NORMAL",
                    "hw_level": "NORMAL",
                }
                for p in forecast[:37]
            ]

        code_to_name = {0: "blocked", 1: "economy", 2: "normal", 3: "luxury"}
        stop_lookup = {
            1: float(hw_cfg.get("stop_temp_eco_c", 48.0)),
            2: float(hw_cfg.get("stop_temp_normal_c", 52.0)),
            3: float(hw_cfg.get("stop_temp_lux_c", 58.0)),
        }
        timeline: List[Dict[str, Any]] = []

        for slot in future_slots:
            ts = float(slot["start_ts"])
            heat_lvl = str(slot.get("heat_level", "NORMAL"))
            hw_lvl = str(slot.get("hw_level", "NORMAL"))

            p_off = self._heat_offset_for_level(p_cfg, heat_lvl) if p_cfg.get("enabled", True) else 0.0
            w_now = min(forecast, key=lambda f: abs(float(f.get("ts", ts)) - ts)) if forecast else {}
            tel_at = tel
            if w_now.get("temp") is not None:
                tel_at = dict(tel)
                tel_at["outdoor_temp"] = w_now.get("temp")
            w_eval = self._eval_weather(config, tel_at, forecast, ts)
            planned = _round_step(_clamp(base_s1 + in_off + w_eval["offset"] + p_off, min_off, max_off), step)

            how_idx = week_hour_index(ts)
            if strategy == "vv_ai":
                slot_day = ((how_idx // 24 + 6) % 7) if (how_idx % 24) < 2 else (how_idx // 24)
                slot_day_learned = (
                    bool(day_has_plan_7[slot_day])
                    if isinstance(day_has_plan_7, list) and len(day_has_plan_7) == 7
                    else has_learned_vv_plan
                )
                raw_m = int(mode_plan_168[how_idx])
                if not slot_day_learned and raw_m == 0:
                    if use_vv_price and has_real_prices:
                        hw_name = self._hw_mode_from_price_level(hw_cfg, hw_lvl)
                        hw_code = HW_MODE_TO_CODE.get(hw_name, 2)
                        # P3-1 (v1.9.13): blocked hours report null, not
                        # 0.0 °C — 0.0 is indistinguishable from a real
                        # 0 °C target temperature.
                        hw_target_t = stop_lookup.get(hw_code) if hw_code > 0 else None
                    else:
                        hw_code = 2
                        hw_name = "normal"
                        hw_target_t = float(hw_cfg.get("stop_temp_normal_c", 52.0))
                else:
                    if use_vv_price and raw_m > 0 and not cheap_mask_168[how_idx]:
                        # Window exists, highlight cheapest selected charging hours as active mode
                        hw_code = raw_m if not any(cheap_mask_168) else 0
                    else:
                        hw_code = raw_m
                    hw_name = code_to_name.get(hw_code, "blocked")
                    hw_target_t = float(temp_plan_168[how_idx]) if hw_code > 0 else None
            else:
                hw_name = self._hw_mode_from_price_level(hw_cfg, hw_lvl)
                hw_code = HW_MODE_TO_CODE.get(hw_name, 2)
                hw_target_t = stop_lookup.get(hw_code) if hw_code > 0 else None

            ui_lvl = (
                "cheap"
                if heat_lvl in ("VERY_CHEAP", "CHEAP")
                else ("expensive" if heat_lvl in ("EXPENSIVE", "VERY_EXPENSIVE") else "normal")
            )
            timeline.append({
                "ts": ts,
                "end_ts": float(slot.get("end_ts", ts + 3600)),
                "price": round(float(slot.get("adj_price", slot.get("price", 0.0))), 3),
                "price_unknown": bool(slot.get("price_unknown", False)),
                "price_level": ui_lvl,
                "heat_price_level": heat_lvl,
                "hw_price_level": hw_lvl,
                "outdoor_forecast": w_now.get("temp"),
                "solar_wm2": w_now.get("solar_wm2"),
                "wind_ms": w_now.get("wind_ms"),
                "weather_offset": round(float(w_eval.get("offset", 0.0)), 2),
                "planned_offset_s1": planned,
                "hw_mode_code": hw_code,  # 0=Stopp/Blockerad, 1=Ekonomi, 2=Normal, 3=Lyx
                "hw_mode": hw_name,
                "hw_target_temp": hw_target_t,
                "vv_profile_drop_c": round(float(profile_168[how_idx]), 2),
                "hw_boost": hw_code >= 2,
            })
        return timeline
