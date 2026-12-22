"""Shared helpers and tables for ha_client (split out in v1.9.22; behaviour unchanged)."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import logging
import math
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Iterator, List, Optional, Tuple

from backend.entity_specs import (
    GRID_CO2_EXCLUDE_RE,
    resolve_mapping_profile,
)

logger = logging.getLogger("nibepilot.ha")

_WRITE_CTX: ContextVar[Optional[Tuple[str, Dict[str, Any]]]] = ContextVar("_nibepilot_write_ctx", default=None)

# Substrings that mark a wrapped/transport write error as a connection
# problem when the exception type alone does not say so (P3-7).
_CONNECTION_WRITE_ERROR_HINTS = (
    "connection",
    "timeout",
    "timed out",
    "unreachable",
    "refused",
    "reset by peer",
    "name or service not known",
    "temporary failure",
)


def _is_connection_write_error(exc: BaseException) -> bool:
    """True when a write failure looks like a connection problem with
    Home Assistant (P3-7, review v1.9.13), not an entity-specific
    write failure (bad value, unknown entity, an HA 400/500 from the
    service call itself). Read-recovery only clears backoffs that a
    recovered connection can actually fix: an entity-specific failure
    (e.g. value out of range) must keep its backoff until it expires
    or a write succeeds, or the next cycle would retry the same
    failing write immediately. Classification is by exception type
    first (urllib errors from _http): HTTP 502/503/504 and transport
    errors are connection problems; any other HTTP status (400/403/
    404/500 from HA itself) is entity/service-specific. Message
    substrings are only a fallback for wrapped errors.
    """
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in (502, 503, 504)
    if isinstance(exc, urllib.error.URLError):
        return True
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return True
    if isinstance(exc, OSError):
        return True
    msg = str(exc).lower()
    return any(hint in msg for hint in _CONNECTION_WRITE_ERROR_HINTS)


@contextmanager
def nibe_write_context(entity_key: str, config: Dict[str, Any]) -> Iterator[None]:
    """Bind validated Nibe write target metadata to the current async execution context."""
    token = _WRITE_CTX.set((entity_key, config))
    try:
        yield
    finally:
        _WRITE_CTX.reset(token)

# Profile keys recorded in a backup snapshot (P2 v1.9.7): the last verified
# connection profile at capture time, so a failsafe restore can still run
# when the *current* profile later becomes unverified.
_BACKUP_PROFILE_META_KEYS = frozenset({"profile_id", "connection_type", "pump_series", "model_id"})
_BACKUP_META_KEYS = frozenset({"captured_at", "source", "partial_hw_period_only"}) | _BACKUP_PROFILE_META_KEYS
NON_ACKABLE_ALARM_CODES = frozenset({"on", "true", "problem", "active", "aktivt larm"})

# v1.9.22: one alarm model. Nibe separates alarms (red lamp, logged,
# block operation) from information messages (green/white lamp, not
# logged, clear by themselves). Sources: NIBE alarm list (Emmy 1747-1),
# TIF M12658EN alarm list SMO 40, NIBE Modbus S-series document (Active
# alarm 2195 / HA 32196 "Class 1 alarm", Alarm number 1975 / HA 31976),
# yozik04/nibe register files.
# Codes Nibe lists as information messages, never alarms (plus S1156/S1256
# periodic EEV calibration pause on register 31976; alarm_class1 == True
# still takes precedence in _classify_alarm):
INFO_ALARM_CODES: Dict[int, Tuple[str, str]] = {
    183: ("Avfrostning pågår", "Defrosting in progress"),
    270: ("Kompressorn förvärms (kallstart)", "Compressor preheating (cold start)"),
    561: ("Kalibrering av expansionsventil (EEV)", "Expansion valve (EEV) calibration"),
}
# Codes that the S-series alarm number shows during a normal defrost
# (reported on an S735 via myUplink: 221 comes and goes with every
# defrost and never reaches the pump's alarm log). Nibe's list calls 221
# "Low pressure alarm", so it is only treated as a notice when the pump
# says it is defrosting, or for a short while when defrost is not mapped.
DEFROST_LINKED_ALARM_CODES = frozenset({221})
DEFROST_LINKED_GRACE_SEC = 20 * 60.0


def _state_bool(raw: Any) -> Optional[bool]:
    """on/off-ish HA state to bool; numbers: non-zero is True. None if unknown."""
    st = str(raw if raw is not None else "").strip().lower()
    if st in ("", "unknown", "unavailable", "none", "null"):
        return None
    if st in ("on", "true", "active", "aktiv", "alarm", "larm", "yes", "ja", "passive", "passiv"):
        return True
    if st in ("off", "false", "inactive", "no alarm", "inget larm", "no", "nej", "ok", "normal"):
        return False
    num = _parse_float(st)
    if num is not None:
        return abs(num) > 0.0
    return None


def backup_read_plan(config: Dict[str, Any]) -> List[Tuple[str, str, str]]:
    """Snapshot key, entity-map key, and value kind for every pump setting backup can own."""
    ent = config.get("entities", {})
    systems = max(1, min(4, int(config.get("pump_profile", {}).get("climate_systems", 1))))
    plan: List[Tuple[str, str, str]] = []
    for sys_idx in range(1, systems + 1):
        plan.append((f"base_offset_s{sys_idx}", f"curve_offset_s{sys_idx}", "float"))
    curve_key = "heat_curve_write_s1" if ent.get("heat_curve_write_s1") else "heat_curve_s1"
    plan.extend([
        ("heat_curve_s1", curve_key, "float"),
        ("hotwater_demand_mode", "hotwater_demand_mode", "str"),
        ("hotwater_period", "hotwater_period", "float"),
        ("allow_heating", "allow_heating_switch", "str"),
        ("stop_heating_outdoor_c", "stop_heating_write", "float"),
        ("stop_additive_outdoor_c", "stop_additive_write", "float"),
        ("min_supply_s1_c", "min_supply_s1_write", "float"),
        ("max_supply_s1_c", "max_supply_s1_write", "float"),
    ])
    return plan


def backup_value_keys(snap: Optional[Dict[str, Any]]) -> set:
    return {k for k in (snap or {}) if k not in _BACKUP_META_KEYS}


def _record_snapshot_profile(snap: Dict[str, Any], config: Dict[str, Any]) -> None:
    """Record the currently verified connection profile in a backup snapshot.

    Only recorded while the profile is verified (a capture happens before the
    first Active Control write). A later failsafe restore can then use this
    last verified profile for exactly these saved targets, even if the
    current config profile has since become unverified (P2, v1.9.7).
    """
    profile = resolve_mapping_profile(config)
    if not profile.get("verified"):
        return
    prof = (config or {}).get("pump_profile") or {}
    snap["profile_id"] = str(profile.get("id"))
    snap["connection_type"] = str(profile.get("id"))
    snap["pump_series"] = str(profile.get("effective_series") or prof.get("pump_series") or "auto")
    snap["model_id"] = str(prof.get("model_id") or "")


def valid_backup_hw_period(snap: Optional[Dict[str, Any]]) -> Optional[float]:
    """Return a positive finite hotwater_period from a backup snapshot, else None."""
    if not isinstance(snap, dict):
        return None
    raw = snap.get("hotwater_period")
    if isinstance(raw, bool):
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val) or val <= 0:
        return None
    return val


def has_full_backup_snapshot(snap: Optional[Dict[str, Any]]) -> bool:
    """True only when a backup snapshot represents a full baseline (not just partial hw_period)."""
    if not isinstance(snap, dict) or snap.get("partial_hw_period_only"):
        return False
    return bool(backup_value_keys(snap))


def merge_backup_snapshot(existing: Optional[Dict[str, Any]], fresh: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Keep already saved originals and fill only keys the previous read missed."""
    base = dict(existing or {})
    added = False
    added_non_period = False
    for key, val in (fresh or {}).items():
        if key in _BACKUP_PROFILE_META_KEYS:
            # Profile meta is not a saved pump value: adopt it when the
            # existing snapshot has none, so an old snapshot can gain the
            # last-verified-profile info on the next capture/fill.
            if key not in base:
                base[key] = val
            continue
        if key in _BACKUP_META_KEYS:
            continue
        if key == "hotwater_period":
            if valid_backup_hw_period({"hotwater_period": val}) is None:
                continue
            # Treat a previously stored <= 0 as missing so a positive reading can replace it.
            if valid_backup_hw_period(base) is not None:
                continue
        elif key in base:
            continue
        base[key] = val
        added = True
        if key != "hotwater_period":
            added_non_period = True
    if base.get("partial_hw_period_only") and added_non_period:
        base["partial_hw_period_only"] = False
    if added and not has_full_backup_snapshot(existing):
        if (fresh or {}).get("captured_at"):
            base["captured_at"] = fresh["captured_at"]
        if (fresh or {}).get("source"):
            base["source"] = fresh["source"]
    elif added and not base.get("captured_at"):
        base["captured_at"] = (fresh or {}).get("captured_at")
        base["source"] = (fresh or {}).get("source")
    return base


