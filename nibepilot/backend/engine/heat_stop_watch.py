"""Heat-stop watchdog (v1.9.54).

Pure, network-free detector that watches raw pump telemetry over a 120-minute
sliding window and reports when the pump appears to have stopped heating:
measured degree minutes stay at or below -200 without rising, supply line
sits at least 4 C below calculated supply without rising, the compressor is
not running (or unknown with flat degree minutes), and the backup heater is
idle.

Read-only by design: this module never writes to the pump, never alters curve
offsets, never pauses control, never acknowledges alarms, and never suggests
restarting the pump.

Thresholds below are named constants derived from a single real S1256 incident
(21-22 Dec) and represent a first proposal.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

NOTIFICATION_ID = "nibepilot_heat_stop"
WINDOW_SEC = 120 * 60.0
MIN_COVERAGE_RATIO = 0.90
MAX_GAP_SEC = 10 * 60.0
BUCKET_SEC = 10 * 60.0
DM_THRESHOLD = -200.0
DM_MAX_RISE = 5.0
DM_FLAT_TOLERANCE = 1.0
SUPPLY_DEFICIT_C = 4.0
SUPPLY_MAX_RISE_C = 1.0
COMPRESSOR_IDLE_HZ = 5.0
HEATER_IDLE_KW = 0.1
BT7_MAX_RISE_UNKNOWN_CPR_C = 1.0
RECOVERY_DM_RISE = 20.0
RECOVERY_CPR_RUN_SEC = 10 * 60.0
NOTIFY_RETRY_SEC = 10 * 60.0


def _finite(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _fmt_dm(val: float) -> str:
    rounded = int(round(val))
    return f"\u2212{abs(rounded)}" if rounded < 0 else str(rounded)


def _fmt_temp(val: float, sv: bool) -> str:
    txt = f"{val:.1f}"
    if val < 0 and txt != "-0.0":
        txt = "\u2212" + txt[1:]
    elif txt == "-0.0":
        txt = "0.0"
    return txt.replace(".", ",") if sv else txt


def _active_alarm_code(telemetry: Dict[str, Any]) -> Optional[str]:
    if telemetry.get("alarm_active") is not True:
        return None
    code = telemetry.get("alarm_code")
    if code is None or isinstance(code, bool):
        return None
    if isinstance(code, (int, float)):
        if not math.isfinite(float(code)) or float(code) == 0.0:
            return None
        return str(int(round(float(code))))
    txt = str(code).strip()
    if not txt or txt.lower() in ("0", "0.0", "none", "ok", "off", "false", "unknown", "unavailable"):
        return None
    return txt


def _compressor_status(telemetry: Dict[str, Any]) -> Tuple[bool, Optional[bool]]:
    """Return (known, running) strictly from raw frequency or verified on/off state.

    Never reads telemetry['compressor_running'], because ha_telemetry falls back
    to priority_mode when frequency is 0 Hz, and never reads the history table.
    """
    raw_hz = _finite(telemetry.get("compressor_freq"))
    if raw_hz is not None:
        return True, raw_hz > COMPRESSOR_IDLE_HZ
    raw_state_run = telemetry.get("compressor_state_running")
    if isinstance(raw_state_run, bool):
        return True, raw_state_run
    return False, None


def _build_message(
    dm: float,
    supply: float,
    calc_supply: float,
    is_flat: bool,
    alarm_code: Optional[str],
) -> Dict[str, str]:
    title_sv = "NibePilot: pumpen verkar inte v\u00e4rma"
    title_en = "NibePilot: the pump does not seem to be heating"
    if is_flat:
        lead_sv = (
            f"Gradminuterna har st\u00e5tt p\u00e5 {_fmt_dm(dm)} i 2 timmar och "
            f"framledningen \u00e4r {_fmt_temp(supply, True)} \u00b0C "
            f"(ber\u00e4knad {_fmt_temp(calc_supply, True)} \u00b0C)."
        )
        lead_en = (
            f"Degree minutes have been at {_fmt_dm(dm)} for 2 hours and "
            f"the supply is {_fmt_temp(supply, False)} \u00b0C "
            f"(calculated {_fmt_temp(calc_supply, False)} \u00b0C)."
        )
    else:
        lead_sv = (
            f"Gradminuterna har legat under {_fmt_dm(DM_THRESHOLD)} i 2 timmar utan att stiga och "
            f"framledningen \u00e4r {_fmt_temp(supply, True)} \u00b0C "
            f"(ber\u00e4knad {_fmt_temp(calc_supply, True)} \u00b0C)."
        )
        lead_en = (
            f"Degree minutes have stayed below {_fmt_dm(DM_THRESHOLD)} for 2 hours without rising and "
            f"the supply is {_fmt_temp(supply, False)} \u00b0C "
            f"(calculated {_fmt_temp(calc_supply, False)} \u00b0C)."
        )
    alarm_sv = f" Pumpen visar larm {alarm_code}." if alarm_code else ""
    alarm_en = f" The pump shows alarm {alarm_code}." if alarm_code else ""
    tail_sv = (
        " Titta efter larm i pumpens display och kontakta din installat\u00f6r om "
        "v\u00e4rmen inte kommer ig\u00e5ng. NibePilot har inte \u00e4ndrat n\u00e5got p\u00e5 grund av detta."
    )
    tail_en = (
        " Check the pump display for alarms and contact your installer if "
        "heating does not resume. NibePilot has not changed anything because of this."
    )
    return {
        "title_sv": title_sv,
        "title_en": title_en,
        "msg_sv": lead_sv + alarm_sv + tail_sv,
        "msg_en": lead_en + alarm_en + tail_en,
    }


class HeatStopWatch:
    """In-memory sliding-window detector for a stalled/non-heating heat pump."""

    def __init__(self) -> None:
        self._samples: List[Dict[str, Any]] = []
        self._active: bool = False
        self._notified: bool = False
        self._last_notify_attempt_ts: float = 0.0
        self._min_dm_since_alert: Optional[float] = None
        self._cpr_run_since: Optional[float] = None
        self._last_payload: Optional[Dict[str, str]] = None
        self._is_flat_alert: bool = True
        self._startup_dismiss_pending: bool = True
        self._startup_cpr_run_since: Optional[float] = None

    def reset(self) -> None:
        self._samples.clear()
        self._active = False
        self._notified = False
        self._last_notify_attempt_ts = 0.0
        self._min_dm_since_alert = None
        self._cpr_run_since = None
        self._last_payload = None
        self._is_flat_alert = True
        self._startup_cpr_run_since = None

    @property
    def active(self) -> bool:
        return self._active

    def mark_notify_attempt(self, now_ts: float, ok: bool) -> None:
        self._last_notify_attempt_ts = float(now_ts)
        if ok:
            self._notified = True

    def observe(
        self,
        telemetry: Dict[str, Any],
        evaluation: Dict[str, Any],
        now_ts: float,
        enabled: bool = True,
    ) -> Dict[str, Any]:
        ts = float(now_ts)
        if not enabled:
            had_notified = self._notified
            self.reset()
            return {
                "active": False,
                "started": False,
                "recovered": False,
                "dismiss": had_notified,
                "should_notify": False,
            }

        tel = telemetry if isinstance(telemetry, dict) else {}
        comb = (evaluation.get("combined") if isinstance(evaluation, dict) else None) or {}

        dm_measured = tel.get("degree_minutes_is_measured") is True
        dm = _finite(tel.get("degree_minutes"))
        supply = _finite(tel.get("supply_temp_s1"))
        calc_supply = _finite(tel.get("calc_supply_s1"))
        bt7 = _finite(tel.get("hotwater_top"))
        heater_kw = _finite(tel.get("heater_power"))
        heating_stopped = bool(comb.get("heating_stopped", False))
        defrosting = tel.get("defrosting") is True
        cpr_known, cpr_running = _compressor_status(tel)
        alarm_code = _active_alarm_code(tel)

        # If an alert is already active, check recovery first.
        if self._active:
            recovered = False
            if dm_measured and dm is not None:
                if self._min_dm_since_alert is None or dm < self._min_dm_since_alert:
                    self._min_dm_since_alert = dm
                elif dm >= self._min_dm_since_alert + RECOVERY_DM_RISE:
                    recovered = True

            if cpr_running is True:
                if self._cpr_run_since is None:
                    self._cpr_run_since = ts
                elif (ts - self._cpr_run_since) >= RECOVERY_CPR_RUN_SEC:
                    recovered = True
            else:
                self._cpr_run_since = None

            if recovered:
                detail_sv = ""
                detail_en = ""
                if dm_measured and dm is not None and supply is not None:
                    detail_sv = f" (GM {_fmt_dm(dm)}, framledning {_fmt_temp(supply, True)} \u00b0C)"
                    detail_en = f" (DM {_fmt_dm(dm)}, supply {_fmt_temp(supply, False)} \u00b0C)"
                self.reset()
                return {
                    "active": False,
                    "started": False,
                    "recovered": True,
                    "dismiss": True,
                    "should_notify": False,
                    "log_sv": f"V\u00e4rmestopp \u00f6ver: pumpen verkar v\u00e4rma igen{detail_sv}.",
                    "log_en": f"Heat stop ended: the pump appears to be heating again{detail_en}.",
                }

            if (not self._notified) and dm_measured and dm is not None and supply is not None and calc_supply is not None:
                self._last_payload = _build_message(dm, supply, calc_supply, self._is_flat_alert, alarm_code)

            should_notify = (not self._notified) and (
                self._last_notify_attempt_ts == 0.0 or (ts - self._last_notify_attempt_ts) >= NOTIFY_RETRY_SEC
            )
            payload = dict(self._last_payload or {})
            return {
                "active": True,
                "started": False,
                "recovered": False,
                "dismiss": False,
                "should_notify": should_notify,
                **payload,
            }

        # Ignore out-of-order samples older than the latest recorded timestamp.
        if self._samples and ts < self._samples[-1]["ts"]:
            return {"active": False, "started": False, "recovered": False, "dismiss": False, "should_notify": False}

        # After an add-on restart, dismiss any stale notification left over from
        # before the restart once measured GM > -200 or the compressor has run
        # continuously for 10 minutes. Done at most once per process startup.
        startup_dismiss = False
        if self._startup_dismiss_pending:
            if dm_measured and dm is not None and dm > DM_THRESHOLD:
                startup_dismiss = True
            elif cpr_running is True:
                if self._startup_cpr_run_since is None:
                    self._startup_cpr_run_since = ts
                elif (ts - self._startup_cpr_run_since) >= RECOVERY_CPR_RUN_SEC:
                    startup_dismiss = True
            else:
                self._startup_cpr_run_since = None
            if startup_dismiss:
                self._startup_dismiss_pending = False
                self._startup_cpr_run_since = None

        valid_required = dm_measured and dm is not None and supply is not None and calc_supply is not None
        self._samples.append(
            {
                "ts": ts,
                "valid_required": valid_required,
                "dm": dm,
                "supply": supply,
                "calc_supply": calc_supply,
                "bt7": bt7,
                "heater_kw": heater_kw,
                "heating_stopped": heating_stopped,
                "defrosting": defrosting,
                "cpr_known": cpr_known,
                "cpr_running": cpr_running,
                "alarm_code": alarm_code,
            }
        )
        cutoff_keep = ts - WINDOW_SEC - MAX_GAP_SEC
        self._samples = [s for s in self._samples if s["ts"] >= cutoff_keep]

        win_start = ts - WINDOW_SEC
        anchors = [s for s in self._samples if s["ts"] <= win_start]
        if not anchors:
            return {
                "active": False,
                "started": False,
                "recovered": False,
                "dismiss": startup_dismiss,
                "should_notify": False,
            }
        anchor = anchors[-1]
        win = [anchor] + [s for s in self._samples if s["ts"] > win_start]
        valid = [s for s in win if s["valid_required"]]

        if not self._window_qualifies(win, valid, win_start, ts):
            return {
                "active": False,
                "started": False,
                "recovered": False,
                "dismiss": startup_dismiss,
                "should_notify": False,
            }

        dms = [float(s["dm"]) for s in valid]
        is_flat = (max(dms) - min(dms)) <= DM_FLAT_TOLERANCE
        latest = valid[-1]
        payload = _build_message(
            float(latest["dm"]),
            float(latest["supply"]),
            float(latest["calc_supply"]),
            is_flat,
            latest["alarm_code"],
        )

        self._active = True
        self._notified = False
        self._last_notify_attempt_ts = 0.0
        self._min_dm_since_alert = float(latest["dm"])
        self._cpr_run_since = None
        self._startup_dismiss_pending = False
        self._startup_cpr_run_since = None
        self._is_flat_alert = is_flat
        self._last_payload = payload
        return {
            "active": True,
            "started": True,
            "recovered": False,
            "dismiss": False,
            "should_notify": True,
            **payload,
        }

    def _window_qualifies(
        self,
        win: List[Dict[str, Any]],
        valid: List[Dict[str, Any]],
        win_start: float,
        now_ts: float,
    ) -> bool:
        if len(valid) < 2:
            return False
        if (valid[-1]["ts"] - valid[0]["ts"]) < WINDOW_SEC:
            return False
        if (now_ts - valid[-1]["ts"]) > MAX_GAP_SEC:
            return False
        if not win or (len(valid) / len(win)) < MIN_COVERAGE_RATIO:
            return False

        for i in range(len(valid) - 1):
            if (valid[i + 1]["ts"] - valid[i]["ts"]) > MAX_GAP_SEC:
                return False

        # Bucket coverage across the 12 ten-minute slices of the 120-min window.
        num_buckets = int(WINDOW_SEC / BUCKET_SEC)
        covered = set()
        for s in valid:
            offset = s["ts"] - win_start
            if offset < 0:
                continue
            idx = int(offset // BUCKET_SEC)
            if idx >= num_buckets:
                idx = num_buckets - 1
            covered.add(idx)
        if len(covered) < math.ceil(num_buckets * MIN_COVERAGE_RATIO):
            return False

        running_min_dm: Optional[float] = None
        running_min_sup: Optional[float] = None
        any_cpr_unknown = False
        dms: List[float] = []
        sup_vals: List[float] = []
        bt7_vals: List[float] = []

        for s in valid:
            dm = float(s["dm"])
            sup = float(s["supply"])
            calc = float(s["calc_supply"])
            hkw = s["heater_kw"]

            if dm > DM_THRESHOLD:
                return False
            if (calc - sup) < SUPPLY_DEFICIT_C:
                return False
            if hkw is not None and hkw > HEATER_IDLE_KW:
                return False
            if s["heating_stopped"]:
                return False
            if s["defrosting"]:
                return False
            if s["cpr_running"] is True:
                return False
            if not s["cpr_known"]:
                any_cpr_unknown = True

            if running_min_dm is None or dm < running_min_dm:
                running_min_dm = dm
            elif (dm - running_min_dm) > DM_MAX_RISE:
                return False

            if running_min_sup is None or sup < running_min_sup:
                running_min_sup = sup
            elif (sup - running_min_sup) > SUPPLY_MAX_RISE_C:
                return False

            dms.append(dm)
            sup_vals.append(sup)
            if s["bt7"] is not None:
                bt7_vals.append(float(s["bt7"]))

        # When compressor freq/state is unknown, require strictly flat degree minutes
        # and no hot-water charging rise on BT7 (> 1 C) across the window.
        if any_cpr_unknown:
            if (max(dms) - min(dms)) > DM_FLAT_TOLERANCE:
                return False
            running_min_bt7: Optional[float] = None
            for b in bt7_vals:
                if running_min_bt7 is None or b < running_min_bt7:
                    running_min_bt7 = b
                elif (b - running_min_bt7) > BT7_MAX_RISE_UNKNOWN_CPR_C:
                    return False

        # Frozen-sensor guard: identical supply AND identical BT7 across the whole window.
        if len(set(sup_vals)) == 1 and len(bt7_vals) == len(valid) and len(set(bt7_vals)) == 1:
            return False

        return True
