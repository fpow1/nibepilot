"""Lightweight Nibe Optimization Advisor & Energy Savings Calculator.

Pure Python stdlib (< 5 ms execution, zero external dependencies).
Decouples house energy class (A–G), thermal mass (heavy/normal/light),
floors/height (1–3 levels), and emitter sizing (floor/combo/modern_rad/older_rad)
so renovated older homes (e.g. 1956 house upgraded to Energy Class B) get
spot-on Nibe tuning recommendations, savings tracking, and a cost-per-°C scale.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple


# Realistic purchased heat-pump electricity (kWh el / m² / year) by Swedish Energy Class (incl. COP ~3.2-3.8)
_ENERGY_CLASS_KWH_M2: Dict[str, Tuple[int, int]] = {
    "A": (15, 30),
    "B": (25, 45),
    "C": (40, 60),
    "D": (55, 80),
    "E": (75, 105),
    "F": (100, 130),
    "G": (125, 170),
    "unknown": (35, 70),
}

# Nibe manual recommended curve range (min, max) by emitter_sizing & energy tier ("high" A-B, "mid" C-D, "low" E-G)
_NIBE_CURVE_TABLE: Dict[Tuple[str, str], Tuple[int, int]] = {
    ("floor", "high"): (3, 4),
    ("floor", "mid"): (4, 5),
    ("floor", "low"): (5, 6),
    ("combo", "high"): (5, 6),
    ("combo", "mid"): (6, 8),
    ("combo", "low"): (8, 9),
    ("modern_rad", "high"): (6, 7),
    ("modern_rad", "mid"): (7, 9),
    ("modern_rad", "low"): (9, 10),
    ("older_rad", "high"): (7, 8),
    ("older_rad", "mid"): (8, 10),
    ("older_rad", "low"): (10, 12),
}

# Recommended GP1 standby circulation speed (%) by number of floors / height
_GP1_STANDBY_BY_FLOORS: Dict[str, Tuple[int, int]] = {
    "1": (15, 20),
    "1.5": (20, 28),
    "2": (20, 30),
    "3": (25, 35),
}

# Recommended electricity price optimization horizon & max cut by thermal mass
_THERMAL_MASS_GUIDE: Dict[str, Tuple[int, int, float, str, str]] = {
    "heavy": (14, 18, 2.5, "Tung stomme (tegel/betong/timmer)", "Heavy thermal mass"),
    "normal": (12, 14, 2.0, "Normal stomme", "Normal thermal mass"),
    "light": (8, 10, 1.5, "Lätt stomme (snabb respons)", "Light thermal mass"),
}


def evaluate_advisor(
    config: Dict[str, Any],
    telemetry: Dict[str, Any],
    evaluation: Dict[str, Any],
    history_rows: List[Dict[str, Any]],
    stats_24h: Dict[str, Any],
    daily_rows: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Analyze Nibe telemetry + history + house profile and return health score, advice, and cost savings."""
    prof = config.get("pump_profile", {})
    hp = config.get("house_profile", {})
    ps = config.get("pump_settings", {})
    pr_cfg = config.get("price", {})
    hw_cfg = config.get("hotwater", {})
    in_cfg = config.get("indoor", {})

    ptype = str(prof.get("pump_type", "ground"))
    cpr_type = str(prof.get("compressor_type", "on_off"))
    emitter_fallback = str(prof.get("emitter_type", "radiators"))

    energy_class = str(hp.get("energy_class", "B")).upper()
    if energy_class not in _ENERGY_CLASS_KWH_M2:
        energy_class = "unknown"
    energy_tier = "high" if energy_class in ("A", "B") else ("low" if energy_class in ("E", "F", "G") else "mid")

    thermal_mass = str(hp.get("thermal_mass", "normal")).lower()
    if thermal_mass not in _THERMAL_MASS_GUIDE:
        thermal_mass = "normal"

    floors_key = str(hp.get("floors", "2")).strip()
    if floors_key not in _GP1_STANDBY_BY_FLOORS:
        floors_key = "2"

    emitter_sizing = str(hp.get("emitter_sizing", "")).strip()
    if emitter_sizing not in ("floor", "combo", "modern_rad", "older_rad"):
        emitter_sizing = "floor" if emitter_fallback == "floor" else ("combo" if emitter_fallback == "combo" else "modern_rad")

    heated_m2 = max(30.0, min(1000.0, float(hp.get("heated_area_m2", 150.0))))
    cpr_kw = max(0.5, min(12.0, float(hp.get("compressor_kw", 1.8))))

    rec_curve_min, rec_curve_max = _NIBE_CURVE_TABLE.get((emitter_sizing, energy_tier), (7, 9))
    rec_gp1_min, rec_gp1_max = _GP1_STANDBY_BY_FLOORS.get(floors_key, (20, 30))
    ref_kwh_m2_min, ref_kwh_m2_max = _ENERGY_CLASS_KWH_M2.get(energy_class, (55, 110))
    rec_win_min, rec_win_max, rec_cut_k, mass_sv, mass_en = _THERMAL_MASS_GUIDE[thermal_mass]

    cur_curve = float(telemetry.get("heat_curve_s1") or ps.get("heat_curve_s1", 7.0))
    target_indoor = float(in_cfg.get("target_s1", 21.0))

    # ------------------------------------------------------------------
    # 1. Energy consumption & price-shifting savings from history
    # ------------------------------------------------------------------
    cur_price = float(
        (evaluation.get("price") or {}).get("current_price")
        or (evaluation.get("price") or {}).get("avg_price")
        or 1.35
    )
    avg_day_price = float((evaluation.get("price") or {}).get("avg_price") or cur_price)

    total_h = max(0.0, float(stats_24h.get("total_hours_24h", stats_24h.get("total_hours", 0.0))))
    heat_h = float(stats_24h.get("heating_hours_24h", stats_24h.get("heating_hours", 0.0)))
    hw_h = float(stats_24h.get("hotwater_hours_24h", stats_24h.get("hotwater_hours", 0.0)))
    run_h = heat_h + hw_h
    starts_24h = int(stats_24h.get("compressor_starts_24h", stats_24h.get("compressor_starts", 0)))
    vb_dt_avg = stats_24h.get("avg_vb_dt", stats_24h.get("avg_vb_delta_t"))
    kb_dt_avg = stats_24h.get("avg_kb_dt", stats_24h.get("avg_kb_delta_t"))
    aux_h_24h = float(stats_24h.get("heater_hours_24h", 0.0))
    # P1-4 / E3 (v1.9.13): use the MEASURED aux-heater energy
    # (aux_heater_kwh_24h, integrated from heater_power) when available.
    # The old *3.0 kW rule survives only as a fallback when heater_power
    # is unmapped/missing — and is then flagged as an estimate.
    aux_kwh_measured = stats_24h.get("aux_heater_kwh_24h")
    if aux_kwh_measured is not None:
        aux_kwh_24h = float(aux_kwh_measured)
        aux_kwh_estimated = False
    else:
        aux_kwh_24h = float(stats_24h.get("aux_heater_kwh", aux_h_24h * 3.0))
        aux_kwh_estimated = True

    scale_24 = (24.0 / total_h) if total_h >= 2.0 else 1.0
    pump_aux_kw = 0.06  # GP1 + GP2 + controller standby average
    measured_kwh_24h = stats_24h.get("measured_pump_kwh_24h")
    meter_h = max(
        0.0,
        float(stats_24h["pump_power_hours_24h"])
        if stats_24h.get("pump_power_hours_24h") is not None
        else total_h,
    )
    if measured_kwh_24h is not None and meter_h >= 18.0:
        kwh_24h = round(float(measured_kwh_24h) * (24.0 / meter_h), 1)
        energy_source = "measured"
    elif measured_kwh_24h is not None and meter_h >= 6.0:
        kwh_24h = round(float(measured_kwh_24h) * (24.0 / meter_h), 1)
        energy_source = "extrapolated"
    elif total_h >= 2.0 and run_h >= 0.2:
        est_run_24h = min(24.0, run_h * scale_24)
        est_aux_24h = aux_kwh_24h * scale_24
        kwh_24h = round(est_run_24h * cpr_kw + est_aux_24h + 24.0 * pump_aux_kw, 1)
        energy_source = "estimated"
    else:
        # Before enough runtime history exists, estimate from House Profile (m² × Energy Class midpoint) + compressor kW
        ref_mid_kwh_m2 = 0.5 * (ref_kwh_m2_min + ref_kwh_m2_max)
        profile_yr_kwh = heated_m2 * ref_mid_kwh_m2
        est_run_24h = min(20.0, max(2.0, (profile_yr_kwh / 210.0) / max(0.5, cpr_kw)))
        est_aux_24h = 0.0
        kwh_24h = round(est_run_24h * cpr_kw + 24.0 * pump_aux_kw, 1)
        energy_source = "estimated"

    # Weighted average electricity price when compressor actually ran (kWh-weighted when pump meter exists)
    run_prices: List[float] = []
    all_prices: List[float] = []
    w_sum_p = 0.0
    w_tot = 0.0
    for r in history_rows:
        p_val = r.get("price")
        if p_val is None:
            continue
        p_f = float(p_val)
        all_prices.append(p_f)
        if r.get("pump_power_kw") is not None:
            p_w = max(0.0, float(r["pump_power_kw"]))
            w_sum_p += p_f * p_w
            w_tot += p_w
        prio_r = str(r.get("priority_mode", "")).strip().lower()
        is_run = (float(r.get("compressor_freq") or 0.0) > 1.0) or any(
            w in prio_r for w in ("heat", "värme", "varme", "hot", "varm")
        ) or prio_r in ("20", "30")
        if is_run:
            run_prices.append(p_f)

    if len(all_prices) >= 6 and (w_tot > 0.5 or len(run_prices) >= 3):
        mean_all_p = sum(all_prices) / len(all_prices)
        mean_run_p = (w_sum_p / w_tot) if w_tot > 0.5 else (sum(run_prices) / len(run_prices))
        eff_price = mean_run_p
        price_vs_avg_pct = round(((mean_run_p - mean_all_p) / max(0.1, mean_all_p)) * 100.0, 1)
        saved_pct = max(0.0, min(35.0, ((mean_all_p - mean_run_p) / max(0.1, mean_all_p)) * 100.0))
    else:
        mean_all_p = avg_day_price
        mean_run_p = avg_day_price
        eff_price = avg_day_price
        price_vs_avg_pct = 0.0
        saved_pct = 0.0

    # Nordic seasonal projection (~210 equivalent heating days/year)
    cost_24h_sek = round(kwh_24h * eff_price, 1)
    kwh_month_est = round(kwh_24h * 30.0, 0)
    cost_month_sek = round(kwh_month_est * eff_price, 0)
    kwh_year_est = round(kwh_24h * 210.0, 0)
    cost_year_sek = round(kwh_year_est * eff_price, 0)
    kwh_per_m2_yr = round(kwh_year_est / heated_m2, 1)

    saved_sek_month = round((cost_month_sek * (saved_pct / max(1.0, 100.0 - saved_pct))) if saved_pct > 0.5 else 0.0, 0)
    saved_sek_year = round(saved_sek_month * 7.0, 0)

    # ------------------------------------------------------------------
    # 2. Temperature Cost Scale ("Vad kostar 1 grad?" — ~5% per °C)
    # ------------------------------------------------------------------
    out_vals = [float(r["outdoor_temp"]) for r in history_rows if r.get("outdoor_temp") is not None]
    avg_out = (sum(out_vals) / len(out_vals)) if out_vals else float(telemetry.get("outdoor_temp") or 2.0)
    deg_span = max(12.0, min(24.0, target_indoor - avg_out))
    pct_per_deg = round(max(4.5, min(6.5, (1.0 / deg_span) * 100.0)), 2)

    temp_scale: List[Dict[str, Any]] = []
    for t_c in (19.0, 20.0, 21.0, 22.0, 23.0):
        diff_c = t_c - target_indoor
        delta_pct = round(diff_c * pct_per_deg, 1)
        m_kwh = round(kwh_month_est * (1.0 + delta_pct / 100.0), 0)
        m_sek = round(cost_month_sek * (1.0 + delta_pct / 100.0), 0)
        y_sek = round(cost_year_sek * (1.0 + delta_pct / 100.0), 0)
        temp_scale.append({
            "temp_c": t_c,
            "is_current": abs(t_c - target_indoor) < 0.25,
            "delta_pct": delta_pct,
            "month_kwh": m_kwh,
            "month_sek": m_sek,
            "diff_month_sek": round(m_sek - cost_month_sek, 0),
            "diff_year_sek": round(y_sek - cost_year_sek, 0),
        })

    # ------------------------------------------------------------------
    # 3. Compressed Nibe Expert Rules (Health Score + Actionable Advice)
    # ------------------------------------------------------------------
    score = 100
    cards: List[Dict[str, Any]] = []
    extra_potential_yr = 0.0

    # Rule 1: Intelligent Compressor Cycling Advisor (Heating vs HW separated, cycle duration, short cycles & real Start-GM 47206)
    if cpr_type == "on_off" and total_h >= 6.0:
        heat_starts_raw = int(stats_24h.get("heating_starts_24h", 0))
        hw_starts_raw = int(stats_24h.get("hotwater_starts_24h", 0))
        eff_heat_starts = heat_starts_raw if heat_starts_raw > 0 else max(0, starts_24h - hw_starts_raw)
        est_heat_starts = int(round(eff_heat_starts * scale_24))
        est_hw_starts = int(round(hw_starts_raw * scale_24))
        short_cycles = int(stats_24h.get("short_cycles_24h", 0))
        med_cycle = stats_24h.get("median_heating_cycle_min")
        avg_cycle = stats_24h.get("avg_heating_cycle_min")
        if avg_cycle is None and est_heat_starts > 0:
            avg_cycle = round((min(24.0, heat_h * scale_24) * 60.0) / max(1, est_heat_starts), 1)
        cycle_ref_min = float(med_cycle if med_cycle is not None else (avg_cycle or 0.0))
        real_start_gm = telemetry.get("dm_start_heating")

        if est_heat_starts <= 0:
            cpr_status = "insufficient_data"
        elif short_cycles >= 5 and cycle_ref_min < 10.0:
            cpr_status = "warning"
        elif cycle_ref_min < 15.0 and est_heat_starts > 30:
            cpr_status = "attention"
        elif cycle_ref_min >= 20.0:
            cpr_status = "good"
        else:
            cpr_status = "monitor"

        gm_info_sv = f"Aktuell start-GM (47206): {float(real_start_gm):.0f} GM." if real_start_gm is not None else "Start-GM (47206) är inte kopplad — ingen GM-ändring föreslås."
        gm_info_en = f"Current start DM (47206): {float(real_start_gm):.0f} DM." if real_start_gm is not None else "Start DM (47206) is not mapped — no DM change recommended."
        obs_sv = f"{est_heat_starts} värmestarter/dygn (+ {est_hw_starts} VV-starter), median/snitt gångtid {cycle_ref_min:.0f} min, korta körningar (<10 min): {short_cycles}."
        obs_en = f"{est_heat_starts} heating starts/day (+ {est_hw_starts} HW starts), median/avg run {cycle_ref_min:.0f} min, short cycles (<10 min): {short_cycles}."

        if cpr_status == "warning":
            score -= 15
            rec_sv = (
                f"Verklig kortcykling upptäckt. {gm_info_sv} Kontrollera öppna radiatorventiler/flöde"
                + (f" och överväg att sänka start-GM från {float(real_start_gm):.0f} GM." if real_start_gm is not None else ".")
            )
            rec_en = (
                f"Short cycling detected. {gm_info_en} Check open radiator valves/flow"
                + (f" and consider lowering start DM below {float(real_start_gm):.0f} DM." if real_start_gm is not None else ".")
            )
            cards.append({
                "id": "compressor_starts",
                "level": "warn",
                "status": cpr_status,
                "confidence": "high" if total_h >= 18.0 else "medium",
                "saving_kr_yr": 0,
                "title_sv": f"Kortcykling upptäckt ({short_cycles} korta körningar < 10 min)",
                "title_en": f"Short cycling detected ({short_cycles} runs < 10 min)",
                "body_sv": f"Observation: {obs_sv} Bedömning: {rec_sv}",
                "body_en": f"Observation: {obs_en} Assessment: {rec_en}",
            })
        elif cpr_status == "attention":
            score -= 8
            cards.append({
                "id": "compressor_starts",
                "level": "tip",
                "status": cpr_status,
                "confidence": "high" if total_h >= 18.0 else "medium",
                "saving_kr_yr": 0,
                "title_sv": f"Kompressordrift: Bevaka ({est_heat_starts} värmestarter/dygn, {cycle_ref_min:.0f} min)",
                "title_en": f"Compressor cycling: Monitor ({est_heat_starts} heat starts/day, {cycle_ref_min:.0f} min)",
                "body_sv": f"Observation: {obs_sv} Bedömning: Något korta gångtider vid många starter. {gm_info_sv} Följ utvecklingen i 2–3 dygn innan eventuell justering.",
                "body_en": f"Observation: {obs_en} Assessment: Moderately short runs. {gm_info_en} Monitor for 2–3 days before adjusting.",
            })
        elif cpr_status in ("good", "monitor"):
            cards.append({
                "id": "compressor_starts",
                "level": "ok",
                "status": cpr_status,
                "confidence": "high" if total_h >= 18.0 else "medium",
                "saving_kr_yr": 0,
                "title_sv": f"Kompressordrift: {'Bra' if cpr_status == 'good' else 'Normal'} ({est_heat_starts} värmestarter/dygn, {cycle_ref_min:.0f} min)",
                "title_en": f"Compressor operation: {'Good' if cpr_status == 'good' else 'Normal'} ({est_heat_starts} heat starts/day, {cycle_ref_min:.0f} min)",
                "body_sv": f"Observation: {obs_sv} Bedömning: Inga tydliga tecken på skadlig kortcykling. {gm_info_sv} Rekommendation: Behåll nuvarande inställning.",
                "body_en": f"Observation: {obs_en} Assessment: No evidence of harmful short cycling. {gm_info_en} Recommendation: Keep current start setting.",
            })

    # Rule 2: GP1 Standby Speed (Floor-aware!) & Heating-Only Medium ΔT
    vb_dt_med = stats_24h.get("median_vb_dt")
    if vb_dt_med is not None:
        vb_dt_avg = vb_dt_med
    gp1_now = telemetry.get("supply_pump_speed")
    cpr_running_now = bool(telemetry.get("compressor_running"))
    # v1.9.25: no GP1 standby card. NibePilot reads GP1's live speed, not
    # the standby setting (menu 5.1.11), so it cannot judge the setting.
    _ = (gp1_now, cpr_running_now)

    # v1.9.25: NIBE: in Auto GP1 sets its own speed for the best
    # supply/return difference (F series: temperature differential in
    # menu 5.1.14). NibePilot cannot read GP1's mode or that setting, so
    # a low or normal ΔT gets no card. Only a high ΔT is shown: it points
    # at too little flow (strainer, closed valves) whatever the mode.
    vb_low, vb_high = (3.0, 5.5) if emitter_sizing == "floor" else (5.0, 9.0)
    _ = vb_low
    if vb_dt_avg is not None and float(vb_dt_avg) > vb_high:
        score -= 10
        cards.append({
            "id": "vb_dt",
            "level": "warn",
            "saving_kr_yr": 0,
            "title_sv": f"Högt värmebärar-ΔT ({float(vb_dt_avg):.1f} K)",
            "title_en": f"High heating medium ΔT ({float(vb_dt_avg):.1f} K)",
            "body_sv": f"Över {vb_high:.0f} K mellan framledning och retur tyder ofta på för lite flöde. Kontrollera smutsfiltret på värmesidan och att termostatventilerna är öppna. I läge Auto styr pumpen själv GP1 mot sitt eget ΔT (NIBE, meny 5.1.14 på F-serien), så ändra inte farten för hand.",
            "body_en": f"More than {vb_high:.0f} K between supply and return often means too little flow. Check the heating-side strainer and that the radiator valves are open. In Auto the pump sets GP1 itself towards its own ΔT (NIBE, menu 5.1.14 on the F series), so do not change the speed by hand.",
        })

    # Rule 3: Ground-source Brine ΔT (BT10 - BT11)
    if ptype == "ground" and kb_dt_avg is not None:
        if float(kb_dt_avg) < 2.0:
            score -= 6
            extra_potential_yr += 180
            cards.append({
                "id": "kb_dt",
                "level": "tip",
                "saving_kr_yr": 180,
                "title_sv": f"Lågt köldbärar-ΔT ({float(kb_dt_avg):.1f} K)",
                "title_en": f"Low brine ΔT ({float(kb_dt_avg):.1f} K)",
                "body_sv": "NIBE anger 2–5 K mellan köldbärare in och ut (BT10/BT11). Under 2 K går GP2 troligen onödigt fort; låt pumpen styra GP2 automatiskt eller sänk farten något.",
                "body_en": "NIBE gives 2–5 K between brine in and out (BT10/BT11). Below 2 K GP2 probably runs faster than needed; let the pump control GP2 automatically or lower the speed slightly.",
            })
        elif float(kb_dt_avg) > 5.0:
            score -= 10
            extra_potential_yr += 350
            cards.append({
                "id": "kb_dt",
                "level": "warn",
                "saving_kr_yr": 350,
                "title_sv": f"Högt köldbärar-ΔT ({float(kb_dt_avg):.1f} K)",
                "title_en": f"High brine ΔT ({float(kb_dt_avg):.1f} K)",
                "body_sv": "NIBE anger 2–5 K mellan köldbärare in och ut (BT10/BT11). Över 5 K: rengör smutsfiltret på köldbärarsidan och kontrollera trycket; låt pumpen styra GP2 automatiskt.",
                "body_en": "NIBE gives 2–5 K between brine in and out (BT10/BT11). Above 5 K: clean the brine strainer and check the pressure; let the pump control GP2 automatically.",
            })

    # Rule 4 (v1.9.25): curve advice from measured data, not a table.
    # NIBE: if the room temperature changes with the outdoor temperature,
    # change the curve slope one step; if it is consistently too cold or
    # too warm, change the offset one step; wait 24 h between changes.
    curve_fit = _curve_fit(history_rows, config, cur_curve)
    fit_card = _curve_fit_card(curve_fit, cur_curve, str(prof.get("pump_series") or ""))
    if fit_card:
        if fit_card["level"] == "tip":
            score -= 5
        cards.append(fit_card)

    # Rule 5: Thermal Mass vs Electricity Price Horizon Tuning
    if pr_cfg.get("enabled", False):
        cur_win = int(pr_cfg.get("window_hours", 14))
        if cur_win < rec_win_min - 1 or cur_win > rec_win_max + 2:
            cards.append({
                "id": "thermal_mass_horizon",
                "level": "tip",
                "saving_kr_yr": 150,
                "title_sv": f"Anpassa elprishorisonten efter husets stomme ({mass_sv})",
                "title_en": f"Tune price horizon to your {mass_en}",
                "body_sv": f"Med {mass_sv.lower()} passar elprishorisont {rec_win_min}–{rec_win_max} h och max sänkning {rec_cut_k:.1f} K bäst (du kör {cur_win} h idag).",
                "body_en": f"With {mass_en.lower()}, a {rec_win_min}–{rec_win_max}h price window and {rec_cut_k:.1f} K max cut work best (currently {cur_win}h).",
            })
            extra_potential_yr += 150

    # Rule 6: Multi-floor Room Balance (Main S1 + Extra Floor/Room 1 & 2)
    room_readings: List[Tuple[str, float]] = []
    if telemetry.get("indoor_temp_s1") is not None:
        room_readings.append(("Huvudgivare S1", float(telemetry["indoor_temp_s1"])))
    if telemetry.get("extra_room_1") is not None:
        room_readings.append((str(hp.get("extra_room_1_label") or "Övervåning"), float(telemetry["extra_room_1"])))
    if telemetry.get("extra_room_2") is not None:
        room_readings.append((str(hp.get("extra_room_2_label") or "Källare / Sovrum"), float(telemetry["extra_room_2"])))

    if len(room_readings) >= 2:
        warmest = max(room_readings, key=lambda x: x[1])
        coldest = min(room_readings, key=lambda x: x[1])
        diff_r = round(warmest[1] - coldest[1], 1)
        if diff_r >= 2.0:
            score -= 7
            save_bal = round(cost_year_sek * 0.03, 0)
            extra_potential_yr += save_bal
            cards.append({
                "id": "room_balance",
                "level": "tip",
                "saving_kr_yr": save_bal,
                "title_sv": f"Obalans mellan våningar ({diff_r:.1f} °C skillnad)",
                "title_en": f"Floor temperature imbalance ({diff_r:.1f} °C spread)",
                "body_sv": f"{warmest[0]} ({warmest[1]:.1f} °C) är {diff_r:.1f} °C varmare än {coldest[0]} ({coldest[1]:.1f} °C). Stryp returen något i varmaste rummet istället för att höja värmekurvan.",
                "body_en": f"{warmest[0]} ({warmest[1]:.1f}°C) is {diff_r:.1f}°C warmer than {coldest[0]} ({coldest[1]:.1f}°C). Slightly throttle flow in the warmest room instead of raising the heat curve.",
            })

    # Rule 7: Smart Modules Potential & Aux Heater
    if not pr_cfg.get("enabled", False):
        pot_pr = round(cost_year_sek * 0.09, 0)
        extra_potential_yr += pot_pr
        cards.append({
            "id": "enable_price",
            "level": "tip",
            "saving_kr_yr": pot_pr,
            "title_sv": "NibePilots elprisstyrning är avstängd",
            "title_en": "NibePilot electricity price optimization is OFF",
            "body_sv": f"Avser NibePilots egen modul (kan även testas riskfritt i Simuleringsläge). Att flytta värmen till billiga timmar ger schablonmässigt 7–12 % (~{pot_pr:.0f} kr/år) mot en fast värmekurva utan prisstyrning (ej jämfört med NIBE:s egen Smart prisanpassning).",
            "body_en": f"Refers to NibePilot's own module (safe to try in Simulation mode too). Shifting heat to cheap hours is a rough estimate of 7–12% (~{pot_pr:.0f} SEK/yr) vs a fixed curve without price control (not measured against NIBE Smart Price Adaption).",
        })

    if not hw_cfg.get("enabled", False):
        pot_hw = round(cost_year_sek * 0.05, 0)
        extra_potential_yr += pot_hw
        cards.append({
            "id": "enable_vvai",
            "level": "tip",
            "saving_kr_yr": pot_hw,
            "title_sv": "NibePilots VV-AI (smart varmvatten) är avstängd",
            "title_en": "NibePilot VV-AI smart hot water is OFF",
            "body_sv": f"Avser NibePilots egen modul (kan testas i Simuleringsläge). VV-AI lär sig duschvanor och laddar under billiga timmar — schablonuppskattning ~{pot_hw:.0f} kr/år mot fast varmvattenladdning utan prisstyrning.",
            "body_en": f"Refers to NibePilot's own module (safe to try in Simulation mode). VV-AI learns shower patterns and charges during cheap hours — rough estimate ~{pot_hw:.0f} SEK/yr vs fixed hot water charging without price control.",
        })

    if aux_kwh_24h > 1.0 and avg_out > -6.0:
        score -= 12
        pot_aux = round(aux_kwh_24h * 60.0 * eff_price, 0)
        extra_potential_yr += pot_aux
        aux_note_sv = (
            " (uppskattning — elpatroneffekten är inte mappad, energin är beräknad som timmar × 3,0 kW)"
            if aux_kwh_estimated
            else " (mätt värde från elpatroneffekten)"
        )
        aux_note_en = (
            " (estimate — aux heater power is not mapped, energy estimated as hours × 3.0 kW)"
            if aux_kwh_estimated
            else " (measured from aux heater power)"
        )
        cards.append({
            "id": "aux_heater",
            "level": "warn",
            "saving_kr_yr": pot_aux,
            # P3-22 (v1.9.13): savings are estimates, never measured.
            "saving_estimated": True,
            "aux_kwh_estimated": aux_kwh_estimated,
            "title_sv": f"Elpatronen har gått ({aux_kwh_24h:.1f} kWh senaste 24 h)",
            "title_en": f"Auxiliary heater ran ({aux_kwh_24h:.1f} kWh in 24h)",
            "body_sv": "Elpatronen användes trots relativt milt väder. Kontrollera Stopp tillsats (47376). Är den högre än huset behöver kan du sänka den." + aux_note_sv,
            "body_en": "Backup electric heater ran despite mild weather. Check Stop Additive (47376). If it is higher than the house needs, you can lower it." + aux_note_en,
        })

    # v1.9.17: borehole health (ground source only), from daily history.
    bh_score, bh_cards = _borehole_health(config, daily_rows or [])
    score -= bh_score
    cards.extend(bh_cards)

    score = max(35, min(100, score))
    capped_extra_potential_yr = min(extra_potential_yr, round(cost_year_sek * 0.25, 0)) if cost_year_sek > 0 else extra_potential_yr

    # P3-22 (v1.9.13): every kr/yr saving in this advisor is a template
    # estimate (year projection x210 heating days / x7 months, "5 % per
    # °C", ...), never a measured saving. Mark each card so the UI can
    # say so instead of presenting estimates as measured savings.
    for card in cards:
        if "saving_kr_yr" in card:
            card.setdefault("saving_estimated", True)

    return {
        "health_score": score,
        "aux_heater_kwh_24h": round(aux_kwh_24h, 2),
        "aux_heater_kwh_estimated": aux_kwh_estimated,
        "savings_estimated": True,
        "savings_note_sv": "Alla besparingar (kr/år) är uppskattningar enligt schabloner, inte uppmätta värden.",
        "savings_note_en": "All savings (SEK/year) are template estimates, not measured values.",
        "curve_fit": curve_fit,
        "recommended_curve_min": rec_curve_min,
        "recommended_curve_max": rec_curve_max,
        "recommended_gp1_standby_min": rec_gp1_min,
        "recommended_gp1_standby_max": rec_gp1_max,
        "energy_class": energy_class,
        "ref_kwh_m2_min": ref_kwh_m2_min,
        "ref_kwh_m2_max": ref_kwh_m2_max,
        "energy": {
            "kwh_24h": kwh_24h,
            "energy_source": energy_source,
            # P3-22 (v1.9.13): month/year projections are estimates.
            "is_estimate": True,
            "measured_hours": round(meter_h, 1) if measured_kwh_24h is not None else 0.0,
            "cost_24h_sek": cost_24h_sek,
            "kwh_month_est": kwh_month_est,
            "cost_month_sek": cost_month_sek,
            "kwh_year_est": kwh_year_est,
            "cost_year_sek": cost_year_sek,
            "kwh_per_m2_yr": kwh_per_m2_yr,
            "avg_day_price": round(mean_all_p, 2),
            "avg_run_price": round(mean_run_p, 2),
            "price_vs_avg_pct": price_vs_avg_pct,
            "saved_pct": round(saved_pct, 1),
            "saved_sek_month": saved_sek_month,
            "saved_sek_year": saved_sek_year,
            "extra_potential_kr_yr": round(capped_extra_potential_yr, 0),
        },
        "temp_scale": {
            "current_target_c": target_indoor,
            "pct_per_degree": pct_per_deg,
            "base_month_kwh": kwh_month_est,
            "base_month_sek": cost_month_sek,
            "base_year_sek": cost_year_sek,
            "rows": temp_scale,
        },
        "room_readings": [{"name": n, "temp_c": round(v, 1)} for n, v in room_readings],
        "cards": cards,
    }