def backup_snapshot_needs_fill(snap: Optional[Dict[str, Any]], config: Dict[str, Any]) -> bool:
    """True when a mapped entity still has no saved original value."""
    ent = config.get("entities", {})
    saved = snap or {}
    if isinstance(saved, dict) and saved.get("partial_hw_period_only"):
        return True
    configured = [
        (snap_key, ent_key)
        for snap_key, ent_key, _kind in backup_read_plan(config)
        if str(ent.get(ent_key) or "").strip()
    ]
    if not configured:
        return not has_full_backup_snapshot(saved)
    for snap_key, _ent_key in configured:
        if snap_key == "hotwater_period":
            if valid_backup_hw_period(saved) is None:
                return True
        elif snap_key not in saved:
            return True
    return False


# Separate discovery rule tables per connection profile so register addresses,
# naming conventions, and writability are never mixed across profiles.
# Note: (?<![a-z0-9])...(?![a-z0-9]) is used instead of \b so underscore-separated entity_ids like
# sensor.nibe_bt1_outdoor still match bt1 without colliding with bt10/bt11/bt12.
_COMMON_HOUSE_DISCOVERY_RULES: Dict[str, List[str]] = {
    "price_sensor": [r"^sensor\..*(nordpool|tibber.*price|electricity_price|spotpris|elpris|energi_data_service)"],
    "house_power_sensor": [
        r"^sensor\..*(tibber.*pulse.*power|pulse.*power|homewizard.*active_power|p1.*power)",
        r"^sensor\..*(power_consumption|total.*power|hus.*effekt|momentan.*effekt)",
    ],
    "pump_power_sensor": [
        r"^sensor\..*shelly.*(?:nibe|vp|pump|varmepump|v.rmepump|heat|innedel|indoor).*(?:total.*active_power|total.*power|active_power)",
        r"^sensor\..*shelly.*(?:nibe|vp|pump|varmepump|v.rmepump|heat|innedel|indoor).*power",
        r"^sensor\..*(?:nibe|s1[12]\d\d|s735|s2125|vvm|smo).*(?:total.*active.*power|active.*power|current.*power|momentan.*effekt|el.*effekt)",
        r"^sensor\..*shelly.*(?:3em|em).*(?:total.*active_power|total_power)",
    ],
    "pump_power_sensor_2": [
        r"^sensor\..*(?:utedel|outdoor_?unit|(?:shelly|3em|em|nibe|vp|pump|varmepump|v.rmepump|heat).*outdoor|outdoor.*(?:nibe|vp|pump|varmepump|v.rmepump|heat)).*(?:total.*active_power|total.*power|active_power|power|effekt)",
        r"^sensor\..*(?:shelly|nibe|vp|varmepump|v.rmepump|heat_?pump).*(?:meter|m.tare|pump|vp)[_ -]?2.*(?:total.*active_power|total.*power|active_power|power|effekt)",
    ],
    "weather_entity": [r"^weather\..*(smhi|home|hem|forecast|met)"],
    "co2_sensor": [r"^sensor\..*(co2|carbon_dioxide|koldioxid)"],
    "humidity_sensor": [r"^sensor\..*(badrum.*humidity|bathroom.*humidity|shower.*humidity|luftfuktighet)"],
}

