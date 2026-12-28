"""Plain-language status text builder for NibePilot (v1.9.56).

Pure module with zero I/O: turns telemetry, evaluation and cycle context into
readable Swedish and English sentences chosen strictly from structured keys
and numbers — never by searching finished ``reason_sv`` strings.
"""

from __future__ import annotations

import math
import time
from typing import Any, Dict, List, Optional, Tuple

from backend.entity_specs import resolve_mapping_profile
from backend.engine.heat_stop_watch import _compressor_status
from backend.tz_util import local_dt

_MINUS = "\u2212"
_HW_MODE_SV = {"economy": "Ekonomi", "normal": "Normal", "luxury": "Lyx", "blocked": "Minimera (period 0)", "off": "Minimera (period 0)"}
_HW_MODE_EN = {"economy": "Economy", "normal": "Normal", "luxury": "Luxury", "blocked": "Minimise (period 0)", "off": "Minimise (period 0)"}
_WEEKDAY_SV = ("mån", "tis", "ons", "tor", "fre", "lör", "sön")
_WEEKDAY_EN = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def _num(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _clean_text(s: str) -> str:
    """Collapse accidental double spaces/periods and strip."""
    out = " ".join(str(s or "").split())
    while ".." in out:
        out = out.replace("..", ".")
    return out.strip()


def _fmt_num(v: float, nd: int, sv: bool, signed: bool = False) -> str:
    val = 0.0 if abs(v) < 0.5 * (10.0 ** (-nd)) else v
    fmt = f"{val:+.{nd}f}" if signed else f"{val:.{nd}f}"
    if fmt.startswith("-"):
        fmt = _MINUS + fmt[1:]
    elif signed and fmt == "+0" and nd == 0:
        fmt = "0"
    elif signed and nd > 0 and fmt == f"+{'0.' + '0' * nd}":
        fmt = "0." + "0" * nd
    return fmt.replace(".", ",") if sv else fmt


def _fmt_curve(v: float, sv: bool, step: float = 1.0, signed: bool = True) -> str:
    """Format curve offset: whole integers without .0 when pump step >= 1."""
    use_step = step if (step is not None and math.isfinite(step) and step > 0) else 1.0
    is_whole = abs(v - round(v)) < 0.05
    if use_step >= 0.99 and is_whole:
        val = int(round(v))
        if val == 0:
            return "0"
        if val > 0:
            return f"+{val}" if signed else str(val)
        return f"{_MINUS}{abs(val)}"
    if abs(v) < 0.05:
        return "0"
    return _fmt_num(v, 1, sv, signed=signed)


def _fmt_duration(minutes: float, sv: bool) -> str:
    m = max(1, int(round(minutes)))
    if m < 60:
        return f"{m} min"
    h = m // 60
    rem = m % 60
    if rem == 0:
        return f"{h} h"
    return f"{h} h {rem} min"


def _fmt_return_time(ts: Optional[float], tz_name: Optional[str], sv: bool) -> str:
    if ts is None or not math.isfinite(ts):
        return ""
    try:
        dt = local_dt(ts, tz_name)
        wd = (_WEEKDAY_SV if sv else _WEEKDAY_EN)[dt.weekday()]
        return f"{wd} {dt.hour:02d}:{dt.minute:02d}"
    except Exception:
        return ""


def _hw_mode_label(mode: str, sv: bool) -> str:
    return (_HW_MODE_SV if sv else _HW_MODE_EN).get(str(mode or "normal").lower(), "Normal")


def _clean_alarm_text(telemetry: Dict[str, Any], sv: bool) -> str:
    txt = str(telemetry.get("alarm_text") or "").strip()
    if txt and txt.lower() not in ("none", "unknown", "unavailable", "nan"):
        return txt
    code = telemetry.get("alarm_code")
    if code is not None and not isinstance(code, bool):
        c_str = str(code).strip()
        if c_str and c_str.lower() not in ("0", "0.0", "none", "ok", "false", "unknown", "unavailable"):
            return f"{'larm' if sv else 'alarm'} {c_str}"
    return "aktivt larm" if sv else "active alarm"


def _priority_kind(telemetry: Dict[str, Any]) -> str:
    raw = str(telemetry.get("priority_mode") or "").strip().lower()
    if not raw:
        return "other"
    if raw == "20" or "hot" in raw or "varm" in raw or "domestic" in raw:
        return "hw"
    if raw == "40" or "pool" in raw:
        return "pool"
    if raw == "60" or "cool" in raw or "kyla" in raw or "kyl" in raw:
        return "cool"
    if raw in ("30", "heating", "heat") or "värm" in raw or "heat" in raw:
        return "heat"
    return "other"


def classify_safety_block(
    config: Dict[str, Any],
    telemetry: Dict[str, Any],
    evaluation: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """Mirror SafetyValidator.validate_cycle_writes conditions without changing its signature.

    Returns ``{"scope": "all", "code": str, "args": dict}`` for hard blocks,
    or ``None`` when writes are allowed, not in active mode, or merely rate-limited.
    """
    if str(config.get("operation_mode", "simulation")) != "active":
        return None
    saf = config.get("safety") or {}
    comb = evaluation.get("combined") or {}
    if bool(saf.get("external_controller_active", False)):
        return {"scope": "all", "code": "external", "args": {}}
    if bool(telemetry.get("alarm_active")) or bool(comb.get("alarm_paused")):
        return {"scope": "all", "code": "alarm", "args": {}}
    if bool(telemetry.get("alarm_unknown")):
        if bool(telemetry.get("alarm_startup_grace")):
            return {"scope": "all", "code": "alarm_grace", "args": {}}
        return {"scope": "all", "code": "alarm_unknown", "args": {}}
    profile = resolve_mapping_profile(config)
    if not profile.get("verified"):
        if profile.get("reason") == "unknown_pump_series":
            return {"scope": "all", "code": "series", "args": {}}
        return {"scope": "all", "code": "profile", "args": {}}
    stale_list = telemetry.get("_stale_entities") or []
    if bool(saf.get("block_writes_on_stale_data", True)) and stale_list:
        ent = config.get("entities") or {}
        out_eid = str(ent.get("outdoor_temp") or "")
        matched = next((s for s in stale_list if out_eid and out_eid in s), None)
        if matched:
            if "saknas eller ogiltig" in matched:
                return {"scope": "all", "code": "outdoor_missing", "args": {}}
            return {"scope": "all", "code": "outdoor_stale", "args": {}}
    if bool(comb.get("auto_heating_enabled")):
        ent = config.get("entities") or {}
        blocked_zones = {int(z) for z in (comb.get("curve_blocked_zones") or [])}
        for sys_idx in (1, 2, 3, 4):
            cur_v = telemetry.get(f"current_offset_s{sys_idx}")
            prop_v = comb.get(f"offset_s{sys_idx}")
            if prop_v is None or sys_idx in blocked_zones or not str(ent.get(f"curve_offset_s{sys_idx}") or "").strip():
                continue
            if cur_v is None:
                return {"scope": "all", "code": "offset_unreadable", "args": {"zone": sys_idx}}
    return None


def _headline(
    telemetry: Dict[str, Any],
    evaluation: Dict[str, Any],
    ctx: Dict[str, Any],
) -> Tuple[str, str, str]:
    """Return (key, headline_sv, headline_en) strictly following B1 precedence."""
    if evaluation.get("evaluation_failed"):
        return (
            "no_eval",
            "Något gick fel i beräkningen. NibePilot använder grundkurvan tills vidare.",
            "Something went wrong in the calculation. NibePilot is using the base curve for now.",
        )
    has_tel = any(
        _num(telemetry.get(k)) is not None
        for k in ("outdoor_temp", "supply_temp_s1", "hotwater_top", "compressor_freq", "degree_minutes", "current_offset_s1")
    ) or bool(telemetry.get("alarm_active")) or isinstance(telemetry.get("compressor_state_running"), bool)
    if not has_tel:
        return ("no_data", "Väntar på värden från pumpen.", "Waiting for values from the pump.")

    if bool(telemetry.get("alarm_active")):
        return (
            "alarm",
            f"Pumpen har larm: {_clean_alarm_text(telemetry, True)}.",
            f"The pump has an alarm: {_clean_alarm_text(telemetry, False)}.",
        )
    if bool(ctx.get("heat_stop_active")):
        return (
            "heat_stop",
            "Pumpen verkar inte värma. Titta efter larm på pumpens display.",
            "The pump does not seem to be heating. Check the pump display for alarms.",
        )
    if bool(telemetry.get("defrosting")):
        return (
            "defrost",
            "Pumpen avfrostar utedelen. Det är normalt och går över av sig självt.",
            "The pump is defrosting the outdoor unit. This is normal and ends by itself.",
        )

    cpr_known, cpr_run = _compressor_status(telemetry)
    heater_kw = _num(telemetry.get("heater_power")) or 0.0
    aux_on = heater_kw > 0.1
    prio = _priority_kind(telemetry)

    if cpr_known and cpr_run:
        if prio == "hw":
            if aux_on:
                return (
                    "hw_aux",
                    "Pumpen gör varmvatten med hjälp av elpatronen.",
                    "The pump is making hot water with help from the electric heater.",
                )
            return ("hw", "Pumpen gör varmvatten.", "The pump is making hot water.")
        if prio == "pool":
            return ("pool", "Pumpen värmer poolen.", "The pump is heating the pool.")
        if prio == "cool":
            return ("cool", "Pumpen kyler huset.", "The pump is cooling the house.")
        if aux_on:
            return (
                "heat_aux",
                "Pumpen värmer huset med hjälp av elpatronen.",
                "The pump is heating the house with help from the electric heater.",
            )
        return ("heat", "Pumpen värmer huset.", "The pump is heating the house.")

    if cpr_known and not cpr_run:
        if aux_on:
            return (
                "aux_only",
                "Elpatronen värmer, kompressorn står still.",
                "The electric heater is running, the compressor is off.",
            )
        comb = evaluation.get("combined") or {}
        if bool(comb.get("heating_stopped")):
            return (
                "idle_summer",
                "Pumpen vilar. Det är så varmt ute att huset inte behöver värme.",
                "The pump is resting. It is warm enough outside that the house needs no heating.",
            )
        ind = evaluation.get("indoor") or {}
        t_in = _num(ind.get("effective_indoor_temp_s1"))
        if t_in is None:
            t_in = _num(ind.get("indoor_temp_s1"))
        t_tg = _num(ind.get("target_s1"))
        deadband = _num(ind.get("deadband_c"))
        if deadband is None:
            deadband = 0.2
        if bool(ind.get("enabled")) and t_in is not None and t_tg is not None:
            if t_in >= t_tg - deadband - 1e-6:
                return ("idle_warm", "Pumpen vilar, huset är varmt nog.", "The pump is resting, the house is warm enough.")
            return (
                "idle_cool",
                "Pumpen vilar just nu, fast huset är lite svalare än målet.",
                "The pump is resting right now, although the house is a little below target.",
            )
        return ("idle", "Pumpen vilar just nu.", "The pump is resting right now.")

    return (
        "unknown",
        "NibePilot kan inte se om pumpen går just nu.",
        "NibePilot cannot see whether the pump is running right now.",
    )


def _mode_note(op_mode: str, can_write: bool, sv: bool) -> str:
    if op_mode == "simulation":
        return (
            "Simulering: NibePilot räknar men ändrar inget i pumpen."
            if sv
            else "Simulation: NibePilot calculates but changes nothing in the pump."
        )
    if op_mode == "paused":
        return (
            "NibePilot är pausad och ändrar inget i pumpen."
            if sv
            else "NibePilot is paused and changes nothing in the pump."
        )
    if not can_write:
        return (
            "NibePilot övervakar bara. Pumpen styr sig själv."
            if sv
            else "NibePilot is only monitoring. The pump controls itself."
        )
    return ""


def _block_sentence(block: Optional[Dict[str, Any]], sv: bool) -> str:
    if not isinstance(block, dict):
        return ""
    code = str(block.get("code") or "")
    args = block.get("args") or {}
    if code == "alarm":
        return (
            "NibePilot ändrar inget så länge larmet är kvar."
            if sv
            else "NibePilot changes nothing while the alarm remains."
        )
    if code == "alarm_grace":
        return (
            "NibePilot har nyss startat och väntar på pumpens larmstatus. Inget ändras under tiden."
            if sv
            else "NibePilot has just started and is waiting for the pump's alarm status. Nothing changes meanwhile."
        )
    if code == "alarm_unknown":
        return (
            "Pumpens larmstatus går inte att läsa, så NibePilot ändrar inget. Kontrollera larmgivaren under System & Entiteter."
            if sv
            else "The pump's alarm status cannot be read, so NibePilot changes nothing. Check the alarm sensor under System & Entities."
        )
    if code == "external":
        return (
            "Ett annat system (t.ex. NibePi) är valt att styra pumpen, så NibePilot ändrar inget."
            if sv
            else "Another system (e.g. NibePi) is set to control the pump, so NibePilot changes nothing."
        )
    if code == "series":
        return (
            "Välj pumpmodell under System & Entiteter, så kan NibePilot börja styra."
            if sv
            else "Choose your pump model under System & Entities so NibePilot can start controlling."
        )
    if code == "profile":
        return (
            "Anslutningen passar inte den valda pumpen, så NibePilot ändrar inget. Kontrollera under System & Entiteter."
            if sv
            else "The connection does not match the selected pump, so NibePilot changes nothing. Check System & Entities."
        )
    if code == "outdoor_missing":
        return (
            "Utegivaren svarar inte, så NibePilot ändrar inget."
            if sv
            else "The outdoor sensor is not responding, so NibePilot changes nothing."
        )
    if code == "outdoor_stale":
        return (
            "Utetemperaturen har inte uppdaterats på länge, så NibePilot ändrar inget."
            if sv
            else "The outdoor temperature has not updated for a long time, so NibePilot changes nothing."
        )
    if code == "offset_unreadable":
        zone = int(args.get("zone") or 1)
        return (
            f"Pumpens kurva (S{zone}) går inte att läsa, så NibePilot ändrar inget."
            if sv
            else f"The pump's curve (S{zone}) cannot be read, so NibePilot changes nothing."
        )
    if code == "foreign":
        mins = max(1, int(round(_num(args.get("minutes")) or 45)))
        return (
            f"Kurvan ändrades utanför NibePilot. NibePilot låter den vara i högst {mins} min. Spara inställningarna för att fortsätta direkt."
            if sv
            else f"The curve was changed outside NibePilot. NibePilot leaves it alone for up to {mins} min. Save the settings to resume now."
        )
    if code == "verify":
        return (
            "Pumpen tog inte senaste ändringen. NibePilot försöker igen om en stund."
            if sv
            else "The pump did not take the last change. NibePilot will try again shortly."
        )
    if code == "write_failed":
        return (
            "Senaste ändringen nådde inte pumpen. NibePilot försöker igen."
            if sv
            else "The last change did not reach the pump. NibePilot is trying again."
        )
    if code == "cap_base":
        val = _num(args.get("value"))
        v_txt = _fmt_curve(val, sv) if val is not None else "0"
        return (
            f"Dagens gräns för kurvändringar är nådd. Kurvan ligger på grundläget {v_txt} till midnatt."
            if sv
            else f"Today's limit for curve changes is reached. The curve stays at base {v_txt} until midnight."
        )
    if code == "cap_stuck":
        val = _num(args.get("value"))
        v_txt = _fmt_curve(val, sv) if val is not None else "0"
        return (
            f"Dagens gräns för kurvändringar är nådd. Kurvan står kvar på {v_txt} till midnatt."
            if sv
            else f"Today's limit for curve changes is reached. The curve stays at {v_txt} until midnight."
        )
    if code == "myuplink_window":
        nt = str(args.get("next_time") or "").strip()
        if nt:
            return (
                f"6-timmarsgränsen för myUplink är nådd. Kurvan står kvar som den är. Nästa ändring tillåts kl {nt}."
                if sv
                else f"The 6-hour myUplink limit is reached. The curve stays where it is. Next change allowed at {nt}."
            )
        return (
            "6-timmarsgränsen för myUplink är nådd. Kurvan står kvar som den är."
            if sv
            else "The 6-hour myUplink limit is reached. The curve stays where it is."
        )
    if code == "smart_price":
        return (
            "Smart prisanpassning är på i pumpen eller myUplink. Stäng av den, annars styr två system samtidigt."
            if sv
            else "Smart price adaption is on in the pump or myUplink. Turn it off, otherwise two systems are in control."
        )
    if code == "step":
        step = _num(args.get("step")) or 1.0
        limit = _num(args.get("limit")) or 0.5
        s_txt = _fmt_num(step, 0 if abs(step - round(step)) < 0.05 else 1, sv)
        l_txt = _fmt_num(limit, 0 if abs(limit - round(limit)) < 0.05 else 1, sv)
        return (
            f"Pumpen ändrar kurvan i steg om {s_txt}, men din gräns är {l_txt}. Höj gränsen under Värmekurva & Läge."
            if sv
            else f"The pump changes the curve in steps of {s_txt}, but your limit is {l_txt}. Raise it under Heat Curve & Mode."
        )
    return ""


def _indoor_vs_target(ind: Dict[str, Any], t_in: float, t_tg: float, sv: bool) -> str:
    """Indoor temperature and how far it is from the target.

    The control uses an averaged temperature. When the sensor shows another
    value right now, both are written so the text matches the dashboard.
    """
    in_txt = _fmt_num(t_in, 1, sv)
    tg_txt = _fmt_num(t_tg, 1, sv)
    lead = f"{'Inne' if sv else 'Indoor'} {in_txt} °C"
    now_t = _num(ind.get("indoor_temp_s1"))
    if now_t is not None and _fmt_num(now_t, 1, sv) != in_txt:
        now_txt = _fmt_num(now_t, 1, sv)
        lead += f" i snitt ({now_txt} °C just nu)" if sv else f" on average ({now_txt} °C right now)"
    # Difference between the shown values, so the numbers always add up.
    diff = round(t_in, 1) - round(t_tg, 1)
    if abs(diff) < 0.05:
        return f"{lead}, precis på målet." if sv else f"{lead}, right on target."
    diff_txt = _fmt_num(abs(diff), 1, sv)
    if sv:
        return f"{lead}, {diff_txt} °C {'över' if diff > 0 else 'under'} målet {tg_txt} °C."
    return f"{lead}, {diff_txt} °C {'above' if diff > 0 else 'below'} the target {tg_txt} °C."


def _base_side(value: float, base: Optional[float], step: float) -> Optional[int]:
    """+1 when the curve is raised from the user's base, -1 lowered, 0 at base.

    A base between two pump steps (e.g. +0.5 on a whole-step pump) counts as
    "at base" on the nearest step. None when the base is unknown.
    """
    if base is None:
        return None
    diff = value - base
    if abs(diff) < max(0.05, 0.95 * step):
        return 0
    return 1 if diff > 0 else -1


def _indoor_drives(evaluation: Dict[str, Any], side: int) -> bool:
    """True when indoor temperature is the main reason the curve is on this side of base."""
    ind = evaluation.get("indoor") or {}
    comb = evaluation.get("combined") or {}
    if (
        not bool(ind.get("enabled"))
        or ind.get("draft_guard_active")
        or ind.get("target_s1_source") == "config_fallback"
    ):
        return False

    def _pull(key: str) -> float:
        return (_num(comb.get(key)) or 0.0) * side

    indoor = _pull("indoor_applied_s1")
    others = [_pull(k) for k in ("price_applied", "weather_applied", "away_curve_adj", "peak_curve_adj")]
    return indoor >= 0.05 and indoor >= max(others)


def _steady_curve_sentence(
    noun: str,
    evaluation: Dict[str, Any],
    shown: float,
    raw: Optional[float],
    base: Optional[float],
    step: float,
    limit: str,
    sv: bool,
) -> str:
    """Where the curve is compared with the user's base, when nothing is about to change."""
    side = _base_side(shown, base, step)
    now_txt = _fmt_curve(shown, sv, step)
    limit_txt = ""
    if limit:
        if sv:
            limit_txt = f", det {'lägsta' if limit == 'min' else 'högsta'} du tillåter"
        else:
            limit_txt = f", the {'lowest' if limit == 'min' else 'highest'} you allow"
    if side is None:
        if limit_txt:
            return f"{noun} är {now_txt}{limit_txt}." if sv else f"{noun} is {now_txt}{limit_txt}."
        return f"{noun} ligger kvar på {now_txt}." if sv else f"{noun} stays at {now_txt}."
    base_txt = _fmt_curve(base if base is not None else shown, sv, step)
    if side != 0:
        because = _indoor_drives(evaluation, side)
        if sv:
            verb = "höjd" if side > 0 else "sänkt"
            head = f"Därför är {noun[0].lower()}{noun[1:]}" if because else f"{noun} är"
            return f"{head} {verb} från ditt grundläge {base_txt} till {now_txt}{limit_txt}."
        verb = "raised" if side > 0 else "lowered"
        head = f"That is why {noun[0].lower()}{noun[1:]} is" if because else f"{noun} is"
        return f"{head} {verb} from your base setting {base_txt} to {now_txt}{limit_txt}."

    at_base = base is not None and abs(shown - base) < 0.05
    if at_base:
        place = f"ditt grundläge {now_txt}" if sv else f"your base setting {now_txt}"
    elif sv:
        place = f"{now_txt}, pumpens närmaste steg till ditt grundläge {base_txt}"
    else:
        place = f"{now_txt}, the pump's nearest step to your base setting {base_txt}"
    if limit_txt:
        return f"{noun} ligger på {place}{limit_txt}." if sv else f"{noun} is at {place}{limit_txt}."
    if at_base and raw is not None and abs(raw - shown) >= 0.1:
        if sv:
            verb = "höja" if raw > shown else "sänka"
            return f"{noun} ligger kvar på {place}. Skillnaden är för liten för att {verb} den."
        verb = "raise" if raw > shown else "lower"
        return f"{noun} stays at {place}. The difference is too small to {verb} it."
    return f"{noun} ligger på {place}." if sv else f"{noun} is at {place}."


def _still_off_base(cur: float, new: float, base: Optional[float], step: float, sv: bool) -> str:
    """Suffix for a move toward base that stops short: raised but still below, or the reverse.

    Without it "raised" reads backwards when the house is too warm.
    """
    up = new > cur
    if base is None or _base_side(new, base, step) != (-1 if up else 1):
        return ""
    base_txt = _fmt_curve(base, sv, step)
    if sv:
        return f", men är fortfarande {'under' if up else 'över'} ditt grundläge {base_txt}"
    return f", but is still {'below' if up else 'above'} your base setting {base_txt}"


def _off_base(value: float, base: Optional[float], step: float, sv: bool) -> str:
    """Suffix ", under ditt grundläge +1" when the curve is not at base."""
    side = _base_side(value, base, step)
    if not side:
        return ""
    base_txt = _fmt_curve(base if base is not None else value, sv, step)
    if sv:
        return f", {'över' if side > 0 else 'under'} ditt grundläge {base_txt}"
    return f", {'above' if side > 0 else 'below'} your base setting {base_txt}"


def _changed_curve_sentence(noun: str, cur: float, new: float, base: Optional[float], step: float, sv: bool) -> str:
    """A change that was just made, with its place relative to base when that is not obvious."""
    up = new > cur
    from_txt, to_txt = _fmt_curve(cur, sv, step), _fmt_curve(new, sv, step)
    if base is not None and abs(new - base) < 0.05:
        to_txt = f"ditt grundläge {to_txt}" if sv else f"your base setting {to_txt}"
    if sv:
        txt = f"{noun} {'höjdes' if up else 'sänktes'} från {from_txt} till {to_txt}"
    else:
        txt = f"{noun} was {'raised' if up else 'lowered'} from {from_txt} to {to_txt}"
    return txt + _still_off_base(cur, new, base, step, sv) + "."


def _indoor_sentence(evaluation: Dict[str, Any], sv: bool) -> str:
    ind = evaluation.get("indoor") or {}
    if not bool(ind.get("enabled")):
        return ""
    parts: List[str] = []
    if ind.get("draft_guard_active"):
        frozen = _num(ind.get("draft_guard_frozen_s1"))
        rem = ind.get("draft_guard_remaining_min")
        if frozen is not None and rem is not None:
            draft_tg = _num(ind.get("target_s1"))
            tg_sv = f" (mål {_fmt_num(draft_tg, 1, True)} °C)" if draft_tg is not None else ""
            tg_en = f" (target {_fmt_num(draft_tg, 1, False)} °C)" if draft_tg is not None else ""
            parts.append(
                f"Snabbt temperaturfall inne, troligen vädring. NibePilot räknar med {_fmt_num(frozen, 1, sv)} °C{tg_sv} i {int(rem)} min till."
                if sv
                else f"Quick drop indoors, probably airing. NibePilot keeps using {_fmt_num(frozen, 1, sv)} °C{tg_en} for {int(rem)} more min."
            )
    else:
        t_in = _num(ind.get("effective_indoor_temp_s1"))
        if t_in is None:
            t_in = _num(ind.get("indoor_temp_s1"))
        t_tg = _num(ind.get("target_s1"))
        if t_in is not None and t_tg is not None:
            parts.append(_indoor_vs_target(ind, t_in, t_tg, sv))
        elif t_in is None:
            parts.append(
                "Innegivaren svarar inte, så innetemperaturen räknas inte med just nu."
                if sv
                else "The indoor sensor is not responding, so indoor temperature is not used right now."
            )
    if ind.get("target_s1_source") == "config_fallback":
        t_fb = _num(ind.get("target_s1"))
        if t_fb is not None:
            parts.append(
                f"Måltemperaturen från Home Assistant saknas, så {_fmt_num(t_fb, 1, sv)} °C används."
                if sv
                else f"The target from Home Assistant is missing, so {_fmt_num(t_fb, 1, sv)} °C is used."
            )
    return " ".join(parts)


def _curve_sentence(
    op_mode: str,
    telemetry: Dict[str, Any],
    evaluation: Dict[str, Any],
    ctx: Dict[str, Any],
    sv: bool,
) -> Tuple[str, int]:
    """Return (sentence, curve_dir) where curve_dir is +1 raised, -1 lowered, or 0."""
    comb = evaluation.get("combined") or {}
    can_write = bool(ctx.get("can_write", True))
    wrote = bool(ctx.get("wrote_physically", False))
    block = ctx.get("block")
    multi_sys = int(comb.get("systems") or 1) > 1
    noun_sv = "Kurvan för S1" if multi_sys else "Kurvan"
    noun_en = "The curve for S1" if multi_sys else "The curve"
    step = _num(comb.get("effective_offset_step_s1")) or 1.0
    cur = _num(telemetry.get("current_offset_s1"))
    new = _num(comb.get("offset_s1"))
    raw = _num(comb.get("raw_s1"))
    base = _num(comb.get("base_offset_s1"))
    limited = str(comb.get("limited") or "")
    blocked_zones = {int(z) for z in (comb.get("curve_blocked_zones") or [])}

    if block and op_mode == "active" and can_write:
        bs = _block_sentence(block, sv)
        if bs:
            code = str(block.get("code") or "")
            if cur is not None and code not in ("cap_base", "cap_stuck", "myuplink_window"):
                keep = (
                    f"{noun_sv} ligger kvar på {_fmt_curve(cur, sv, step)}{_off_base(cur, base, step, sv)}."
                    if sv
                    else f"{noun_en} stays at {_fmt_curve(cur, sv, step)}{_off_base(cur, base, step, sv)}."
                )
                return f"{bs} {keep}", 0
            return bs, 0

    if 1 in blocked_zones:
        return (
            (
                "Pumpens egen rumsgivare styr S1, så NibePilot ändrar inte kurvan där."
                if sv
                else "The pump's own room sensor controls S1, so NibePilot does not change the curve there."
            ),
            0,
        )

    if not bool(comb.get("auto_heating_enabled")):
        if cur is not None:
            return (
                (
                    f"{noun_sv} är {_fmt_curve(cur, sv, step)}. Ingen automatisk styrning är på."
                    if sv
                    else f"{noun_en} is {_fmt_curve(cur, sv, step)}. No automatic control is on."
                ),
                0,
            )
        return ("Pumpens kurva går inte att läsa just nu." if sv else "The pump's curve cannot be read right now."), 0

    if cur is None and op_mode == "active" and can_write:
        return ("Pumpens kurva går inte att läsa just nu." if sv else "The pump's curve cannot be read right now."), 0

    if op_mode in ("simulation", "paused") or not can_write:
        if cur is not None and new is not None:
            if abs(new - cur) >= 0.05:
                return (
                    (
                        f"{noun_sv} är {_fmt_curve(cur, sv, step)}. NibePilot skulle välja {_fmt_curve(new, sv, step)}."
                        if sv
                        else f"{noun_en} is {_fmt_curve(cur, sv, step)}. NibePilot would choose {_fmt_curve(new, sv, step)}."
                    ),
                    0,
                )
            return (
                (
                    f"{noun_sv} är {_fmt_curve(cur, sv, step)}, och NibePilot hade valt samma."
                    if sv
                    else f"{noun_en} is {_fmt_curve(cur, sv, step)}, and NibePilot would choose the same."
                ),
                0,
            )
        if new is not None:
            return (
                (
                    f"NibePilot skulle välja {_fmt_curve(new, sv, step)}."
                    if sv
                    else f"NibePilot would choose {_fmt_curve(new, sv, step)}."
                ),
                0,
            )
        return "", 0

    # Active and able to write
    gov_st = (comb.get("governor_status") or {}).get("s1")
    gov_left = _num(comb.get("governor_left_min"))
    gov_wait = _num(comb.get("governor_waiting"))

    if new is not None and cur is not None and wrote and abs(new - cur) >= 0.05:
        c_dir = 1 if new > cur else -1
        if raw is not None and abs(raw - new) >= 0.95 and (
            (new > cur and raw > new) or (new < cur and raw < new)
        ):
            return (
                (
                    f"{noun_sv} {'höjs' if raw > new else 'sänks'} stegvis till {_fmt_curve(raw, sv, step)}, nu {_fmt_curve(new, sv, step)}."
                    if sv
                    else f"{noun_en} is {'raised' if raw > new else 'lowered'} step by step to {_fmt_curve(raw, sv, step)}, now {_fmt_curve(new, sv, step)}."
                ),
                c_dir,
            )
        return _changed_curve_sentence(noun_sv if sv else noun_en, cur, new, base, step, sv), c_dir

    if new is not None and cur is not None and abs(new - cur) >= 0.05:
        if abs(new - cur) > 1.05:
            return (
                (
                    f"{noun_sv} {'höjs' if new > cur else 'sänks'} stegvis till {_fmt_curve(new, sv, step)}, nu {_fmt_curve(cur, sv, step)}."
                    if sv
                    else f"{noun_en} is {'raised' if new > cur else 'lowered'} step by step to {_fmt_curve(new, sv, step)}, now {_fmt_curve(cur, sv, step)}."
                ),
                0,
            )
        return (
            (
                f"{noun_sv} står på {_fmt_curve(cur, sv, step)} och {'höjs' if new > cur else 'sänks'} till {_fmt_curve(new, sv, step)} så snart det går{_still_off_base(cur, new, base, step, sv)}."
                if sv
                else f"{noun_en} is at {_fmt_curve(cur, sv, step)} and will be {'raised' if new > cur else 'lowered'} to {_fmt_curve(new, sv, step)} as soon as possible{_still_off_base(cur, new, base, step, sv)}."
            ),
            0,
        )

    shown = new if new is not None else cur
    if shown is None:
        return "", 0

    if comb.get("watchdog_active"):
        # The watchdog replaced the governor's value with base, so neither the
        # governor's plan nor the calculated value describes the curve now.
        gov_st, raw, limited = None, None, ""

    if gov_st in ("frozen", "hunting") and gov_left is not None:
        dur = _fmt_duration(gov_left, sv)
        at_base = base is not None and abs(shown - base) < 0.05
        return (
            (
                f"{noun_sv} har ändrats fram och tillbaka för ofta. Den hålls på {'ditt grundläge ' if at_base else ''}{_fmt_curve(shown, sv, step)} i {dur} till."
                if sv
                else f"{noun_en} has gone back and forth too often. It is held at {'your base setting ' if at_base else ''}{_fmt_curve(shown, sv, step)} for {dur} more."
            ),
            0,
        )

    if gov_st == "hold" and gov_left is not None and gov_wait is not None:
        mins = max(1, int(round(gov_left)))
        up = gov_wait > shown
        rel = _off_base(shown, base, step, sv) if _still_off_base(shown, gov_wait, base, step, sv) else ""
        return (
            (
                f"{noun_sv} är {_fmt_curve(shown, sv, step)}{rel}. Den {'höjs' if up else 'sänks'} till {_fmt_curve(gov_wait, sv, step)} tidigast om {mins} min, så att pumpen får arbeta lugnt."
                if sv
                else f"{noun_en} is {_fmt_curve(shown, sv, step)}{rel}. It will be {'raised' if up else 'lowered'} to {_fmt_curve(gov_wait, sv, step)} in {mins} min at the earliest, so the pump can work steadily."
            ),
            0,
        )

    # "limited" describes the calculated value. Only name the limit when the
    # curve has actually reached it.
    at_limit = limited in ("min", "max") and (raw is None or abs(raw - shown) < 0.1)
    return (
        _steady_curve_sentence(
            noun_sv if sv else noun_en, evaluation, shown, raw, base, step, limited if at_limit else "", sv
        ),
        0,
    )


def _price_sentence(evaluation: Dict[str, Any], curve_dir: int, sv: bool) -> str:
    pr = evaluation.get("price") or {}
    if not bool(pr.get("enabled")):
        return ""
    if pr.get("current_price") is None:
        return (
            "Aktuellt elpris saknas, så kurvan styrs utan pris."
            if sv
            else "No current price is available, so the curve is controlled without it."
        )
    if pr.get("indoor_floor_blocked"):
        return (
            "Elen är dyr, men huset är redan svalt, så priset får inte sänka kurvan."
            if sv
            else "Electricity is expensive, but the house is already cool, so the price may not lower the curve."
        )
    if pr.get("indoor_ceiling_blocked"):
        return (
            "Elen är billig, men huset är redan varmt, så priset får inte höja kurvan."
            if sv
            else "Electricity is cheap, but the house is already warm, so the price may not raise the curve."
        )
    if str(pr.get("level") or "").lower() == "flat":
        return (
            "Elpriset är nästan samma hela dygnet, så det påverkar inte kurvan."
            if sv
            else "The price is almost the same all day, so it does not affect the curve."
        )
    comb = evaluation.get("combined") or {}
    p_app = _num(comb.get("price_applied"))
    if p_app is None:
        p_app = _num(pr.get("offset")) or 0.0
    hl = str(pr.get("heat_level") or "NORMAL").upper()
    cold_damp = _num(pr.get("cold_damp_factor"))
    moved_up = curve_dir > 0
    moved_down = curve_dir < 0
    if cold_damp is not None and cold_damp < 0.99 and p_app < 0:
        if moved_down:
            return (
                "Elen är dyr, men det är kallt ute, så kurvan sänks mindre än vanligt."
                if sv
                else "Electricity is expensive, but it is cold outside, so the curve is lowered less than usual."
            )
        return (
            "Elen är dyr, men det är kallt ute, så priset drar ner kurvan mindre än vanligt."
            if sv
            else "Electricity is expensive, but it is cold outside, so the price pulls the curve down less than usual."
        )
    if bool(pr.get("spike")) and p_app < 0:
        if sv:
            return "Ovanligt hög pristopp nu, så kurvan sänks." if moved_down else "Ovanligt hög pristopp nu, vilket drar kurvan nedåt."
        return "Unusually high price peak now, so the curve is lowered." if moved_down else "Unusually high price peak now, which pulls the curve down."
    if hl == "NORMAL":
        return (
            "Elpriset är normalt, så ingen prisjustering nu."
            if sv
            else "The price is normal, so no price adjustment now."
        )
    if abs(p_app) < 0.05:
        adj_sv = "billig" if hl in ("VERY_CHEAP", "CHEAP") else "dyr"
        adj_en = "cheap" if hl in ("VERY_CHEAP", "CHEAP") else "expensive"
        return (
            f"Elen är {adj_sv} nu, men det ändrar inte kurvan den här timmen."
            if sv
            else f"Electricity is {adj_en} now, but it does not change the curve this hour."
        )
    if hl == "VERY_CHEAP":
        if sv:
            return "Elen är mycket billig nu, så kurvan höjs." if moved_up else "Elen är mycket billig nu, vilket drar kurvan uppåt."
        return "Electricity is very cheap now, so the curve is raised." if moved_up else "Electricity is very cheap now, which pulls the curve up."
    if hl == "CHEAP":
        if sv:
            return "Elen är billig nu, så kurvan höjs lite." if moved_up else "Elen är billig nu, vilket drar kurvan uppåt."
        return "Electricity is cheap now, so the curve is raised a little." if moved_up else "Electricity is cheap now, which pulls the curve up."
    if hl == "EXPENSIVE":
        if sv:
            return "Elen är dyr nu, så kurvan sänks lite." if moved_down else "Elen är dyr nu, vilket drar kurvan nedåt."
        return "Electricity is expensive now, so the curve is lowered a little." if moved_down else "Electricity is expensive now, which pulls the curve down."
    if hl == "VERY_EXPENSIVE":
        if sv:
            return "Elen är mycket dyr nu, så kurvan sänks." if moved_down else "Elen är mycket dyr nu, vilket drar kurvan nedåt."
        return "Electricity is very expensive now, so the curve is lowered." if moved_down else "Electricity is very expensive now, which pulls the curve down."
    return ""


def _weather_sentence(evaluation: Dict[str, Any], curve_dir: int, sv: bool) -> str:
    wea = evaluation.get("weather") or {}
    comb = evaluation.get("combined") or {}
    if not bool(wea.get("enabled")):
        return ""
    w_app = _num(comb.get("weather_applied"))
    if w_app is None:
        w_app = _num(wea.get("offset")) or 0.0
    if abs(w_app) < 0.05:
        return ""
    t_comp = _num(wea.get("temp_component")) or 0.0
    wind_comp = _num(wea.get("wind_component")) or 0.0
    sun_comp = _num(wea.get("sun_component")) or 0.0
    fc = _num(wea.get("forecast_temp"))
    lh = int(_num(wea.get("lookahead_hours")) or 6)
    wind = _num(wea.get("forecast_wind"))
    moved_up = curve_dir > 0
    moved_down = curve_dir < 0
    if abs(t_comp) >= 0.05 and fc is not None:
        colder = t_comp > 0
        same_dir = moved_up if colder else moved_down
        if sv:
            dir_w = "kallare" if colder else "varmare"
            if same_dir:
                act = ("höjs" if colder else "sänks") + " i förväg"
                return f"Det blir {dir_w} ({_fmt_num(fc, 0, True)} °C om {lh} h), så kurvan {act}."
            act = "drar kurvan uppåt" if colder else "drar kurvan nedåt"
            return f"Det blir {dir_w} ({_fmt_num(fc, 0, True)} °C om {lh} h), vilket {act}."
        dir_w = "colder" if colder else "warmer"
        if same_dir:
            act = f"is {'raised' if colder else 'lowered'} in advance"
            return f"It is getting {dir_w} ({_fmt_num(fc, 0, False)} °C in {lh} h), so the curve {act}."
        act = f"pulls the curve {'up' if colder else 'down'}"
        return f"It is getting {dir_w} ({_fmt_num(fc, 0, False)} °C in {lh} h), which {act}."
    if wind_comp >= 0.05 and wind is not None:
        if sv:
            return (
                f"Det blåser {_fmt_num(wind, 0, True)} m/s, så kurvan höjs lite."
                if moved_up
                else f"Det blåser {_fmt_num(wind, 0, True)} m/s, vilket drar kurvan uppåt."
            )
        return (
            f"Wind is {_fmt_num(wind, 0, False)} m/s, so the curve is raised a little."
            if moved_up
            else f"Wind is {_fmt_num(wind, 0, False)} m/s, which pulls the curve up."
        )
    if sun_comp <= -0.05:
        if sv:
            return "Solen värmer huset, så kurvan sänks lite." if moved_down else "Solen värmer huset, vilket drar kurvan nedåt."
        return (
            "The sun is warming the house, so the curve is lowered a little."
            if moved_down
            else "The sun is warming the house, which pulls the curve down."
        )
    return ""


def _curve_is_blocked(op_mode: str, evaluation: Dict[str, Any], ctx: Dict[str, Any]) -> bool:
    """True when NibePilot cannot move the S1 curve, so price or weather reasons would mislead."""
    blocked = (evaluation.get("combined") or {}).get("curve_blocked_zones") or []
    if 1 in {int(z) for z in blocked}:
        return True
    return op_mode == "active" and bool(ctx.get("can_write", True)) and bool(ctx.get("block"))


def _extra_why(
    telemetry: Dict[str, Any],
    evaluation: Dict[str, Any],
    curve_dir: int,
    tz_name: Optional[str],
    sv: bool,
) -> str:
    comb = evaluation.get("combined") or {}
    if comb.get("watchdog_active"):
        return (
            "Huset är för kallt, så kurvan sänks inte under grundläget vad elpriset än är."
            if sv
            else "The house is too cold, so the curve is not lowered below base whatever the price."
        )
    if comb.get("peak_shaving_active"):
        h_kw = _num(telemetry.get("house_power_kw"))
        lim_kw = _num(comb.get("peak_limit_kw"))
        if h_kw is not None and lim_kw is not None:
            if curve_dir < 0:
                return (
                    f"Huset drar {_fmt_num(h_kw, 1, True)} kW och din gräns är {_fmt_num(lim_kw, 1, True)}. Kurvan sänks för att hålla nere effekten."
                    if sv
                    else f"The house is using {_fmt_num(h_kw, 1, False)} kW and your limit is {_fmt_num(lim_kw, 1, False)}. The curve is lowered to keep power down."
                )
            return (
                f"Huset drar {_fmt_num(h_kw, 1, True)} kW och din gräns är {_fmt_num(lim_kw, 1, True)}, vilket drar kurvan nedåt för att hålla nere effekten."
                if sv
                else f"The house is using {_fmt_num(h_kw, 1, False)} kW and your limit is {_fmt_num(lim_kw, 1, False)}, which pulls the curve down to keep power down."
            )
    rules = list(comb.get("guard_rules") or [])
    out_t = _num(telemetry.get("outdoor_temp"))
    for rk in ("boost_blocked", "buffer", "indoor_held", "cut_blocked_heater", "cut_blocked_cold", "boost_damped", "indoor_allowed", "watching"):
        if rk in rules:
            if rk in ("boost_blocked", "buffer"):
                return (
                    "Elpatronen är nära att starta, så kurvan höjs inte för elpris eller väder."
                    if sv
                    else "The electric heater is close to starting, so the curve is not raised for price or weather."
                )
            if rk == "indoor_held":
                return (
                    "Elpatronen är nära att starta. Huset är bara lite under målet, så kurvan höjs inte."
                    if sv
                    else "The electric heater is close to starting. The house is only a little below target, so the curve is not raised."
                )
            if rk == "cut_blocked_heater":
                return (
                    "Elpatronen är nära att starta, så kurvan sänks inte för elpriset."
                    if sv
                    else "The electric heater is close to starting, so the curve is not lowered for price."
                )
            if rk == "cut_blocked_cold" and out_t is not None:
                return (
                    f"Det är {_fmt_num(out_t, 0, True)} °C ute, så kurvan sänks inte för elpriset."
                    if sv
                    else f"It is {_fmt_num(out_t, 0, False)} °C outside, so the curve is not lowered for price."
                )
            if rk == "boost_damped" and out_t is not None:
                return (
                    f"Det är {_fmt_num(out_t, 0, True)} °C ute, så höjningen vid billig el är mindre än vanligt."
                    if sv
                    else f"It is {_fmt_num(out_t, 0, False)} °C outside, so the cheap-price raise is smaller than usual."
                )
            if rk == "indoor_allowed":
                return (
                    "Elpatronen är nära att starta, men huset behöver värmen, så kurvan får höjas."
                    if sv
                    else "The electric heater is close to starting, but the house needs the heat, so the curve may be raised."
                )
            if rk == "watching":
                return (
                    "Elpatronen är igång, så kurvan höjs inte extra."
                    if sv
                    else "The electric heater is running, so the curve gets no extra raise."
                )
    away = evaluation.get("away") or {}
    if away.get("preheat_active") and away.get("hours_until_return") is not None:
        h_ret = max(1, int(round(_num(away.get("hours_until_return")) or 1)))
        return (
            f"Värmer upp inför hemkomst om {h_ret} {'timme' if h_ret == 1 else 'timmar'}."
            if sv
            else f"Heating up for your return in {h_ret} {'hour' if h_ret == 1 else 'hours'}."
        )
    if away.get("active"):
        ret_txt = _fmt_return_time(_num(away.get("return_ts")), tz_name, sv)
        if sv:
            return "Bortaläge: huset hålls svalare." + (f" Hemkomst {ret_txt}." if ret_txt else "")
        return "Away mode: the house is kept cooler." + (f" Return {ret_txt}." if ret_txt else "")
    solar = evaluation.get("solar") or {}
    if solar.get("active"):
        exp_w = _num(solar.get("export_w"))
        applied = _num(solar.get("boost_applied")) or 0.0
        if comb.get("heater_guard_active") and applied <= 0.0:
            return (
                "Solelen räcker över, men kurvan höjs inte eftersom elpatronen då kan starta."
                if sv
                else "There is spare solar power, but the curve is not raised because the electric heater could start."
            )
        if exp_w is not None and applied > 0.0:
            step_txt = _fmt_curve(applied, sv, signed=False)
            if curve_dir > 0:
                return (
                    f"Solelen räcker över ({_fmt_num(exp_w, 0, True)} W), så kurvan höjs {step_txt} steg."
                    if sv
                    else f"There is spare solar power ({_fmt_num(exp_w, 0, False)} W), so the curve is raised {step_txt} step."
                )
            return (
                f"Solelen räcker över ({_fmt_num(exp_w, 0, True)} W), vilket drar kurvan uppåt {step_txt} steg."
                if sv
                else f"There is spare solar power ({_fmt_num(exp_w, 0, False)} W), which pulls the curve up {step_txt} step."
            )
    bits: List[str] = []
    ps = _price_sentence(evaluation, curve_dir, sv)
    if ps:
        bits.append(ps)
    ws = _weather_sentence(evaluation, curve_dir, sv)
    if ws:
        bits.append(ws)
    return " ".join(bits)


def _warmup_suffix(ready_ts: Optional[float], now_ts: float, learning_enabled: bool, sv: bool) -> str:
    if not learning_enabled:
        return ""
    if ready_ts is None or not math.isfinite(ready_ts):
        return "tills duschinlärningen är klar" if sv else "until shower learning is done"
    diff_h = (ready_ts - now_ts) / 3600.0
    if diff_h < 24.0:
        return "tills duschinlärningen är klar om mindre än ett dygn" if sv else "until shower learning is done in less than a day"
    days = max(1, int(round(diff_h / 24.0)))
    if sv:
        unit = "dag" if days == 1 else "dagar"
        return f"tills duschinlärningen är klar om cirka {days} {unit}"
    unit = "day" if days == 1 else "days"
    return f"until shower learning is done in about {days} {unit}"


def _hw_price_sentence(level: str, mode: str, sv: bool) -> str:
    lvl = str(level or "NORMAL").upper()
    m = str(mode or "normal").lower()
    m_lbl = _hw_mode_label(m, sv)
    if m == "blocked":
        if lvl == "VERY_EXPENSIVE":
            return f"Elen är mycket dyr nu, så läget är {m_lbl}." if sv else f"Electricity is very expensive now, so the mode is {m_lbl}."
        if lvl == "EXPENSIVE":
            return f"Elen är dyr nu, så läget är {m_lbl}." if sv else f"Electricity is expensive now, so the mode is {m_lbl}."
        if lvl == "NORMAL":
            return f"Priset är normalt, så läget är {m_lbl}." if sv else f"The price is normal, so the mode is {m_lbl}."
        return f"Elen är billig nu, så läget är {m_lbl}." if sv else f"Electricity is cheap now, so the mode is {m_lbl}."
    if lvl == "VERY_CHEAP":
        return f"Elen är mycket billig nu, så läget är {m_lbl}." if sv else f"Electricity is very cheap now, so the mode is {m_lbl}."
    if lvl == "CHEAP":
        return f"Elen är billig nu, så läget är {m_lbl}." if sv else f"Electricity is cheap now, so the mode is {m_lbl}."
    if lvl == "EXPENSIVE":
        return f"Elen är dyr nu, så läget är {m_lbl}." if sv else f"Electricity is expensive now, so the mode is {m_lbl}."
    if lvl == "VERY_EXPENSIVE":
        return f"Elen är mycket dyr nu, så läget är {m_lbl}." if sv else f"Electricity is very expensive now, so the mode is {m_lbl}."
    return f"Priset är normalt, så läget är {m_lbl}." if sv else f"The price is normal, so the mode is {m_lbl}."


def _hotwater_line(
    op_mode: str,
    telemetry: Dict[str, Any],
    evaluation: Dict[str, Any],
    ctx: Dict[str, Any],
    now_ts: float,
    sv: bool,
) -> str:
    hw = evaluation.get("hotwater") or {}
    bt7 = _num(telemetry.get("hotwater_top"))
    lead = (
        f"Varmvatten {_fmt_num(bt7, 1, True)} °C."
        if (sv and bt7 is not None)
        else (f"Hot water {_fmt_num(bt7, 1, False)} °C." if bt7 is not None else ("Varmvatten:" if sv else "Hot water:"))
    )
    if not bool(hw.get("enabled")):
        body = (
            "Pumpen sköter varmvattnet själv. NibePilots varmvattenstyrning är av."
            if sv
            else "The pump handles hot water itself. NibePilot's hot water control is off."
        )
        return _clean_text(f"{lead} {body}")
    can_write = bool(ctx.get("can_write", True))
    hw_ctrl = bool(hw.get("controllable", True))
    if not hw_ctrl:
        body = (
            "Pumpen sköter varmvattnet själv. NibePilot kan inte styra det på den här anslutningen."
            if sv
            else "The pump handles hot water itself. NibePilot cannot control it on this connection."
        )
        return _clean_text(f"{lead} {body}")

    block = ctx.get("block")
    block_all = bool(block and block.get("scope") == "all")
    if op_mode in ("simulation", "paused") or not can_write or block_all:
        body = (
            "Pumpen sköter varmvattnet själv just nu."
            if sv
            else "The pump is handling hot water itself right now."
        )
        if op_mode == "simulation":
            m_lbl = _hw_mode_label(str(hw.get("demand_mode") or "normal"), sv)
            body += (
                f" NibePilot skulle välja {m_lbl}."
                if sv
                else f" NibePilot would choose {m_lbl}."
            )
        return _clean_text(f"{lead} {body}")

    r_key = str(hw.get("reason_key") or "")
    args = hw.get("reason_args") or {}
    vv_ai = evaluation.get("vv_ai") or {}
    mode = str(hw.get("demand_mode") or "normal")
    hw_lvl = str(args.get("hw_level") or hw.get("price_level_used") or "NORMAL")
    learning_on = bool(args.get("learning_enabled", vv_ai.get("learning_enabled", True)))
    ready_ts = _num(args.get("warmup_ready_ts", vv_ai.get("warmup_ready_ts")))
    # The mode only allows or limits charging; the pump decides when it runs.
    cpr_known, cpr_run = _compressor_status(telemetry)
    charging = cpr_known and cpr_run and _priority_kind(telemetry) == "hw"

    if r_key == "off":
        body = "Pumpen sköter varmvattnet själv. NibePilots varmvattenstyrning är av." if sv else "The pump handles hot water itself. NibePilot's hot water control is off."
    elif r_key == "ai_learning_price":
        if not learning_on:
            body = (
                f"Duschinlärningen är avstängd, så elpriset styr laddningen. {_hw_price_sentence(hw_lvl, mode, True)}"
                if sv
                else f"Shower learning is off, so the electricity price controls charging. {_hw_price_sentence(hw_lvl, mode, False)}"
            )
        else:
            suf = _warmup_suffix(ready_ts, now_ts, True, sv)
            body = (
                f"Elpriset styr laddningen {suf}. {_hw_price_sentence(hw_lvl, mode, True)}"
                if sv
                else f"The electricity price controls charging {suf}. {_hw_price_sentence(hw_lvl, mode, False)}"
            )
    elif r_key == "ai_learning_normal":
        if not learning_on:
            body = (
                "Duschinlärningen är avstängd, så pumpen laddar som vanligt."
                if sv
                else "Shower learning is off, so the pump charges as usual."
            )
        else:
            suf = _warmup_suffix(ready_ts, now_ts, True, sv)
            body = (
                f"Laddas som vanligt av pumpen {suf}."
                if sv
                else f"Charged as usual by the pump {suf}."
            )
    elif r_key == "ai_no_day_price":
        body = (
            f"Inga vanliga duschtider är inlärda för idag, så elpriset styr laddningen. {_hw_price_sentence(hw_lvl, mode, True)}"
            if sv
            else f"No usual shower times are learned for today, so the price controls charging. {_hw_price_sentence(hw_lvl, mode, False)}"
        )
    elif r_key == "ai_no_day_normal":
        body = (
            "Inga vanliga duschtider är inlärda för idag, så pumpen laddar som vanligt."
            if sv
            else "No usual shower times are learned for today, so the pump charges as usual."
        )
    elif r_key == "ai_charge":
        t_c = _num(args.get("target_temp_c", hw.get("target_temp_c")))
        body = (
            f"{'Laddas' if charging else 'Ska laddas'} till {_fmt_num(t_c, 0, sv)} °C inför era vanliga duschtider."
            if (sv and t_c is not None)
            else (f"{'Charging' if charging else 'Will be charged'} to {_fmt_num(t_c, 0, False)} °C before your usual shower times." if t_c is not None else (f"{'Laddas' if charging else 'Ska laddas'} inför era vanliga duschtider." if sv else f"{'Charging' if charging else 'Will be charged'} before your usual shower times."))
        )
    elif r_key in ("ai_reached", "ai_closed"):
        body = (
            "Färdigladdat. Nästa laddning blir före nästa vanliga duschtid."
            if sv
            else "Charged. The next charge comes before the next usual shower time."
        )
    elif r_key == "ai_rest":
        fl = _num(args.get("min_temp_c")) or 42.0
        body = (
            f"Väntar på billigare timmar före nästa vanliga duschtid. Laddas ändå om det blir under {_fmt_num(fl, 0, sv)} °C."
            if sv
            else f"Waiting for cheaper hours before the next usual shower time. Charges anyway if it falls below {_fmt_num(fl, 0, False)} °C."
        )
    elif r_key == "ai_floor":
        fl = _num(args.get("min_temp_c")) or 42.0
        tg = _num(args.get("target_temp_c")) or (fl + 4.0)
        body = (
            f"Det var under {_fmt_num(fl, 0, sv)} °C, så det {'laddas' if charging else 'ska laddas'} till {_fmt_num(tg, 0, sv)} °C oavsett plan."
            if sv
            else f"It was below {_fmt_num(fl, 0, False)} °C, so it {'is charging' if charging else 'will be charged'} to {_fmt_num(tg, 0, False)} °C regardless of plan."
        )
    elif r_key == "price":
        body = (
            f"Elpriset styr laddningen. {_hw_price_sentence(hw_lvl, mode, True)}"
            if sv
            else f"The electricity price controls charging. {_hw_price_sentence(hw_lvl, mode, False)}"
        )
    elif r_key == "price_no_data":
        m_lbl = _hw_mode_label(mode, sv)
        body = (
            f"Aktuellt elpris saknas, så läget är {m_lbl} tills det kommer."
            if sv
            else f"No current price is available, so the mode is {m_lbl} until it is."
        )
    elif r_key == "price_full":
        body = (
            "Elen är mycket billig, men vattnet är redan varmt, så ingen extra laddning behövs."
            if sv
            else "Electricity is very cheap, but the water is already hot, so no extra charge is needed."
        )
    elif r_key == "floor":
        rel = _num(args.get("release_c")) or 43.0
        # The floor also applies when a normal price is set to a saving mode.
        dear = str(args.get("hw_level") or "").upper() in ("EXPENSIVE", "VERY_EXPENSIVE")
        lead_sv = "Elen är dyr, men vattnet" if dear else "Vattnet"
        lead_en = "Electricity is expensive, but the water" if dear else "The water"
        body = (
            f"{lead_sv} är för svalt för att spara. Läget är Normal tills det är {_fmt_num(rel, 0, sv)} °C."
            if sv
            else f"{lead_en} is too cool to save. The mode is Normal until it reaches {_fmt_num(rel, 0, False)} °C."
        )
    elif r_key == "lux_shower":
        body = (
            f"Mycket varmvatten har använts, så extra varmvatten {'laddas nu' if charging else 'ska laddas'}."
            if sv
            else f"A lot of hot water was used, so extra hot water {'is being charged now' if charging else 'will be charged'}."
        )
    elif r_key == "lux_low":
        body = (
            f"Vattnet är för kallt, så extra varmvatten {'laddas nu' if charging else 'ska laddas'}."
            if sv
            else f"The water is too cold, so extra hot water {'is being charged now' if charging else 'will be charged'}."
        )
    elif r_key == "solar":
        m_lbl = _hw_mode_label(mode, sv)
        body = (
            f"Solelen räcker över, så varmvattnet laddas lite mer ({m_lbl})."
            if sv
            else f"There is spare solar power, so hot water is charged a little more ({m_lbl})."
        )
    elif r_key == "away_eco":
        body = "Bortaläge: varmvattnet hålls på Ekonomi." if sv else "Away mode: hot water is kept on Economy."
    elif r_key == "away_preheat":
        body = (
            "Förvärmning inför hemkomst: varmvattnet står på Normal så att tanken laddas."
            if sv
            else "Pre-heating for return: hot water is set to Normal so the tank is charged."
        )
    elif r_key == "away_stop":
        body = "Bortaläge: varmvattnet står på Minimera (period 0)." if sv else "Away mode: hot water is set to Minimise (period 0)."
    elif r_key == "peak":
        body = (
            "Varmvattnet står på Minimera (period 0) eftersom huset drar mycket el."
            if sv
            else "Hot water is set to Minimise (period 0) because the house is using a lot of power."
        )
    elif r_key == "hold":
        m_lbl = _hw_mode_label(mode, sv)
        left = max(1, int(round(_num(args.get("left_min")) or 1)))
        body = (
            f"Läget har växlat för ofta. {m_lbl} hålls i {left} min till."
            if sv
            else f"The mode has changed too often. {m_lbl} is held for {left} more min."
        )
    else:
        body = "Pumpen sköter varmvattnet just nu." if sv else "The pump handles hot water right now."
    if charging and (mode in ("blocked", "off") or r_key in ("ai_reached", "ai_closed", "ai_rest")):
        body += (
            " Pumpen laddar ändå just nu. Det bestämmer den själv."
            if sv
            else " The pump is charging right now anyway. It decides that itself."
        )
    return _clean_text(f"{lead} {body}")


def _details_line(telemetry: Dict[str, Any], evaluation: Dict[str, Any], sv: bool) -> str:
    """Build B6 compact detail row with ' · ' separators."""
    bits: List[str] = []
    out_t = _num(telemetry.get("outdoor_temp"))
    if out_t is not None:
        bits.append(f"{'Ute' if sv else 'Outdoor'} {_fmt_num(out_t, 1, sv)} °C")
    sup = _num(telemetry.get("supply_temp_s1"))
    if sup is not None:
        bits.append(f"{'framledning' if sv else 'supply'} {_fmt_num(sup, 1, sv)} °C")
    dm = _num(telemetry.get("degree_minutes"))
    if dm is not None and telemetry.get("degree_minutes_is_measured", True) is not False:
        bits.append(f"{'gradminuter' if sv else 'degree minutes'} {_fmt_num(dm, 0, sv)}")
    pr = evaluation.get("price") or {}
    cur_p = _num(pr.get("current_price"))
    if cur_p is not None:
        med = _num(pr.get("plan_median"))
        med_txt = f" (median {_fmt_num(med, 2, sv)})" if med is not None else ""
        bits.append(f"{'elpris' if sv else 'price'} {_fmt_num(cur_p, 2, sv)} kr/kWh{med_txt}")
    comb = evaluation.get("combined") or {}
    base = _num(comb.get("base_offset_s1"))
    if base is not None and abs(base) >= 0.05:
        bits.append(f"{'bas' if sv else 'base'} {_fmt_num(base, 1, sv, signed=True)}")
    ind = evaluation.get("indoor") or {}
    i_off = _num(comb.get("indoor_applied_s1"))
    if i_off is None:
        i_off = _num(ind.get("offset_s1"))
    if i_off is not None and abs(i_off) >= 0.05:
        bits.append(f"{'inne' if sv else 'indoor'} {_fmt_num(i_off, 1, sv, signed=True)}")
    wea = evaluation.get("weather") or {}
    w_off = _num(comb.get("weather_applied"))
    if w_off is None:
        w_off = _num(wea.get("offset"))
    if w_off is not None and abs(w_off) >= 0.05:
        bits.append(f"{'väder' if sv else 'weather'} {_fmt_num(w_off, 1, sv, signed=True)}")
    p_off = _num(comb.get("price_applied"))
    if p_off is None:
        p_off = _num(pr.get("offset"))
    if p_off is not None and abs(p_off) >= 0.05:
        bits.append(f"{'prisjustering' if sv else 'price adjustment'} {_fmt_num(p_off, 1, sv, signed=True)}")
    h_kw = _num(telemetry.get("heater_power"))
    if h_kw is not None and h_kw > 0.1:
        bits.append(f"{'elpatron' if sv else 'electric heater'} {_fmt_num(h_kw, 1, sv)} kW")
    vv_ai = evaluation.get("vv_ai") or {}
    hw = evaluation.get("hotwater") or {}
    if (
        bool(hw.get("enabled"))
        and bool(hw.get("controllable", True))
        and bool(vv_ai.get("learning_enabled", True))
        and not bool(vv_ai.get("warmup_complete", True))
        and vv_ai.get("observed_hours") is not None
        and vv_ai.get("required_observed_hours") is not None
    ):
        obs = int(vv_ai["observed_hours"])
        req = int(vv_ai["required_observed_hours"])
        bits.append(f"{'duschinlärning' if sv else 'shower learning'} {obs}/{req} h")
    return " · ".join(bits)


def _calculated_detail(op_mode: str, telemetry: Dict[str, Any], evaluation: Dict[str, Any], ctx: Dict[str, Any], sv: bool) -> str:
    """Explain why the calculated value and the curve differ while the curve is left alone."""
    comb = evaluation.get("combined") or {}
    cur = _num(telemetry.get("current_offset_s1"))
    new = _num(comb.get("offset_s1"))
    raw = _num(comb.get("raw_s1"))
    status = (comb.get("governor_status") or {}).get("s1")
    if op_mode != "active" or ctx.get("block") or not ctx.get("can_write", True) or status not in ("steady", "deadband"):
        return ""
    if comb.get("watchdog_active"):
        return ""
    if cur is None or new is None or raw is None or abs(new - cur) >= 0.05 or abs(raw - cur) < 0.1:
        return ""
    step = _num(comb.get("effective_offset_step_s1")) or 1.0
    raw_txt, cur_txt = _fmt_num(raw, 1, sv, signed=True), _fmt_curve(cur, sv, step)
    if sv:
        return f"uträknat {raw_txt} (för nära {cur_txt} för en ny ändring)"
    return f"calculated {raw_txt} (too close to {cur_txt} for a new change)"


def build_status(
    op_mode: str,
    telemetry: Dict[str, Any],
    evaluation: Dict[str, Any],
    ctx: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build structured plain-language status texts in SV and EN.

    Never raises: missing or malformed inputs simply omit the affected sentence.
    """
    try:
        tel = telemetry if isinstance(telemetry, dict) else {}
        ev = evaluation if isinstance(evaluation, dict) else {}
        c = dict(ctx or {})
        mode = str(op_mode or ev.get("mode") or "simulation").lower()
        now_ts = _num(c.get("now_ts")) or _num(ev.get("timestamp")) or time.time()
        tz_name = c.get("time_zone")

        key, hl_sv, hl_en = _headline(tel, ev, c)
        out: Dict[str, Any] = {"key": key}
        for sv, hl in ((True, hl_sv), (False, hl_en)):
            lang_k = "sv" if sv else "en"
            m_note = _mode_note(mode, bool(c.get("can_write", True)), sv)
            if ev.get("evaluation_failed"):
                why = ""
                hw_line = ""
                details = _details_line(tel, ev, sv)
            else:
                ind_s = _indoor_sentence(ev, sv)
                cur_s, curve_dir = _curve_sentence(mode, tel, ev, c, sv)
                extra_s = "" if _curve_is_blocked(mode, ev, c) else _extra_why(tel, ev, curve_dir, tz_name, sv)
                why = _clean_text(" ".join(x for x in (ind_s, cur_s, extra_s) if x))
                hw_line = _hotwater_line(mode, tel, ev, c, now_ts, sv)
                details = " · ".join(
                    x for x in (_details_line(tel, ev, sv), _calculated_detail(mode, tel, ev, c, sv)) if x
                )
            out[lang_k] = {
                "headline": _clean_text(hl),
                "mode_note": _clean_text(m_note),
                "why": why,
                "hotwater": hw_line,
                "details": details,
            }
        return out
    except Exception:
        return {
            "key": "no_eval",
            "sv": {
                "headline": "Något gick fel i beräkningen. NibePilot använder grundkurvan tills vidare.",
                "mode_note": "",
                "why": "",
                "hotwater": "",
                "details": "",
            },
            "en": {
                "headline": "Something went wrong in the calculation. NibePilot is using the base curve for now.",
                "mode_note": "",
                "why": "",
                "hotwater": "",
                "details": "",
            },
        }