CURVE_FIT_MIN_DAYS = 5.0
CURVE_FIT_MIN_HOURS = 60.0
CURVE_FIT_SLOPE_K = 1.5
CURVE_FIT_OFFSET_K = 1.0
CURVE_FIT_SHARE = 0.7
CURVE_FIT_MIN_SPREAD_C = 5.0


def _is_non_heating_priority(val: Any) -> bool:
    s = str(val or "").strip().lower()
    if not s:
        return False
    if s in ("hotwater", "hot_water", "hot water", "varmvatten", "vv", "20", "cooling", "kylning", "pool"):
        return True
    return any(tok in s for tok in ("hot water", "hotwater", "varmvatten", "cool", "kyl", "pool"))


def _curve_fit(history_rows: List[Dict[str, Any]], config: Dict[str, Any], cur_curve: float) -> Dict[str, Any]:
    """v1.9.25: does the heating curve fit the house? From the last 7 days.

    For every heating sample (outdoor below the heating stop, not hot
    water) the extra offset the house needed beyond the base offset is
    (live offset - base offset) + (target - indoor): one offset step moves
    the room roughly 1 °C. If that need grows as it gets colder, the
    slope is wrong (curve); if it is steady, the offset is wrong.
    """
    ps = config.get("pump_settings") or {}
    target = float((config.get("indoor") or {}).get("target_s1", 21.0))
    stop = float(ps.get("stop_heating_outdoor_c", 17.0) or 17.0)
    base = float(ps.get("base_offset_s1", 0.0) or 0.0)
    out: Dict[str, Any] = {"status": "no_data", "days": 0.0, "hours": 0.0}
    rows = [r for r in (history_rows or []) if isinstance(r, dict) and r.get("ts") is not None]
    if len(rows) < 2:
        return out
    rows.sort(key=lambda r: float(r["ts"]))
    gaps = sorted(float(b["ts"]) - float(a["ts"]) for a, b in zip(rows, rows[1:]))
    step = max(60.0, min(3600.0, gaps[len(gaps) // 2] if gaps else 600.0))
    if not any(r.get("indoor_temp_s1") is not None for r in rows):
        out["status"] = "no_indoor"
        return out
    heat = [
        r for r in rows
        if r.get("indoor_temp_s1") is not None and r.get("offset_s1") is not None
        and r.get("outdoor_temp") is not None and float(r["outdoor_temp"]) < stop - 1.0
        and not _is_non_heating_priority(r.get("priority_mode"))
    ]
    days = (float(rows[-1]["ts"]) - float(rows[0]["ts"])) / 86400.0
    hours = len(heat) * step / 3600.0
    out.update({"days": round(days, 1), "hours": round(hours, 0)})
    if days < CURVE_FIT_MIN_DAYS or hours < CURVE_FIT_MIN_HOURS:
        out["status"] = "too_little"
        return out
    devs = [(float(r["offset_s1"]) - base) + (target - float(r["indoor_temp_s1"])) for r in heat]
    mean_dev = sum(devs) / len(devs)
    share_pos = sum(1 for d in devs if d > 0.5) / len(devs)
    share_neg = sum(1 for d in devs if d < -0.5) / len(devs)
    by_out = sorted(zip((float(r["outdoor_temp"]) for r in heat), devs))
    third = max(1, len(by_out) // 3)
    cold, mild = by_out[:third], by_out[-third:]
    cold_out = sum(o for o, _ in cold) / len(cold)
    mild_out = sum(o for o, _ in mild) / len(mild)
    slope = sum(d for _, d in cold) / len(cold) - sum(d for _, d in mild) / len(mild)
    spread = mild_out - cold_out
    status = "ok"
    if spread >= CURVE_FIT_MIN_SPREAD_C and slope >= CURVE_FIT_SLOPE_K:
        status = "raise_curve"
    elif spread >= CURVE_FIT_MIN_SPREAD_C and slope <= -CURVE_FIT_SLOPE_K:
        status = "lower_curve"
    elif mean_dev >= CURVE_FIT_OFFSET_K and share_pos >= CURVE_FIT_SHARE:
        status = "raise_offset"
    elif mean_dev <= -CURVE_FIT_OFFSET_K and share_neg >= CURVE_FIT_SHARE:
        status = "lower_offset"
    out.update({
        "status": status,
        "mean_extra_k": round(mean_dev, 1),
        "slope_k": round(slope, 1),
        "cold_out_c": round(cold_out, 1),
        "mild_out_c": round(mild_out, 1),
        "spread_c": round(spread, 1),
        "base_offset": base,
        "curve": cur_curve,
    })
    return out


def _curve_fit_card(fit: Dict[str, Any], cur_curve: float, series: str) -> Optional[Dict[str, Any]]:
    st = fit.get("status")
    menu = "1.30.1" if series == "s_series" else "1.9.1"
    nibe_sv = f"NIBE: ändras innetemperaturen med utetemperaturen, ändra kurvans lutning ett steg; är det jämnt för kallt eller varmt, ändra förskjutningen ett steg. Vänta ett dygn mellan ändringar (meny {menu})."
    nibe_en = f"NIBE: if the room temperature changes with the outdoor temperature, change the curve slope one step; if it is consistently too cold or too warm, change the offset one step. Wait a day between changes (menu {menu})."
    c = f"{cur_curve:.0f}"
    if st in ("no_data", "no_indoor"):
        return {
            "id": "curve_fit", "level": "info", "saving_kr_yr": 0,
            "title_sv": f"Värmekurva {c}: ingen bedömning än",
            "title_en": f"Heating curve {c}: no assessment yet",
            "body_sv": "NibePilot bedömer kurvan från innetemperaturen. Koppla en innegivare (Inne S1) så kommer en bedömning efter några dygn.",
            "body_en": "NibePilot judges the curve from the indoor temperature. Map an indoor sensor (Indoor S1) and an assessment follows after a few days.",
        }
    if st == "too_little":
        return {
            "id": "curve_fit", "level": "info", "saving_kr_yr": 0,
            "title_sv": f"Värmekurva {c}: samlar mätdata",
            "title_en": f"Heating curve {c}: collecting data",
            "body_sv": f"Bedömningen kräver minst {CURVE_FIT_MIN_DAYS:.0f} dygn och {CURVE_FIT_MIN_HOURS:.0f} värmetimmar. Hittills {fit.get('days', 0):.1f} dygn och {fit.get('hours', 0):.0f} timmar.",
            "body_en": f"The assessment needs at least {CURVE_FIT_MIN_DAYS:.0f} days and {CURVE_FIT_MIN_HOURS:.0f} heating hours. So far {fit.get('days', 0):.1f} days and {fit.get('hours', 0):.0f} hours.",
        }
    extra = float(fit.get("mean_extra_k", 0.0))
    slope = float(fit.get("slope_k", 0.0))
    cold_o, mild_o = fit.get("cold_out_c"), fit.get("mild_out_c")
    if st == "ok":
        spread = float(fit.get("spread_c") or 0.0)
        if spread >= CURVE_FIT_MIN_SPREAD_C:
            body_sv = f"Senaste veckan höll huset måltemperaturen utan att NibePilot behövde lägga till mer än ±1 K i snitt (nu {extra:+.1f} K), både när det var kallt och milt. Behåll kurvan."
            body_en = f"Last week the house held its target without NibePilot adding more than ±1 K on average (now {extra:+.1f} K), in cold and mild weather alike. Keep the curve."
        else:
            body_sv = f"Senaste veckan höll huset måltemperaturen utan att NibePilot behövde lägga till mer än ±1 K i snitt (nu {extra:+.1f} K). Utetemperaturen varierade mindre än {CURVE_FIT_MIN_SPREAD_C:.0f} °C, så lutningen prövas först vid större väderomslag. Behåll kurvan."
            body_en = f"Last week the house held its target without NibePilot adding more than ±1 K on average (now {extra:+.1f} K). Outdoor temperature varied less than {CURVE_FIT_MIN_SPREAD_C:.0f} °C, so the slope is only tested on wider weather swings. Keep the curve."
        return {
            "id": "curve_fit", "level": "ok", "saving_kr_yr": 0,
            "title_sv": f"Värmekurva {c} passar huset",
            "title_en": f"Heating curve {c} fits the house",
            "body_sv": body_sv,
            "body_en": body_en,
        }
    if st in ("raise_curve", "lower_curve"):
        up = st == "raise_curve"
        return {
            "id": "curve_fit", "level": "tip", "saving_kr_yr": 0,
            "title_sv": f"Värmekurva {c}: prova {'ett steg högre' if up else 'ett steg lägre'}",
            "title_en": f"Heating curve {c}: try one step {'higher' if up else 'lower'}",
            "body_sv": f"Huset behövde {abs(slope):.1f} K {'mer' if up else 'mindre'} tillägg vid kallt väder (snitt {cold_o} °C) än vid milt (snitt {mild_o} °C). Det tyder på att kurvans lutning är för {'flack' if up else 'brant'}. {nibe_sv}",
            "body_en": f"The house needed {abs(slope):.1f} K {'more' if up else 'less'} extra in cold weather (average {cold_o} °C) than in mild weather (average {mild_o} °C). That points to a curve slope that is too {'flat' if up else 'steep'}. {nibe_en}",
        }
    up = st == "raise_offset"
    return {
        "id": "curve_fit", "level": "tip", "saving_kr_yr": 0,
        "title_sv": f"Kurvan passar, men grundförskjutningen bör {'höjas' if up else 'sänkas'} ett steg",
        "title_en": f"The curve fits, but the base offset should go one step {'up' if up else 'down'}",
        "body_sv": f"Huset behövde i snitt {extra:+.1f} K utöver grundförskjutningen, lika mycket i kallt som milt väder. Då är lutningen rätt och det är förskjutningen som ska ändras (Grundförskjutning S1 på sidan Värmekurva). {nibe_sv}",
        "body_en": f"The house needed {extra:+.1f} K beyond the base offset on average, the same in cold and mild weather. The slope is right; it is the offset that should change (Base offset S1 on the Heating curve page). {nibe_en}",
    }


def _avg(vals: List[float]) -> Optional[float]:
    return sum(vals) / len(vals) if vals else None


def _borehole_health(config: Dict[str, Any], daily_rows: List[Dict[str, Any]]) -> "tuple[int, List[Dict[str, Any]]]":
    """v1.9.17: compare the last 14 days' brine-in with the same days a
    year ago, and flag very cold brine. Needs measured daily rows only;
    nothing is shown without enough data (never guessed)."""
    prof = config.get("pump_profile", {}) or {}
    if prof.get("pump_type", "ground") != "ground" or not daily_rows:
        return 0, []
    from datetime import date, timedelta

    by_day: Dict[str, Dict[str, Any]] = {}
    for r in daily_rows:
        d = str(r.get("day") or "")
        if d:
            by_day[d] = r
    if not by_day:
        return 0, []
    last = max(by_day)
    try:
        end = date.fromisoformat(last)
    except ValueError:
        return 0, []

    def window(center_end: date, days: int, key: str) -> List[float]:
        out: List[float] = []
        for i in range(days):
            r = by_day.get((center_end - timedelta(days=i)).isoformat())
            v = r.get(key) if r else None
            if isinstance(v, (int, float)):
                out.append(float(v))
        return out

    score = 0
    cards: List[Dict[str, Any]] = []
    recent = window(end, 14, "brine_in_avg")
    year_ago = window(end - timedelta(days=365), 14, "brine_in_avg")
    out_recent = window(end, 14, "outdoor_avg")
    out_year = window(end - timedelta(days=365), 14, "outdoor_avg")
    if len(recent) >= 7 and len(year_ago) >= 7:
        diff = (_avg(recent) or 0.0) - (_avg(year_ago) or 0.0)
        out_diff = None
        if len(out_recent) >= 7 and len(out_year) >= 7:
            out_diff = (_avg(out_recent) or 0.0) - (_avg(out_year) or 0.0)
        if diff <= -1.5:
            score += 6
            ctx_sv = f" Ute var det {out_diff:+.1f} °C jämfört med i fjol." if out_diff is not None else ""
            ctx_en = f" Outdoor was {out_diff:+.1f} °C compared with last year." if out_diff is not None else ""
            cards.append({
                "id": "borehole_trend",
                "level": "warn",
                "title_sv": f"Borrhålet är {abs(diff):.1f} °C kallare än samma tid i fjol",
                "title_en": f"The borehole is {abs(diff):.1f} °C colder than the same time last year",
                "body_sv": "Köldbäraren in (BT10) har varit kallare de senaste 14 dygnen än samma period för ett år sedan." + ctx_sv
                + " Är det mycket kallare ute förklarar det oftast saken. Annars kan hålet vara för kort för husets behov, eller flödet i kollektorn för lågt.",
                "body_en": "Brine in (BT10) has been colder over the last 14 days than the same period a year ago." + ctx_en
                + " A much colder winter usually explains it. Otherwise the borehole may be too short for the house, or the collector flow too low.",
            })
    recent_min = window(end, 14, "brine_in_min")
    if recent_min and min(recent_min) <= -5.0:
        score += 6
        lo = min(recent_min)
        cards.append({
            "id": "brine_cold",
            "level": "warn",
            "title_sv": f"Köldbäraren har varit nere på {lo:.1f} °C",
            "title_en": f"Brine has been down to {lo:.1f} °C",
            "body_sv": "Under -5 °C in till pumpen går den sämre och närmar sig pumpens larmgräns för låg köldbärare. Kontrollera köldbärarpumpen (GP2), tryck och frostskydd, och att borrhålet räcker.",
            "body_en": "Below -5 °C brine in, the pump runs less efficiently and approaches its low-brine alarm limit. Check the brine pump (GP2), pressure and antifreeze, and that the borehole is large enough.",
        })
    return score, cards