_NIBEGW_DISCOVERY_RULES: Dict[str, List[str]] = {
    "outdoor_temp": [r"(?<![0-9])40004(?![0-9])", r"(?<![a-z0-9])bt1(?![a-z0-9])", r"outdoor.*temp", r"outd.*temp", r"utetemp", r"utomhus.*temp"],
    "heat_curve_s1": [r"(?<![0-9])47007(?![0-9])", r"heating.*curve", r"heat.*curve(?![a-z0-9])", r"v.rmekurva"],
    "supply_temp_s1": [r"(?<![0-9])40008(?![0-9])", r"(?<![a-z0-9])bt2(?![a-z0-9])", r"(?<![a-z0-9])bt25(?![a-z0-9])", r"supply.*temp.*s1", r"supply.*line", r"framledning"],
    "return_temp": [r"(?<![0-9])40012(?![0-9])", r"(?<![a-z0-9])bt3(?![a-z0-9])", r"return.*temp", r"returtemp", r"returledning"],
    "calc_supply_s1": [r"(?<![0-9])43009(?![0-9])", r"calc.*supply.*s1", r"calculated.*supply", r"ber.*framledning"],
    "supply_temp_s2": [r"(?<![0-9])40007(?![0-9])", r"supply.*temp.*s2", r"framledning.*s2"],
    "calc_supply_s2": [r"(?<![0-9])43008(?![0-9])", r"calc.*supply.*s2", r"calculated.*supply.*s2", r"ber.*framledning.*s2"],
    "supply_temp_s3": [r"(?<![0-9])40006(?![0-9])", r"supply.*temp.*s3", r"framledning.*s3"],
    "calc_supply_s3": [r"(?<![0-9])43007(?![0-9])", r"calc.*supply.*s3", r"calculated.*supply.*s3", r"ber.*framledning.*s3"],
    "supply_temp_s4": [r"(?<![0-9])40005(?![0-9])", r"supply.*temp.*s4", r"framledning.*s4"],
    "calc_supply_s4": [r"(?<![0-9])43006(?![0-9])", r"calc.*supply.*s4", r"calculated.*supply.*s4", r"ber.*framledning.*s4"],
    "brine_in": [r"(?<![0-9])40015(?![0-9])", r"(?<![a-z0-9])bt10(?![a-z0-9])", r"brine.*in(?![a-z])", r"k.ldb.rare.*in(?![a-z])", r"kb.*in(?![a-z])"],
    "brine_out": [r"(?<![0-9])40016(?![0-9])", r"(?<![a-z0-9])bt11(?![a-z0-9])", r"brine.*out(?![a-z])", r"k.ldb.rare.*ut(?![a-z])", r"kb.*ut(?![a-z])"],
    "brine_in_2": [r"brine.*in.*2", r"k.ldb.rare.*in.*2", r"kb.*in.*2", r"borrh.l.*2.*in", r"collector.*2.*in"],
    "brine_out_2": [r"brine.*out.*2", r"k.ldb.rare.*ut.*2", r"kb.*ut.*2", r"borrh.l.*2.*(?:ut|out)", r"collector.*2.*out"],
    "exhaust_temp": [r"(?<![0-9])40025(?![0-9])", r"(?<![a-z0-9])bt20(?![a-z0-9])", r"exhaust.*air", r"fr.nluft"],
    "extract_temp": [r"(?<![0-9])40026(?![0-9])", r"(?<![a-z0-9])bt21(?![a-z0-9])", r"extract.*air", r"vented.*air", r"avluft"],
    "evaporator_temp": [r"(?<![0-9])(40020|44363)(?![0-9])", r"(?<![a-z0-9])bt16(?![a-z0-9])", r"evaporator", r"f.r.ngare"],
    "hotwater_top": [r"(?<![0-9])40013(?![0-9])", r"(?<![a-z0-9])bt7(?![a-z0-9])", r"hot.*water.*top", r"hw.*top", r"varmvatten.*topp"],
    "hotwater_charging": [r"(?<![0-9])40014(?![0-9])", r"(?<![a-z0-9])bt6(?![a-z0-9])", r"hot.*water.*charg", r"hw.*load", r"varmvatten.*ladd"],
    "hw_stop_eco": [r"^(number|sensor)\..*(47049|stop.*temp.*eco|stop.*hw.*eco|stopptemp.*ekonomi)"],
    "hw_stop_normal": [r"^(number|sensor)\..*(47048|stop.*temp.*norm|stop.*hw.*norm|stopptemp.*normal)"],
    "hw_stop_lux": [r"^(number|sensor)\..*(47047|stop.*temp.*lux|stop.*hw.*lux|stopptemp.*lyx)"],
    "degree_minutes": [r"^sensor\..*(?<![0-9])43005(?![0-9])", r"^sensor\..*(degree.*minute|gradminut)"],
    "dm_start_heating": [r"^(number|sensor)\..*(47206|dm.*start.*heat|start.*compressor|start.*kompressor)"],
    "dm_diff_start_additive": [r"^(number|sensor)\..*(48072|dm.*diff.*add|diff.*start.*add|startdifferens.*tillsats)"],
    "compressor_freq": [r"(?<![0-9])(43136|41778)(?![0-9])", r"compressor.*freq", r"kompressor.*frekvens"],
    "compressor_state": [r"(?<![0-9])43427(?![0-9])", r"compressor.*state", r"compressor.*status", r"status.*compressor", r"kompressor.*status", r"status.*kompressor"],
    "supply_pump_speed": [r"(?<![0-9])43437(?![0-9])", r"(?<![a-z0-9])gp1(?![a-z0-9])", r"supply.*pump.*speed", r"heat.*medium.*pump.*speed", r"v.rmeb.rarpump"],
    "brine_pump_speed": [r"(?<![0-9])43439(?![0-9])", r"(?<![a-z0-9])gp2(?![a-z0-9])", r"brine.*pump.*status", r"brine.*pump.*speed", r"k.ldb.rarpump"],
    "heater_power": [r"(?<![0-9])43084(?![0-9])", r"additional.*heat", r"int.*add.*power", r"tillsats.*effekt", r"elpatron"],
    "priority_mode": [r"(?<![0-9])43086(?![0-9])", r"prio", r"prioritet"],
    "alarm_number": [
        r"(?<![0-9])45001(?![0-9])",
        r"^sensor\..*(?<![a-z0-9])alarm_number(?![a-z0-9])",
        r"^sensor\..*(?<![a-z0-9])alarm_status(?![a-z0-9])",
        r"^sensor\..*(?<![a-z0-9])alarm(?![a-z0-9])",
    ],
    "curve_offset_s1": [
        r"^number\..*(?<![0-9])47011(?![0-9])",
        r"^number\..*(?:heating.*offset|heat.*curve.*offset|curve.*offset|kurv.*justering|f.rskjutning)(?!.*(?:climate.*system.*[234]|(?<![a-z0-9])s[234](?![a-z0-9])))",
        r"^number\..*(?:offset.*(?<![a-z0-9])s1(?![a-z0-9])|offset.*(?<![a-z0-9])1(?![0-9]))",
    ],
    "curve_offset_s2": [
        r"^number\..*(?<![0-9])47010(?![0-9])",
        r"^number\..*(?:offset.*(?<![a-z0-9])s2(?![a-z0-9])|kurv.*justering.*(?<![0-9])2(?![0-9])|offset.*(?<![a-z0-9])2(?![0-9]))",
    ],
    "curve_offset_s3": [
        r"^number\..*(?<![0-9])47009(?![0-9])",
        r"^number\..*(?:offset.*(?<![a-z0-9])s3(?![a-z0-9])|kurv.*justering.*(?<![0-9])3(?![0-9])|offset.*(?<![a-z0-9])3(?![0-9]))",
    ],
    "curve_offset_s4": [
        r"^number\..*(?<![0-9])47008(?![0-9])",
        r"^number\..*(?:offset.*(?<![a-z0-9])s4(?![a-z0-9])|kurv.*justering.*(?<![0-9])4(?![0-9])|offset.*(?<![a-z0-9])4(?![0-9]))",
    ],
    "heat_curve_write_s1": [r"^number\..*(47007|heat.*curve.*s1|heating.*curve|v.rmekurva)"],
    "heat_curve_write_s2": [r"^number\..*(47006|heat.*curve.*s2|v.rmekurva.*2)"],
    "heat_curve_write_s3": [r"^number\..*(47005|heat.*curve.*s3|v.rmekurva.*3)"],
    "heat_curve_write_s4": [r"^number\..*(47004|heat.*curve.*s4|v.rmekurva.*4)"],
    "stop_heating_write": [r"^number\..*(47375|stop.*temp.*heat|stop.*heating|stopp.*v.rme|heating.*stop)"],
    "stop_additive_write": [r"^number\..*(47376|stop.*temp.*add|stop.*additional|stopp.*tillsats)"],
    "min_supply_s1_write": [r"^number\..*(47015|min.*supply.*1|min.*framledning)"],
    "max_supply_s1_write": [r"^number\..*(47019|max.*supply.*1|max.*framledning)"],
    "degree_minutes_write": [r"^number\..*(43005|degree.*minute|gradminut)"],
    "hotwater_demand_mode": [r"^select\..*(47041|hot.*water.*demand|comfort.*mode|varmvatten.*behov|komfortl.ge)"],
    "hotwater_temp_lux": [r"^(switch|button|select|number)\..*(48132|temporary.*lux|tillf.llig.*lyx)"],
    "hotwater_period": [r"^number\..*(47134|period.*hw|hw_period|periodic.*interval)"],
    "fan_speed_mode": [r"(?<![0-9])47260(?![0-9])", r"fan.*speed", r"fl.kthastighet", r"ventilation"],
    "allow_heating_switch": [r"^(switch|select)\..*(47371|allow.*heating|till.t.*v.rme)"],
    "pump_operating_mode": [r"^(select|sensor)\..*(?<![0-9])47137(?![0-9])", r"^(select|sensor)\..*operational.?mode"],
    # v1.9.22 compressor log: register numbers only (EP15 / EB10x look alike).
    "compressor_starts_total": [r"^sensor\..*(?<![0-9])(43416|44069)(?![0-9])"],
    "compressor_hours_total": [r"^sensor\..*(?<![0-9])(43420|44071)(?![0-9])"],
    "compressor_hours_hw": [r"^sensor\..*(?<![0-9])(43424|44073)(?![0-9])"],
    "hot_gas_temp": [r"^sensor\..*(?<![0-9])(40018|44059)(?![0-9])"],
    "suction_gas_temp": [r"^sensor\..*(?<![0-9])(40022|44061)(?![0-9])"],
    "condenser_out_temp": [r"^sensor\..*(?<![0-9])(40017|44058)(?![0-9])"],
    "rmu40_sensor_s1": [r"^number\..*(10060|rmu.*s1|rmu.*1.*temp)"],
    "rmu40_sensor_s2": [r"^number\..*(10160|rmu.*s2|rmu.*2.*temp)"],
    "rmu40_sensor_s3": [r"^number\..*(10260|rmu.*s3|rmu.*3.*temp)"],
    "rmu40_sensor_s4": [r"^number\..*(10360|rmu.*s4|rmu.*4.*temp)"],
    "room_sensor_use_s4": [r"(?<![0-9])47391(?![0-9])", r"use room sensor.*(?:s4|system\s*4)", r"room sensor setting.*(?:s4|system\s*4)", r"styrning rumsgivare.*s4", r"rumsgivare.*inst.*s4"],
    "room_sensor_use_s3": [r"(?<![0-9])47392(?![0-9])", r"use room sensor.*(?:s3|system\s*3)", r"room sensor setting.*(?:s3|system\s*3)", r"styrning rumsgivare.*s3", r"rumsgivare.*inst.*s3"],
    "room_sensor_use_s2": [r"(?<![0-9])47393(?![0-9])", r"use room sensor.*(?:s2|system\s*2)", r"room sensor setting.*(?:s2|system\s*2)", r"styrning rumsgivare.*s2", r"rumsgivare.*inst.*s2"],
    "room_sensor_use_s1": [r"(?<![0-9])47394(?![0-9])", r"use room sensor(?!.*(?:s[2-8]|system\s*[2-8]|klimatsystem\s*[2-8]))", r"room sensor setting(?!.*(?:s[2-8]|system\s*[2-8]))", r"styrning rumsgivare(?!.*s[2-8])", r"rumsgivare.*inst(?!.*s[2-8])"],
    "room_sensor_factor_s4": [r"(?<![0-9])47399(?![0-9])", r"room sensor factor.*(?:s4|system\s*4)", r"rumsgivarfaktor.*s4"],
    "room_sensor_factor_s3": [r"(?<![0-9])47400(?![0-9])", r"room sensor factor.*(?:s3|system\s*3)", r"rumsgivarfaktor.*s3"],
    "room_sensor_factor_s2": [r"(?<![0-9])47401(?![0-9])", r"room sensor factor.*(?:s2|system\s*2)", r"rumsgivarfaktor.*s2"],
    "room_sensor_factor_s1": [r"(?<![0-9])47402(?![0-9])", r"room sensor factor(?!.*(?:s[2-8]|system\s*[2-8]))", r"rumsgivarfaktor(?!.*s[2-8])"],
}

