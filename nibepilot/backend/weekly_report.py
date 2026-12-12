"""Weekly summary sent to Home Assistant as a persistent notification (v1.9.22).

Covers the previous full ISO week (Monday..Sunday, local time) from the
daily summaries and the decision log. It never touches the pump: the only
call is persistent_notification.create, with a fixed notification_id so a
new week replaces last week's card instead of piling up.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from backend.tz_util import get_tzinfo

NOTIFICATION_ID = "nibepilot_weekly_report"
SEND_WEEKDAY = 0  # Monday
SEND_HOUR = 8  # local time


def report_language(cfg: Dict[str, Any]) -> str:
    return "en" if str(cfg.get("language") or "").lower() == "en" else "sv"


def previous_week(now_ts: float, tz_name: Optional[str]) -> Tuple[str, str, str, float, float]:
    """(week_key, first_day, last_day, start_ts, end_ts) of the last full ISO week."""
    tz = get_tzinfo(tz_name)
    now = datetime.fromtimestamp(now_ts, tz)
    this_monday = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    start = this_monday - timedelta(days=7)
    end_day = this_monday - timedelta(days=1)
    iso = start.isocalendar()
    key = f"{iso[0]}-W{iso[1]:02d}"
    return key, start.strftime("%Y-%m-%d"), end_day.strftime("%Y-%m-%d"), start.timestamp(), this_monday.timestamp()


def is_due(now_ts: float, tz_name: Optional[str], last_week_key: str) -> Optional[str]:
    """Week key to send now, or None. Due from Monday 08:00 local until sent."""
    tz = get_tzinfo(tz_name)
    now = datetime.fromtimestamp(now_ts, tz)
    key = previous_week(now_ts, tz_name)[0]
    if key == str(last_week_key or ""):
        return None
    if now.weekday() == SEND_WEEKDAY and now.hour < SEND_HOUR:
        return None
    return key


def _sum(rows: List[Dict[str, Any]], col: str, digits: int = 1) -> Optional[float]:
    vals = [float(r[col]) for r in rows if r.get(col) is not None]
    return round(sum(vals), digits) if vals else None


def _avg(rows: List[Dict[str, Any]], col: str, digits: int = 1) -> Optional[float]:
    vals = [float(r[col]) for r in rows if r.get(col) is not None]
    return round(sum(vals) / len(vals), digits) if vals else None


def _min(rows: List[Dict[str, Any]], col: str) -> Optional[float]:
    vals = [float(r[col]) for r in rows if r.get(col) is not None]
    return round(min(vals), 1) if vals else None


def _num(v: Optional[float], digits: int = 1, lang: str = "sv") -> str:
    if v is None:
        return "–"
    s = f"{v:.{digits}f}"
    return s.replace(".", ",") if lang == "sv" else s


def build_report(
    daily_rows: List[Dict[str, Any]],
    decision_counts: Dict[str, int],
    cfg: Dict[str, Any],
    now_ts: float,
) -> Dict[str, Any]:
    tz_name = (cfg.get("location") or {}).get("time_zone")
    lang = report_language(cfg)
    key, first, last, _s, _e = previous_week(now_ts, tz_name)
    rows = [r for r in daily_rows if first <= str(r.get("day") or "") <= last]
    sv = lang == "sv"
    week_no = key.split("-W")[1].lstrip("0")
    title = f"NibePilot vecka {week_no}" if sv else f"NibePilot week {week_no}"

    if not rows:
        msg = (
            "Ingen mätdata sparades förra veckan. Kontrollera att NibePilot är igång och har kontakt med pumpen."
            if sv
            else "No data was recorded last week. Check that NibePilot is running and can reach the pump."
        )
        return {"week": key, "title": title, "message": msg, "days": 0, "lang": lang}

    n = lambda v, d=1: _num(v, d, lang)  # noqa: E731
    out_avg, out_min = _avg(rows, "outdoor_avg"), _min(rows, "outdoor_min")
    indoor = _avg(rows, "indoor_avg")
    pump_kwh, pump_cost = _sum(rows, "pump_kwh"), _sum(rows, "pump_cost_sek", 0)
    house_kwh, house_cost = _sum(rows, "house_kwh"), _sum(rows, "house_cost_sek", 0)
    heater_kwh, heater_h = _sum(rows, "heater_kwh"), _sum(rows, "heater_hours")
    heat_h, hw_h = _sum(rows, "heating_hours"), _sum(rows, "hotwater_hours")
    starts = sum(int(r.get("compressor_starts") or 0) for r in rows)
    brine_min = _min(rows, "brine_in_min")
    p_avg, p_run = _avg(rows, "price_avg", 3), _avg(rows, "price_run_avg", 3)
    saving = None
    if p_avg is not None and p_run is not None and p_avg > 0.05:
        saving = round((p_avg - p_run) / p_avg * 100.0, 0)
    gaps = sum(1 for r in rows if r.get("has_gaps"))
    actions = int(decision_counts.get("control", 0)) + int(decision_counts.get("manual", 0))
    safety = int(decision_counts.get("safety", 0))
    simulation = str(cfg.get("operation_mode") or "simulation") != "active"

    lines: List[str] = []
    if sv:
        lines.append(f"**{first} – {last}** ({len(rows)} dagar med data)")
        lines.append(f"- Ute: snitt {n(out_avg)} °C, lägst {n(out_min)} °C" + (f". Inne: {n(indoor)} °C" if indoor is not None else ""))
        lines.append(f"- Kompressor: {n(heat_h)} h värme, {n(hw_h)} h varmvatten, {starts} starter ({n(starts / len(rows), 0)} per dag)")
        if pump_kwh is not None:
            lines.append(f"- Pumpens el: {n(pump_kwh)} kWh" + (f", {n(pump_cost, 0)} kr" if pump_cost is not None else ""))
        if house_kwh is not None:
            lines.append(f"- Huset totalt: {n(house_kwh)} kWh" + (f", {n(house_cost, 0)} kr" if house_cost is not None else ""))
        if heater_h:
            lines.append(f"- Elpatron: {n(heater_h)} h" + (f", {n(heater_kwh)} kWh" if heater_kwh is not None else ""))
        if saving is not None:
            lines.append(f"- Elpris: snitt {n(p_avg, 2)} kr/kWh, när pumpen gick {n(p_run, 2)} kr/kWh ({n(saving, 0)} % lägre)")
        if brine_min is not None:
            lines.append(f"- Köldbärare in, lägst: {n(brine_min)} °C")
        lines.append(
            f"- NibePilot: {actions} beslut" + (" i simulering (inget skrevs till pumpen)" if simulation else "")
            + (f", {safety} säkerhetshändelser" if safety else "")
        )
        if gaps:
            lines.append(f"- {gaps} dagar hade luckor i mätningen.")
        lines.append("\nDetaljer och logg finns i NibePilot.")
    else:
        lines.append(f"**{first} – {last}** ({len(rows)} days with data)")
        lines.append(f"- Outdoor: avg {n(out_avg)} °C, min {n(out_min)} °C" + (f". Indoor: {n(indoor)} °C" if indoor is not None else ""))
        lines.append(f"- Compressor: {n(heat_h)} h heating, {n(hw_h)} h hot water, {starts} starts ({n(starts / len(rows), 0)} per day)")
        if pump_kwh is not None:
            lines.append(f"- Pump electricity: {n(pump_kwh)} kWh" + (f", {n(pump_cost, 0)} SEK" if pump_cost is not None else ""))
        if house_kwh is not None:
            lines.append(f"- House total: {n(house_kwh)} kWh" + (f", {n(house_cost, 0)} SEK" if house_cost is not None else ""))
        if heater_h:
            lines.append(f"- Immersion heater: {n(heater_h)} h" + (f", {n(heater_kwh)} kWh" if heater_kwh is not None else ""))
        if saving is not None:
            lines.append(f"- Price: avg {n(p_avg, 2)} SEK/kWh, while running {n(p_run, 2)} SEK/kWh ({n(saving, 0)} % lower)")
        if brine_min is not None:
            lines.append(f"- Brine in, lowest: {n(brine_min)} °C")
        lines.append(
            f"- NibePilot: {actions} decisions" + (" in simulation (nothing written to the pump)" if simulation else "")
            + (f", {safety} safety events" if safety else "")
        )
        if gaps:
            lines.append(f"- {gaps} days had gaps in the data.")
        lines.append("\nDetails and log are in NibePilot.")
    # Keep a number and its unit together on narrow screens.
    msg = re.sub(r"(\d) (°C|kWh|kr/kWh|SEK/kWh|kr|SEK|h|%)(?=[\s,.)]|$)", "\\1\u00a0\\2", "\n".join(lines))
    return {"week": key, "title": title, "message": msg, "days": len(rows), "lang": lang}
