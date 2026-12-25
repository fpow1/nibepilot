"""Price slots, price and solar decisions of the control engine (split from controller in v1.9.22)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from backend.engine.price_trading import classify_price_levels
from backend.engine.write_governor import build_heat_plan, count_planned_changes, resolve_rules
from backend.tz_util import local_dt
from backend.engine.ctl_common import (  # noqa: F401
    _measured_degree_minutes,
)


# v1.9.44: indoor ceiling for price boosts releases this far below the limit.
CEILING_RELEASE_C = 0.3

class PriceSolarMixin:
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

        # v1.9.39/v1.9.52: heating and hot water share the hourly price plan
        # (median and quartiles around each hour) so both agree on peaks and
        # valleys. Damping and cautious amplitude still apply to heat offsets
        # only. Fixed/hybrid modes and VV-AI's own learned plan stay unchanged.
        self._last_heat_plan = []
        # The plan compares hours within a day, so it needs at least 12 hours of
        # prices; with fewer (a provider hiccup) the old relative levels apply.
        hour_count = len({int(float(x.get("start_ts", 0)) // 3600) for x in enriched})
        if pricing_mode == "trading" and cfg.get("hourly_plan_enabled", True) and hour_count >= 12:
            rules = resolve_rules(config)
            damping = bool(getattr(self, "_damping_active", False))
            plan = build_heat_plan(enriched, tz_name, cfg, rules, damping_active=damping)
            by_hour = {int(e["start_ts"] // 3600): e for e in plan}
            for item in enriched:
                entry = by_hour.get(int(float(item.get("start_ts", 0)) // 3600))
                if entry is not None:
                    item["heat_level"] = entry["heat_level"]
                    item["hw_level"] = entry["heat_level"]
                    item["plan_offset"] = entry["offset"]
                    item["plan_spike"] = entry["spike"]
                    item["plan_median"] = entry["median"]
            self._last_heat_plan = plan
        return enriched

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
                "indoor_ceiling_blocked": False,
                "ceiling_limit_c": None,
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
                    "indoor_ceiling_blocked": False,
                    "ceiling_limit_c": None,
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
        planned = active.get("plan_offset") is not None
        offset = float(active["plan_offset"]) if planned else self._heat_offset_for_level(cfg, heat_level)
        spike = bool(active.get("plan_spike"))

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
        indoor_ceiling_blocked = False
        ceiling_limit_c: Optional[float] = None
        dm_override: Optional[float] = None
        extra_notes_sv: List[str] = []
        extra_notes_en: List[str] = []
        cold_damp_factor = 1.0

        pricing_mode = str(cfg.get("pricing_mode", "trading")).lower()
        if pricing_mode == "trading" and spread <= min_spread and not planned:
            offset = 0.0
            reason_sv = f"Elpris {cur_p:.2f} kr/kWh (låg spridning {spread:.2f} kr → neutral)"
            reason_en = f"Price {cur_p:.2f} SEK/kWh (low spread {spread:.2f} → neutral)"
            ui_level = "flat"
        else:
            # 1. NibePi indoor comfort floor guard during expensive electricity (lib/price.js lines 114 & 225)
            if cfg.get("min_indoor_guard_enabled", False) and heat_level in ("EXPENSIVE", "VERY_EXPENSIVE") and offset < 0:
                in_s1 = self._smooth_indoor(1, tel.get("indoor_temp_s1"), now_ts)
                eff_tg = getattr(self, "_eff_target_s1", None)
                target_s1 = float(eff_tg) if eff_tg is not None else float(config.get("indoor", {}).get("target_s1", 21.0))
                floor_c = target_s1 + float(cfg.get("min_indoor_offset_c", -0.5))
                if in_s1 is not None and float(in_s1) <= floor_c:
                    offset = 0.0
                    indoor_floor_blocked = True
                    extra_notes_sv.append(f"innetemp {float(in_s1):.1f}°C ≤ golv {floor_c:.1f}°C → spärrar prissänkning")
                    extra_notes_en.append(f"indoor {float(in_s1):.1f}°C ≤ floor {floor_c:.1f}°C → cut blocked")

            # v1.9.44: indoor ceiling for price boosts. Pre-heating a room that
            # is already warmer than target buys nothing (Freddie's F1245,
            # 21 Dec: 21.7 °C, target 21, a cheap night still gave +2 K and the
            # indoor term only -1.4 K, so the pump went to +3). Boosts only;
            # cuts are untouched. Needs indoor control and a live room sensor.
            ceil_c = float(cfg.get("max_indoor_offset_c", 0.5) or 0.0)
            ind_cfg = config.get("indoor", {}) or {}
            ceil_on = bool(cfg.get("max_indoor_guard_enabled", True))
            # Hysteresis: the ceiling trips at target + ceiling and only lets
            # go once the averaged room is CEILING_RELEASE_C below it, so a
            # room resting on the limit cannot flip the boost +2 <-> 0.
            if ceil_on and ceil_c > 0 and bool(ind_cfg.get("enabled", False)):
                in_s1 = getattr(self, "_eff_indoor_s1", None)
                if in_s1 is None:
                    in_s1 = self._smooth_indoor(1, tel.get("indoor_temp_s1"), now_ts)
                eff_tg = getattr(self, "_eff_target_s1", None)
                target_s1_ceil = float(eff_tg) if eff_tg is not None else float(ind_cfg.get("target_s1", 21.0))
                limit_c = round(target_s1_ceil + ceil_c, 2)
                ceiling_limit_c = limit_c
                if in_s1 is None:
                    self._price_ceiling_latched = False
                elif float(in_s1) >= limit_c:
                    self._price_ceiling_latched = True
                elif float(in_s1) < limit_c - CEILING_RELEASE_C:
                    self._price_ceiling_latched = False
            else:
                self._price_ceiling_latched = False
            if offset > 0 and getattr(self, "_price_ceiling_latched", False):
                offset = 0.0
                indoor_ceiling_blocked = True
                rel_c = limit_c - CEILING_RELEASE_C
                away_on = bool(getattr(self, "_eff_away_heating", False))
                tgt_sv = f"bortaläge {target_s1_ceil:.1f} + {ceil_c:.1f}" if away_on else f"mål {target_s1_ceil:.1f} + {ceil_c:.1f}"
                tgt_en = f"away {target_s1_ceil:.1f} + {ceil_c:.1f}" if away_on else f"target {target_s1_ceil:.1f} + {ceil_c:.1f}"
                extra_notes_sv.append(
                    f"innetemp {float(in_s1):.1f}°C, tak {limit_c:.1f}°C ({tgt_sv}, släpper under {rel_c:.1f}°C) → spärrar prishöjning"
                )
                extra_notes_en.append(
                    f"indoor {float(in_s1):.1f}°C, ceiling {limit_c:.1f}°C ({tgt_en}, releases below {rel_c:.1f}°C) → boost blocked"
                )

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
            if planned:
                hour_p = next(
                    (e["price"] for e in self._last_heat_plan if e["start_ts"] <= now_ts < e["end_ts"]), cur_p
                )
                med = active.get("plan_median")
                med_sv = f", median ±24 h {float(med):.2f}" if med is not None else ""
                med_en = f", median ±24 h {float(med):.2f}" if med is not None else ""
                name_sv = "Extrem pristopp" if spike else level_sv_map[heat_level]
                name_en = "Extreme price spike" if spike else level_en_map[heat_level]
                reason_sv = f"Prisplan: {name_sv}, timsnitt {hour_p:.2f} kr/kWh{med_sv}{act_sv}"
                reason_en = f"Price plan: {name_en}, hour average {hour_p:.2f}{med_en}{act_en}"
            else:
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
            "indoor_ceiling_blocked": indoor_ceiling_blocked,
            "ceiling_limit_c": ceiling_limit_c,
            "cold_damp_factor": round(cold_damp_factor, 2),
            "dm_override": dm_override,
            "hourly_plan": planned,
            # v1.9.41: the numbers the plan decided on, so the log can show them
            "plan_hour_price": round(float(next(
                (e["price"] for e in self._last_heat_plan if e["start_ts"] <= now_ts < e["end_ts"]), cur_p
            )), 3) if planned else None,
            "plan_median": round(float(active["plan_median"]), 3)
            if planned and active.get("plan_median") is not None else None,
            "spike": spike,
            "plan_changes_24h": count_planned_changes(self._last_heat_plan, now_ts) if planned else None,
            "plan": [
                {k: e[k] for k in ("start_ts", "price", "level", "offset")}
                for e in self._last_heat_plan
                if now_ts - 3600 < e["start_ts"] < now_ts + 36 * 3600
            ] if planned else [],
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