_MODBUS_TCP_DISCOVERY_RULES: Dict[str, List[str]] = {
    "alarm_class1": [
        r"^(binary_sensor|sensor)\..*(?<![0-9])32196(?![0-9])",
        r"^(binary_sensor|sensor)\..*class.?1.?alarm",
    ],
    "defrosting": [
        r"^(binary_sensor|sensor)\..*(?<![0-9])31820(?![0-9])",
        r"^(binary_sensor|sensor)\..*defrosting.*eb100.*ep14",
        r"^(binary_sensor|sensor)\..*(?<![a-z])(defrosting|avfrostning)(?!.*(time|tid|index|count|antal|allow|air.?flow|passive|eb10[1-8]|ep15|start|manuell|manual))",
    ],
    "outdoor_temp": [r"(?<![0-9])30002(?![0-9])", r"(?<![a-z0-9])bt1(?![a-z0-9])", r"outdoor.*temp", r"outd.*temp", r"utetemp", r"utomhus.*temp"],
    "heat_curve_s1": [r"(?<![0-9])40027(?![0-9])", r"heating.*curve", r"heat.*curve(?![a-z0-9])", r"v.rmekurva"],
    "supply_temp_s1": [r"(?<![0-9])30006(?![0-9])", r"(?<![0-9])31691(?![0-9])", r"(?<![a-z0-9])bt2(?![a-z0-9])", r"(?<![a-z0-9])bt25(?![a-z0-9])", r"supply.*temp.*s1", r"supply.*line", r"framledning"],
    "return_temp": [r"(?<![0-9])30008(?![0-9])", r"(?<![a-z0-9])bt3(?![a-z0-9])", r"return.*temp", r"returtemp", r"returledning"],
    "calc_supply_s1": [r"(?<![0-9])31018(?![0-9])", r"calculated.*supply.*climate.*system.*1", r"calc.*supply.*s1", r"calculated.*supply", r"ber.*framledning"],
    "supply_temp_s2": [r"supply.*temp.*s2", r"framledning.*s2"],
    "calc_supply_s2": [r"calculated.*supply.*climate.*system.*2", r"calc.*supply.*s2", r"calculated.*supply.*s2", r"ber.*framledning.*s2"],
    "supply_temp_s3": [r"supply.*temp.*s3", r"framledning.*s3"],
    "calc_supply_s3": [r"calculated.*supply.*climate.*system.*3", r"calc.*supply.*s3", r"calculated.*supply.*s3", r"ber.*framledning.*s3"],
    "supply_temp_s4": [r"supply.*temp.*s4", r"framledning.*s4"],
    "calc_supply_s4": [r"calculated.*supply.*climate.*system.*4", r"calc.*supply.*s4", r"calculated.*supply.*s4", r"ber.*framledning.*s4"],
    "brine_in": [r"(?<![0-9])30011(?![0-9])", r"(?<![a-z0-9])bt10(?![a-z0-9])", r"brine.*in(?![a-z])", r"k.ldb.rare.*in(?![a-z])", r"kb.*in(?![a-z])"],
    "brine_out": [r"(?<![0-9])30012(?![0-9])", r"(?<![a-z0-9])bt11(?![a-z0-9])", r"brine.*out(?![a-z])", r"k.ldb.rare.*ut(?![a-z])", r"kb.*ut(?![a-z])"],
    "brine_in_2": [r"brine.*in.*2", r"k.ldb.rare.*in.*2", r"kb.*in.*2", r"borrh.l.*2.*in", r"collector.*2.*in"],
    "brine_out_2": [r"brine.*out.*2", r"k.ldb.rare.*ut.*2", r"kb.*ut.*2", r"borrh.l.*2.*(?:ut|out)", r"collector.*2.*out"],
    "exhaust_temp": [r"(?<![0-9])30020(?![0-9])", r"(?<![a-z0-9])bt20(?![a-z0-9])", r"exhaust.*air", r"fr.nluft"],
    "extract_temp": [r"(?<![0-9])30021(?![0-9])", r"(?<![a-z0-9])bt21(?![a-z0-9])", r"extract.*air", r"vented.*air", r"avluft"],
    "evaporator_temp": [r"(?<![0-9])(31623|31625|31627)(?![0-9])", r"(?<![a-z0-9])bt16(?![a-z0-9])", r"evaporator", r"f.r.ngare"],
    "hotwater_top": [r"(?<![0-9])30009(?![0-9])", r"(?<![a-z0-9])bt7(?![a-z0-9])", r"hot.*water.*top", r"hw.*top", r"varmvatten.*topp"],
    "hotwater_charging": [r"(?<![0-9])30010(?![0-9])", r"(?<![a-z0-9])bt6(?![a-z0-9])", r"hot.*water.*charg", r"hw.*load", r"varmvatten.*ladd"],
    "hw_stop_eco": [r"^(number|sensor)\..*(stop.*temp.*eco|stop.*hw.*eco|stopptemp.*ekonomi)"],
    "hw_stop_normal": [r"^(number|sensor)\..*(stop.*temp.*norm|stop.*hw.*norm|stopptemp.*normal)"],
    "hw_stop_lux": [r"^(number|sensor)\..*(stop.*temp.*lux|stop.*hw.*lux|stopptemp.*lyx|stop.*temp.*hw.*high|stop.*hw.*high)"],
    "degree_minutes": [
        # v1.9.15: degree minutes on Modbus TCP = 40012 (Nibe ID 11, confirmed
        # in a VVM S325 register export). 40019 is "Begränsning GM" there and
        # 40940 is EB103/104-GP12, so neither is matched.
        r"^(sensor|number)\..*(?<![0-9])40012(?![0-9])",
        r"^sensor\..*(degree.*minute|gradminut)",
    ],
    "dm_start_heating": [r"^(number|sensor)\..*(dm.*start.*heat|dm.*start.*compressor|start.*compressor|start.*kompressor|start.*gm|start.*dm)"],
    "dm_diff_start_additive": [r"^(number|sensor)\..*(dm.*diff.*add|diff.*start.*add|startdifferens.*tillsats)"],
    "compressor_freq": [r"(?<![0-9])31047(?![0-9])", r"(?<![0-9])31804(?![0-9])", r"compressor.*freq.*current", r"current.*compressor.*freq", r"compressor.*freq", r"kompressor.*frekvens"],
    "compressor_state": [r"compressor.*state", r"compressor.*status", r"status.*compressor", r"kompressor.*status", r"status.*kompressor"],
    "supply_pump_speed": [r"(?<![0-9])31103(?![0-9])", r"(?<![0-9])31637(?![0-9])", r"(?<![a-z0-9])gp1(?![a-z0-9])", r"supply.*pump.*speed", r"heat.*medium.*pump.*speed", r"v.rmeb.rarpump"],
    "brine_pump_speed": [r"(?<![0-9])31105(?![0-9])", r"(?<![a-z0-9])gp2(?![a-z0-9])", r"brine.*pump.*status", r"brine.*pump.*speed", r"k.ldb.rarpump"],
    "heater_power": [r"(?<![0-9])31028(?![0-9])", r"power.*internal.*add", r"additional.*heat", r"int.*add.*power", r"tillsats.*effekt", r"elpatron"],
    "priority_mode": [r"(?<![0-9])31029(?![0-9])", r"prio", r"prioritet"],
    "alarm_number": [
        r"(?<![0-9])31976(?![0-9])",
        r"^sensor\..*(?<![a-z0-9])1975(?![a-z0-9])",
        r"^sensor\..*(?<![a-z0-9])alarm_number(?![a-z0-9])",
        r"^sensor\..*(?<![a-z0-9])alarm_status(?![a-z0-9])",
        r"^sensor\..*(?<![a-z0-9])alarm(?![a-z0-9])",
    ],
    "curve_offset_s1": [
        r"^number\..*(?<![0-9])40031(?![0-9])",
        r"^number\..*(?<![0-9])40030(?![0-9])",
        r"^number\..*(?:heating.*offset|offset.*climate.*system.*(?<![0-9])1(?![0-9])|heat.*curve.*offset|curve.*offset|kurv.*justering|f.rskjutning)(?!.*(?:climate.*system.*[234]|(?<![a-z0-9])s[234](?![a-z0-9])))",
        r"^number\..*(?:offset.*(?<![a-z0-9])s1(?![a-z0-9])|offset.*(?<![a-z0-9])1(?![0-9]))",
    ],
    "curve_offset_s2": [r"^number\..*(?:offset.*climate.*system.*(?<![0-9])2(?![0-9])|offset.*(?<![a-z0-9])s2(?![a-z0-9])|kurv.*justering.*(?<![0-9])2(?![0-9])|offset.*(?<![a-z0-9])2(?![0-9]))"],
    "curve_offset_s3": [r"^number\..*(?:offset.*climate.*system.*(?<![0-9])3(?![0-9])|offset.*(?<![a-z0-9])s3(?![a-z0-9])|kurv.*justering.*(?<![0-9])3(?![0-9])|offset.*(?<![a-z0-9])3(?![0-9]))"],
    "curve_offset_s4": [r"^number\..*(?:offset.*climate.*system.*(?<![0-9])4(?![0-9])|offset.*(?<![a-z0-9])s4(?![a-z0-9])|kurv.*justering.*(?<![0-9])4(?![0-9])|offset.*(?<![a-z0-9])4(?![0-9]))"],
    "heat_curve_write_s1": [r"^number\..*(40027|40026|heating.*curve.*climate.*system.*1|heat.*curve.*s1|heating.*curve|v.rmekurva)"],
    "heat_curve_write_s2": [r"^number\..*(heating.*curve.*climate.*system.*2|heat.*curve.*s2|v.rmekurva.*2)"],
    "heat_curve_write_s3": [r"^number\..*(heating.*curve.*climate.*system.*3|heat.*curve.*s3|v.rmekurva.*3)"],
    "heat_curve_write_s4": [r"^number\..*(heating.*curve.*climate.*system.*4|heat.*curve.*s4|v.rmekurva.*4)"],
    "stop_heating_write": [r"^number\..*(stop.*temp.*heat|stop.*heating|stopp.*v.rme|heating.*stop)"],
    "stop_additive_write": [r"^number\..*(stop.*temp.*add|stop.*additional|stopp.*tillsats)"],
    "min_supply_s1_write": [r"^number\..*(min.*supply.*1|min.*framledning)"],
    "max_supply_s1_write": [r"^number\..*(max.*supply.*1|max.*framledning)"],
    "degree_minutes_write": [
        r"^number\..*(?<![0-9])40018(?![0-9])",
        r"^number\..*(degree.*minute|gradminut)",
    ],
    "hotwater_demand_mode": [r"^select\..*(40057|40056|hot.*water.*demand|comfort.*mode|varmvatten.*behov|komfortl.ge)"],
    "hotwater_temp_lux": [r"^(switch|button|select|number)\..*(40698|more.*hot.*water|extra.*varmvatten|temporary.*lux|tillf.llig.*lyx)"],
    "fan_speed_mode": [r"(?<![0-9])40105(?![0-9])", r"ventilation.*mode", r"fan.*speed", r"fl.kthastighet", r"ventilation"],
    "allow_heating_switch": [r"^(switch|select)\..*(allow.*heating|till.t.*v.rme)"],
    "room_sensor_use_s4": [r"use room sensor.*(?:s4|system\s*4)", r"room sensor setting.*(?:s4|system\s*4)", r"styrning rumsgivare.*s4", r"rumsgivare.*inst.*s4"],
    "room_sensor_use_s3": [r"use room sensor.*(?:s3|system\s*3)", r"room sensor setting.*(?:s3|system\s*3)", r"styrning rumsgivare.*s3", r"rumsgivare.*inst.*s3"],
    "room_sensor_use_s2": [r"use room sensor.*(?:s2|system\s*2)", r"room sensor setting.*(?:s2|system\s*2)", r"styrning rumsgivare.*s2", r"rumsgivare.*inst.*s2"],
    "room_sensor_use_s1": [r"use room sensor(?!.*(?:s[2-8]|system\s*[2-8]|klimatsystem\s*[2-8]))", r"room sensor setting(?!.*(?:s[2-8]|system\s*[2-8]))", r"styrning rumsgivare(?!.*s[2-8])", r"rumsgivare.*inst(?!.*s[2-8])"],
    "room_sensor_factor_s4": [r"room sensor factor.*(?:s4|system\s*4)", r"rumsgivarfaktor.*s4"],
    "room_sensor_factor_s3": [r"room sensor factor.*(?:s3|system\s*3)", r"rumsgivarfaktor.*s3"],
    "room_sensor_factor_s2": [r"room sensor factor.*(?:s2|system\s*2)", r"rumsgivarfaktor.*s2"],
    "room_sensor_factor_s1": [r"room sensor factor(?!.*(?:s[2-8]|system\s*[2-8]))", r"rumsgivarfaktor(?!.*s[2-8])"],
}

