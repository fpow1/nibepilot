"""Weekly or monthly summary sent to Home Assistant as a persistent notification.

v1.9.22 weekly; v1.9.23 adds report_frequency "off" / "weekly" / "monthly".
v1.9.58 (Del L): full-day thresholds (20 h coverage; 5 days/week, 7 days/month),
measured energy first (with optional separate other heat pump meter),
previous-period comparison only when both periods meet the threshold,
no ISO dates in report text, next-report forecast line, and decision count
only when the decision log reaches back to the period start.
Never touches the pump: only calls persistent_notification.create with a fixed id.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from backend.tz_util import get_tzinfo

NOTIFICATION_ID = "nibepilot_weekly_report"
SEND_WEEKDAY = 0  # Monday
SEND_HOUR = 8  # local time
FULL_DAY_MIN_HOURS = 20.0
MIN_FULL_DAYS_WEEK = 5
MIN_FULL_DAYS_MONTH = 7

FREQUENCIES = ("off", "weekly", "monthly")
_MONTHS_SV = (
    "januari", "februari", "mars", "april", "maj", "juni",
    "juli", "augusti", "september", "oktober", "november", "december",
)
_MONTHS_EN = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)


def report_language(cfg: Dict[str, Any]) -> str:
    return "en" if str(cfg.get("language") or "").lower() == "en" else "sv"


def report_frequency(cfg: Dict[str, Any]) -> str:
    """v1.9.23: "off", "weekly" or "monthly" (older configs: weekly_report_enabled)."""
    freq = str(cfg.get("report_frequency") or "").strip().lower()
    if freq in FREQUENCIES:
        return freq
    return "off" if cfg.get("weekly_report_enabled") is False else "weekly"


def day_covered_hours(row: Dict[str, Any]) -> float:
    """Return measured hours for one daily_summary row (fallback: samples * 1 min)."""
    raw = row.get("covered_hours")
    if raw is not None:
        try:
            return max(0.0, float(raw))
        except (TypeError, ValueError):
            pass
    samples = row.get("samples")
    if samples is not None:
        try:
            return max(0.0, float(samples) / 60.0)
        except (TypeError, ValueError):
            pass
    return 0.0


def is_full_day(row: Dict[str, Any]) -> bool:
    return day_covered_hours(row) >= FULL_DAY_MIN_HOURS


def format_date_range(first_day: str, last_day: str, sv: bool = True) -> str:
    """Format 'YYYY-MM-DD'..'YYYY-MM-DD' as '1–31 december' / '30 november–6 december'."""
    months = _MONTHS_SV if sv else _MONTHS_EN
    try:
        d1 = datetime.strptime(first_day, "%Y-%m-%d").date()
        d2 = datetime.strptime(last_day, "%Y-%m-%d").date()
    except ValueError:
        return f"{first_day}–{last_day}"
    if d1.month == d2.month and d1.year == d2.year:
        return f"{d1.day}–{d2.day} {months[d2.month - 1]}"
    return f"{d1.day} {months[d1.month - 1]}–{d2.day} {months[d2.month - 1]}"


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


def previous_month(now_ts: float, tz_name: Optional[str]) -> Tuple[str, str, str, float, float]:
    """(month_key, first_day, last_day, start_ts, end_ts) of the last full calendar month."""
    tz = get_tzinfo(tz_name)
    now = datetime.fromtimestamp(now_ts, tz)
    this_first = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    last_day = this_first - timedelta(days=1)
    start = last_day.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    key = start.strftime("%Y-%m")
    return key, start.strftime("%Y-%m-%d"), last_day.strftime("%Y-%m-%d"), start.timestamp(), this_first.timestamp()


def previous_period(now_ts: float, tz_name: Optional[str], freq: str = "weekly") -> Tuple[str, str, str, float, float]:
    return previous_month(now_ts, tz_name) if freq == "monthly" else previous_week(now_ts, tz_name)


def previous_period_before(first_day: str, last_day: str, freq: str = "weekly") -> Tuple[str, str]:
    """Return (prev_first_day, prev_last_day) immediately preceding [first_day, last_day]."""
    d1 = datetime.strptime(first_day, "%Y-%m-%d").date()
    if freq == "monthly":
        prev_last = d1 - timedelta(days=1)
        prev_first = prev_last.replace(day=1)
        return prev_first.strftime("%Y-%m-%d"), prev_last.strftime("%Y-%m-%d")
    prev_last = d1 - timedelta(days=1)
    prev_first = d1 - timedelta(days=7)
    return prev_first.strftime("%Y-%m-%d"), prev_last.strftime("%Y-%m-%d")


def is_due_period(now_ts: float, tz_name: Optional[str], last_key: str, freq: str) -> Optional[str]:
    """Period key to send now, or None. Weekly: from Monday 08:00; monthly: from the 1st 08:00."""
    if freq == "off":
        return None
    if freq != "monthly":
        return is_due(now_ts, tz_name, last_key)
    now = datetime.fromtimestamp(now_ts, get_tzinfo(tz_name))
    key = previous_month(now_ts, tz_name)[0]
    if key == str(last_key or ""):
        return None
    if now.day == 1 and now.hour < SEND_HOUR:
        return None
    return key


def _full_days_label(count: int, sv: bool) -> str:
    if sv:
        return "1 helt dygn" if count == 1 else f"{count} hela dygn"
    return "1 full day" if count == 1 else f"{count} full days"


def next_report_text(
    daily_rows: List[Dict[str, Any]],
    cfg: Dict[str, Any],
    now_ts: float,
    freq: Optional[str] = None,
) -> str:
    """Plain-language note describing when the next report will be sent and progress so far."""
    eff_freq = report_frequency(cfg) if freq is None else str(freq).strip().lower()
    if eff_freq == "off":
        return ""
    tz_name = (cfg.get("location") or {}).get("time_zone")
    tz = get_tzinfo(tz_name)
    now = datetime.fromtimestamp(now_ts, tz)
    sv = report_language(cfg) == "sv"
    months = _MONTHS_SV if sv else _MONTHS_EN
    last_sent_key = str(cfg.get("weekly_report_last_week") or "")
    if eff_freq == "monthly":
        prev_key, prev_first, prev_last, _ps, _pe = previous_month(now_ts, tz_name)
        if now.day == 1 and last_sent_key != prev_key:
            p_month = int(prev_key.split("-")[1])
            n_full = sum(
                1 for r in daily_rows
                if prev_first <= str(r.get("day") or "") <= prev_last and is_full_day(r)
            )
            m_name = months[p_month - 1]
            send_m = months[now.month - 1]
            if sv:
                return f"Nästa rapport: {m_name}, skickas 1 {send_m} kl. 08. Hittills {_full_days_label(n_full, True)}."
            return f"Next report: {m_name}, sent 1 {send_m} at 08:00. {_full_days_label(n_full, False)} so far."
        cur_first = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).date()
        if now.month == 12:
            next_first = cur_first.replace(year=now.year + 1, month=1, day=1)
        else:
            next_first = cur_first.replace(month=now.month + 1, day=1)
        first_str = cur_first.strftime("%Y-%m-%d")
        last_str = (next_first - timedelta(days=1)).strftime("%Y-%m-%d")
        n_full = sum(
            1 for r in daily_rows
            if first_str <= str(r.get("day") or "") <= last_str and is_full_day(r)
        )
        m_name = months[now.month - 1]
        next_m = months[next_first.month - 1]
        if sv:
            return f"Nästa rapport: {m_name}, skickas 1 {next_m} kl. 08. Hittills {_full_days_label(n_full, True)}."
        return f"Next report: {m_name}, sent 1 {next_m} at 08:00. {_full_days_label(n_full, False)} so far."
    prev_key, prev_first, prev_last, _ps, _pe = previous_week(now_ts, tz_name)
    if now.weekday() == SEND_WEEKDAY and last_sent_key != prev_key:
        iso_week = int(prev_key.split("-W")[1])
        n_full = sum(
            1 for r in daily_rows
            if prev_first <= str(r.get("day") or "") <= prev_last and is_full_day(r)
        )
        send_m = months[now.month - 1]
        if sv:
            return f"Nästa rapport: vecka {iso_week}, skickas måndag {now.day} {send_m} kl. 08. Hittills {_full_days_label(n_full, True)}."
        return f"Next report: week {iso_week}, sent Monday {now.day} {send_m} at 08:00. {_full_days_label(n_full, False)} so far."
    this_monday = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0).date()
    this_sunday = this_monday + timedelta(days=6)
    next_monday = this_monday + timedelta(days=7)
    first_str = this_monday.strftime("%Y-%m-%d")
    last_str = this_sunday.strftime("%Y-%m-%d")
    n_full = sum(
        1 for r in daily_rows
        if first_str <= str(r.get("day") or "") <= last_str and is_full_day(r)
    )
    iso_week = this_monday.isocalendar()[1]
    next_m = months[next_monday.month - 1]
    if sv:
        return f"Nästa rapport: vecka {iso_week}, skickas måndag {next_monday.day} {next_m} kl. 08. Hittills {_full_days_label(n_full, True)}."
    return f"Next report: week {iso_week}, sent Monday {next_monday.day} {next_m} at 08:00. {_full_days_label(n_full, False)} so far."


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


def _with_nbsp(text: str) -> str:
    return re.sub(r"(\d) (°C|kWh|kr/kWh|SEK/kWh|kr|SEK|h|%)(?=[\s,.)*:;]|$)", "\\1\u00a0\\2", text)


def _format_negative(val_str: str) -> str:
    return val_str.replace("-", "\u2212") if val_str.startswith("-") else val_str


def build_report(
    daily_rows: List[Dict[str, Any]],
    decision_counts: Dict[str, int],
    cfg: Dict[str, Any],
    now_ts: float,
    compressor: Optional[Dict[str, Any]] = None,
    freq: str = "weekly",
    *,
    decision_log_earliest_ts: Optional[float] = None,
    has_prior_data: bool = False,
) -> Dict[str, Any]:
    tz_name = (cfg.get("location") or {}).get("time_zone")
    lang = report_language(cfg)
    monthly = freq == "monthly"
    sv = lang == "sv"
    key, first, last, start_ts, _end_ts = previous_period(now_ts, tz_name, "monthly" if monthly else "weekly")
    rows = [r for r in daily_rows if first <= str(r.get("day") or "") <= last]
    full_rows = [r for r in rows if is_full_day(r)]
    full_days = len(full_rows)
    min_days = MIN_FULL_DAYS_MONTH if monthly else MIN_FULL_DAYS_WEEK
    cfg_freq = report_frequency(cfg)
    next_text = next_report_text(daily_rows, cfg, now_ts, cfg_freq)

    if monthly:
        year, month = key.split("-")
        name = (_MONTHS_SV if sv else _MONTHS_EN)[int(month) - 1]
        title = f"NibePilot {name} {year}"
        period_lbl = f"{name} {year}"
    else:
        week_no = key.split("-W")[1].lstrip("0")
        title = f"NibePilot vecka {week_no}" if sv else f"NibePilot week {week_no}"
        period_lbl = f"vecka {week_no}" if sv else f"week {week_no}"
    last_word = ("förra månaden" if monthly else "förra veckan") if sv else ("last month" if monthly else "last week")

    # Case A: had history before this period, zero rows during this period -> connection check warning.
    if not rows and has_prior_data:
        msg = (
            f"Ingen mätdata sparades {last_word}. Kontrollera att NibePilot är igång och har kontakt med pumpen."
            if sv
            else f"No data was recorded {last_word}. Check that NibePilot is running and can reach the pump."
        )
        return {
            "week": key,
            "title": title,
            "message": msg,
            "days": 0,
            "full_days": 0,
            "min_days": min_days,
            "insufficient_data": False,
            "can_send": True,
            "next_report_text": next_text,
            "lang": lang,
            "freq": freq,
        }

    # Case B: fewer full days than required -> do not send automatically or allow manual send.
    if full_days < min_days:
        msg = (
            f"För lite data för {period_lbl}. Det finns {_full_days_label(full_days, True)}, och det behövs minst {min_days}."
            if sv
            else f"Not enough data for {period_lbl}. There {'is' if full_days == 1 else 'are'} {_full_days_label(full_days, False)}, and at least {min_days} are needed."
        )
        return {
            "week": key,
            "title": title,
            "message": msg,
            "days": len(rows),
            "full_days": full_days,
            "min_days": min_days,
            "insufficient_data": True,
            "can_send": False,
            "next_report_text": next_text,
            "lang": lang,
            "freq": freq,
        }

    n = lambda v, d=1: _format_negative(_num(v, d, lang))  # noqa: E731
    date_range = format_date_range(first, last, sv=sv)

    # Energy (measured only, never estimated or substituted with house total).
    # Per-day averages use ONLY full days (is_full_day) so incomplete days never
    # create phantom savings; totals still include all measured days.
    pump_rows = [r for r in rows if r.get("pump_kwh") is not None]
    pump_kwh = round(sum(float(r["pump_kwh"]) for r in pump_rows), 1) if pump_rows else None
    pump_cost = _sum(pump_rows, "pump_cost_sek", 0) if pump_rows else None
    pump_day_set = {str(r.get("day") or "") for r in pump_rows}
    pump_full_rows = [r for r in full_rows if r.get("pump_kwh") is not None]
    pump_per_day = (
        sum(float(r["pump_kwh"]) for r in pump_full_rows) / len(pump_full_rows)
        if pump_full_rows
        else None
    )

    other_rows = [r for r in rows if r.get("other_heat_kwh") is not None]
    other_kwh = round(sum(float(r["other_heat_kwh"]) for r in other_rows), 1) if other_rows else None
    other_day_set = {str(r.get("day") or "") for r in other_rows}
    other_full_rows = [r for r in full_rows if r.get("other_heat_kwh") is not None]
    other_per_day = (
        sum(float(r["other_heat_kwh"]) for r in other_full_rows) / len(other_full_rows)
        if other_full_rows
        else None
    )
    other_name_raw = str(cfg.get("other_heat_name") or "").strip()
    other_name = other_name_raw or ("luftvärmepumpen" if sv else "the air heat pump")

    # Previous period comparison (only when both periods reach min_days and have full days with pump_kwh)
    prev_first, prev_last = previous_period_before(first, last, "monthly" if monthly else "weekly")
    prev_rows = [r for r in daily_rows if prev_first <= str(r.get("day") or "") <= prev_last]
    prev_full_rows = [r for r in prev_rows if is_full_day(r)]
    prev_pump_full_rows = [r for r in prev_full_rows if r.get("pump_kwh") is not None]
    prev_compare_line = ""
    if len(prev_full_rows) >= min_days and prev_pump_full_rows and pump_full_rows:
        prev_kwh_sum = sum(float(r["pump_kwh"]) for r in prev_pump_full_rows)
        prev_per_day = prev_kwh_sum / len(prev_pump_full_rows)
        prev_out_avg = _avg(prev_full_rows, "outdoor_avg")
        if sv:
            lbl = "Förra månaden" if monthly else "Förra veckan"
            if prev_out_avg is not None:
                prev_compare_line = f"- {lbl} {n(prev_per_day, 1)} kWh per dygn vid {n(prev_out_avg, 1)} °C ute."
            else:
                prev_compare_line = f"- {lbl} {n(prev_per_day, 1)} kWh per dygn."
        else:
            lbl = "Last month" if monthly else "Last week"
            if prev_out_avg is not None:
                prev_compare_line = f"- {lbl} {n(prev_per_day, 1)} kWh per day at {n(prev_out_avg, 1)} °C outdoors."
            else:
                prev_compare_line = f"- {lbl} {n(prev_per_day, 1)} kWh per day."

    out_avg, out_min = _avg(rows, "outdoor_avg"), _min(rows, "outdoor_min")
    indoor = _avg(rows, "indoor_avg")
    house_kwh, house_cost = _sum(rows, "house_kwh"), _sum(rows, "house_cost_sek", 0)
    heater_kwh, heater_h = _sum(rows, "heater_kwh"), _sum(rows, "heater_hours")
    heat_h, hw_h = _sum(rows, "heating_hours"), _sum(rows, "hotwater_hours")
    starts_full = sum(int(r.get("compressor_starts") or 0) for r in full_rows)
    brine_min = _min(rows, "brine_in_min")
    p_avg, p_run = _avg(rows, "price_avg", 3), _avg(rows, "price_run_avg", 3)
    saving_exact: Optional[float] = None
    if p_avg is not None and p_run is not None and p_avg > 0.05:
        saving_exact = (p_avg - p_run) / p_avg * 100.0
    simulation = str(cfg.get("operation_mode") or "simulation") != "active"
    if simulation:
        actions = int(decision_counts.get("simulation", 0))
    else:
        actions = int(decision_counts.get("control", 0)) + int(decision_counts.get("manual", 0))
    safety = int(decision_counts.get("safety", 0))
    log_covers_period = decision_log_earliest_ts is not None and float(decision_log_earliest_ts) <= start_ts

    # Single unified compressor source: use pump's own log for BOTH starts and hours when present.
    comp_this = (compressor or {}).get("this") or {}
    use_pump_log = bool(
        comp_this.get("days")
        and (comp_this.get("starts") is not None or comp_this.get("hours") is not None)
    )

    lines: List[str] = []
    if sv:
        lines.append(f"{date_range}, {_full_days_label(full_days, True)}")
        if pump_kwh is not None:
            p_str = n(pump_kwh, 0 if pump_kwh >= 100 else 1)
            if pump_per_day is None:
                lines.append(f"- **El till värmepumpen: {p_str} kWh**")
            elif len(pump_full_rows) < full_days:
                lines.append(
                    f"- **El till värmepumpen: {p_str} kWh** "
                    f"(uppmätt {len(pump_full_rows)} av {full_days} dygn, {n(pump_per_day, 1)} kWh per dygn)"
                )
            else:
                lines.append(
                    f"- **El till värmepumpen: {p_str} kWh** "
                    f"({n(pump_per_day, 1)} kWh per dygn)"
                )
        else:
            lines.append("- Pumpens el mäts inte. Välj en effektmätare under System & Entiteter.")
        if other_kwh is not None:
            o_str = n(other_kwh, 0 if other_kwh >= 100 else 1)
            if other_per_day is None:
                lines.append(f"- El till {other_name}: {o_str} kWh")
            elif len(other_full_rows) < full_days:
                lines.append(
                    f"- El till {other_name}: {o_str} kWh "
                    f"(uppmätt {len(other_full_rows)} av {full_days} dygn, {n(other_per_day, 1)} kWh per dygn)"
                )
            else:
                lines.append(
                    f"- El till {other_name}: {o_str} kWh "
                    f"({n(other_per_day, 1)} kWh per dygn)"
                )
        if pump_kwh is not None and other_kwh is not None and pump_day_set == other_day_set:
            tot_kwh = pump_kwh + other_kwh
            lines.append(f"- Tillsammans: {n(tot_kwh, 0 if tot_kwh >= 100 else 1)} kWh")
        if prev_compare_line:
            lines.append(prev_compare_line)

        temp_parts: List[str] = []
        if out_avg is not None or out_min is not None:
            if out_avg is not None and out_min is not None:
                temp_parts.append(f"Ute i snitt {n(out_avg, 1)} °C, lägst {n(out_min, 1)} °C.")
            elif out_avg is not None:
                temp_parts.append(f"Ute i snitt {n(out_avg, 1)} °C.")
            else:
                temp_parts.append(f"Ute lägst {n(out_min, 1)} °C.")
        if indoor is not None:
            temp_parts.append(f"Inne {n(indoor, 1)} °C")
        if temp_parts:
            lines.append("- " + " ".join(temp_parts))

        comp_line = _unified_compressor_line(comp_this, use_pump_log, heat_h, hw_h, starts_full, full_days, True, n)
        if comp_line:
            lines.append(comp_line)
        if comp_this.get("hot_gas_max") is not None:
            lines.append(f"- Hetgas BT14, högst: {n(comp_this['hot_gas_max'], 0)} °C")

        if heater_h is not None:
            h_txt = f"- Elpatronen: {n(heater_h, 0 if heater_h == 0 else 1)} h"
            if heater_kwh is not None and heater_kwh > 0:
                h_txt += f", {n(heater_kwh, 1)} kWh"
            lines.append(h_txt)

        cost_parts: List[str] = []
        if pump_cost is not None:
            cost_parts.append(f"Kostnad för värmepumpen: {n(pump_cost, 0)} kr.")
        if saving_exact is not None:
            if abs(saving_exact) < 1.0:
                cost_parts.append("Priset när pumpen gick var ungefär samma som snittpriset")
            else:
                cost_parts.append(
                    f"Priset när pumpen gick var {n(abs(saving_exact), 0)} % "
                    f"{'lägre' if saving_exact > 0 else 'högre'} än snittpriset"
                )
        if cost_parts:
            lines.append("- " + " ".join(cost_parts))

        if brine_min is not None:
            lines.append(f"- Kallaste köldbärare in: {n(brine_min, 1)} °C")

        if log_covers_period and (not simulation or actions > 0):
            if simulation:
                d_txt = f"- Simuleringsläge: {actions} simulerade beslut (inget skrevs till pumpen)"
            else:
                d_txt = f"- NibePilot ändrade kurvan eller varmvattnet {actions} gånger"
            if safety:
                d_txt += f", {safety} säkerhetshändelser"
            lines.append(d_txt)

        if house_kwh is not None:
            hs_txt = f"- Husets totala el: {n(house_kwh, 0 if house_kwh >= 100 else 1)} kWh"
            if house_cost is not None:
                hs_txt += f", {n(house_cost, 0)} kr"
            lines.append(hs_txt)
    else:
        lines.append(f"{date_range}, {_full_days_label(full_days, False)}")
        if pump_kwh is not None:
            p_str = n(pump_kwh, 0 if pump_kwh >= 100 else 1)
            if pump_per_day is None:
                lines.append(f"- **Heat pump electricity: {p_str} kWh**")
            elif len(pump_full_rows) < full_days:
                lines.append(
                    f"- **Heat pump electricity: {p_str} kWh** "
                    f"(measured {len(pump_full_rows)} of {full_days} days, {n(pump_per_day, 1)} kWh per day)"
                )
            else:
                lines.append(
                    f"- **Heat pump electricity: {p_str} kWh** "
                    f"({n(pump_per_day, 1)} kWh per day)"
                )
        else:
            lines.append("- Heat pump electricity is not measured. Select a power sensor under System & Entities.")
        if other_kwh is not None:
            o_str = n(other_kwh, 0 if other_kwh >= 100 else 1)
            if other_per_day is None:
                lines.append(f"- Electricity for {other_name}: {o_str} kWh")
            elif len(other_full_rows) < full_days:
                lines.append(
                    f"- Electricity for {other_name}: {o_str} kWh "
                    f"(measured {len(other_full_rows)} of {full_days} days, {n(other_per_day, 1)} kWh per day)"
                )
            else:
                lines.append(
                    f"- Electricity for {other_name}: {o_str} kWh "
                    f"({n(other_per_day, 1)} kWh per day)"
                )
        if pump_kwh is not None and other_kwh is not None and pump_day_set == other_day_set:
            tot_kwh = pump_kwh + other_kwh
            lines.append(f"- Combined: {n(tot_kwh, 0 if tot_kwh >= 100 else 1)} kWh")
        if prev_compare_line:
            lines.append(prev_compare_line)

        temp_parts = []
        if out_avg is not None or out_min is not None:
            if out_avg is not None and out_min is not None:
                temp_parts.append(f"Outdoor avg {n(out_avg, 1)} °C, lowest {n(out_min, 1)} °C.")
            elif out_avg is not None:
                temp_parts.append(f"Outdoor avg {n(out_avg, 1)} °C.")
            else:
                temp_parts.append(f"Outdoor lowest {n(out_min, 1)} °C.")
        if indoor is not None:
            temp_parts.append(f"Indoor {n(indoor, 1)} °C")
        if temp_parts:
            lines.append("- " + " ".join(temp_parts))

        comp_line = _unified_compressor_line(comp_this, use_pump_log, heat_h, hw_h, starts_full, full_days, False, n)
        if comp_line:
            lines.append(comp_line)
        if comp_this.get("hot_gas_max") is not None:
            lines.append(f"- Hot gas BT14, highest: {n(comp_this['hot_gas_max'], 0)} °C")

        if heater_h is not None:
            h_txt = f"- Electric heater: {n(heater_h, 0 if heater_h == 0 else 1)} h"
            if heater_kwh is not None and heater_kwh > 0:
                h_txt += f", {n(heater_kwh, 1)} kWh"
            lines.append(h_txt)

        cost_parts = []
        if pump_cost is not None:
            cost_parts.append(f"Heat pump cost: {n(pump_cost, 0)} SEK.")
        if saving_exact is not None:
            if abs(saving_exact) < 1.0:
                cost_parts.append("The price while the pump ran was about the same as the average price")
            else:
                cost_parts.append(
                    f"The price while the pump ran was {n(abs(saving_exact), 0)} % "
                    f"{'lower' if saving_exact > 0 else 'higher'} than the average price"
                )
        if cost_parts:
            lines.append("- " + " ".join(cost_parts))

        if brine_min is not None:
            lines.append(f"- Coldest brine in: {n(brine_min, 1)} °C")

        if log_covers_period and (not simulation or actions > 0):
            if simulation:
                d_txt = f"- Simulation mode: {actions} simulated decisions (nothing written to the pump)"
            else:
                d_txt = f"- NibePilot changed the curve or hot water {actions} times"
            if safety:
                d_txt += f", {safety} safety events"
            lines.append(d_txt)

        if house_kwh is not None:
            hs_txt = f"- House total electricity: {n(house_kwh, 0 if house_kwh >= 100 else 1)} kWh"
            if house_cost is not None:
                hs_txt += f", {n(house_cost, 0)} SEK"
            lines.append(hs_txt)

    msg = _with_nbsp("\n".join(lines))
    return {
        "week": key,
        "title": title,
        "message": msg,
        "days": len(rows),
        "full_days": full_days,
        "min_days": min_days,
        "insufficient_data": False,
        "can_send": True,
        "next_report_text": next_text,
        "lang": lang,
        "freq": freq,
    }


def _unified_compressor_line(
    comp_this: Dict[str, Any],
    use_pump_log: bool,
    heat_h: Optional[float],
    hw_h: Optional[float],
    starts_daily: int,
    full_days: int,
    sv: bool,
    n,
) -> str:
    """Emit one compressor line using either the pump's own log or daily summaries."""
    if use_pump_log:
        c_days = max(1, int(comp_this.get("days") or full_days))
        c_hours = comp_this.get("hours")
        c_hw = comp_this.get("hw_hours")
        c_starts = comp_this.get("starts")
        parts: List[str] = []
        if c_hours is not None:
            if c_hw is not None and c_hours >= c_hw:
                c_heat = max(0.0, float(c_hours) - float(c_hw))
                if sv:
                    parts.append(f"Kompressorn gick {n(c_hours, 0)} h: {n(c_heat, 0)} h värme och {n(c_hw, 0)} h varmvatten")
                else:
                    parts.append(f"Compressor ran {n(c_hours, 0)} h: {n(c_heat, 0)} h heating and {n(c_hw, 0)} h hot water")
            else:
                parts.append(f"Kompressorn gick {n(c_hours, 0)} h" if sv else f"Compressor ran {n(c_hours, 0)} h")
        if c_starts is not None:
            spd = float(c_starts) / c_days
            s_part = f"{n(spd, 0)} starter per dygn" if sv else f"{n(spd, 0)} starts per day"
            if parts:
                parts[0] += f", {s_part}"
            else:
                parts.append(("Kompressorn: " if sv else "Compressor: ") + s_part)
        return ("- " + parts[0]) if parts else ""

    if heat_h is None and hw_h is None:
        return ""
    h_val = float(heat_h or 0.0)
    hw_val = float(hw_h or 0.0)
    tot_h = h_val + hw_val
    spd = starts_daily / max(1, full_days)
    if sv:
        return f"- Kompressorn gick {n(tot_h, 0)} h: {n(h_val, 0)} h värme och {n(hw_val, 0)} h varmvatten, {n(spd, 0)} starter per dygn"
    return f"- Compressor ran {n(tot_h, 0)} h: {n(h_val, 0)} h heating and {n(hw_val, 0)} h hot water, {n(spd, 0)} starts per day"
