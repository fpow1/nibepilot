"""Diagnostics and the 36 h schedule of the control engine (split from controller in v1.9.22)."""

from __future__ import annotations

from typing import Any, Dict, List

from backend.engine.vv_ai import week_hour_index
from backend.entity_specs import resolve_mapping_profile
from backend.engine.ctl_common import (  # noqa: F401
    HW_MODE_TO_CODE,
    _clamp,
    _round_step,
    room_sensor_controls_heating,
)


class DiagnosticsScheduleMixin:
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

        if tel.get("alarm_unknown") and tel.get("alarm_startup_grace"):
            alerts.append({
                "level": "info",
                "sv": "Väntar på larmstatus från pumpen efter start. Skrivningar väntar tills den svarar.",
                "en": "Waiting for the pump's alarm status after start. Writes wait until it responds.",
            })
        elif tel.get("alarm_unknown"):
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
        cfg_step = max(0.1, float(saf.get("offset_step", 1.0)))
        try:
            hw_step = float(tel.get("curve_offset_step_s1")) if tel.get("curve_offset_step_s1") is not None else 0.0
        except (TypeError, ValueError):
            hw_step = 0.0
        step = max(cfg_step, hw_step) if hw_step > 0.0 else cfg_step
        in_off = float(indoor_res.get("offset_s1", 0.0))
        strategy = str(hw_cfg.get("strategy", "vv_ai"))

        mode_plan_168 = vv_ai_res.get("mode_plan_168", [0] * 168)
        temp_plan_168 = vv_ai_res.get("temp_plan_168", [0.0] * 168)
        cheap_mask_168 = vv_ai_res.get("cheap_mask_168", [False] * 168)
        profile_168 = vv_ai_res.get("profile_168", [0.0] * 168)
        day_has_plan_7 = vv_ai_res.get("day_has_plan_7")
        has_learned_vv_plan = bool(vv_ai_res.get("has_learned_plan", True))
        vv_warmup_complete = bool(vv_ai_res.get("warmup_complete", True))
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

            if not p_cfg.get("enabled", True):
                p_off = 0.0
            elif slot.get("plan_offset") is not None:
                p_off = float(slot["plan_offset"])
            else:
                p_off = self._heat_offset_for_level(p_cfg, heat_lvl)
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
                if (not vv_warmup_complete) or (not slot_day_learned and raw_m == 0):
                    if use_vv_price and has_real_prices:
                        hw_name = self._hw_mode_from_price_level(hw_cfg, hw_lvl)
                        if hw_name == "luxury":
                            hw_name = "normal"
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