_MYUPLINK_DISCOVERY_RULES: Dict[str, List[str]] = {
    "alarm_class1": [
        r"^(binary_sensor|sensor)\..*(?<![0-9])32196(?![0-9])",
        r"^(binary_sensor|sensor)\..*class.?1.?alarm",
    ],
    "defrosting": [
        r"^(binary_sensor|sensor)\..*(?<![0-9])31820(?![0-9])",
        r"^(binary_sensor|sensor)\..*defrosting.*eb100.*ep14",
        r"^(binary_sensor|sensor)\..*(?<![a-z])(defrosting|avfrostning)(?!.*(time|tid|index|count|antal|allow|air.?flow|passive|eb10[1-8]|ep15|start|manuell|manual))",
    ],
    "outdoor_temp": [r"(?<![a-z0-9])bt1(?![a-z0-9])", r"outdoor.*temp", r"outd.*temp", r"utetemp", r"utomhus.*temp"],
    "heat_curve_s1": [r"heating.*curve", r"heat.*curve(?![a-z0-9])", r"v.rmekurva"],
    "supply_temp_s1": [r"(?<![a-z0-9])bt2(?![a-z0-9])", r"(?<![a-z0-9])bt25(?![a-z0-9])", r"supply.*temp.*s1", r"supply.*line", r"framledning"],
    "return_temp": [r"(?<![a-z0-9])bt3(?![a-z0-9])", r"return.*temp", r"returtemp", r"returledning"],
    "calc_supply_s1": [r"calculated.*supply.*climate.*system.*1", r"calc.*supply.*s1", r"calculated.*supply", r"ber.*framledning"],
    "supply_temp_s2": [r"supply.*temp.*s2", r"framledning.*s2"],
    "calc_supply_s2": [r"calculated.*supply.*climate.*system.*2", r"calc.*supply.*s2", r"calculated.*supply.*s2", r"ber.*framledning.*s2"],
    "supply_temp_s3": [r"supply.*temp.*s3", r"framledning.*s3"],
    "calc_supply_s3": [r"calculated.*supply.*climate.*system.*3", r"calc.*supply.*s3", r"calculated.*supply.*s3", r"ber.*framledning.*s3"],
    "supply_temp_s4": [r"supply.*temp.*s4", r"framledning.*s4"],
    "calc_supply_s4": [r"calculated.*supply.*climate.*system.*4", r"calc.*supply.*s4", r"calculated.*supply.*s4", r"ber.*framledning.*s4"],
    "brine_in": [r"(?<![a-z0-9])bt10(?![a-z0-9])", r"brine.*in(?![a-z])", r"k.ldb.rare.*in(?![a-z])", r"kb.*in(?![a-z])"],
    "brine_out": [r"(?<![a-z0-9])bt11(?![a-z0-9])", r"brine.*out(?![a-z])", r"k.ldb.rare.*ut(?![a-z])", r"kb.*ut(?![a-z])"],
    "brine_in_2": [r"brine.*in.*2", r"k.ldb.rare.*in.*2", r"kb.*in.*2", r"borrh.l.*2.*in", r"collector.*2.*in"],
    "brine_out_2": [r"brine.*out.*2", r"k.ldb.rare.*ut.*2", r"kb.*ut.*2", r"borrh.l.*2.*(?:ut|out)", r"collector.*2.*out"],
    "exhaust_temp": [r"(?<![a-z0-9])bt20(?![a-z0-9])", r"exhaust.*air", r"fr.nluft"],
    "extract_temp": [r"(?<![a-z0-9])bt21(?![a-z0-9])", r"extract.*air", r"vented.*air", r"avluft"],
    "evaporator_temp": [r"(?<![a-z0-9])bt16(?![a-z0-9])", r"evaporator", r"f.r.ngare"],
    "hotwater_top": [r"(?<![a-z0-9])bt7(?![a-z0-9])", r"hot.*water.*top", r"hw.*top", r"varmvatten.*topp"],
    "hotwater_charging": [r"(?<![a-z0-9])bt6(?![a-z0-9])", r"hot.*water.*charg", r"hw.*load", r"varmvatten.*ladd"],
    "hw_stop_eco": [r"^(number|sensor)\..*(stop.*temp.*eco|stop.*hw.*eco|stopptemp.*ekonomi)"],
    "hw_stop_normal": [r"^(number|sensor)\..*(stop.*temp.*norm|stop.*hw.*norm|stopptemp.*normal)"],
    "hw_stop_lux": [r"^(number|sensor)\..*(stop.*temp.*lux|stop.*hw.*lux|stopptemp.*lyx|stop.*temp.*hw.*high|stop.*hw.*high)"],
    "degree_minutes": [r"^sensor\..*(degree.*minute|gradminut)"],
    "dm_start_heating": [r"^(number|sensor)\..*(dm.*start.*heat|dm.*start.*compressor|start.*compressor|start.*kompressor|start.*gm|start.*dm)"],
    "dm_diff_start_additive": [r"^(number|sensor)\..*(dm.*diff.*add|diff.*start.*add|startdifferens.*tillsats)"],
    "compressor_freq": [r"compressor.*freq", r"kompressor.*frekvens"],
    "compressor_state": [r"compressor.*state", r"compressor.*status", r"status.*compressor", r"kompressor.*status", r"status.*kompressor"],
    "supply_pump_speed": [r"(?<![a-z0-9])gp1(?![a-z0-9])", r"supply.*pump.*speed", r"heat.*medium.*pump.*speed", r"v.rmeb.rarpump"],
    "brine_pump_speed": [r"(?<![a-z0-9])gp2(?![a-z0-9])", r"brine.*pump.*status", r"brine.*pump.*speed", r"k.ldb.rarpump"],
    "heater_power": [r"additional.*heat", r"int.*add.*power", r"tillsats.*effekt", r"elpatron"],
    "priority_mode": [r"prio", r"prioritet"],
    "alarm_number": [
        r"^binary_sensor\..*(?<![a-z0-9])alarm(?![a-z0-9])",
        r"^sensor\..*(?<![a-z0-9])alarm_number(?![a-z0-9])",
        r"^sensor\..*(?<![a-z0-9])alarm_status(?![a-z0-9])",
        r"^sensor\..*(?<![a-z0-9])alarm(?![a-z0-9])",
    ],
    "curve_offset_s1": [
        r"^number\..*(?:heating.*offset|offset.*climate.*system.*(?<![0-9])1(?![0-9])|heat.*curve.*offset|curve.*offset|kurv.*justering|f.rskjutning)(?!.*(?:climate.*system.*[234]|(?<![a-z0-9])s[234](?![a-z0-9])))",
        r"^number\..*(?:offset.*(?<![a-z0-9])s1(?![a-z0-9])|offset.*(?<![a-z0-9])1(?![0-9]))",
    ],
    "curve_offset_s2": [r"^number\..*(?:offset.*climate.*system.*(?<![0-9])2(?![0-9])|offset.*(?<![a-z0-9])s2(?![a-z0-9])|kurv.*justering.*(?<![0-9])2(?![0-9])|offset.*(?<![a-z0-9])2(?![0-9]))"],
    "curve_offset_s3": [r"^number\..*(?:offset.*climate.*system.*(?<![0-9])3(?![0-9])|offset.*(?<![a-z0-9])s3(?![a-z0-9])|kurv.*justering.*(?<![0-9])3(?![0-9])|offset.*(?<![a-z0-9])3(?![0-9]))"],
    "curve_offset_s4": [r"^number\..*(?:offset.*climate.*system.*(?<![0-9])4(?![0-9])|offset.*(?<![a-z0-9])s4(?![a-z0-9])|kurv.*justering.*(?<![0-9])4(?![0-9])|offset.*(?<![a-z0-9])4(?![0-9]))"],
    "heat_curve_write_s1": [r"^number\..*(heating.*curve.*climate.*system.*1|heat.*curve.*s1|heating.*curve|v.rmekurva)"],
    "heat_curve_write_s2": [r"^number\..*(heating.*curve.*climate.*system.*2|heat.*curve.*s2|v.rmekurva.*2)"],
    "heat_curve_write_s3": [r"^number\..*(heating.*curve.*climate.*system.*3|heat.*curve.*s3|v.rmekurva.*3)"],
    "heat_curve_write_s4": [r"^number\..*(heating.*curve.*climate.*system.*4|heat.*curve.*s4|v.rmekurva.*4)"],
    "stop_heating_write": [r"^number\..*(stop.*temp.*heat|stop.*heating|stopp.*v.rme|heating.*stop)"],
    "stop_additive_write": [r"^number\..*(stop.*temp.*add|stop.*additional|stopp.*tillsats)"],
    "min_supply_s1_write": [r"^number\..*(min.*supply.*1|min.*framledning)"],
    "max_supply_s1_write": [r"^number\..*(max.*supply.*1|max.*framledning)"],
    "degree_minutes_write": [r"^number\..*(degree.*minute|gradminut)"],
    "hotwater_demand_mode": [r"^select\..*(hot.*water.*demand|comfort.*mode|varmvatten.*behov|komfortl.ge)"],
    "hotwater_temp_lux": [r"^(switch|button|select|number)\..*(more.*hot.*water|extra.*varmvatten|temporary.*lux|tillf.llig.*lyx)"],
    "fan_speed_mode": [r"fan.*speed", r"fl.kthastighet", r"ventilation"],
    "allow_heating_switch": [r"^(switch|select)\..*(allow.*heating|till.t.*v.rme)"],
    "room_sensor_use_s4": [r"use room sensor.*(?:s4|system\s*4)", r"room sensor setting.*(?:s4|system\s*4)", r"styrning rumsgivare.*s4", r"rumsgivare.*inst.*s4"],
    "room_sensor_use_s3": [r"use room sensor.*(?:s3|system\s*3)", r"room sensor setting.*(?:s3|system\s*3)", r"styrning rumsgivare.*s3", r"rumsgivare.*inst.*s3"],
    "room_sensor_use_s2": [r"use room sensor.*(?:s2|system\s*2)", r"room sensor setting.*(?:s2|system\s*2)", r"styrning rumsgivare.*s2", r"rumsgivare.*inst.*s2"],
    "room_sensor_use_s1": [r"use room sensor(?!.*(?:s[2-8]|system\s*[2-8]|klimatsystem\s*[2-8]))", r"room sensor setting(?!.*(?:s[2-8]|system\s*[2-8]))", r"styrning rumsgivare(?!.*s[2-8])", r"rumsgivare.*inst(?!.*s[2-8])"],
    "room_sensor_factor_s4": [r"room sensor factor.*(?:s4|system\s*4)", r"rumsgivarfaktor.*s4"],
    "room_sensor_factor_s3": [r"room sensor factor.*(?:s3|system\s*3)", r"rumsgivarfaktor.*s3"],
    "room_sensor_factor_s2": [r"room sensor factor.*(?:s2|system\s*2)", r"rumsgivarfaktor.*s2"],
    "room_sensor_factor_s1": [r"room sensor factor(?!.*(?:s[2-8]|system\s*[2-8]))", r"rumsgivarfaktor(?!.*s[2-8])"],
}

