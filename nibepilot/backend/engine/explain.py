"""Plain-language explanation of a control cycle (v1.9.17).

Turns the evaluation into one readable sentence per language: what
NibePilot changed (or would change), from what to what, and why, broken
down by module, plus the house state it was based on. Pure function, no
I/O, so it can be unit tested and reused by the log, the UI and HA.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

_HW_MODE_SV = {"economy": "Ekonomi", "normal": "Normal", "luxury": "Lyx", "blocked": "paus", "off": "paus"}
_HW_MODE_EN = {"economy": "Economy", "normal": "Normal", "luxury": "Luxury", "blocked": "paused", "off": "paused"}
_LEVEL_SV = {"cheap": "billigt", "normal": "normalt", "expensive": "dyrt", "very_cheap": "mycket billigt", "very_expensive": "mycket dyrt"}


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def _k(v: float, sv: bool) -> str:
    s = f"{v:+.1f}"
    return s.replace(".", ",") if sv else s


def _f(v: float, nd: int, sv: bool) -> str:
    s = f"{v:.{nd}f}"
    return s.replace(".", ",") if sv else s


def _parts(evaluation: Dict[str, Any], sv: bool) -> List[str]:
    """Non-zero module contributions to the S1 curve offset."""
    comb = evaluation.get("combined") or {}
    out: List[str] = []
    base = _num(comb.get("base_offset_s1"))
    if base:
        out.append(f"{'grund' if sv else 'base'} {_k(base, sv)}")
    price = evaluation.get("price") or {}
    p_off = _num(price.get("offset"))
    if p_off:
        cur, avg = _num(price.get("current_price")), _num(price.get("avg_price"))
        lvl = str(price.get("level") or "")
        detail = ""
        lvl_txt = _LEVEL_SV.get(lvl, lvl) if sv else lvl.replace("_", " ")
        plan_p, plan_med = _num(price.get("plan_hour_price")), _num(price.get("plan_median"))
        if plan_p is not None and plan_med is not None:
            # v1.9.41: show what the hourly plan compared, not the 48 h mean
            detail = (
                f" ({lvl_txt}: {'timpris' if sv else 'hour price'} {_f(plan_p, 2, sv)} kr/kWh, "
                f"median ±24 h {_f(plan_med, 2, sv)})"
            )
        elif cur is not None:
            avg_txt = f", {'snitt' if sv else 'avg'} {_f(avg, 2, sv)}" if avg is not None else ""
            detail = f" ({lvl_txt}: {_f(cur, 2, sv)} kr/kWh{avg_txt})"
        out.append(f"{'elpris' if sv else 'price'} {_k(p_off, sv)}{detail}")
    indoor = evaluation.get("indoor") or {}
    i_off = _num(indoor.get("offset_s1"))
    if i_off:
        t_in, t_tg = _num(indoor.get("indoor_temp_s1")), _num(indoor.get("target_s1"))
        detail = ""
        if t_in is not None and t_tg is not None:
            detail = f" ({_f(t_in, 1, sv)} °C, {'mål' if sv else 'target'} {_f(t_tg, 1, sv)})"
        out.append(f"{'inne' if sv else 'indoor'} {_k(i_off, sv)}{detail}")
    weather = evaluation.get("weather") or {}
    w_off = _num(weather.get("offset"))
    if w_off:
        fc = _num(weather.get("forecast_temp"))
        w_wind_c = _num(weather.get("wind_component"))
        w_wind = _num(weather.get("forecast_wind"))
        w_details: List[str] = []
        if fc is not None:
            w_details.append(f"{'prognos' if sv else 'forecast'} {_f(fc, 1, sv)} °C")
        if w_wind_c is not None and w_wind_c >= 0.2 and w_wind is not None:
            w_details.append(f"{'vind' if sv else 'wind'} {_f(w_wind, 1, sv)} m/s")
        detail = f" ({', '.join(w_details)})" if w_details else ""
        out.append(f"{'väder' if sv else 'weather'} {_k(w_off, sv)}{detail}")
    solar = evaluation.get("solar") or {}
    s_off = _num(solar.get("boost_applied"))
    if s_off:
        out.append(f"{'solöverskott' if sv else 'solar surplus'} {_k(s_off, sv)}")
    return out


def _state(telemetry: Dict[str, Any], sv: bool) -> str:
    bits: List[str] = []
    out_t = _num(telemetry.get("outdoor_temp"))
    if out_t is not None:
        bits.append(f"{'ute' if sv else 'outdoor'} {_f(out_t, 1, sv)} °C")
    sup = _num(telemetry.get("supply_temp_s1"))
    if sup is not None:
        bits.append(f"{'framledning' if sv else 'supply'} {_f(sup, 1, sv)} °C")
    dm = _num(telemetry.get("degree_minutes"))
    if dm is not None and telemetry.get("degree_minutes_is_measured", True) is not False:
        bits.append(f"{'gradminuter' if sv else 'degree minutes'} {dm:.0f}")
    hw = _num(telemetry.get("hotwater_top"))
    if hw is not None:
        bits.append(f"{'varmvatten' if sv else 'hot water'} {_f(hw, 1, sv)} °C")
    return ", ".join(bits)


def explain_cycle(
    mode: str,
    telemetry: Dict[str, Any],
    evaluation: Dict[str, Any],
    actions: Optional[List[Dict[str, Any]]] = None,
    blocked_reason_sv: str = "",
    blocked_reason_en: str = "",
    hw_controllable: Optional[bool] = None,
) -> Tuple[str, str]:
    """Return (sv, en) plain-language text for one control cycle.

    mode: "active" (actions were written), "simulation" (proposal only).
    """
    comb = evaluation.get("combined") or {}
    new = _num(comb.get("offset_s1"))
    cur = _num(telemetry.get("current_offset_s1"))
    hw = evaluation.get("hotwater") or {}
    texts: Dict[bool, str] = {}
    for sv in (True, False):
        segs: List[str] = []
        blk_reason = str(blocked_reason_sv if sv else blocked_reason_en or "").strip()
        if new is not None:
            changed = cur is None or abs(new - cur) >= 0.05
            if mode == "active":
                if blk_reason:
                    shown_cur = _k(cur if cur is not None else new, sv)
                    want_note = (
                        f" ({'önskat' if sv else 'target'}: {_k(new, sv)} K)"
                        if (cur is not None and changed)
                        else ""
                    )
                    reason_dot = blk_reason if blk_reason.endswith(".") else f"{blk_reason}."
                    segs.append(
                        f"{'Skrivning blockerad — kurvjusteringen S1 ligger kvar på' if sv else 'Writes blocked — curve offset S1 stays at'} "
                        f"{shown_cur} K{want_note}. {reason_dot}"
                    )
                elif changed and actions:
                    frm = f" {'från' if sv else 'from'} {_k(cur, sv)}" if cur is not None else ""
                    segs.append(
                        f"{'Ändrade kurvjusteringen S1' if sv else 'Changed curve offset S1'}{frm} "
                        f"{'till' if sv else 'to'} {_k(new, sv)} K."
                    )
                elif cur is not None and changed:
                    segs.append(
                        f"{'Kurvjusteringen S1 ligger kvar på' if sv else 'Curve offset S1 stays at'} "
                        f"{_k(cur, sv)} K ({'inväntar skrivning till' if sv else 'awaiting write to'} {_k(new, sv)} K)."
                    )
                else:
                    segs.append(
                        f"{'Kurvjusteringen S1 ligger kvar på' if sv else 'Curve offset S1 stays at'} {_k(new, sv)} K."
                    )
            else:
                if changed:
                    frm = f" {'från' if sv else 'from'} {_k(cur, sv)}" if cur is not None else ""
                    segs.append(
                        f"{'Skulle ändra kurvjusteringen S1' if sv else 'Would change curve offset S1'}{frm} "
                        f"{'till' if sv else 'to'} {_k(new, sv)} K."
                    )
                else:
                    segs.append(
                        f"{'Ingen ändring behövs, kurvjusteringen S1 är' if sv else 'No change needed, curve offset S1 is'} {_k(new, sv)} K."
                    )
        parts = _parts(evaluation, sv)
        if parts:
            segs.append(f"{'Varför' if sv else 'Why'}: " + ", ".join(parts) + ".")
        indoor = evaluation.get("indoor") or {}
        if indoor.get("draft_guard_active"):
            frozen = _num(indoor.get("draft_guard_frozen_s1"))
            rem = indoor.get("draft_guard_remaining_min")
            drop = _num(indoor.get("draft_guard_drop_c"))
            details: List[str] = []
            if drop is not None and frozen is not None:
                details.append(
                    f"{'snabbt fall' if sv else 'rapid drop'} -{_f(drop, 1, sv)} °C → {'håller' if sv else 'holding'} {_f(frozen, 1, sv)} °C"
                )
            elif frozen is not None:
                details.append(f"{'håller' if sv else 'holding'} {_f(frozen, 1, sv)} °C")
            if rem is not None:
                details.append(f"{rem} min {'kvar' if sv else 'left'}")
            suffix = f" ({', '.join(details)})" if details else ""
            segs.append(f"{'Vädringsskydd aktivt' if sv else 'Draft guard active'}{suffix}.")
        if comb.get("heater_guard_active") or comb.get("peak_shaving_active") or comb.get("alarm_paused"):
            guard_reason = str(comb.get("reason_sv" if sv else "reason_en") or "").strip()
            if guard_reason:
                segs.append(guard_reason if guard_reason.endswith(".") else guard_reason + ".")
        hg = comb.get("heater_guard") if isinstance(comb.get("heater_guard"), dict) else None
        if hg and hg.get("enabled") and hg.get("resting") and not comb.get("heater_guard_active"):
            hg_txt = str(hg.get("summary_sv" if sv else "summary_en") or "").strip()
            if hg_txt:
                segs.append(hg_txt if hg_txt.endswith(".") else hg_txt + ".")
        if hw.get("enabled"):
            can_hw = hw.get("controllable", True) if hw_controllable is None else bool(hw_controllable)
            if not can_hw:
                segs.append("Varmvatten: styrs av pumpen." if sv else "Hot water: controlled by the pump.")
            else:
                mode_key = str(hw.get("demand_mode") or "normal")
                name = (_HW_MODE_SV if sv else _HW_MODE_EN).get(mode_key, mode_key)
                reason = str(hw.get("reason_sv" if sv else "reason_en") or "").strip()
                segs.append(f"{'Varmvatten' if sv else 'Hot water'}: {name}" + (f" ({reason})" if reason else "") + ".")
        state = _state(telemetry, sv)
        if state:
            segs.append(f"{'Läge' if sv else 'State'}: {state}.")
        summary = str(evaluation.get("summary_sv" if sv else "summary_en") or "").strip()
        if summary and not parts:
            segs.append(summary)
        texts[sv] = " ".join(segs)
    return texts[True], texts[False]
