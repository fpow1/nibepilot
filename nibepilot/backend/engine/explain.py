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
    _clean_text,
    _details_line,
    _extra_why,
    _fmt_curve,
    _hotwater_line,
    _hw_mode_label,
    _indoor_sentence,
    _num,
)


def _action_kind(actions: Optional[List[Dict[str, Any]]]) -> Tuple[bool, bool, str]:
    """Return (curve_written, hw_written, other_target) from an actions list."""
    if not actions:
        return False, False, ""
    curve_written = False
    hw_written = False
    other = ""
    for act in actions:
        if not isinstance(act, dict):
            continue
        tgt = str(act.get("target") or "")
        low = tgt.lower()
        if "offset" in low or "47011" in low or "47010" in low or "40031" in low or tgt == "x":
            curve_written = True
        elif "hw" in low or "hotwater" in low or "hot_water" in low or "47041" in low or "47134" in low or "47050" in low:
            hw_written = True
        elif tgt and not other:
            other = tgt
    return curve_written, hw_written, other


def _first_sentence(
    mode: str,
    telemetry: Dict[str, Any],
    evaluation: Dict[str, Any],
    actions: Optional[List[Dict[str, Any]]],
    blocked_reason_sv: str,
    blocked_reason_en: str,
    sv: bool,
) -> Tuple[str, bool]:
    """Build B5 first sentence for the decision log. Returns (text, curve_moved)."""
    comb = evaluation.get("combined") or {}
    hw = evaluation.get("hotwater") or {}
    step = _num(comb.get("effective_offset_step_s1")) or 1.0
    cur = _num(telemetry.get("current_offset_s1"))
    new = _num(comb.get("offset_s1"))
    changed = new is not None and (cur is None or abs(new - cur) >= 0.05)
    blk_info = evaluation.get("write_block") if isinstance(evaluation.get("write_block"), dict) else None
    blk_raw = str(blocked_reason_sv if sv else blocked_reason_en or "").strip()

    if mode == "paused":
        return (
            "NibePilot är pausad och ändrar inget i pumpen."
            if sv
            else "NibePilot is paused and changes nothing in the pump."
        ), False

    if mode == "active":
        if blk_raw or blk_info:
            plain_blk = _block_sentence(blk_info, sv) if blk_info else ""
            blk_txt = plain_blk if plain_blk else (blk_raw if blk_raw.endswith(".") else f"{blk_raw}.")
            code = str((blk_info or {}).get("code") or "")
            if cur is not None and code not in ("cap_base", "cap_stuck"):
                keep = (
                    f"Kurvan ligger kvar på {_fmt_curve(cur, sv, step)}."
                    if sv
                    else f"The curve stays at {_fmt_curve(cur, sv, step)}."
                )
                return f"{blk_txt} {keep}", False
            return blk_txt, False
        curve_written, hw_written, other_target = _action_kind(actions)
        if hw_written and not curve_written:
            m_lbl = _hw_mode_label(str(hw.get("demand_mode") or "normal"), sv)
            return (
                f"Ändrade varmvattnet till {m_lbl}."
                if sv
                else f"Changed hot water to {m_lbl}."
            ), False
        if (curve_written or (not hw_written and bool(actions))) and new is not None and changed:
            if cur is not None:
                return (
                    f"Ändrade kurvan från {_fmt_curve(cur, sv, step)} till {_fmt_curve(new, sv, step)}."
                    if sv
                    else f"Changed the curve from {_fmt_curve(cur, sv, step)} to {_fmt_curve(new, sv, step)}."
                ), True
            return (
                f"Ändrade kurvan till {_fmt_curve(new, sv, step)}."
                if sv
                else f"Changed the curve to {_fmt_curve(new, sv, step)}."
            ), True
        if other_target and not curve_written and not hw_written:
            return (
                "Uppdaterade inställningen i pumpen."
                if sv
                else "Updated the setting in the pump."
            ), False
        if cur is not None and changed and new is not None:
            return (
                f"Kurvan står på {_fmt_curve(cur, sv, step)} och ändras till {_fmt_curve(new, sv, step)} så snart det går."
                if sv
                else f"The curve is at {_fmt_curve(cur, sv, step)} and will change to {_fmt_curve(new, sv, step)} as soon as possible."
            ), False
        shown = cur if cur is not None else new
        if shown is not None:
            return (
                f"Kurvan ligger kvar på {_fmt_curve(shown, sv, step)}."
                if sv
                else f"The curve stays at {_fmt_curve(shown, sv, step)}."
            ), False
        return "", False

    # Simulation
    if changed and new is not None:
        if cur is not None:
            return (
                f"Skulle ändra kurvan från {_fmt_curve(cur, sv, step)} till {_fmt_curve(new, sv, step)}."
                if sv
                else f"Would change the curve from {_fmt_curve(cur, sv, step)} to {_fmt_curve(new, sv, step)}."
            ), False
        return (
            f"Skulle ändra kurvan till {_fmt_curve(new, sv, step)}."
            if sv
            else f"Would change the curve to {_fmt_curve(new, sv, step)}."
        ), False
    shown = new if new is not None else cur
    if shown is not None:
        return (
            f"Ingen ändring behövs. Kurvan är {_fmt_curve(shown, sv, step)}."
            if sv
            else f"No change needed. The curve is {_fmt_curve(shown, sv, step)}."
        ), False
    return "", False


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

    mode: "active", "simulation", or "paused".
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
    texts: Dict[bool, str] = {}
    for sv in (True, False):
        segs: List[str] = []
        lead, moved = _first_sentence(mode, tel, ev, actions, blocked_reason_sv, blocked_reason_en, sv)
        if lead:
            segs.append(lead)
        ind_s = _indoor_sentence(ev, sv)
        if ind_s:
            segs.append(ind_s)
        extra_s = _extra_why(tel, ev, moved, None, sv)
        if extra_s:
            segs.append(extra_s)
        hw_s = _hotwater_line(mode, tel, ev, ctx, now_ts, sv)
        if hw_s:
            segs.append(hw_s)
        det_s = _details_line(tel, ev, sv)
        if det_s:
            segs.append(det_s)
        texts[sv] = _clean_text(" ".join(segs))
    return texts[True], texts[False]
