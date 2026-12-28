"""Hot water and fan decisions of the control engine (split from controller in v1.9.22)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from backend.engine.ctl_common import (  # noqa: F401
    HW_MODE_TO_CODE,
)


# v1.9.42 (#68): the comfort floor and the emergency lux used to compare the
# raw BT7 reading with the limit. NibeGW BT7 jitters 0.1 K, so a tank resting
# at the floor flipped the mode every few minutes. Now:
#   * the floor compares a 10-minute mean of BT7 and has a release band,
#   * emergency lux releases only 2 K above its trigger,
#   * flip-flop guard: after 3 direction reversals within 2 h, a change to
#     LESS heat (normal -> economy -> blocked) waits until the current mode has
#     held 60 min. Changes to more heat, the peak-shaving pause, lux triggers
#     and a learned VV-AI plan (target reached -> stop) go at once. A plain
#     price-level change is not delayed, so an expensive hour still saves.
HW_SMOOTH_SEC = 600.0
HW_FLOOR_RELEASE_K = 1.0
HW_EMERGENCY_RELEASE_K = 2.0
HW_MODE_FLIPFLOP_HOLD_SEC = 3600.0
HW_MODE_FLIPFLOP_WINDOW_SEC = 7200.0
HW_MODE_FLIPFLOP_REVERSALS = 3
_HW_RANK = {"blocked": 0, "economy": 1, "normal": 2}
_HW_SV = {"blocked": "Minimera (period 0)", "economy": "Ekonomi", "normal": "Normal", "luxury": "Lyx"}
_HW_EN = {"blocked": "Minimise (period 0)", "economy": "Economy", "normal": "Normal", "luxury": "Luxury"}


class HotwaterMixin:
    def _hw_smoothed(self, now_ts: float, fallback: Optional[float]) -> Optional[float]:
        vals = [v for (t, v) in getattr(self, "_hw_history", []) if now_ts - t <= HW_SMOOTH_SEC]
        if not vals:
            return fallback
        return sum(vals) / len(vals)

    def _hw_floor_active(self, hw_smooth: Optional[float], floor: float) -> bool:
        """Comfort floor with hysteresis: on below the floor, off only once the
        10-min mean is HW_FLOOR_RELEASE_K above it."""
        if hw_smooth is None:
            self._hw_floor_latched = False
            return False
        if getattr(self, "_hw_floor_latched", False):
            if hw_smooth >= floor + HW_FLOOR_RELEASE_K:
                self._hw_floor_latched = False
        elif hw_smooth < floor:
            self._hw_floor_latched = True
        return bool(self._hw_floor_latched)

    def _hw_floor_text(self, hw_smooth: Optional[float], floor: float) -> tuple:
        cur = f"{hw_smooth:.1f}" if hw_smooth is not None else "?"
        rel = floor + HW_FLOOR_RELEASE_K
        return (
            f"BT7 {cur}°C (10 min medel), golv {floor:.0f}°C, släpper vid {rel:.0f}°C",
            f"BT7 {cur}°C (10 min mean), floor {floor:.0f}°C, releases at {rel:.0f}°C",
        )

    def _hw_emergency_on(self, cur_hw: float, trigger: float) -> bool:
        """Emergency lux with a release band so a 0.1 K jitter at the trigger
        does not switch temporary lux on and off."""
        if getattr(self, "_hw_emergency_latched", False):
            if cur_hw > trigger + HW_EMERGENCY_RELEASE_K:
                self._hw_emergency_latched = False
        elif cur_hw <= trigger:
            self._hw_emergency_latched = True
        return bool(self._hw_emergency_latched)

    def _hw_mode_hold(self, demand_mode: str, now_ts: float, urgent: bool) -> Optional[tuple]:
        """Hold/flip-flop guard for the hot water mode. Returns (held_mode,
        reason_sv, reason_en) when a change to less heat must wait, else None
        (and records the change). Luxury is driven by its own triggers and
        passes through."""
        last = getattr(self, "_hw_mode_last", None)
        if last is None or demand_mode == last:
            if last is None:
                self._hw_mode_last, self._hw_mode_since = demand_mode, now_ts
            return None
        if demand_mode not in _HW_RANK or last not in _HW_RANK:
            self._hw_mode_last, self._hw_mode_since = demand_mode, now_ts
            return None
        direction = 1 if _HW_RANK[demand_mode] > _HW_RANK[last] else -1
        revs = [t for t in getattr(self, "_hw_mode_reversals", []) if now_ts - t <= HW_MODE_FLIPFLOP_WINDOW_SEC]
        self._hw_mode_reversals = revs
        flipflop = len(revs) >= HW_MODE_FLIPFLOP_REVERSALS
        held_for = now_ts - float(getattr(self, "_hw_mode_since", 0.0))
        if direction < 0 and not urgent and flipflop and held_for < HW_MODE_FLIPFLOP_HOLD_SEC:
            left = max(1, int(round((HW_MODE_FLIPFLOP_HOLD_SEC - held_for) / 60.0)))
            self._hw_mode_hold_left_min = left
            return (
                last,
                f"VV skrivvakt: läget har växlat fram och tillbaka, håller {_HW_SV.get(last, last)} {left} min till",
                f"HW write guard: mode went back and forth, holding {_HW_EN.get(last, last.capitalize())} {left} more min",
            )
        last_dir = int(getattr(self, "_hw_mode_last_dir", 0))
        if last_dir and direction != last_dir:
            self._hw_mode_reversals.append(now_ts)
        self._hw_mode_last_dir = direction
        self._hw_mode_last, self._hw_mode_since = demand_mode, now_ts
        return None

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
            self._hw_mode_last = None
            self._hw_floor_latched = False
            self._hw_emergency_latched = False
            return {
                "enabled": False,
                "strategy": cfg.get("strategy", "vv_ai"),
                "demand_mode": "normal",
                "mode_code": 2,
                "trigger_temp_lux": False,
                "block_hw": False,
                "target_temp_c": None,
                "reason_key": "off",
                "reason_args": {},
                "price_level_used": None,
                "has_price": False,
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

        min_comfort = float(cfg.get("min_comfort_temp_c", 42.0))
        hw_smooth = self._hw_smoothed(now_ts, float(hw_temp) if hw_temp is not None else None)
        if hw_temp is None:
            hw_smooth = None
        floor_on = self._hw_floor_active(hw_smooth, min_comfort)
        floor_sv, floor_en = self._hw_floor_text(hw_smooth, min_comfort)

        strategy = str(cfg.get("strategy", "vv_ai"))
        vv_plan = False
        demand_mode = "normal"
        temp_lux = False
        block_hw = False
        target_temp_c: Optional[float] = None
        reason_sv = ""
        reason_en = ""
        reason_key = ""
        reason_args: Dict[str, Any] = {}
        price_level_used: Optional[str] = None
        has_price_used = False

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
                reason_key = "lux_shower"
                reason_args = {"drop_c": round(drop, 1)}
            elif self._hw_emergency_on(cur_hw, float(cfg.get("emergency_lux_below_c", 38.0))):
                temp_lux = True
                demand_mode = "luxury"
                reason_sv = f"VV Auto-Lyx (låg temp {cur_hw:.1f}°C)"
                reason_en = f"HW Auto-Luxury (low temp {cur_hw:.1f}°C)"
                reason_key = "lux_low"
                reason_args = {"temp_c": round(cur_hw, 1)}
        else:
            self._hw_emergency_latched = False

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
                price_level_used = hw_level
                has_price_used = True
                chosen = self._hw_mode_from_price_level(cfg, hw_level)
                if chosen == "luxury":
                    chosen = "normal"
                in_warmup = not bool(vv_ai_res.get("warmup_complete", True))
                obs_h = int(vv_ai_res.get("observed_hours", 0))
                req_h = int(vv_ai_res.get("required_observed_hours", 168))
                if chosen in ("blocked", "economy") and floor_on:
                    demand_mode = "normal"
                    block_hw = False
                    temp_lux = False
                    reason_key = "floor"
                    reason_args = {
                        "floor_c": min_comfort,
                        "release_c": min_comfort + HW_FLOOR_RELEASE_K,
                        "hw_level": hw_level,
                    }
                    if in_warmup:
                        reason_sv = f"VV-AI samlar in data ({obs_h}/{req_h} h) – komfortvakt behåller Normal ({floor_sv})"
                        reason_en = f"VV-AI collecting data ({obs_h}/{req_h} h) – comfort guard keeps Normal ({floor_en})"
                    else:
                        reason_sv = f"VV-AI saknar profil – komfortvakt behåller Normal ({floor_sv})"
                        reason_en = f"VV-AI unlearned weekday – comfort guard keeps Normal ({floor_en})"
                else:
                    demand_mode = chosen
                    block_hw = chosen == "blocked"
                    temp_lux = False
                    sv_names = _HW_SV
                    reason_key = "ai_learning_price" if in_warmup else "ai_no_day_price"
                    reason_args = {
                        "hw_level": hw_level,
                        "mode": demand_mode,
                        "has_price": True,
                        "warmup_ready_ts": vv_ai_res.get("warmup_ready_ts"),
                        "learning_enabled": bool(cfg.get("vv_ai_learning_enabled", True)),
                        "observed_hours": obs_h,
                        "required_observed_hours": req_h,
                    }
                    if in_warmup:
                        reason_sv = f"VV-AI samlar in data ({obs_h}/{req_h} h) – elprisstyrning: {sv_names.get(chosen, chosen)} ({hw_level})"
                        reason_en = f"VV-AI collecting data ({obs_h}/{req_h} h) – price control: {_HW_EN.get(chosen, chosen.capitalize())} ({hw_level})"
                    else:
                        reason_sv = f"VV-AI saknar profil för dagen – prisstyrd fallback: {sv_names.get(chosen, chosen)} ({hw_level})"
                        reason_en = f"VV-AI unlearned weekday – price-aware fallback: {_HW_EN.get(chosen, chosen.capitalize())} ({hw_level})"
            else:
                demand_mode = vv_ai_res.get("demand_mode", "blocked")
                vv_want_heat = bool(vv_ai_res.get("want_heat", False))
                temp_lux = vv_want_heat and demand_mode == "luxury"
                block_hw = (demand_mode == "blocked") and not vv_want_heat
                target_temp_c = vv_ai_res.get("target_temp_c")
                reason_sv = vv_ai_res.get("reason_sv", "")
                reason_en = vv_ai_res.get("reason_en", "")
                reason_key = str(vv_ai_res.get("reason_key") or "")
                reason_args = dict(vv_ai_res.get("reason_args") or {})
                vv_plan = True

        # 3. NibePi 5-Level Electricity Price Mode Strategy (Economy / Normal / Luxury / Blocked)
        elif not temp_lux:
            hw_level = str(price_res.get("hw_level", "NORMAL"))
            has_cur_price = price_res.get("current_price") is not None
            price_level_used = hw_level if has_cur_price else None
            has_price_used = has_cur_price
            chosen = self._hw_mode_from_price_level(cfg, hw_level)
            norm_stop = float(tel.get("hw_stop_normal") or cfg.get("stop_temp_normal_c", 52.0))

            if chosen in ("blocked", "economy") and floor_on:
                demand_mode = "normal"
                reason_sv = f"VV Komfortvakt behåller Normal ({floor_sv})"
                reason_en = f"HW Comfort guard keeps Normal ({floor_en})"
                reason_key = "floor"
                reason_args = {
                    "floor_c": min_comfort,
                    "release_c": min_comfort + HW_FLOOR_RELEASE_K,
                    "hw_level": hw_level if has_cur_price else None,
                }
            elif chosen == "luxury" and hw_temp is not None and float(hw_temp) >= norm_stop:
                demand_mode = "normal"
                block_hw = False
                temp_lux = False
                reason_sv = f"VV Prisläge: Normal (tank redan {float(hw_temp):.1f}°C ≥ {norm_stop:.0f}°C – undviker onödig Lyx)"
                reason_en = f"HW Price mode: Normal (tank already {float(hw_temp):.1f}°C ≥ {norm_stop:.0f}°C – skipping unnecessary Luxury)"
                reason_key = "price_full"
                reason_args = {"temp_c": round(float(hw_temp), 1), "norm_stop_c": norm_stop, "hw_level": hw_level}
            else:
                demand_mode = chosen
                block_hw = chosen == "blocked"
                temp_lux = chosen == "luxury"
                sv_names = _HW_SV
                reason_sv = f"VV Prisläge: {sv_names.get(demand_mode, demand_mode)} ({hw_level})"
                reason_en = f"HW Price mode: {_HW_EN.get(demand_mode, demand_mode.capitalize())} ({hw_level})"
                if has_cur_price:
                    reason_key = "price"
                    reason_args = {"hw_level": hw_level, "mode": demand_mode, "has_price": True}
                else:
                    reason_key = "price_no_data"
                    reason_args = {"mode": demand_mode, "has_price": False}

        # One comfort step on confirmed export. Temporary lux stays untouched, so the
        # immersion heater is not pulsed. Away mode and peak shaving below still win.
        if combined_res and combined_res.get("solar_hw_lift") and not temp_lux:
            lifted = {"blocked": "economy", "economy": "normal", "normal": "luxury"}.get(demand_mode)
            if lifted and lifted != demand_mode:
                demand_mode = lifted
                block_hw = False
                sv_names = _HW_SV
                reason_sv = f"VV solöverskott: {sv_names.get(demand_mode, demand_mode)}"
                reason_en = f"HW solar surplus: {_HW_EN.get(demand_mode, demand_mode.capitalize())}"
                reason_key = "solar"
                reason_args = {"mode": demand_mode}

        # Away mode HW cap (respects min_comfort_temp_c guard if tank gets cold and stops during return preheat)
        qm = config.get("quick_modes", {})
        if away_state is None:
            away_state = self._eval_away_state(config, tel, now_ts)
        away_active = bool(away_state.get("effective_away_hw", False))
        away_hw = str(qm.get("away_hw_mode", "economy"))
        if away_active and not temp_lux and away_hw in ("economy", "blocked"):
            if not floor_on:
                if away_hw == "blocked":
                    demand_mode = "blocked"
                    block_hw = True
                    temp_lux = False
                    reason_sv = "VV Bortaläge: Minimera (period 0)"
                    reason_en = "HW Away mode: Minimise (period 0)"
                    reason_key = "away_stop"
                    reason_args = {}
                elif away_hw == "economy" and demand_mode in ("normal", "luxury"):
                    demand_mode = "economy"
                    block_hw = False
                    temp_lux = False
                    reason_sv = "VV Bortaläge: Ekonomi"
                    reason_en = "HW Away mode: Economy"
                    reason_key = "away_eco"
                    reason_args = {}

        # v1.9.64 (#112): pre-heat for return charges the tank: at least Normal,
        # whatever the price level says (Luxury from the price stays Luxury).
        if bool(away_state.get("preheat_hw", False)) and demand_mode in ("blocked", "economy"):
            demand_mode = "normal"
            block_hw = False
            reason_sv = "VV förvärmning inför hemkomst: Normal"
            reason_en = "HW pre-heat for return: Normal"
            reason_key = "away_preheat"
            reason_args = {}

        # Peak Shaving HW pause (unless tank is in emergency low-temp)
        peak_pause = False
        if (
            combined_res
            and combined_res.get("peak_shaving_active")
            and bool(config.get("price", {}).get("peak_pause_hw", True))
            and not (hw_temp is not None and float(hw_temp) <= float(cfg.get("emergency_lux_below_c", 38.0)))
        ):
            demand_mode = "blocked"
            block_hw = True
            temp_lux = False
            reason_sv = "⚡ VV minimerat av Effektvakt (period 0)"
            reason_en = "⚡ HW minimised by Peak Shaving (period 0)"
            reason_key = "peak"
            reason_args = {}
            peak_pause = True

        # v1.9.42 (#68): hold / flip-flop guard for the mode written to the pump.
        held = self._hw_mode_hold(demand_mode, now_ts, urgent=peak_pause or temp_lux or vv_plan)
        if held:
            demand_mode, reason_sv, reason_en = held
            block_hw = demand_mode == "blocked"
            reason_key = "hold"
            reason_args = {"mode": demand_mode, "left_min": getattr(self, "_hw_mode_hold_left_min", 1)}

        return {
            "enabled": True,
            "strategy": strategy,
            "demand_mode": demand_mode,
            "mode_code": HW_MODE_TO_CODE.get(demand_mode, 2),
            "trigger_temp_lux": temp_lux,
            "block_hw": block_hw,
            "target_temp_c": target_temp_c,
            "reason_key": reason_key,
            "reason_args": reason_args,
            "price_level_used": price_level_used,
            "has_price": has_price_used,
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
