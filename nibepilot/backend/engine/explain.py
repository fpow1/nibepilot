"""Plain-language explanation of a control cycle (v1.9.17 / v1.9.56).

Reuses the structured status builders from ``status_text.py`` so the decision
log uses the same plain Swedish/English wording as the overview (without the
resting/heating headline), while keeping the exact ``explain_cycle`` signature.
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional, Tuple

from backend.engine.status_text import (
    _block_sentence,
    _curve_is_blocked,
    _clean_text,
    _details_line,
    _extra_why,
    _fmt_curve,
    _hotwater_line,
    _hw_mode_label,
    _indoor_sentence,
    _num,
    _off_base,
    _still_off_base,
)


CURVE_KEYS = {"curve_offset_s1", "curve_offset_s2", "curve_offset_s3", "curve_offset_s4"}
HW_KEYS = {"hotwater_demand_mode", "hotwater_period", "hotwater_temp_lux"}
OTHER_KEY_LABELS: Dict[str, Tuple[str, str]] = {
    "degree_minutes_write": ("gradminuterna", "degree minutes"),
    "degree_minutes": ("gradminuterna", "degree minutes"),
    "fan_speed_mode": ("fläkthastigheten", "fan speed"),
    "allow_heating_switch": ("värmetillåtelsen", "heating allow setting"),
    "away_mode_entity": ("bortaläget", "away mode"),
}


def _action_kind(actions: Optional[List[Dict[str, Any]]]) -> Tuple[List[str], List[str], List[str]]:
    """Return (curve_keys, hw_keys, other_keys) from an actions list.

    Prefers the structured ``key`` field set by ``ha_controls.py`` and
    ``cap_fallback_to_base``; falls back to target-name matching only when
    ``key`` is missing or empty.
    """
    if not actions:
        return [], [], []
    curve_keys: List[str] = []
    hw_keys: List[str] = []
    other_keys: List[str] = []

    def _add(dst: List[str], k: str) -> None:
        if k not in dst:
            dst.append(k)

    for act in actions:
        if not isinstance(act, dict):
            continue
        raw_key = str(act.get("key") or "").strip()
        if raw_key:
            if raw_key in CURVE_KEYS:
                _add(curve_keys, raw_key)
            elif raw_key in HW_KEYS:
                _add(hw_keys, raw_key)
            else:
                _add(other_keys, raw_key)
            continue
        tgt = str(act.get("target") or "").strip()
        if not tgt:
            continue
        low = tgt.lower()
        if "offset" in low or "47011" in low or "47010" in low or "40031" in low or "kurv" in low or tgt in ("x", "number.x"):
            _add(curve_keys, "curve_offset_s1")
        elif (
            "hw" in low
            or "hotwater" in low
            or "hot_water" in low
            or "varmvatten" in low
            or "lux" in low
            or "47041" in low
            or "47134" in low
            or "47050" in low
            or "48132" in low
            or "40057" in low
            or "40698" in low
        ):
            if "lux" in low or "48132" in low or "47050" in low or "40698" in low:
                _add(hw_keys, "hotwater_temp_lux")
            else:
                _add(hw_keys, "hotwater_demand_mode")
        elif "degree_min" in low or "gradmin" in low or "43005" in low:
            _add(other_keys, "degree_minutes_write")
        elif "fan" in low or "flakt" in low or "fläkt" in low or "47260" in low:
            _add(other_keys, "fan_speed_mode")
        elif "allow_heat" in low or "47371" in low:
            _add(other_keys, "allow_heating_switch")
        else:
            _add(other_keys, "other")
    return curve_keys, hw_keys, other_keys


def _other_sentence(other_keys: List[str], sv: bool) -> str:
    labels: List[str] = []
    for k in other_keys:
        pair = OTHER_KEY_LABELS.get(k)
        if pair is None:
            continue
        lbl = pair[0] if sv else pair[1]
        if lbl not in labels:
            labels.append(lbl)
    if not labels:
        return "Uppdaterade inställningen i pumpen." if sv else "Updated the setting in the pump."
    joined = ", ".join(labels[:-1]) + (f" och {labels[-1]}" if sv else f" and {labels[-1]}") if len(labels) > 1 else labels[0]
    return f"Uppdaterade {joined} i pumpen." if sv else f"Updated {joined} in the pump."


def _hw_action_sentence(hw_keys: List[str], hw: Dict[str, Any], sv: bool) -> str:
    if hw_keys == ["hotwater_temp_lux"]:
        return (
            "Ändrade varmvattnet till tillfällig lyx."
            if sv
            else "Changed hot water to temporary luxury."
        )
    m_lbl = _hw_mode_label(str(hw.get("demand_mode") or "normal"), sv)
    return f"Ändrade varmvattnet till {m_lbl}." if sv else f"Changed hot water to {m_lbl}."


def _first_sentence(
    mode: str,
    telemetry: Dict[str, Any],
    evaluation: Dict[str, Any],
    actions: Optional[List[Dict[str, Any]]],
    blocked_reason_sv: str,
    blocked_reason_en: str,
    sv: bool,
) -> Tuple[str, int]:
    """Build B5 first sentence for the decision log. Returns (text, curve_dir)."""
    comb = evaluation.get("combined") or {}
    hw = evaluation.get("hotwater") or {}
    step = _num(comb.get("effective_offset_step_s1")) or 1.0
    cur = _num(telemetry.get("current_offset_s1"))
    new = _num(comb.get("offset_s1"))
    base = _num(comb.get("base_offset_s1"))
    changed = new is not None and (cur is None or abs(new - cur) >= 0.05)
    blk_info = evaluation.get("write_block") if isinstance(evaluation.get("write_block"), dict) else None
    blk_raw = str(blocked_reason_sv if sv else blocked_reason_en or "").strip()

    if mode == "paused":
        return (
            "NibePilot är pausad och ändrar inget i pumpen."
            if sv
            else "NibePilot is paused and changes nothing in the pump."
        ), 0

    if mode == "active":
        blk_part = ""
        if blk_raw or blk_info:
            plain_blk = _block_sentence(blk_info, sv) if blk_info else ""
            blk_txt = plain_blk if plain_blk else (blk_raw if blk_raw.endswith(".") else f"{blk_raw}.")
            code = str((blk_info or {}).get("code") or "")
            if cur is not None and code not in ("cap_base", "cap_stuck", "myuplink_window"):
                keep = (
                    f"Kurvan ligger kvar på {_fmt_curve(cur, sv, step)}{_off_base(cur, base, step, sv)}."
                    if sv
                    else f"The curve stays at {_fmt_curve(cur, sv, step)}{_off_base(cur, base, step, sv)}."
                )
                blk_part = f"{blk_txt} {keep}"
            else:
                blk_part = blk_txt

        curve_keys, hw_keys, other_keys = _action_kind(actions)
        curve_part = ""
        c_dir = 0
        if curve_keys:
            if "curve_offset_s1" in curve_keys and new is not None:
                if cur is not None and abs(new - cur) >= 0.05:
                    c_dir = 1 if new > cur else -1
                    toward = _still_off_base(cur, new, base, step, sv).replace("men är", "men den är").replace("but is", "but it is")
                    curve_part = (
                        f"{'Höjde' if c_dir > 0 else 'Sänkte'} kurvan från {_fmt_curve(cur, sv, step)} till {_fmt_curve(new, sv, step)}{toward}."
                        if sv
                        else f"{'Raised' if c_dir > 0 else 'Lowered'} the curve from {_fmt_curve(cur, sv, step)} to {_fmt_curve(new, sv, step)}{toward}."
                    )
                else:
                    curve_part = (
                        f"Ändrade kurvan till {_fmt_curve(new, sv, step)}."
                        if sv
                        else f"Changed the curve to {_fmt_curve(new, sv, step)}."
                    )
            else:
                zones = [k[-1] for k in curve_keys if k[-1:].isdigit()]
                z_txt = ", ".join(f"S{z}" for z in zones) if zones else "S1"
                curve_part = (
                    f"Ändrade kurvan för {z_txt}."
                    if sv
                    else f"Changed the curve for {z_txt}."
                )
        hw_part = _hw_action_sentence(hw_keys, hw, sv) if hw_keys else ""
        other_part = _other_sentence(other_keys, sv) if other_keys else ""

        if hw_keys and not curve_keys and blk_part:
            return " ".join(p for p in (hw_part, blk_part, other_part) if p), 0
        if curve_keys and hw_keys:
            return " ".join(p for p in (curve_part, hw_part, other_part) if p), c_dir
        if blk_part:
            return blk_part, 0
        if curve_keys:
            return " ".join(p for p in (curve_part, other_part) if p), c_dir
        if hw_keys:
            return " ".join(p for p in (hw_part, other_part) if p), 0
        if other_keys:
            return other_part, 0
        if cur is not None and changed and new is not None:
            return (
                f"Kurvan står på {_fmt_curve(cur, sv, step)} och {'höjs' if new > cur else 'sänks'} till {_fmt_curve(new, sv, step)} så snart det går."
                if sv
                else f"The curve is at {_fmt_curve(cur, sv, step)} and will be {'raised' if new > cur else 'lowered'} to {_fmt_curve(new, sv, step)} as soon as possible."
            ), 0
        shown = cur if cur is not None else new
        if shown is not None:
            return (
                f"Kurvan ligger kvar på {_fmt_curve(shown, sv, step)}{_off_base(shown, base, step, sv)}."
                if sv
                else f"The curve stays at {_fmt_curve(shown, sv, step)}{_off_base(shown, base, step, sv)}."
            ), 0
        return "", 0

    # Simulation
    if changed and new is not None:
        if cur is not None:
            return (
                f"Skulle {'höja' if new > cur else 'sänka'} kurvan från {_fmt_curve(cur, sv, step)} till {_fmt_curve(new, sv, step)}."
                if sv
                else f"Would {'raise' if new > cur else 'lower'} the curve from {_fmt_curve(cur, sv, step)} to {_fmt_curve(new, sv, step)}."
            ), 0
        return (
            f"Skulle ändra kurvan till {_fmt_curve(new, sv, step)}."
            if sv
            else f"Would change the curve to {_fmt_curve(new, sv, step)}."
        ), 0
    shown = new if new is not None else cur
    if shown is not None:
        return (
            f"Ingen ändring behövs. Kurvan är {_fmt_curve(shown, sv, step)}."
            if sv
            else f"No change needed. The curve is {_fmt_curve(shown, sv, step)}."
        ), 0
    return "", 0


def explain_cycle_split(
    mode: str,
    telemetry: Dict[str, Any],
    evaluation: Dict[str, Any],
    actions: Optional[List[Dict[str, Any]]] = None,
    blocked_reason_sv: str = "",
    blocked_reason_en: str = "",
    hw_controllable: Optional[bool] = None,
) -> Tuple[str, str, str, str]:
    """Return (msg_sv, msg_en, details_sv, details_en) for one control cycle (v1.9.58 L6).

    ``msg_*`` contains only what happened and why (plus hot water only when hot
    water itself was changed). ``details_*`` holds the remaining context
    (hot water otherwise, outdoor, supply, degree minutes, components).
    """
    ev = evaluation if isinstance(evaluation, dict) else {}
    if hw_controllable is not None:
        hw_copy = dict(ev.get("hotwater") or {})
        hw_copy["controllable"] = bool(hw_controllable)
        ev = {**ev, "hotwater": hw_copy}
    tel = telemetry if isinstance(telemetry, dict) else {}
    now_ts = _num(ev.get("timestamp")) or time.time()
    ctx = {
        "can_write": mode == "active",
        "block": ev.get("write_block") if isinstance(ev.get("write_block"), dict) else None,
        "now_ts": now_ts,
    }
    _, hw_keys, _ = _action_kind(actions)
    hw_changed = bool(hw_keys)
    msgs: Dict[bool, str] = {}
    dets: Dict[bool, str] = {}
    for sv in (True, False):
        main_segs: List[str] = []
        det_segs: List[str] = []
        lead, curve_dir = _first_sentence(mode, tel, ev, actions, blocked_reason_sv, blocked_reason_en, sv)
        if lead:
            main_segs.append(lead)
        ind_s = _indoor_sentence(ev, sv)
        if ind_s:
            main_segs.append(ind_s)
        # A curve that was written this cycle was not blocked, whatever else was.
        blocked = curve_dir == 0 and _curve_is_blocked(mode, ev, ctx)
        extra_s = "" if blocked else _extra_why(tel, ev, curve_dir, None, sv)
        if extra_s:
            main_segs.append(extra_s)
        hw_s = _hotwater_line(mode, tel, ev, ctx, now_ts, sv)
        if hw_s:
            if hw_changed:
                main_segs.append(hw_s)
            else:
                det_segs.append(hw_s)
        det_s = _details_line(tel, ev, sv)
        if det_s:
            det_segs.append(det_s)
        msgs[sv] = _clean_text(" ".join(main_segs))
        dets[sv] = _clean_text(" · ".join(det_segs))
    return msgs[True], msgs[False], dets[True], dets[False]


def explain_cycle(
    mode: str,
    telemetry: Dict[str, Any],
    evaluation: Dict[str, Any],
    actions: Optional[List[Dict[str, Any]]] = None,
    blocked_reason_sv: str = "",
    blocked_reason_en: str = "",
    hw_controllable: Optional[bool] = None,
) -> Tuple[str, str]:
    """Return (sv, en) plain-language text for one control cycle (combined message + details)."""
    msg_sv, msg_en, det_sv, det_en = explain_cycle_split(
        mode, telemetry, evaluation, actions, blocked_reason_sv, blocked_reason_en, hw_controllable
    )
    full_sv = _clean_text(" ".join(p for p in (msg_sv, det_sv) if p))
    full_en = _clean_text(" ".join(p for p in (msg_en, det_en) if p))
    return full_sv, full_en