_DISCOVERY_RULES_BY_PROFILE: Dict[str, Dict[str, List[str]]] = {
    "nibegw": {**_NIBEGW_DISCOVERY_RULES, **_COMMON_HOUSE_DISCOVERY_RULES},
    "modbus_tcp": {**_MODBUS_TCP_DISCOVERY_RULES, **_COMMON_HOUSE_DISCOVERY_RULES},
    "myuplink": {**_MYUPLINK_DISCOVERY_RULES, **_COMMON_HOUSE_DISCOVERY_RULES},
}

DISCOVERY_RULES: Dict[str, List[str]] = {
    **_NIBEGW_DISCOVERY_RULES,
    **_MODBUS_TCP_DISCOVERY_RULES,
    **_MYUPLINK_DISCOVERY_RULES,
    **_COMMON_HOUSE_DISCOVERY_RULES,
}

# Read-only sensor keys that must only match Home Assistant `sensor.*` entities
_SENSOR_ONLY_DISCOVERY_KEYS = {
    "outdoor_temp",
    "supply_temp_s1",
    "return_temp",
    "calc_supply_s1",
    "supply_temp_s2",
    "calc_supply_s2",
    "supply_temp_s3",
    "calc_supply_s3",
    "supply_temp_s4",
    "calc_supply_s4",
    "brine_in",
    "brine_out",
    "brine_in_2",
    "brine_out_2",
    "exhaust_temp",
    "extract_temp",
    "evaporator_temp",
    "hotwater_top",
    "hotwater_charging",
    "degree_minutes",
    "compressor_freq",
    "supply_pump_speed",
    "brine_pump_speed",
    "heater_power",
    "priority_mode",
    "house_power_sensor",
    "pump_power_sensor",
    "pump_power_sensor_2",
}

