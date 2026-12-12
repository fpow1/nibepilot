"""Compressor health from the pump's own log counters (v1.9.22, read only).

Inputs are per-day deltas from HistoryStore.compressor_days() plus live
telemetry. Nothing here is written to the pump.

Thresholds are NibePilot rules of thumb ("tumregel"), not NIBE values:
- short cycling: under 20 minutes of compressor run time per start on
  average, with at least 6 starts a day, or more than 24 starts a day.
  Each start wears an on/off compressor most; long, even runs are best.
- hot gas (BT14): shown as the week's highest value next to the previous
  week. The pump has its own hot-gas protection and alarm, so NibePilot
  only reports, it does not judge a limit.
- BT17 suction minus BT10 brine in: information only.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

SHORT_RUN_MIN = 20.0
MIN_STARTS_FOR_SHORT_RUN = 6.0
MAX_STARTS_PER_DAY = 24.0


def _sum(rows: List[Dict[str, Any]], key: str) -> Optional[float]:
    vals = [float(r[key]) for r in rows if r.get(key) is not None]
    return round(sum(vals), 2) if vals else None


def _max(rows: List[Dict[str, Any]], key: str) -> Optional[float]:
    vals = [float(r[key]) for r in rows if r.get(key) is not None]
    return round(max(vals), 1) if vals else None


def week_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Totals for a list of full days (starts, run hours, hot-water share, hot gas max)."""
    days = len([r for r in rows if r.get("starts") is not None or r.get("hours") is not None])
    starts, hours, hw = _sum(rows, "starts"), _sum(rows, "hours"), _sum(rows, "hw_hours")
    out: Dict[str, Any] = {
        "days": days,
        "starts": starts,
        "hours": hours,
        "hw_hours": hw,
        "hot_gas_max": _max(rows, "hot_gas_max"),
        "starts_per_day": round(starts / days, 1) if starts is not None and days else None,
        "min_per_start": round(hours * 60.0 / starts, 0) if hours is not None and starts else None,
        "hw_share_pct": round(hw / hours * 100.0, 0) if hw is not None and hours else None,
    }
    return out


def evaluate(days: List[Dict[str, Any]], tel: Dict[str, Any], today: str) -> Dict[str, Any]:
    full = [d for d in days if d.get("day") != today]
    this_week = week_summary(full[-7:])
    prev_week = week_summary(full[-14:-7]) if len(full) > 7 else week_summary([])
    cards: List[Dict[str, Any]] = []

    spd, mps = this_week["starts_per_day"], this_week["min_per_start"]
    if this_week["days"] >= 2 and spd is not None:
        short = mps is not None and mps < SHORT_RUN_MIN and spd >= MIN_STARTS_FOR_SHORT_RUN
        many = spd > MAX_STARTS_PER_DAY
        detail_sv = f"{spd:.0f} starter per dag" + (f", {mps:.0f} min per start" if mps is not None else "")
        detail_en = f"{spd:.0f} starts per day" + (f", {mps:.0f} min per start" if mps is not None else "")
        if short or many:
            cards.append({
                "id": "compressor_short_cycling",
                "level": "warn",
                "title_sv": f"Kompressorn startar ofta ({detail_sv})",
                "title_en": f"The compressor starts often ({detail_en})",
                "body_sv": "Tumregel: under 20 minuter per start eller fler än 24 starter per dygn sliter på kompressorn. Vanliga orsaker är för lite flöde i värmesystemet (stängda termostater), för snäv start/stopp i gradminuter eller en för hög kurva. Fråga gärna din installatör.",
                "body_en": "Rule of thumb: under 20 minutes per start or more than 24 starts a day wears the compressor. Common causes are too little flow in the heating system (closed thermostats), too tight degree-minute start/stop or a curve that is too high. Ask your installer if unsure.",
            })
        else:
            cards.append({
                "id": "compressor_cycling_ok",
                "level": "ok",
                "title_sv": f"Kompressorn går jämnt ({detail_sv})",
                "title_en": f"The compressor runs evenly ({detail_en})",
                "body_sv": "Långa, jämna drifttider skonar kompressorn. Gränserna är NibePilots tumregler, inte NIBE-värden.",
                "body_en": "Long, even runs are easy on the compressor. The limits are NibePilot rules of thumb, not NIBE values.",
            })

    hot, hot_prev = this_week["hot_gas_max"], prev_week["hot_gas_max"]
    if hot is not None:
        cmp_sv = f" (veckan innan {hot_prev:.0f} °C)" if hot_prev is not None else ""
        cmp_en = f" (week before {hot_prev:.0f} °C)" if hot_prev is not None else ""
        cards.append({
            "id": "compressor_hot_gas",
            "level": "tip",
            "title_sv": f"Hetgas BT14, högst {hot:.0f} °C senaste veckan{cmp_sv}",
            "title_en": f"Hot gas BT14, highest {hot:.0f} °C last week{cmp_en}",
            "body_sv": "Visas för att följa trenden. Pumpen har eget skydd och larm för hetgas, så NibePilot bedömer ingen gräns. Stiger värdet vecka för vecka vid samma väder, nämn det för din installatör.",
            "body_en": "Shown to follow the trend. The pump has its own hot-gas protection and alarm, so NibePilot judges no limit. If it rises week by week in similar weather, mention it to your installer.",
        })

    live: Dict[str, Any] = {}
    try:
        if tel.get("suction_gas_temp") is not None and tel.get("brine_in") is not None:
            live["suction_minus_brine_in"] = round(float(tel["suction_gas_temp"]) - float(tel["brine_in"]), 1)
    except (TypeError, ValueError):
        pass
    for key in ("hot_gas_temp", "suction_gas_temp", "condenser_out_temp", "compressor_starts_total", "compressor_hours_total", "compressor_hours_hw"):
        if tel.get(key) is not None:
            live[key] = tel.get(key)
    if "compressor_starts_total" in live and "compressor_hours_total" in live:
        try:
            st, hr = float(live["compressor_starts_total"]), float(live["compressor_hours_total"])
            if st > 0:
                live["lifetime_min_per_start"] = round(hr * 60.0 / st, 0)
        except (TypeError, ValueError):
            pass

    return {"this_week": this_week, "prev_week": prev_week, "live": live, "cards": cards,
            "available": bool(live) or bool(this_week["days"])}