_CURVE_OFFSET_EXCLUDE_RE = re.compile(
    r"(?<![a-z0-9])bt\d+(?![a-z0-9])|cooling|kyl|sensor|givare|outdoor|utetemp|utomhus|supply|framledning|return|retur"
    r"|brine|k.ldb.rare|condenser|kondensor|hot.?water|varmvatten|exhaust|fr.nluft|extract|avluft|evaporator|f.r.ngare",
    re.IGNORECASE,
)

# Exclusion filters for specific keys to avoid false positives (e.g. average outdoor temp 40067)
_DISCOVERY_EXCLUDE: Dict[str, re.Pattern[str]] = {
    "outdoor_temp": re.compile(r"average|medel|(?<![0-9])40067(?![0-9])|brine|k.ldb.rare|condenser|kondensor|temp.*point|maximum|minimum|allowable|limit|(?<![a-z0-9])(max|min)(?![a-z0-9])|(?<![a-z0-9])bt28(?![a-z0-9])|eb101", re.IGNORECASE),
    "supply_temp_s1": re.compile(r"bt61|bt62|bt63|eb101|cooling|kyl|maximum|minimum|allowable|limit|(?<![a-z0-9])(max|min)(?![a-z0-9])", re.IGNORECASE),
    "calc_supply_s1": re.compile(r"cooling|kyl|maximum|minimum|allowable|limit|gr.ns|till.ten|(?<![a-z0-9])(max|min)(?![a-z0-9])|climate system [234]|system [234]|(?<![a-z0-9])s[234](?![a-z0-9])", re.IGNORECASE),
    "calc_supply_s2": re.compile(r"cooling|kyl|maximum|minimum|allowable|limit|gr.ns|till.ten|(?<![a-z0-9])(max|min)(?![a-z0-9])", re.IGNORECASE),
    "calc_supply_s3": re.compile(r"cooling|kyl|maximum|minimum|allowable|limit|gr.ns|till.ten|(?<![a-z0-9])(max|min)(?![a-z0-9])", re.IGNORECASE),
    "calc_supply_s4": re.compile(r"cooling|kyl|maximum|minimum|allowable|limit|gr.ns|till.ten|(?<![a-z0-9])(max|min)(?![a-z0-9])", re.IGNORECASE),
    "heat_curve_s1": re.compile(r"offset|f.rskjutning|kurvjustering|change in curve|cooling|kyl", re.IGNORECASE),
    "heat_curve_write_s1": re.compile(r"offset|f.rskjutning|kurvjustering|change in curve|cooling|kyl", re.IGNORECASE),
    "heat_curve_write_s2": re.compile(r"offset|f.rskjutning|kurvjustering|change in curve|cooling|kyl", re.IGNORECASE),
    "heat_curve_write_s3": re.compile(r"offset|f.rskjutning|kurvjustering|change in curve|cooling|kyl", re.IGNORECASE),
    "heat_curve_write_s4": re.compile(r"offset|f.rskjutning|kurvjustering|change in curve|cooling|kyl", re.IGNORECASE),
    "curve_offset_s1": _CURVE_OFFSET_EXCLUDE_RE,
    "curve_offset_s2": _CURVE_OFFSET_EXCLUDE_RE,
    "curve_offset_s3": _CURVE_OFFSET_EXCLUDE_RE,
    "curve_offset_s4": _CURVE_OFFSET_EXCLUDE_RE,
    # co2_sensor is indoor air CO2 in ppm (200..10000): never pick grid
    # CO2-intensity sensors (e.g. Electricity Maps, 37 g/kWh in Sweden).
    # Shared pattern, see backend.entity_specs.GRID_CO2_EXCLUDE_RE.
    "co2_sensor": GRID_CO2_EXCLUDE_RE,
    "brine_in": re.compile(r"brine.*out|k.ldb.rare.*ut|(?<![0-9])40016(?![0-9])|(?<![0-9])30012(?![0-9])|(?<![a-z0-9])bt11(?![a-z0-9])|in.?2|borrh.l.? ?2|collector.? ?2", re.IGNORECASE),
    "brine_out": re.compile(r"brine.*in(?![a-z])|k.ldb.rare.*in(?![a-z])|(?<![0-9])40015(?![0-9])|(?<![0-9])30011(?![0-9])|(?<![a-z0-9])bt10(?![a-z0-9])|condenser|kondensor|(?<![0-9])40017(?![0-9])|outdoor|utetemp|utomhus|ut.?2|out.?2|borrh.l.? ?2|collector.? ?2", re.IGNORECASE),
    "degree_minutes": re.compile(r"cooling|kyl|start|stop|add|tillsats|compressor|kompressor|aux|diff|hot.?gas|hetgas|bt14", re.IGNORECASE),
    "degree_minutes_write": re.compile(r"cooling|kyl|start|stop|add|tillsats|compressor|kompressor|aux|diff|hot.?gas|hetgas|bt14", re.IGNORECASE),
    "dm_start_heating": re.compile(r"freq|frekvens|(?<![a-z0-9])hz(?![a-z0-9])|additional.*heat|step.*controlled|tillsats|accessory|elpatron|cooling|kyl|current.?value|aktuellt.?v.rde", re.IGNORECASE),
    "dm_diff_start_additive": re.compile(r"freq|frekvens|(?<![a-z0-9])hz(?![a-z0-9])|cooling|kyl|current.?value|aktuellt.?v.rde|(?<![0-9])(?:43005|47206|40012|40018)(?![0-9])|hot.?gas|hetgas", re.IGNORECASE),
    "return_temp": re.compile(r"degree.*minute|gradminut", re.IGNORECASE),
    "supply_pump_speed": re.compile(r"gp12|eb10\d.*gp12", re.IGNORECASE),
    "room_sensor_use_s1": re.compile(r"factor|faktor|setpoint|b.rv|temp|bt50", re.IGNORECASE),
    "room_sensor_use_s2": re.compile(r"factor|faktor|setpoint|b.rv|temp|bt50", re.IGNORECASE),
    "room_sensor_use_s3": re.compile(r"factor|faktor|setpoint|b.rv|temp|bt50", re.IGNORECASE),
    "room_sensor_use_s4": re.compile(r"factor|faktor|setpoint|b.rv|temp|bt50", re.IGNORECASE),
    "room_sensor_factor_s1": re.compile(r"setpoint|b.rv|temp|bt50|use room|inst.llning|setting", re.IGNORECASE),
    "room_sensor_factor_s2": re.compile(r"setpoint|b.rv|temp|bt50|use room|inst.llning|setting", re.IGNORECASE),
    "room_sensor_factor_s3": re.compile(r"setpoint|b.rv|temp|bt50|use room|inst.llning|setting", re.IGNORECASE),
    "room_sensor_factor_s4": re.compile(r"setpoint|b.rv|temp|bt50|use room|inst.llning|setting", re.IGNORECASE),
    "alarm_number": re.compile(
        r"condensor|condenser|level|reset|lower|brine|ground.*water|aa23|45171"
        r"|action|delay|time|count|history|log|limit|temp|high|low|min|max|setpoint|threshold"
        r"|smoke|battery|clock|next|phone|mobile|siren|burglar|security|panel|zone|armed",
        re.IGNORECASE,
    ),
    "heater_power": re.compile(r"including|includ|kwh|of which|varav|(?<![a-z0-9])bt63(?![a-z0-9])", re.IGNORECASE),
    "priority_mode": re.compile(r"sub.?unit|all.?sub", re.IGNORECASE),
    # 1.9.22: EME 20 / solar PV registers (F 42035, S 32177/32179) are
    # solar production on the pump's own meter, never house consumption.
    "house_power_sensor": re.compile(r"(?<![a-z0-9])(nibe|varmepump|v.rmepump|heat_?pump|heatpump|pump|kompressor|compressor|elpatron|43084|utedel|innedel|outdoor|indoor|eme ?\d*|solar|pv|sol)(?![a-z0-9])|kwh|energy|energi|solar|eme_?20|(?<![0-9])(42035|32177|32179|32181)(?![0-9])", re.IGNORECASE),
    # 1.9.22: the pump's own "Smart energy source" price registers hold a
    # price the user typed into the pump, not a spot price list.
    "price_sensor": re.compile(r"smart.?energy.?source|smart_energy|el\.? ?price|energy.?price|(?<![0-9])(41427|411[0-3]\d|46\d{3})(?![0-9])", re.IGNORECASE),
    # 1.9.22: on S-series 40226 is "More hot water (Number of minutes)";
    # the mode is 40698. Durations are never the lux mode.
    "hotwater_temp_lux": re.compile(r"number of minutes|minutes|minuter|(?<![0-9])40226(?![0-9])|status", re.IGNORECASE),
    # 1.9.22: "Exhaust/Supply air fan speed 1..4/normal" are % settings
    # per step, and BT16/fan rpm sensors are readings; neither is the mode.
    "fan_speed_mode": re.compile(r"fan speed [1-4]|fan speed normal|speed_[1-4](?![0-9])|_speed_normal|max fan|min fan|eb10\d|ep1[45]|gq\d|az\d0|ers ?1|mixing|filter", re.IGNORECASE),
    # 1.9.22: S135 is the exhaust-air recovery module, not the outdoor
    # unit; its BT16 must not stand in for the outdoor unit's EB101-BT16.
    "evaporator_temp": re.compile(r"s135|f135|bt84|(?<![0-9])(40949|44977)(?![0-9])|evaporator 2|eb10[2-8]|(?<![0-9])(30363|31967|31970|31973|30556|30540)(?![0-9])", re.IGNORECASE),
    "pump_power_sensor": re.compile(
        r"additional|tillsats|elpatron|43084|kwh|energy|energi|tibber|pulse|homewizard|p1|hus|house|grid"
        r"|apparent|reactive|power_factor|power factor|channel[_ ]?[abc123]|phase[_ ]?[abc123]"
        r"|(?<![a-z0-9])[abc]_active_power(?![a-z0-9])|(?<![a-z0-9])l[123][_ ]?(?:active_)?power(?![a-z0-9])",
        re.IGNORECASE,
    ),
    "pump_power_sensor_2": re.compile(
        r"additional|tillsats|elpatron|43084|kwh|energy|energi|tibber|pulse|homewizard|p1|hus|house|grid"
        r"|apparent|reactive|power_factor|power factor|channel[_ ]?[abc123]|phase[_ ]?[abc123]"
        r"|(?<![a-z0-9])[abc]_active_power(?![a-z0-9])|(?<![a-z0-9])l[123][_ ]?(?:active_)?power(?![a-z0-9])"
        r"|innedel|indoor",
        re.IGNORECASE,
    ),
}

# Profile-specific pattern tables are selected directly in auto_discover(); no cross-profile overrides needed.


def _parse_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        f = float(val)
        return None if (math.isnan(f) or math.isinf(f) or abs(f - (-3276.8)) < 0.05) else f
    s = str(val).strip().lower()
    if s in ("", "unknown", "unavailable", "none", "null", "nan"):
        return None
    if s in ("on", "true", "heating", "active"):
        return 1.0
    if s in ("off", "false", "idle", "standby"):
        return 0.0
    try:
        f = float(s.replace(",", "."))
        if math.isnan(f) or math.isinf(f) or abs(f - (-3276.8)) < 0.05:
            return None
        return f
    except ValueError:
        return None


_TEMPERATURE_TELEMETRY_KEYS = frozenset({
    "outdoor_temp",
    "supply_temp_s1",
    "return_temp",
    "calc_supply_s1",
    "supply_temp_s2",
    "calc_supply_s2",
    "supply_temp_s3",
    "calc_supply_s3",
    "supply_temp_s4",
    "calc_supply_s4",
    "brine_in",
    "brine_out",
    "brine_in_2",
    "brine_out_2",
    "exhaust_temp",
    "extract_temp",
    "evaporator_temp",
    "hotwater_top",
    "hotwater_charging",
    "indoor_temp_s1",
    "indoor_temp_s2",
    "indoor_temp_s3",
    "indoor_temp_s4",
    "extra_room_1",
    "extra_room_2",
})


def validate_temperature(value: Any, minimum: float = -50.0, maximum: float = 110.0) -> Optional[float]:
    """Reject unknown/unavailable/-3276.8 sentinel and physically impossible temperatures."""
    num = _parse_float(value)
    if num is None:
        return None
    if not (minimum <= num <= maximum):
        return None
    return num
