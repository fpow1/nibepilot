"""Home Assistant Core / Supervisor REST client, State-Diff Guard, Nibe auto-discovery & simulator."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import ipaddress
import json
import logging
import math
import os
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Iterator, List, Optional, Tuple

from backend.engine.safety_validator import SafetyValidator
from backend.entity_specs import (
    MYUPLINK_BETA_MAX_KELVIN_PER_DAY,
    MYUPLINK_BETA_MAX_WRITES_PER_DAY,
    MYUPLINK_BETA_VERIFY_GIVE_UP_SEC,
    ENTITY_GATE_REQUIREMENTS,
    ENTITY_SPECS,
    GRID_CO2_EXCLUDE_RE,
    MANUAL_WRITE_KEYS,
    MANUAL_WRITE_MAX_DELTA,
    OPTIONAL_ENTITY_KEYS,
    entity_key_active,
    gate_context_from_config,
    manual_write_profile_ok,
    manual_write_scope,
    resolve_mapping_profile,
    validate_entity_candidate,
    validate_entity_for_profile,
    validate_runtime_entity_value,
    validate_write_target,
)
from backend.pump_models import get_model_spec, infer_model_id, infer_pump_series, model_supports_rmu40
from backend.tz_util import set_default_timezone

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
_BACKUP_META_KEYS = frozenset({"captured_at", "source"}) | _BACKUP_PROFILE_META_KEYS
NON_ACKABLE_ALARM_CODES = frozenset({"on", "true", "problem", "active", "aktivt larm"})

# v1.9.22: one alarm model. Nibe separates alarms (red lamp, logged,
# block operation) from information messages (green/white lamp, not
# logged, clear by themselves). Sources: NIBE alarm list (Emmy 1747-1),
# TIF M12658EN alarm list SMO 40, NIBE Modbus S-series document (Active
# alarm 2195 / HA 32196 "Class 1 alarm", Alarm number 1975 / HA 31976),
# yozik04/nibe register files.
# Codes Nibe lists as information messages, never alarms:
INFO_ALARM_CODES: Dict[int, Tuple[str, str]] = {
    183: ("Avfrostning pågår", "Defrosting in progress"),
    270: ("Kompressorn förvärms (kallstart)", "Compressor preheating (cold start)"),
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


def merge_backup_snapshot(existing: Optional[Dict[str, Any]], fresh: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Keep already saved originals and fill only keys the previous read missed."""
    base = dict(existing or {})
    added = False
    for key, val in (fresh or {}).items():
        if key in _BACKUP_PROFILE_META_KEYS:
            # Profile meta is not a saved pump value: adopt it when the
            # existing snapshot has none, so an old snapshot can gain the
            # last-verified-profile info on the next capture/fill.
            if key not in base:
                base[key] = val
            continue
        if key in _BACKUP_META_KEYS or key in base:
            continue
        base[key] = val
        added = True
    if added and not backup_value_keys(existing):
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
    configured = [
        (snap_key, ent_key)
        for snap_key, ent_key, _kind in backup_read_plan(config)
        if str(ent.get(ent_key) or "").strip()
    ]
    saved = snap or {}
    if not configured:
        return not backup_value_keys(saved)
    return any(snap_key not in saved for snap_key, _ent_key in configured)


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
        r"^(binary_sensor|sensor)\..*(?<![a-z])(defrosting|avfrostning)(?!.*(time|tid|index|count|antal|allow|air.?flow|passive|eb10[1-8]|ep15))",
    ],
    "outdoor_temp": [r"(?<![0-9])30002(?![0-9])", r"(?<![a-z0-9])bt1(?![a-z0-9])", r"outdoor.*temp", r"outd.*temp", r"utetemp", r"utomhus.*temp"],
    "heat_curve_s1": [r"(?<![0-9])40027(?![0-9])", r"heating.*curve", r"heat.*curve(?![a-z0-9])", r"v.rmekurva"],
    "supply_temp_s1": [r"(?<![0-9])30006(?![0-9])", r"(?<![a-z0-9])bt2(?![a-z0-9])", r"(?<![a-z0-9])bt25(?![a-z0-9])", r"supply.*temp.*s1", r"supply.*line", r"framledning"],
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
    "hw_stop_lux": [r"^(number|sensor)\..*(stop.*temp.*lux|stop.*hw.*lux|stopptemp.*lyx)"],
    "degree_minutes": [
        # v1.9.15: degree minutes on Modbus TCP = 40012 (Nibe ID 11, confirmed
        # in a VVM S325 register export). 40019 is "Begränsning GM" there and
        # 40940 is EB103/104-GP12, so neither is matched.
        r"^(sensor|number)\..*(?<![0-9])40012(?![0-9])",
        r"^sensor\..*(degree.*minute|gradminut)",
    ],
    "dm_start_heating": [r"^(number|sensor)\..*(dm.*start.*heat|dm.*start.*compressor|start.*compressor|start.*kompressor|start.*gm|start.*dm)"],
    "compressor_freq": [r"(?<![0-9])31047(?![0-9])", r"(?<![0-9])31804(?![0-9])", r"compressor.*freq.*current", r"current.*compressor.*freq", r"compressor.*freq", r"kompressor.*frekvens"],
    "compressor_state": [r"compressor.*state", r"compressor.*status", r"status.*compressor", r"kompressor.*status", r"status.*kompressor"],
    "supply_pump_speed": [r"(?<![0-9])31103(?![0-9])", r"(?<![a-z0-9])gp1(?![a-z0-9])", r"supply.*pump.*speed", r"heat.*medium.*pump.*speed", r"v.rmeb.rarpump"],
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
        r"^number\..*(?<![0-9])40940(?![0-9])",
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
        r"^(binary_sensor|sensor)\..*(?<![a-z])(defrosting|avfrostning)(?!.*(time|tid|index|count|antal|allow|air.?flow|passive|eb10[1-8]|ep15))",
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
    "hw_stop_lux": [r"^(number|sensor)\..*(stop.*temp.*lux|stop.*hw.*lux|stopptemp.*lyx)"],
    "degree_minutes": [r"^sensor\..*(degree.*minute|gradminut)"],
    "dm_start_heating": [r"^(number|sensor)\..*(dm.*start.*heat|dm.*start.*compressor|start.*compressor|start.*kompressor|start.*gm|start.*dm)"],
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
    "return_temp": re.compile(r"degree.*minute|gradminut", re.IGNORECASE),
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


class HomeAssistantClient:
    """Communicates with Home Assistant Core API (via Supervisor token or URL+Token).

    Includes:
    - Targeted per-entity fetching (`GET /states/<entity_id>`) instead of full `/states` dumps
    - State-Diff Guard so identical register values are NEVER re-written over RS485/Modbus
    - Physics-inspired Nibe simulator when running outside Home Assistant
    """

    @staticmethod
    def _read_supervisor_token() -> str:
        for env_key in ("SUPERVISOR_TOKEN", "HASSIO_TOKEN"):
            val = os.environ.get(env_key, "").strip()
            if val:
                return val
        for s6_path in (
            "/run/s6/container_environment/SUPERVISOR_TOKEN",
            "/var/run/s6/container_environment/SUPERVISOR_TOKEN",
            "/run/s6/container_environment/HASSIO_TOKEN",
            "/var/run/s6/container_environment/HASSIO_TOKEN",
        ):
            try:
                if os.path.isfile(s6_path):
                    with open(s6_path, "r", encoding="utf-8") as fh:
                        val = fh.read().strip()
                    if val:
                        return val
            except OSError:
                continue
        return ""

    def __init__(self) -> None:
        sup_token = self._read_supervisor_token()
        ha_token = os.environ.get("HA_TOKEN", "").strip()
        if sup_token:
            self.base_url = os.environ.get("HA_URL", "http://supervisor/core/api").rstrip("/")
            self.token = sup_token
            self.mode = "supervisor"
            logger.info("Home Assistant Supervisor API token loaded (base_url=%s)", self.base_url)
        elif ha_token:
            raw_url = os.environ.get("HA_URL", "http://homeassistant.local:8123").rstrip("/")
            self.base_url = raw_url if raw_url.endswith("/api") else f"{raw_url}/api"
            self.token = ha_token
            self.mode = "external"
            logger.info("Home Assistant External API token loaded (base_url=%s)", self.base_url)
        else:
            self.base_url = ""
            self.token = ""
            self.mode = "demo_simulator"
            logger.warning("No SUPERVISOR_TOKEN or HA_TOKEN found — running in built-in Demo Simulator mode")

        self._sim_offset_s1: float = 0.0
        self._sim_offset_s2: float = 0.0
        self._sim_offset_s3: float = 0.0
        self._sim_offset_s4: float = 0.0
        self._sim_dm: float = -145.0
        self._sim_hw_mode: str = "normal"
        self._sim_temp_lux: bool = False
        self._sim_hw_boost_until: float = 0.0
        self._sim_fan: str = "normal"
        self._last_states_cache: Dict[str, Dict[str, Any]] = {}
        self._cache_fetched_at: Dict[str, float] = {}
        self._hw_period_forced_off = False
        self.restore_failures: List[Dict[str, str]] = []
        self.last_error: Optional[str] = None
        self.last_write_error: Optional[str] = None
        # P1-2 (v1.9.13): True when the last apply_controls() cycle had a
        # failed or backoff-skipped write, so main.py can withhold
        # _last_write_ts and retry next cycle despite the interval.
        self.last_apply_any_failed: bool = False
        self._last_read_had_conn_errors: bool = False
        self._write_fail_backoff: Dict[str, Tuple[float, int, str]] = {}
        # P3-7 (review, v1.9.13): entity ids whose current backoff came
        # from a CONNECTION failure (see _is_connection_write_error).
        # Read-recovery clears only these; a backoff from an
        # entity-specific write failure survives a healthy read.
        self._write_backoff_conn_error: set = set()
        # v1.9.17: read-back verification. Every physical write is checked
        # against HA's live state on later reads; a pump that does not take
        # the value is reported and the entity is paused (never retried
        # blindly). Entries: eid -> {expected, key, at, checks}.
        self._pending_verify: Dict[str, Dict[str, Any]] = {}
        self.write_verify_failures: List[Dict[str, Any]] = []
        self.write_verify_ok_count: int = 0
        # v1.9.17: daily write caps (per local day, in memory).
        self._daily_caps: Dict[str, Any] = {"day": "", "writes": {}, "kelvin": 0.0, "logged": set()}
        # v1.9.17: foreign-change detection. Last curve offset value that
        # NibePilot wrote or accepted, per entity id. A different value on
        # a later read, with no write of ours in flight, means something
        # else changed it (pump display, myUplink, an HA automation).
        self._known_values: Dict[str, str] = {}
        self.foreign_changes: List[Dict[str, Any]] = []

    # --- v1.9.17: daily caps -------------------------------------------
    _CAP_EXEMPT_PREFIXES = ("rmu40_sensor_",)

    def _caps_today(self) -> Dict[str, Any]:
        day = time.strftime("%Y-%m-%d", time.localtime())
        if self._daily_caps.get("day") != day:
            self._daily_caps = {"day": day, "writes": {}, "kelvin": 0.0, "logged": set()}
        return self._daily_caps

    def daily_cap_block_reason(self, eid: str, entity_key: Optional[str], new_value: Optional[float], config: Dict[str, Any]) -> Optional[str]:
        """Return why a write is over today's cap, or None when it may go."""
        if not entity_key or entity_key.startswith(self._CAP_EXEMPT_PREFIXES):
            return None
        safety = config.get("safety", {}) if isinstance(config, dict) else {}
        max_writes = int(safety.get("max_writes_per_entity_per_day") or 48)
        max_kelvin = float(safety.get("max_offset_kelvin_per_day") or 16.0)
        beta = resolve_mapping_profile(config).get("control_beta")
        if beta == "s_modbus":
            # S-series beta: tighter caps until confirmed on real pumps.
            max_writes = min(max_writes, 24)
            max_kelvin = min(max_kelvin, 6.0)
        elif beta == "myuplink":
            # v1.9.21 myUplink beta: cloud writes, tighter still.
            max_writes = min(max_writes, MYUPLINK_BETA_MAX_WRITES_PER_DAY)
            max_kelvin = min(max_kelvin, MYUPLINK_BETA_MAX_KELVIN_PER_DAY)
        caps = self._caps_today()
        if int(caps["writes"].get(eid, 0)) >= max_writes:
            return f"{eid}: dagens tak på {max_writes} skrivningar är nått"
        if entity_key.startswith("curve_offset_s") and new_value is not None:
            prev = self._cached_float(eid)
            delta = abs(float(new_value) - prev) if prev is not None else 0.0
            if caps["kelvin"] + delta > max_kelvin + 1e-9:
                return f"{eid}: dagens tak på {max_kelvin:g} K kurvändring är nått"
        return None

    def _record_daily_write(self, eid: str, entity_key: Optional[str], prev: Optional[float], new: Optional[float]) -> None:
        if not entity_key or entity_key.startswith(self._CAP_EXEMPT_PREFIXES):
            return
        caps = self._caps_today()
        caps["writes"][eid] = int(caps["writes"].get(eid, 0)) + 1
        if entity_key.startswith("curve_offset_s") and prev is not None and new is not None:
            caps["kelvin"] = float(caps["kelvin"]) + abs(float(new) - float(prev))

    def daily_caps_summary(self) -> Dict[str, Any]:
        caps = self._caps_today()
        return {"day": caps["day"], "writes": dict(caps["writes"]), "kelvin": round(float(caps["kelvin"]), 2)}

    # --- v1.9.22: alarm model ---------------------------------------------
    def _optional_bool(self, key: str, ent_map: Dict[str, str], by_id: Dict[str, Dict[str, Any]], unverified: Any) -> Optional[bool]:
        eid = ent_map.get(key, "")
        if not eid or eid not in by_id or key in (unverified or ()):
            return None
        return _state_bool(by_id[eid].get("state"))

    def _pump_operating_mode(self, ent_map: Dict[str, str], by_id: Dict[str, Dict[str, Any]], unverified: Any) -> Optional[str]:
        """F-series 47137 as "auto" / "manual" / "add_heat_only" (None when
        unmapped or unknown). Read only; NibePilot never writes this."""
        eid = ent_map.get("pump_operating_mode", "")
        if not eid or eid not in by_id or "pump_operating_mode" in (unverified or ()):
            return None
        raw = str(by_id[eid].get("state") or "").strip().lower()
        if raw in ("0", "auto", "automatic", "automatisk"):
            return "auto"
        if raw in ("1", "manual", "manuell", "manuellt"):
            return "manual"
        if raw in ("2",) or "add" in raw or "tillsats" in raw:
            return "add_heat_only"
        return None

    def _classify_alarm(self, tel: Dict[str, Any], ent_map: Dict[str, str], by_id: Dict[str, Dict[str, Any]], unverified: Any) -> None:
        """Split what the alarm entity shows into a real alarm, a pump notice
        (information message) or normal operation such as defrost.

        Order: the pump's own Class 1 alarm flag wins when it is mapped.
        Then Nibe's information codes. Then 221 together with defrost.
        Everything else with a non-zero number stays a real alarm.
        """
        defrost = self._optional_bool("defrosting", ent_map, by_id, unverified)
        class1 = self._optional_bool("alarm_class1", ent_map, by_id, unverified)
        tel["defrosting"] = defrost
        tel["alarm_class1"] = class1
        tel["alarm_notice"] = False
        tel["pump_notice_sv"] = ""
        tel["pump_notice_en"] = ""
        code = tel.get("alarm_code")
        code_i = int(code) if isinstance(code, int) else None

        def notice(sv: str, en: str) -> None:
            tel["alarm_active"] = False
            tel["alarm_notice"] = True
            tel["pump_notice_sv"] = sv
            tel["pump_notice_en"] = en
            tel["alarm_text"] = sv

        if code_i not in DEFROST_LINKED_ALARM_CODES:
            self._defrost_code_seen_at = None

        if class1 is True:
            # The pump itself reports a real (class 1) alarm.
            tel["alarm_active"] = True
            if not tel.get("alarm_code"):
                tel["alarm_code"] = "class1"
                tel["alarm_text"] = "Aktivt larm (klass 1)"
            return
        if not tel.get("alarm_active"):
            if defrost:
                notice("Avfrostning pågår", "Defrosting in progress")
            return
        if class1 is False and code_i is not None:
            sv, en = INFO_ALARM_CODES.get(code_i, (f"Meddelande {code_i} från pumpen (inget larm)", f"Notice {code_i} from the pump (not an alarm)"))
            if code_i in DEFROST_LINKED_ALARM_CODES and defrost:
                sv, en = f"Avfrostning pågår (kod {code_i})", f"Defrosting (code {code_i})"
            notice(sv, en)
            return
        if code_i in INFO_ALARM_CODES:
            sv, en = INFO_ALARM_CODES[code_i]
            notice(f"{sv} (kod {code_i})", f"{en} (code {code_i})")
            return
        if code_i in DEFROST_LINKED_ALARM_CODES:
            if defrost:
                notice(f"Avfrostning pågår (kod {code_i})", f"Defrosting (code {code_i})")
                return
            if defrost is None:
                now = time.monotonic()
                first = getattr(self, "_defrost_code_seen_at", None)
                if first is None:
                    first = now
                    self._defrost_code_seen_at = now
                if now - first < DEFROST_LINKED_GRACE_SEC:
                    notice(
                        f"Kod {code_i}, troligen avfrostning. Blir larm om den ligger kvar i {int(DEFROST_LINKED_GRACE_SEC // 60)} min",
                        f"Code {code_i}, probably defrost. Becomes an alarm if it stays for {int(DEFROST_LINKED_GRACE_SEC // 60)} min",
                    )
                    return
            # defrost is False, or the code outlasted the grace: real alarm.

    # --- v1.9.17: read-back verification -----------------------------------
    VERIFY_MIN_AGE_SEC = 60.0
    VERIFY_GIVE_UP_SEC = 300.0
    VERIFY_PAUSE_SEC = 1800.0

    def _queue_verify(self, eid: str, entity_key: Optional[str], give_up_sec: Optional[float] = None) -> None:
        st = self._last_states_cache.get(eid) or {}
        expected = st.get("state")
        if expected is None:
            return
        self._pending_verify[eid] = {
            "expected": str(expected),
            "key": entity_key or "",
            "at": time.monotonic(),
            "checks": 0,
            "give_up": float(give_up_sec or self.VERIFY_GIVE_UP_SEC),
        }

    # --- v1.9.21: Smart price adaption guard for the myUplink beta ---------
    SMART_PRICE_RE = re.compile(r"smart.?price|smart.?pris|prisanpass", re.IGNORECASE)
    SMART_PRICE_REFRESH_SEC = 600.0

    def smart_price_adaption_on(self) -> Optional[str]:
        """Return the entity that shows Smart price adaption switched on,
        from the last full state list, or None. Only on/true/1/active
        counts as on; a price sensor (a number) never does."""
        for eid, st in (self._last_states_cache or {}).items():
            if not eid.split(".", 1)[0] in ("switch", "binary_sensor", "select", "sensor"):
                continue
            name = f"{eid} {(st.get('attributes') or {}).get('friendly_name', '')}"
            if not self.SMART_PRICE_RE.search(name):
                continue
            state = str(st.get("state", "")).strip().lower()
            if state in ("on", "true", "1", "active", "aktiv", "på"):
                return eid
        return None

    async def refresh_smart_price_state(self, config: Dict[str, Any]) -> None:
        """Re-read all HA states now and then while the myUplink beta is on,
        so the Smart price adaption guard sees entities NibePilot does not map."""
        if resolve_mapping_profile(config).get("control_beta") != "myuplink" or not self.is_connected_to_ha:
            return
        now = time.monotonic()
        if now - float(getattr(self, "_smart_price_checked_at", 0.0)) < self.SMART_PRICE_REFRESH_SEC:
            return
        self._smart_price_checked_at = now
        try:
            await self.list_entities()
        except Exception as exc:  # a failed refresh keeps the last known state
            logger.warning("Smart prisanpassning: kunde inte läsa HA-tillstånd: %s", exc)

    @staticmethod
    def _states_match(actual: Any, expected: Any) -> bool:
        a, e = _parse_float(actual), _parse_float(expected)
        if a is not None and e is not None:
            return abs(a - e) < 0.05
        return str(actual).strip().casefold() == str(expected).strip().casefold()

    def verify_pending_writes(self, fresh: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Compare pending writes with freshly read HA states.

        Returns the verification failures found in this pass. A failure
        pauses that entity for VERIFY_PAUSE_SEC and is kept in
        write_verify_failures for the UI/log.
        """
        now = time.monotonic()
        failed: List[Dict[str, Any]] = []
        for eid, pend in list(self._pending_verify.items()):
            age = now - float(pend["at"])
            if age < self.VERIFY_MIN_AGE_SEC:
                continue
            st = fresh.get(eid)
            if st is None:
                continue
            actual = st.get("state")
            if self._states_match(actual, pend["expected"]):
                self.write_verify_ok_count += 1
                self._known_values[eid] = str(pend["expected"])
                logger.info("Skrivning bekräftad: %s = %s", eid, pend["expected"])
                self._pending_verify.pop(eid, None)
                continue
            pend["checks"] = int(pend["checks"]) + 1
            if age >= float(pend.get("give_up", self.VERIFY_GIVE_UP_SEC)) and pend["checks"] >= 2:
                self._pending_verify.pop(eid, None)
                self._known_values[eid] = str(actual)
                msg = (
                    f"Pumpen tog inte värdet: {eid} skulle bli {pend['expected']} men är {actual}. "
                    f"Skrivningar dit pausas i {int(self.VERIFY_PAUSE_SEC // 60)} min."
                )
                logger.warning(msg)
                entry = {
                    "entity_id": eid,
                    "key": pend["key"],
                    "expected": pend["expected"],
                    "actual": str(actual),
                    "ts": int(time.time()),
                    "message_sv": msg,
                    "message_en": (
                        f"The pump did not take the value: {eid} should be {pend['expected']} but is {actual}. "
                        f"Writes there are paused for {int(self.VERIFY_PAUSE_SEC // 60)} min."
                    ),
                }
                self.write_verify_failures = (self.write_verify_failures + [entry])[-20:]
                self._write_fail_backoff[eid] = (now + self.VERIFY_PAUSE_SEC, 1, msg)
                self.last_write_error = msg
                failed.append(entry)
        return failed

    FOREIGN_WATCH_KEYS = ("curve_offset_s1", "curve_offset_s2", "curve_offset_s3", "curve_offset_s4")

    def detect_foreign_changes(self, config: Dict[str, Any], fresh: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
        """v1.9.17: notice when the curve offset changed without NibePilot.

        Two controllers on one pump fight each other. When the offset is
        changed by something else while NibePilot is in active mode, its
        own writes there pause for safety.foreign_change_pause_hours so
        the person's (or myUplink's) change is respected. Only in active
        mode: in simulation every change is someone else's by design.
        """
        if str(config.get("operation_mode", "simulation")) != "active":
            self._known_values.clear()
            return []
        safety = config.get("safety", {}) or {}
        try:
            pause_h = float(safety.get("foreign_change_pause_hours", 6.0))
        except (TypeError, ValueError):
            pause_h = 6.0
        ent_map = config.get("entities", {}) or {}
        found: List[Dict[str, Any]] = []
        now_mono = time.monotonic()
        for key in self.FOREIGN_WATCH_KEYS:
            eid = str(ent_map.get(key) or "").strip()
            st = fresh.get(eid) if eid else None
            if not st:
                continue
            val = st.get("state")
            if _parse_float(val) is None:
                continue
            if eid in self._pending_verify:
                continue  # our own write is still on its way
            known = self._known_values.get(eid)
            self._known_values[eid] = str(val)
            if known is None or self._states_match(val, known):
                continue
            if pause_h > 0:
                self._write_fail_backoff[eid] = (now_mono + pause_h * 3600.0, 1, "foreign_change")
                tail_sv = f" NibePilot pausar sin styrning där i {pause_h:g} h. Spara inställningarna för att återuppta direkt."
                tail_en = f" NibePilot pauses its control there for {pause_h:g} h. Save the settings to resume at once."
            else:
                tail_sv = " Pausen är avstängd, så NibePilot styr vidare vid nästa cykel."
                tail_en = " The pause is switched off, so NibePilot resumes control next cycle."
            entry = {
                "entity_id": eid,
                "key": key,
                "from": known,
                "to": str(val),
                "ts": int(time.time()),
                "pause_h": pause_h,
                "message_sv": f"Kurvjusteringen ändrades utanför NibePilot ({eid}: {known} → {val}), "
                f"t.ex. på pumpens display, i myUplink eller av en automation i HA." + tail_sv,
                "message_en": f"The curve offset was changed outside NibePilot ({eid}: {known} → {val}), "
                f"e.g. on the pump display, in myUplink or by an HA automation." + tail_en,
            }
            logger.warning(entry["message_sv"])
            self.foreign_changes = (self.foreign_changes + [entry])[-20:]
            found.append(entry)
        return found

    def clear_write_backoff(self) -> None:
        self._write_fail_backoff.clear()
        self._write_backoff_conn_error.clear()
        self.last_write_error = None

    @property
    def is_connected_to_ha(self) -> bool:
        return bool(self.token and self.base_url)

    def _http_sync(self, method: str, path: str, payload: Optional[Dict[str, Any]] = None, timeout: float = 8.0) -> Any:
        url = f"{self.base_url}/{path.lstrip('/')}"
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as hexc:
            detail = ""
            try:
                detail = hexc.read().decode("utf-8", errors="replace").strip()[:300]
            except Exception:
                pass
            if detail:
                base_reason = getattr(hexc, "reason", "") or getattr(hexc, "msg", "") or f"HTTP {hexc.code}"
                enriched = f"{base_reason} ({detail})"
                hexc.msg = enriched
                try:
                    hexc.reason = enriched
                except AttributeError:
                    pass
            raise

    async def _http(self, method: str, path: str, payload: Optional[Dict[str, Any]] = None, timeout: float = 8.0) -> Any:
        return await asyncio.to_thread(self._http_sync, method, path, payload, timeout)

    async def disabled_pump_entity_counts(self) -> Optional[Dict[str, int]]:
        """v1.9.22: Nibe/myUplink entities disabled in HA's entity registry.

        Read-only WebSocket call (config/entity_registry/list). Returns None
        in demo mode or on any failure, so callers fall back to generic text.
        """
        if not self.is_connected_to_ha:
            return None
        try:
            from backend import ha_ws
            return await asyncio.to_thread(ha_ws.disabled_pump_entity_counts, self.base_url, self.token, 6.0)
        except Exception as exc:
            logger.info("Could not count disabled Nibe entities via WebSocket: %s", exc)
            return None

    async def create_notification(self, title: str, message: str, notification_id: str) -> bool:
        """v1.9.22: HA persistent notification (weekly report). Not a pump write."""
        if not self.is_connected_to_ha:
            return False
        await self._http(
            "POST",
            "/services/persistent_notification/create",
            {"title": title, "message": message, "notification_id": notification_id},
        )
        return True

    async def fetch_ha_config(self) -> Dict[str, Any]:
        if not self.is_connected_to_ha:
            return {
                "language": "sv",
                "latitude": 59.3293,
                "longitude": 18.0686,
                "time_zone": "Europe/Stockholm",
                "location_name": "Demo Villa (F1245)",
                "connected": False,
                "connection_mode": self.mode,
            }
        try:
            cfg = await self._http("GET", "/config")
            tz_name = str(cfg.get("time_zone") or "Europe/Stockholm")
            set_default_timezone(tz_name)
            self.last_error = None
            return {
                "language": str(cfg.get("language", "sv"))[:2].lower(),
                "latitude": cfg.get("latitude", 59.3293),
                "longitude": cfg.get("longitude", 18.0686),
                "time_zone": tz_name,
                "location_name": cfg.get("location_name", "Home Assistant"),
                "connected": True,
                "connection_mode": self.mode,
            }
        except Exception as exc:
            logger.warning("Failed to fetch Home Assistant /config: %s", exc)
            self.last_error = str(exc)
            return {
                "language": "sv",
                "latitude": 59.3293,
                "longitude": 18.0686,
                "time_zone": "Europe/Stockholm",
                "location_name": "Home Assistant (Offline)",
                "connected": False,
                "connection_mode": self.mode,
                "error": str(exc),
            }

    async def list_entities(self) -> List[Dict[str, Any]]:
        if not self.is_connected_to_ha:
            return self._demo_entity_catalog()
        try:
            states = await self._http("GET", "/states", timeout=20.0)
            now_mono = time.monotonic()
            self._last_states_cache = {s["entity_id"]: s for s in states if "entity_id" in s}
            self._cache_fetched_at = {eid: now_mono for eid in self._last_states_cache}
            out = []
            for s in states:
                eid = s.get("entity_id", "")
                attrs = s.get("attributes", {})
                out.append({
                    "entity_id": eid,
                    "domain": eid.split(".")[0] if "." in eid else "",
                    "friendly_name": attrs.get("friendly_name", eid),
                    "state": s.get("state"),
                    "unit": attrs.get("unit_of_measurement", ""),
                    "device_class": attrs.get("device_class", ""),
                    "attributes": attrs,
                })
            out.sort(key=lambda item: item["entity_id"])
            return out
        except Exception as exc:
            logger.warning("Failed to list Home Assistant entities: %s", exc)
            self.last_error = str(exc)
            return []

    async def auto_discover(
        self,
        connection_type: str = "auto",
        pump_series: str = "auto",
        model_id: str = "",
        climate_systems: int = 1,
        gate_ctx: Optional[Dict[str, Any]] = None,
        include_gated: bool = False,
        entities: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        # v1.9.13: `entities` lets find_inactive_entities() reuse one
        # /states fetch instead of listing HA entities twice; callers
        # that pass nothing get the usual fresh list.
        if entities is None:
            entities = await self.list_entities()
        matched: Dict[str, str] = {}
        # v1.9.13: with include_gated, keys whose function is currently
        # off are matched too — but only into `gated_matched`, never into
        # `matched`, and they never consume a sensor id, so the normal
        # discovery result is byte-identical with or without the flag.
        gated_matched: Dict[str, str] = {}
        detected_type = "ground"
        try:
            cs_count = max(1, min(4, int(climate_systems or 1)))
        except (TypeError, ValueError):
            cs_count = 1
        conn_pref = str(connection_type or "auto").strip().lower()
        if conn_pref not in ("nibegw", "modbus_tcp", "myuplink", "auto"):
            conn_pref = "auto"

        req_series = str(pump_series or "auto").strip().lower()
        if req_series in ("f_series", "s_series"):
            effective_series = req_series
        else:
            effective_series = infer_pump_series(model_id=str(model_id or ""))

        if effective_series == "auto":
            s_hint_re = re.compile(
                r"(?<![a-z0-9])(s1[12]\d\d|s735|s2125|vvm.?s|smo.?s40)(?![a-z0-9])"
                r"|(?<![0-9])(31976|31977|31029|30001|30002|30005|30006|30008|30009|30010|30011|30012|30020|30021|32134)(?![0-9])",
                re.IGNORECASE,
            )
            f_only_re = re.compile(
                r"(?<![0-9])(45001|47011|47007|47041|43084|43086|43005|43009|43427|43437|43439|47206)(?![0-9])"
            )
            has_s = any(
                s_hint_re.search(f"{e.get('entity_id', '')} {e.get('friendly_name', '')}")
                for e in entities
            )
            has_f = any(
                f_only_re.search(f"{e.get('entity_id', '')} {e.get('friendly_name', '')}")
                for e in entities
            )
            if has_s and not has_f:
                effective_series = "s_series"
            elif has_f and not has_s:
                effective_series = "f_series"

        _reg5_re = re.compile(r"(?<![0-9])[134]\d{4}(?![0-9])")
        _nibe_model_re = re.compile(r"(?<![a-z0-9])(f1[12]\d\d|f[347]\d\d|s1[12]\d\d|s[237]\d\d|vvm|smo)(?![a-z0-9])", re.IGNORECASE)
        _alarm_reg_re = re.compile(r"(?<![0-9])(45001|31976)(?![0-9])")
        _s_modbus_sig_re = re.compile(
            r"(?<![0-9])(30001|30002|30005|30006|30007|30008|30009|30010|30011|30012|30020|30021|31029|31047|31976|31977|40027|40030|40031|40056|40057|40697|40698|40019|40940)(?![0-9])"
        )
        _f_nibegw_sig_re = re.compile(
            r"(?<![0-9])(40004|40008|40013|40014|40015|40016|43005|43009|43084|43086|43136|43427|43437|43439|45001|47007|47011|47041|47134|47206|47371|48132|10060)(?![0-9])"
        )

        def is_nibe_entity(ent: Dict[str, Any]) -> bool:
            eid = str(ent.get("entity_id", "")).lower()
            fname = str(ent.get("friendly_name", "")).lower()
            txt = f"{eid} {fname}"
            return bool(
                "nibe" in txt
                or "myuplink" in txt
                or "nibegw" in txt
                or "heat_pump" in txt
                or "heatpump" in txt
                or "varmepump" in txt
                or "värmepump" in txt
                or _nibe_model_re.search(txt)
            )

        explicit_profile = resolve_mapping_profile({
            "pump_profile": {
                "connection_type": conn_pref,
                "pump_series": effective_series,
                "model_id": model_id,
                "climate_systems": cs_count,
            }
        })

        active_rule_profile_id = "unknown"
        validation_profile = explicit_profile
        detected_connection = "unknown"

        if conn_pref in ("nibegw", "modbus_tcp", "myuplink"):
            if explicit_profile.get("verified"):
                active_rule_profile_id = explicit_profile["id"]
                detected_connection = explicit_profile["id"]
        else:
            # connection_type == "auto": only suggest a single unambiguous profile without mixing.
            has_f_sig = False
            has_s_modbus_sig = False
            has_explicit_myuplink = False
            has_nibe_no_reg5 = False
            for ent in entities:
                eid_l = str(ent.get("entity_id", "")).lower()
                fname_l = str(ent.get("friendly_name", "")).lower()
                txt_l = f"{eid_l} {fname_l}"
                if _f_nibegw_sig_re.search(txt_l) or "nibegw" in txt_l:
                    has_f_sig = True
                if _s_modbus_sig_re.search(txt_l) or "modbus_tcp" in txt_l:
                    has_s_modbus_sig = True
                nibe_ent = is_nibe_entity(ent)
                # v1.9.22: the official Nibe Heat Pump integration (Modbus
                # TCP) also creates climate.climate_system_s1 and
                # number.heat_offset_climate_system_1_40031, so
                # "climate_system_" is a myUplink hint only on non-climate
                # entities without a 5-digit register.
                cs_myuplink = (
                    "climate_system_" in eid_l
                    and not eid_l.startswith("climate.")
                    and not _reg5_re.search(txt_l)
                )
                if "myuplink" in txt_l or cs_myuplink or (
                    eid_l.startswith("binary_sensor.") and nibe_ent and "alarm" in eid_l
                ):
                    has_explicit_myuplink = True
                if nibe_ent and not _reg5_re.search(txt_l):
                    has_nibe_no_reg5 = True
            candidates: List[str] = []
            if has_f_sig and effective_series != "s_series":
                candidates.append("nibegw")
            if has_s_modbus_sig and effective_series != "f_series":
                candidates.append("modbus_tcp")
            if has_explicit_myuplink or (has_nibe_no_reg5 and not has_f_sig and not has_s_modbus_sig):
                candidates.append("myuplink")
            if len(candidates) == 1:
                active_rule_profile_id = candidates[0]
                detected_connection = candidates[0]
                validation_profile = resolve_mapping_profile({
                    "pump_profile": {
                        "connection_type": candidates[0],
                        "pump_series": effective_series,
                        "model_id": model_id,
                        "climate_systems": cs_count,
                    }
                })

        def entity_score(ent: Dict[str, Any]) -> int:
            eid = str(ent.get("entity_id", "")).lower()
            fname = str(ent.get("friendly_name", "")).lower()
            txt = f"{eid} {fname}"
            is_nibe = is_nibe_entity(ent)
            has_reg5 = bool(_reg5_re.search(eid) or _reg5_re.search(fname))
            is_myuplink_hint = bool(
                "myuplink" in txt
                or ("climate_system_" in eid and not eid.startswith("climate.") and not has_reg5)
                or (is_nibe and not has_reg5)
            )

            score = 2 if is_nibe else 1
            if active_rule_profile_id == "nibegw":
                if has_reg5 or "nibegw" in txt:
                    score += 4
                elif "myuplink" in txt:
                    score -= 3
            elif active_rule_profile_id == "modbus_tcp":
                if _s_modbus_sig_re.search(txt) or (has_reg5 and "nibegw" not in txt):
                    score += 4
                elif "myuplink" in txt or "nibegw" in txt:
                    score -= 3
            elif active_rule_profile_id == "myuplink":
                if "myuplink" in txt:
                    score += 5
                elif is_myuplink_hint:
                    score += 3
                elif has_reg5:
                    score -= 3
            return score

        ranked = sorted(entities, key=entity_score, reverse=True)
        used_sensor_eids: set[str] = set()
        model_spec = get_model_spec(model_id)
        concrete_spec = model_spec if (model_spec and model_spec.get("id") != "custom") else None

        active_rules = _DISCOVERY_RULES_BY_PROFILE.get(active_rule_profile_id, _COMMON_HOUSE_DISCOVERY_RULES)

        # v1.9.11: discovery only maps keys whose function is enabled,
        # using the same activation conditions as the UI field list
        # (frontend/js/forms.js getActiveEntityDefs). A caller-provided
        # gate context (stored config, see /api/discover) wins for the
        # install-specific flags (FLM, boreholes, hot-water strategy,
        # fast start, RMU-40); the effective connection/series/climate
        # systems of this discovery run always win over stored values.
        eff_gate = gate_context_from_config(
            None,
            model_spec=concrete_spec,
            model_id=model_id,
            climate_systems=cs_count,
        )
        if gate_ctx:
            for _gk, _gv in gate_ctx.items():
                if _gv is not None:
                    eff_gate[_gk] = _gv
        eff_gate["connection_type"] = (
            active_rule_profile_id
            if active_rule_profile_id in ("nibegw", "modbus_tcp", "myuplink")
            else conn_pref
        )
        eff_gate["pump_series"] = effective_series
        eff_gate["climate_systems"] = cs_count

        for key, patterns in active_rules.items():
            # Fields for functions that are not enabled are never mapped:
            # they are only mapped once the user enables the function.
            # This subsumes the earlier per-key skips (RMU-40, hot-water
            # period, brine, evaporator, ventilation, compressor type).
            # v1.9.13: with include_gated the same matching still runs
            # for those keys, but the hit is only recorded as gated
            # information for the inactive-entities banner.
            gated_off = not entity_key_active(key, eff_gate)
            if gated_off and not include_gated:
                continue
            sensor_only = key in _SENSOR_ONLY_DISCOVERY_KEYS
            excl = _DISCOVERY_EXCLUDE.get(key)
            for pat in patterns:
                regex = re.compile(pat, re.IGNORECASE)
                found = None
                for e in ranked:
                    eid = e["entity_id"]
                    if sensor_only:
                        if not eid.startswith("sensor.") or eid in used_sensor_eids:
                            continue
                    fname = str(e.get("friendly_name", ""))
                    if key == "alarm_number":
                        if not eid.startswith(("sensor.", "binary_sensor.")) or eid in used_sensor_eids:
                            continue
                        if str(e.get("unit") or "").strip():
                            continue
                        if not is_nibe_entity(e) and not _alarm_reg_re.search(f"{eid} {fname}"):
                            continue
                    if excl and (excl.search(eid) or excl.search(fname)):
                        continue
                    ok_cand, _cand_reason = validate_entity_candidate(key, e, strict_semantic=True)
                    if not ok_cand:
                        continue
                    ok_prof, _prof_reason = validate_entity_for_profile(key, e, validation_profile)
                    if not ok_prof:
                        continue
                    if key in ("heater_power", "house_power_sensor", "pump_power_sensor", "pump_power_sensor_2"):
                        unit = str(e.get("unit") or "").lower()
                        if "wh" in unit or "°" in unit or unit in {"h", "hrs", "hours"}:
                            continue
                    if key in ("pump_power_sensor", "pump_power_sensor_2") and eid == matched.get("house_power_sensor"):
                        continue
                    if key == "pump_power_sensor_2" and matched.get("pump_power_sensor"):
                        p1_stem = re.sub(
                            r"_(?:total_active_power|total_power|active_power|power|effekt)$",
                            "",
                            matched["pump_power_sensor"].lower().removeprefix("sensor."),
                        )
                        cand_stem = re.sub(
                            r"_(?:total_active_power|total_power|active_power|power|effekt)$",
                            "",
                            eid.lower().removeprefix("sensor."),
                        )
                        if p1_stem and p1_stem == cand_stem:
                            continue
                    if key == "price_sensor":
                        attrs = e.get("attributes") or {}
                        has_price_list = any(
                            isinstance(attrs.get(ak), list) and len(attrs.get(ak)) > 0
                            for ak in ("raw_today", "today", "prices")
                        )
                        if not has_price_list:
                            dc = str(e.get("device_class") or attrs.get("device_class") or "").strip().lower()
                            if dc and dc != "monetary":
                                continue
                            st_val = str(e.get("state") or "").strip()
                            if re.match(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", st_val):
                                continue
                            if st_val and st_val.lower() not in ("unknown", "unavailable") and _parse_float(st_val) is None:
                                continue
                            p_unit = str(e.get("unit") or "").strip().lower()
                            if p_unit and not re.search(r"kr|sek|eur|nok|dkk|öre|ore|cent|kwh|mwh", p_unit):
                                continue
                    if regex.search(eid) or regex.search(fname):
                        found = eid
                        break
                if found:
                    if gated_off:
                        gated_matched[key] = found
                    else:
                        matched[key] = found
                        if sensor_only or key == "alarm_number":
                            used_sensor_eids.add(found)
                    break

        # myUplink names the writable degree-minute register (40940) "current value", unit DM.
        # "Start compressor" is also DM, so the name has to be exact and the unit has to be DM/GM.
        if active_rule_profile_id == "myuplink" and "degree_minutes_write" not in matched:
            dm_value_name = re.compile(r"^(current value|aktuellt v[aä]rde)$", re.IGNORECASE)
            for e in ranked:
                eid = str(e.get("entity_id", ""))
                if not eid.startswith("number."):
                    continue
                fname = str(e.get("friendly_name", "")).strip()
                unit = str(e.get("unit") or "").lower().replace("°", "").strip()
                if dm_value_name.match(fname) and unit in {"dm", "gm"}:
                    ok_prof, _ = validate_entity_for_profile("degree_minutes_write", e, validation_profile)
                    if ok_prof:
                        matched["degree_minutes_write"] = eid
                        break

        if "degree_minutes" not in matched and matched.get("degree_minutes_write"):
            matched["degree_minutes"] = matched["degree_minutes_write"]

        if matched.get("exhaust_temp") or matched.get("extract_temp"):
            detected_type = "exhaust" if not matched.get("brine_in") else "ground"
        elif matched.get("evaporator_temp") and not matched.get("brine_in"):
            detected_type = "air_water"

        suggested_model_id = str(model_id or "").strip().lower()
        if not suggested_model_id or suggested_model_id == "custom":
            suggested_model_id = ""
            for e in ranked:
                guess = infer_model_id(f"{e.get('entity_id', '')} {e.get('friendly_name', '')}")
                if guess != "custom":
                    suggested_model_id = guess
                    break

        profile_verified = bool(explicit_profile.get("verified"))
        profile_id = explicit_profile["id"] if profile_verified else "unknown"
        profile_reason = "" if profile_verified else str(explicit_profile.get("reason") or "unknown_connection_type")
        unverified_entities = (
            []
            if profile_verified
            else sorted(k for k in matched if ENTITY_SPECS.get(k, {}).get("profile_scoped", True))
        )

        return {
            "matched_entities": matched,
            "gated_matched_entities": gated_matched,
            "suggested_pump_type": detected_type,
            "detected_connection": detected_connection,
            "detected_series": effective_series,
            "suggested_model_id": suggested_model_id,
            "profile_id": profile_id,
            "profile_verified": profile_verified,
            "profile_reason": profile_reason,
            "unverified_entities": unverified_entities,
            "total_ha_entities": len(entities),
        }

    async def find_inactive_entities(self, config: Dict[str, Any]) -> Dict[str, Any]:
        """Inactive entities the user could enable, for the config-tab banner (v1.9.13).

        Runs the same discovery as /api/discover (same rules, same gate
        conditions as the UI field list) with include_gated=True, then
        compares against the stored mappings. Three states are told apart:

        - "available": discovery found a candidate, the slot is empty and
          the function is on — the entity can be mapped right now.
        - "unavailable": a candidate exists in HA but its state is
          "unavailable"/"unknown" (or it has no state at all) — it cannot
          be used until it answers in HA again, so the banner tells the
          user to check/enable it in HA instead of re-mapping here.
        - "optional": an empty, gate-active slot from OPTIONAL_ENTITY_KEYS
          with no candidate at all — shown muted as a voluntary slot,
          never as an error.

        What is deliberately NOT listed: already-mapped keys; since
        v1.9.22 every gated-off key, with or without a candidate (it
        suggested a second borehole on one-borehole pumps and house CO2 /
        humidity sensors without ventilation; S4 fields with one climate
        system are normal to lack); gate-active keys outside OPTIONAL_ENTITY_KEYS
        with no candidate (a missing core sensor is a setup matter, not
        something to "turn on", and the empty field already shows it).

        Limitation (do not guess around it): Home Assistant exposes
        disabled entities only through the entity registry (WebSocket API
        config/entity_registry/list). This client talks REST only
        (/states), and the registry-disabled entities have no state
        object, so they are invisible here and can never appear in the
        banner. What the banner CAN see is an entity that exists in the
        state machine but reports unavailable — that is labelled
        "unavailable", never "disabled", because the two are not the
        same thing. Since v1.9.22 /api/discover adds a count of
        registry-disabled Nibe entities (backend/ha_ws.py) for the
        zero-hit message; the banner still lists only what /states shows.
        """
        prof = config.get("pump_profile") if isinstance(config.get("pump_profile"), dict) else {}
        entities = await self.list_entities()
        result = await self.auto_discover(
            connection_type=str(prof.get("connection_type") or "auto"),
            pump_series=str(prof.get("pump_series") or "auto"),
            model_id=str(prof.get("model_id") or ""),
            climate_systems=prof.get("climate_systems", 1),
            gate_ctx=gate_context_from_config(config),
            include_gated=True,
            entities=entities,
        )
        stored = config.get("entities") if isinstance(config.get("entities"), dict) else {}
        states = {str(e.get("entity_id") or ""): str(e.get("state") or "") for e in entities}
        matched = result.get("matched_entities", {}) or {}
        gated = result.get("gated_matched_entities", {}) or {}
        items: List[Dict[str, Any]] = []
        # v1.9.22: only suggest slots whose function is on for this pump
        # and setup. Gated-off slots (a second borehole with one borehole,
        # CO2/humidity without ventilation) only added noise and pulled in
        # unrelated house sensors.
        for key in sorted(set(matched)):
            if str(stored.get(key) or "").strip():
                continue  # already mapped
            is_gated = False
            eid = str((gated if is_gated else matched)[key])
            state = states.get(eid, "").strip().lower()
            items.append({
                "key": key,
                "entity_id": eid,
                # An entity with no usable state cannot be mapped
                # meaningfully; say so instead of offering it as ready.
                "status": "unavailable" if state in ("unavailable", "unknown", "") else "available",
                "gated": is_gated,
                "requirement": ENTITY_GATE_REQUIREMENTS.get(key, ""),
            })
        gate_ctx = gate_context_from_config(config)
        optional: List[Dict[str, Any]] = []
        for key in sorted(OPTIONAL_ENTITY_KEYS):
            if str(stored.get(key) or "").strip():
                continue
            if key in matched or key in gated:
                continue
            if not entity_key_active(key, gate_ctx):
                continue
            optional.append({"key": key})
        return {
            "items": items,
            "optional": optional,
            "total_ha_entities": len(entities),
        }

    async def _fetch_single_entity(self, eid: str) -> Tuple[str, Optional[Dict[str, Any]], Optional[str]]:
        safe_eid = urllib.parse.quote(eid, safe="._-")
        try:
            state_obj = await self._http("GET", f"/states/{safe_eid}")
            if isinstance(state_obj, dict) and "entity_id" in state_obj:
                return eid, state_obj, None
            return eid, None, "invalid_response"
        except urllib.error.HTTPError as hexc:
            if hexc.code == 404:
                return eid, None, "not_found"
            return eid, None, f"HTTP {hexc.code}"
        except Exception as exc:
            return eid, None, str(exc)

    async def read_telemetry(self, config: Dict[str, Any]) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
        """Read ONLY mapped entities from Home Assistant (avoids downloading thousands of unrelated states)."""
        if not self.is_connected_to_ha:
            return self._generate_demo_telemetry(config), None

        ent_map = config.get("entities", {})
        mapped_eids = sorted({
            str(eid).strip()
            for eid in ent_map.values()
            if isinstance(eid, str) and str(eid).strip()
        })

        by_id: Dict[str, Dict[str, Any]] = {}
        missing_entities: List[str] = []
        conn_errors: List[str] = []

        if mapped_eids:
            now_mono = time.monotonic()
            results = await asyncio.gather(*(self._fetch_single_entity(eid) for eid in mapped_eids))
            for eid, st_obj, err in results:
                if st_obj is not None:
                    by_id[eid] = st_obj
                    self._last_states_cache[eid] = st_obj
                    self._cache_fetched_at[eid] = now_mono
                    st_str = str(st_obj.get("state", "")).strip().lower()
                    if st_str in ("unavailable", "unknown"):
                        missing_entities.append(f"{eid} ({st_str})")
                else:
                    self._last_states_cache.pop(eid, None)
                    self._cache_fetched_at.pop(eid, None)
                    if err == "not_found":
                        missing_entities.append(eid)
                    elif err:
                        conn_errors.append(f"{eid}: {err}")

        # v1.9.21: keep the Smart price adaption guard fresh for the myUplink beta.
        await self.refresh_smart_price_state(config)

        # v1.9.17: check that earlier writes actually reached the pump.
        if self._pending_verify and by_id:
            self.verify_pending_writes(by_id)
        if by_id:
            self.detect_foreign_changes(config, by_id)

        if conn_errors:
            self.last_error = conn_errors[0]
            self._last_read_had_conn_errors = True
            logger.warning("HA telemetry fetch errors: %s", "; ".join(conn_errors[:3]))
        else:
            self.last_error = None
            # P2-2 (v1.9.13): a write backoff (up to 15 min) used to be
            # cleared only by POST /api/config. When HA recovers from a
            # connection failure — this read succeeded after a failed one
            # — a backoff for an entity that is now readable and healthy
            # is stale, so clear it per entity. Entities still
            # missing/unavailable keep their backoff. P3-7 (review):
            # only backoffs that came from a CONNECTION failure are
            # cleared here — a merely successful read does NOT clear
            # backoff for entity-specific write failures (that would
            # defeat the backoff entirely: the next cycle would retry
            # the same failing write at once).
            if self._last_read_had_conn_errors:
                for eid_ok, st_ok in by_id.items():
                    if str(st_ok.get("state", "")).strip().lower() not in ("unavailable", "unknown"):
                        if eid_ok in self._write_backoff_conn_error:
                            self._write_fail_backoff.pop(eid_ok, None)
                            self._write_backoff_conn_error.discard(eid_ok)
            self._last_read_had_conn_errors = False

        mapping_profile = resolve_mapping_profile(config)
        tel: Dict[str, Any] = {
            "_mapping_profile": {
                "id": mapping_profile["id"],
                "verified": bool(mapping_profile["verified"]),
                "reason": str(mapping_profile.get("reason") or ""),
            },
            "_profile_unverified": not bool(mapping_profile["verified"]),
        }
        err_msg = self.last_error or self.last_write_error
        if err_msg:
            tel["_ha_error"] = err_msg
        if missing_entities:
            tel["_missing_entities"] = missing_entities

        unverified_entities: List[str] = []
        unverified_keys: set[str] = set()
        for k, spec in ENTITY_SPECS.items():
            if not spec.get("profile_scoped", True):
                continue
            raw_eid = ent_map.get(k, "")
            eid_s = raw_eid.strip() if isinstance(raw_eid, str) else ""
            if not eid_s:
                continue
            cand_obj = by_id.get(eid_s) or {"entity_id": eid_s}
            if spec.get("write_domains"):
                ok_prof, prof_err = validate_write_target(k, cand_obj, mapping_profile)
            else:
                ok_prof, prof_err = validate_entity_for_profile(k, cand_obj, mapping_profile)
            if not ok_prof:
                unverified_keys.add(k)
                unverified_entities.append(f"{k}={eid_s} ({prof_err})")

        numeric_keys = [
            "outdoor_temp",
            "heat_curve_s1",
            "heat_curve_write_s1",
            "heat_curve_write_s2",
            "heat_curve_write_s3",
            "heat_curve_write_s4",
            "stop_heating_write",
            "stop_additive_write",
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
            "hw_stop_eco",
            "hw_stop_normal",
            "hw_stop_lux",
            "degree_minutes",
            "degree_minutes_write",
            "dm_start_heating",
            "compressor_freq",
            "supply_pump_speed",
            "brine_pump_speed",
            "heater_power",
            "curve_offset_s1",
            "curve_offset_s2",
            "curve_offset_s3",
            "curve_offset_s4",
            "indoor_temp_s1",
            "indoor_temp_s2",
            "indoor_temp_s3",
            "indoor_temp_s4",
            "extra_room_1",
            "extra_room_2",
            "co2_sensor",
            "humidity_sensor",
        ]
        alias_out = {
            "co2_sensor": "co2_ppm",
            "humidity_sensor": "humidity_rh",
            "curve_offset_s1": "current_offset_s1",
            "curve_offset_s2": "current_offset_s2",
            "curve_offset_s3": "current_offset_s3",
            "curve_offset_s4": "current_offset_s4",
            "stop_heating_write": "stop_heating_outdoor_c",
            "stop_additive_write": "stop_additive_outdoor_c",
            "heat_curve_write_s2": "heat_curve_s2",
            "heat_curve_write_s3": "heat_curve_s3",
            "heat_curve_write_s4": "heat_curve_s4",
        }

        misconfigured_entities: List[str] = []
        dm_eid = str(ent_map.get("degree_minutes", "") or "").strip()
        for k in numeric_keys:
            eid = ent_map.get(k, "")
            if k in unverified_keys:
                if k == "heat_curve_write_s1":
                    continue
                if k == "degree_minutes":
                    tel["degree_minutes"] = None
                    tel["degree_minutes_is_measured"] = False
                    continue
                if k == "degree_minutes_write":
                    continue
                tel[alias_out.get(k, k)] = None
                continue
            if k == "heat_curve_write_s1":
                if tel.get("heat_curve_s1") is None and eid and eid in by_id:
                    v_hc, err_hc = validate_runtime_entity_value(k, by_id[eid], _parse_float(by_id[eid].get("state")))
                    if err_hc:
                        misconfigured_entities.append(f"{k}={eid} ({err_hc})")
                    else:
                        tel["heat_curve_s1"] = v_hc
                continue
            if k == "degree_minutes":
                raw_dm = by_id[eid].get("state") if eid and eid in by_id else None
                dm_val = _parse_float(raw_dm)
                if eid and eid in by_id:
                    dm_val, err_dm = validate_runtime_entity_value(k, by_id[eid], dm_val)
                    if err_dm:
                        misconfigured_entities.append(f"{k}={eid} ({err_dm})")
                tel["degree_minutes"] = dm_val
                tel["degree_minutes_is_measured"] = bool(dm_eid.startswith("sensor.") and dm_val is not None)
                continue
            if k == "degree_minutes_write":
                if not dm_eid and tel.get("degree_minutes") is None and eid and eid in by_id:
                    dm_fb, err_dmw = validate_runtime_entity_value(k, by_id[eid], _parse_float(by_id[eid].get("state")))
                    if err_dmw:
                        misconfigured_entities.append(f"{k}={eid} ({err_dmw})")
                    else:
                        tel["degree_minutes"] = dm_fb
                        if dm_fb is not None:
                            tel["degree_minutes_is_measured"] = False
                continue
            out_key = alias_out.get(k, k)
            raw_val = by_id[eid].get("state") if eid and eid in by_id else None
            if out_key in _TEMPERATURE_TELEMETRY_KEYS:
                parsed_v = validate_temperature(raw_val)
            else:
                parsed_v = _parse_float(raw_val)
            if k == "heater_power" and parsed_v is not None and eid and eid in by_id:
                # P3-18 (v1.9.13): same W->kW conversion as house/pump
                # power (_read_power_kw below). A sensor reporting W used
                # to be read as thousands of "kW", corrupting heater
                # hours and the measured heater energy.
                unit_hp = str((by_id[eid].get("attributes") or {}).get("unit_of_measurement", "")).strip().lower()
                if unit_hp == "w" or (unit_hp != "kw" and abs(parsed_v) > 60.0):
                    parsed_v = round(parsed_v / 1000.0, 2)
            if eid and eid in by_id:
                parsed_v, err_v = validate_runtime_entity_value(k, by_id[eid], parsed_v)
                if err_v:
                    misconfigured_entities.append(f"{k}={eid} ({err_v})")
            tel[out_key] = parsed_v

        # Stale Sensor Watchdog: detect frozen/dead battery sensors via HA `last_updated`
        stale_max_min = float(config.get("safety", {}).get("stale_sensor_max_min", 150.0))
        stale_max_sec = max(15.0, stale_max_min) * 60.0
        now_utc = datetime.now(timezone.utc)
        stale_entities: List[str] = []
        for skey in ("indoor_temp_s1", "indoor_temp_s2", "indoor_temp_s3", "indoor_temp_s4", "outdoor_temp"):
            eid = ent_map.get(skey, "")
            if not eid:
                continue
            if eid not in by_id or tel.get(skey) is None:
                stale_entities.append(f"{eid} (saknas eller ogiltig)")
                if skey.startswith("indoor_temp_"):
                    tel[skey] = None
                continue
            if eid in by_id and tel.get(skey) is not None:
                lu_raw = str(by_id[eid].get("last_updated") or by_id[eid].get("last_changed") or "").strip()
                if lu_raw:
                    try:
                        ts_dt = datetime.fromisoformat(lu_raw.replace("Z", "+00:00"))
                        if ts_dt.tzinfo is None:
                            ts_dt = ts_dt.replace(tzinfo=timezone.utc)
                        age_sec = (now_utc - ts_dt).total_seconds()
                        if age_sec > stale_max_sec:
                            stale_mins = int(age_sec // 60)
                            stale_entities.append(f"{eid} ({stale_mins} min)")
                            # Reset frozen indoor sensor to None so indoor module falls back to 0.0
                            if skey.startswith("indoor_temp_"):
                                tel[skey] = None
                    except ValueError:
                        pass
        if stale_entities:
            tel["_stale_entities"] = stale_entities

        prio_eid = ent_map.get("priority_mode", "")
        tel["priority_mode"] = (
            by_id[prio_eid]["state"]
            if prio_eid and prio_eid in by_id and "priority_mode" not in unverified_keys
            else "heating"
        )

        def _is_temp_state(st: Optional[Dict[str, Any]]) -> bool:
            if not isinstance(st, dict):
                return False
            attrs = st.get("attributes") or {}
            if str(attrs.get("device_class") or "").strip().lower() == "temperature":
                return True
            unit_l = str(attrs.get("unit_of_measurement") or "").strip().lower()
            return "°" in unit_l or unit_l in {"c", "f", "k"}

        misconfigured_room_guards: List[str] = []
        for zone_idx in (1, 2, 3, 4):
            use_k = f"room_sensor_use_s{zone_idx}"
            fac_k = f"room_sensor_factor_s{zone_idx}"
            use_eid = ent_map.get(use_k, "")
            factor_eid = ent_map.get(fac_k, "")
            use_st = None if use_k in unverified_keys else (by_id.get(use_eid) if use_eid else None)
            factor_st = None if fac_k in unverified_keys else (by_id.get(factor_eid) if factor_eid else None)
            if use_st is not None and _is_temp_state(use_st):
                tel[f"room_sensor_use_s{zone_idx}"] = None
                misconfigured_room_guards.append(use_eid)
            else:
                use_state = use_st.get("state") if use_st is not None else None
                tel[f"room_sensor_use_s{zone_idx}"] = None if use_state is None else str(use_state)
            if factor_st is not None and _is_temp_state(factor_st):
                tel[f"room_sensor_factor_s{zone_idx}"] = None
                if factor_eid not in misconfigured_room_guards:
                    misconfigured_room_guards.append(factor_eid)
            else:
                factor_state = factor_st.get("state") if factor_st is not None else None
                tel[f"room_sensor_factor_s{zone_idx}"] = None if factor_state is None else str(factor_state)
        if misconfigured_room_guards:
            tel["_misconfigured_room_guard_entities"] = misconfigured_room_guards

        def _read_power_kw(ent_key: str, eid: str, non_negative: bool = False) -> Optional[float]:
            if not eid or eid not in by_id:
                return None
            ok_pwr, err_pwr = validate_entity_candidate(ent_key, by_id[eid], strict_semantic=False)
            if not ok_pwr:
                misconfigured_entities.append(f"{ent_key}={eid} ({err_pwr})")
                return None
            raw_pwr = _parse_float(by_id[eid].get("state"))
            if raw_pwr is None:
                return None
            unit_pwr = str((by_id[eid].get("attributes") or {}).get("unit_of_measurement", "")).strip().lower()
            kw = (raw_pwr / 1000.0) if (unit_pwr == "w" or (unit_pwr != "kw" and abs(raw_pwr) > 60.0)) else raw_pwr
            if non_negative:
                kw = max(0.0, kw)
            return round(kw, 2)

        # House total power (Tibber Pulse / HomeWizard P1 / Shelly 3EM) & dedicated heat pump power (Shelly 3EM / S-series EM, 1 or 2 meters)
        tel["house_power_kw"] = _read_power_kw("house_power_sensor", ent_map.get("house_power_sensor", ""), non_negative=False)
        p1_eid = str(ent_map.get("pump_power_sensor", "") or "").strip()
        p2_eid = str(ent_map.get("pump_power_sensor_2", "") or "").strip()
        p1_kw = _read_power_kw("pump_power_sensor", p1_eid, non_negative=True)
        p2_kw = _read_power_kw("pump_power_sensor_2", p2_eid, non_negative=True) if (p2_eid and p2_eid != p1_eid) else None
        tel["pump_power_1_kw"] = p1_kw
        tel["pump_power_2_kw"] = p2_kw
        dual_configured = bool(p1_eid and p2_eid and p1_eid != p2_eid)
        if dual_configured:
            # Fail closed when two pump meters are configured and either is unavailable,
            # so a partial reading is never logged as the heat pump's total power.
            tel["pump_power_kw"] = round(p1_kw + p2_kw, 2) if (p1_kw is not None and p2_kw is not None) else None
        elif p1_kw is not None:
            tel["pump_power_kw"] = p1_kw
        elif p2_kw is not None:
            tel["pump_power_kw"] = p2_kw
        else:
            tel["pump_power_kw"] = None

        # Nibe Alarm status (F-series 45001, S-series 1975/31976, or myUplink binary_sensor.*_alarm)
        alarm_eid = ent_map.get("alarm_number", "")
        raw_alarm = str(by_id[alarm_eid]["state"]).strip() if alarm_eid and alarm_eid in by_id else ""
        alarm_l = raw_alarm.lower()
        alarm_num = _parse_float(raw_alarm)
        tel["alarm_entity"] = alarm_eid
        tel["alarm_unknown"] = False
        tel["alarm_acknowledged"] = False
        tel["alarm_can_acknowledge"] = False
        tel["acknowledged_alarm_code"] = ""
        tel["acknowledged_alarm_text"] = ""
        if alarm_eid and "alarm_number" in unverified_keys:
            tel["alarm_active"] = False
            tel["alarm_unknown"] = True
            tel["alarm_code"] = None
            tel["alarm_text"] = "Larmstatus overifierad"
        elif alarm_eid and (alarm_eid not in by_id or alarm_l in ("", "unknown", "unavailable", "null")):
            tel["alarm_active"] = False
            tel["alarm_unknown"] = True
            tel["alarm_code"] = None
            tel["alarm_text"] = "Larmstatus okänd"
        elif alarm_eid and alarm_eid in by_id and not validate_entity_candidate("alarm_number", by_id[alarm_eid], strict_semantic=False)[0]:
            _, alarm_err = validate_entity_candidate("alarm_number", by_id[alarm_eid], strict_semantic=False)
            misconfigured_entities.append(f"alarm_number={alarm_eid} ({alarm_err})")
            tel["alarm_active"] = False
            tel["alarm_unknown"] = True
            tel["alarm_code"] = None
            tel["alarm_text"] = "Larmstatus ogiltig"
        elif not alarm_eid or alarm_l in ("none", "0", "0.0", "no alarm", "ok", "off", "false", "inget larm", "normal", "inactive"):
            tel["alarm_active"] = False
            tel["alarm_code"] = 0
            tel["alarm_text"] = ""
        elif alarm_l in ("on", "true", "problem", "active"):
            tel["alarm_active"] = True
            tel["alarm_code"] = raw_alarm
            tel["alarm_text"] = "Aktivt larm"
        elif alarm_num is not None:
            tel["alarm_active"] = abs(alarm_num) > 0.0
            tel["alarm_code"] = int(round(alarm_num))
            tel["alarm_text"] = f"Larmkod {int(round(alarm_num))}" if tel["alarm_active"] else ""
        else:
            tel["alarm_active"] = True
            tel["alarm_code"] = raw_alarm
            tel["alarm_text"] = raw_alarm

        self._classify_alarm(tel, ent_map, by_id, unverified_keys)
        tel["pump_operating_mode"] = self._pump_operating_mode(ent_map, by_id, unverified_keys)

        if tel["alarm_active"]:
            cur_code_l = str(tel.get("alarm_code") if tel.get("alarm_code") is not None else "").strip().lower()
            cur_text_l = str(tel.get("alarm_text") or "").strip().lower()
            can_ack = (
                not str(alarm_eid).startswith("binary_sensor.")
                and bool(cur_code_l)
                and cur_code_l not in NON_ACKABLE_ALARM_CODES
            )
            if can_ack:
                ack_codes = {
                    str(x).strip().lower()
                    for x in (config.get("safety", {}).get("acknowledged_alarm_codes") or [])
                    if str(x).strip()
                }
                if cur_code_l in ack_codes or (cur_text_l and cur_text_l in ack_codes):
                    tel["alarm_acknowledged"] = True
                    tel["acknowledged_alarm_code"] = str(tel.get("alarm_code") or "")
                    tel["acknowledged_alarm_text"] = str(tel.get("alarm_text") or "")
                    tel["alarm_active"] = False
            tel["alarm_can_acknowledge"] = bool(can_ack and not tel["alarm_acknowledged"])

        # Unified compressor running boolean for On/Off (43427: 60=Running) & Inverter (Hz > 5)
        cpr_st_eid = ent_map.get("compressor_state", "")
        raw_cpr_st = (
            str(by_id[cpr_st_eid]["state"]).strip().lower()
            if cpr_st_eid and cpr_st_eid in by_id and "compressor_state" not in unverified_keys
            else ""
        )
        cpr_hz_val = float(tel.get("compressor_freq") or 0.0)
        if raw_cpr_st and raw_cpr_st not in ("unknown", "unavailable", "none", "null"):
            num_st = _parse_float(raw_cpr_st)
            is_run = (
                (num_st is not None and num_st in (1.0, 40.0, 60.0))
                or any(w in raw_cpr_st for w in ("run", "on", "active", "start", "igång", "till"))
            )
            tel["compressor_running"] = is_run
            tel["compressor_state_text"] = by_id[cpr_st_eid]["state"]
        elif cpr_hz_val > 5.0:
            tel["compressor_running"] = True
            tel["compressor_state_text"] = "running"
        else:
            prio_l = str(tel["priority_mode"]).lower()
            tel["compressor_running"] = prio_l not in ("off", "standby", "10", "från", "idle")
            tel["compressor_state_text"] = "running" if tel["compressor_running"] else "stopped"

        away_eid = ent_map.get("away_mode_entity", "")
        tel["away_mode"] = (
            str(by_id[away_eid]["state"]).lower() in ("on", "true", "away", "not_home")
            if away_eid and away_eid in by_id
            else False
        )

        if misconfigured_entities:
            tel["_misconfigured_entities"] = misconfigured_entities
        if unverified_entities:
            tel["_unverified_entities"] = unverified_entities
        if unverified_keys:
            tel["_unverified_entity_keys"] = sorted(unverified_keys)

        raw_extras: Dict[str, Any] = {}
        p_eid = ent_map.get("price_sensor", "")
        if p_eid and p_eid in by_id:
            raw_extras["price_state"] = by_id[p_eid]
        w_eid = ent_map.get("weather_entity", "")
        if w_eid and w_eid in by_id:
            raw_extras["weather_state"] = by_id[w_eid]

        return tel, raw_extras

    def _cached_float(self, entity_id: str) -> Optional[float]:
        st = self._last_states_cache.get(entity_id)
        if not st:
            return None
        return _parse_float(st.get("state"))

    def _cached_state_str(self, entity_id: str) -> Optional[str]:
        st = self._last_states_cache.get(entity_id)
        if not st or st.get("state") is None:
            return None
        return str(st.get("state")).strip()

    async def apply_controls(self, config: Dict[str, Any], evaluation: Dict[str, Any]) -> List[Dict[str, str]]:
        """Write calculated control targets to Home Assistant ONLY when values actually change (State-Diff Guard)."""
        # P1-2 (v1.9.13): reset the partial-cycle flag; the HA-connected
        # path below sets it again when a write fails or is skipped.
        self.last_apply_any_failed = False
        actions: List[Dict[str, str]] = []
        op_mode = config.get("operation_mode", "simulation")
        # Hard server-side lock: NEVER write to Home Assistant outside Active Control or when external controller is active
        if op_mode != "active" or bool(config.get("safety", {}).get("external_controller_active", False)):
            return actions
        mapping_profile = resolve_mapping_profile(config)
        if not mapping_profile.get("verified"):
            logger.warning("Writes blocked: connection profile is unknown or unverified (%s)", mapping_profile.get("reason"))
            return actions
        ent = config.get("entities", {})
        comb = evaluation.get("combined", {})
        hw = evaluation.get("hotwater", {})
        fan = evaluation.get("fan", {})

        auto_heat = bool(comb.get("auto_heating_enabled", False))
        target_s1 = comb.get("offset_s1")
        target_s2 = comb.get("offset_s2")
        target_s3 = comb.get("offset_s3")
        target_s4 = comb.get("offset_s4")
        dm_override = comb.get("dm_override")

        if op_mode != "active":
            return actions

        if not self.is_connected_to_ha:
            blocked_zones = {int(z) for z in (comb.get("curve_blocked_zones") or [])}
            if auto_heat and 1 not in blocked_zones and target_s1 is not None and abs(self._sim_offset_s1 - float(target_s1)) >= 0.05:
                self._sim_offset_s1 = float(target_s1)
                actions.append({"target": "curve_offset_s1", "value": str(target_s1)})
            if auto_heat and 2 not in blocked_zones and target_s2 is not None and abs(self._sim_offset_s2 - float(target_s2)) >= 0.05:
                self._sim_offset_s2 = float(target_s2)
                actions.append({"target": "curve_offset_s2", "value": str(target_s2)})
            if auto_heat and 3 not in blocked_zones and target_s3 is not None and abs(self._sim_offset_s3 - float(target_s3)) >= 0.05:
                self._sim_offset_s3 = float(target_s3)
                actions.append({"target": "curve_offset_s3", "value": str(target_s3)})
            if auto_heat and 4 not in blocked_zones and target_s4 is not None and abs(self._sim_offset_s4 - float(target_s4)) >= 0.05:
                self._sim_offset_s4 = float(target_s4)
                actions.append({"target": "curve_offset_s4", "value": str(target_s4)})
            if dm_override is not None and abs(self._sim_dm - float(dm_override)) >= 0.5:
                self._sim_dm = float(dm_override)
                actions.append({"target": "degree_minutes", "value": str(dm_override)})
            if hw.get("enabled"):
                self._sim_hw_mode = hw.get("demand_mode", "normal")
                self._sim_temp_lux = bool(hw.get("trigger_temp_lux", False))
            if fan.get("enabled") and fan.get("applicable"):
                self._sim_fan = fan.get("target_speed", "normal")
            return actions

        now_mono = time.monotonic()
        any_failed = False
        any_skipped = False

        async def _try_write(eid: str, value_desc: str, coro_fn, record_action: bool = True, *, entity_key: Optional[str] = None) -> bool:
            nonlocal any_failed, any_skipped
            backoff = self._write_fail_backoff.get(eid)
            if backoff and now_mono < backoff[0]:
                # P1-2 (v1.9.13): a backoff-skipped write is also an
                # incomplete cycle — it must count as failed so the
                # cycle is retried and _last_write_ts is withheld.
                any_skipped = True
                return False
            new_num = _parse_float(value_desc)
            is_myuplink_beta = resolve_mapping_profile(config).get("control_beta") == "myuplink"
            if is_myuplink_beta:
                sp = self.smart_price_adaption_on()
                if sp:
                    msg = f"myUplink-beta: Smart prisanpassning är på ({sp}). Stäng av den i pumpen eller myUplink, annars styr två system."
                    if self.last_write_error != msg:
                        logger.warning(msg)
                    self.last_write_error = msg
                    return False
            cap_reason = self.daily_cap_block_reason(eid, entity_key, new_num, config)
            if cap_reason:
                caps = self._caps_today()
                if eid not in caps["logged"]:
                    caps["logged"].add(eid)
                    logger.warning("Skrivning stoppad av dygnstak: %s", cap_reason)
                    self.last_write_error = f"Dygnstak: {cap_reason}"
                return False
            prev_num = self._cached_float(eid)
            token = _WRITE_CTX.set((entity_key, config)) if entity_key else None
            try:
                changed = bool(await coro_fn())
                self._write_fail_backoff.pop(eid, None)
                self._write_backoff_conn_error.discard(eid)
                if changed:
                    self._record_daily_write(eid, entity_key, prev_num, self._cached_float(eid))
                    self._queue_verify(eid, entity_key, MYUPLINK_BETA_VERIFY_GIVE_UP_SEC if is_myuplink_beta else None)
                    cached = (self._last_states_cache.get(eid) or {}).get("state")
                    if cached is not None:
                        self._known_values[eid] = str(cached)
                if changed and record_action:
                    actions.append({"target": eid, "value": value_desc})
                return changed
            except Exception as exc:
                any_failed = True
                prev_cnt = backoff[1] if backoff else 0
                fail_count = prev_cnt + 1
                delay = min(900.0, 120.0 * (2 ** (fail_count - 1)))
                err_str = str(exc)
                self._write_fail_backoff[eid] = (now_mono + delay, fail_count, err_str)
                # P3-7 (review): remember whether this backoff came from
                # a connection failure, so read-recovery clears only
                # those (see the P2-2 block in read_telemetry).
                if _is_connection_write_error(exc):
                    self._write_backoff_conn_error.add(eid)
                else:
                    self._write_backoff_conn_error.discard(eid)
                self.last_write_error = f"Write failed ({eid} = {value_desc}): {err_str}"
                hint = ""
                if "500" in err_str or "403" in err_str:
                    hint = " [Hint: check HA Core log, entity min/max, NibeGW write port, or myUplink Premium Manage]"
                logger.error(
                    "Failed writing %s = %s to Home Assistant: %s (retrying in %ds)%s",
                    eid,
                    value_desc,
                    err_str,
                    int(delay),
                    hint,
                )
                return False
            finally:
                if token is not None:
                    _WRITE_CTX.reset(token)

        # 1-4. Curve offsets S1..S4 — ONLY written if whitelisted & smart heating modulation is ON!
        if auto_heat:
            blocked_zones = {int(z) for z in (comb.get("curve_blocked_zones") or [])}
            for sys_idx, t_val in ((1, target_s1), (2, target_s2), (3, target_s3), (4, target_s4)):
                if sys_idx in blocked_zones:
                    continue
                e_key = f"curve_offset_s{sys_idx}"
                eid = ent.get(e_key, "")
                if t_val is not None and SafetyValidator.entity_target_allowed(
                    e_key, eid, config=config, entity_obj=self._last_states_cache.get(eid)
                ):
                    await _try_write(
                        eid,
                        str(t_val),
                        lambda target=eid, val=float(t_val): self._set_number_if_changed(target, val),
                        entity_key=e_key,
                    )

        # 3. Degree minutes brake/reset
        dm_eid = ent.get("degree_minutes_write", "")
        if dm_override is not None and SafetyValidator.entity_target_allowed(
            "degree_minutes_write", dm_eid, config=config, entity_obj=self._last_states_cache.get(dm_eid)
        ):
            await _try_write(
                dm_eid,
                str(dm_override),
                lambda target=dm_eid, val=float(dm_override): self._set_number_if_changed(target, val, tol=0.5),
                entity_key="degree_minutes_write",
            )

        # 4. Hot water temporary luxury, period block (47134) & demand mode (47041)
        if hw.get("enabled"):
            hw_period_eid = ent.get("hotwater_period", "")
            period_ok = SafetyValidator.entity_target_allowed(
                "hotwater_period", hw_period_eid, config=config, entity_obj=self._last_states_cache.get(hw_period_eid)
            )
            if hw.get("block_hw") and period_ok:
                await _try_write(
                    hw_period_eid,
                    "0.0",
                    lambda target=hw_period_eid: self._set_number_if_changed(target, 0.0),
                    entity_key="hotwater_period",
                )
                if hw_period_eid not in self._write_fail_backoff:
                    self._hw_period_forced_off = True
            elif period_ok and hw.get("strategy") == "vv_ai":
                await _try_write(
                    hw_period_eid,
                    "20.0",
                    lambda target=hw_period_eid: self._set_number_if_changed(target, 20.0),
                    entity_key="hotwater_period",
                )
                if hw_period_eid not in self._write_fail_backoff:
                    self._hw_period_forced_off = False
            elif period_ok and self._hw_period_forced_off:
                snap = config.get("pump_backup_snapshot") or {}
                try:
                    restore_period = float(snap.get("hotwater_period"))
                except (TypeError, ValueError):
                    restore_period = 20.0
                if restore_period <= 0:
                    restore_period = 20.0
                await _try_write(
                    hw_period_eid,
                    str(restore_period),
                    lambda target=hw_period_eid, val=restore_period: self._set_number_if_changed(target, val),
                    entity_key="hotwater_period",
                )
                if hw_period_eid not in self._write_fail_backoff:
                    self._hw_period_forced_off = False
            lux_eid = ent.get("hotwater_temp_lux", "")
            if SafetyValidator.entity_target_allowed(
                "hotwater_temp_lux", lux_eid, config=config, entity_obj=self._last_states_cache.get(lux_eid)
            ):
                want_lux = bool(hw.get("trigger_temp_lux", False))

                async def _write_lux(target=lux_eid, want=want_lux) -> bool:
                    if target.startswith("number."):
                        return await self._set_number_if_changed(target, 4.0 if want else 0.0)
                    if target.startswith("select."):
                        return await self._select_option_fuzzy_if_changed(
                            target, "one_time" if want else "off"
                        )
                    if want or target.startswith("switch.") or target.startswith("input_boolean."):
                        return await self._trigger_entity_if_changed(target, want)
                    return False

                await _try_write(lux_eid, "startHW=4" if want_lux else "off", _write_lux, record_action=want_lux, entity_key="hotwater_temp_lux")
            demand_mode = str(hw.get("demand_mode", "normal"))
            if demand_mode == "blocked" and not period_ok:
                demand_mode = "economy"
            hw_mode_eid = ent.get("hotwater_demand_mode", "")
            if demand_mode != "blocked" and SafetyValidator.entity_target_allowed(
                "hotwater_demand_mode", hw_mode_eid, config=config, entity_obj=self._last_states_cache.get(hw_mode_eid)
            ):
                await _try_write(
                    hw_mode_eid,
                    demand_mode,
                    lambda target=hw_mode_eid, mode=demand_mode: self._select_option_fuzzy_if_changed(target, mode),
                    entity_key="hotwater_demand_mode",
                )

        # 5. Ventilation fan speed
        fan_eid = ent.get("fan_speed_mode", "")
        if fan.get("applicable") and fan.get("enabled") and SafetyValidator.entity_target_allowed(
            "fan_speed_mode", fan_eid, config=config, entity_obj=self._last_states_cache.get(fan_eid)
        ):
            target_spd = str(fan.get("target_speed", "normal"))
            if fan_eid.startswith("number."):
                step_map = {"normal": 0.0, "speed_1": 1.0, "speed_2": 2.0, "speed_3": 3.0, "speed_4": 4.0}
                step_val = step_map.get(target_spd)
                if step_val is not None:
                    # P2-10 (v1.9.13): record the ACTUAL clamped step.
                    # "normal" (0.0) on a 1..4 entity used to be logged
                    # as "0.0" while the pump really got speed 1.
                    written_val: List[float] = []

                    async def _write_fan_num(target=fan_eid, val=step_val) -> bool:
                        st = await self._ensure_entity_cached(target)
                        if self.is_connected_to_ha and st is None:
                            return False
                        attrs = (st or {}).get("attributes") or {}
                        min_v = _parse_float(attrs.get("min"))
                        max_v = _parse_float(attrs.get("max"))
                        # P2 (v1.9.7): a discrete-step fan entity with min > 0
                        # (e.g. speeds 1..4, no 0/off step) is legitimate. Reject
                        # only unverifiable ranges (missing/negative/inverted
                        # bounds, or max above the 0..4 step scale); clamp the
                        # wanted step into [min, max] instead of skipping the
                        # write entirely (_set_number_if_changed clamps too).
                        if min_v is None or max_v is None or min_v < 0.0 or min_v > max_v or max_v > 4.0:
                            logger.warning(
                                "Skipping write to fan %s: unverified discrete step range (min=%r, max=%r)",
                                target,
                                attrs.get("min"),
                                attrs.get("max"),
                            )
                            return False
                        clamped = min(max(val, min_v), max_v)
                        written_val.append(clamped)
                        return await self._set_number_if_changed(target, clamped, tol=0.2)

                    await _try_write(fan_eid, str(step_val), _write_fan_num, entity_key="fan_speed_mode")
                    if written_val and written_val[0] != step_val:
                        for act in reversed(actions):
                            if act.get("target") == fan_eid:
                                act["value"] = str(written_val[0])
                                break
                        logger.info(
                            "Fan %s: requested step %s clamped to %s (entity min/max)",
                            fan_eid,
                            step_val,
                            written_val[0],
                        )
            else:
                await _try_write(
                    fan_eid,
                    target_spd,
                    lambda target=fan_eid, spd=target_spd: self._select_option_fuzzy_if_changed(target, spd),
                    entity_key="fan_speed_mode",
                )

        # 6. v1.9.22: summer mode is removed and Allow heating (47371) is
        # never turned OFF by the automation. Only a one-time restore: an
        # older version with summer mode ON may have left it OFF, so turn
        # it back ON once (config.allow_heating_restore_pending, set by
        # the config migration) and report it so main can clear the flag.
        self.allow_heating_restored = False
        allow_eid = ent.get("allow_heating_switch") or ""
        if config.get("allow_heating_restore_pending") and not any_failed and not any_skipped and SafetyValidator.entity_target_allowed(
            "allow_heating_switch", allow_eid, config=config, entity_obj=self._last_states_cache.get(allow_eid)
        ):
            if allow_eid.startswith("select."):
                await _try_write(
                    allow_eid,
                    "auto",
                    lambda target=allow_eid: self._select_option_fuzzy_if_changed(target, "auto"),
                    entity_key="allow_heating_switch",
                )
            else:
                await _try_write(
                    allow_eid,
                    "on",
                    lambda target=allow_eid: self._trigger_entity_if_changed(target, True),
                    entity_key="allow_heating_switch",
                )
            # Done when the write went through or the switch was already ON.
            self.allow_heating_restored = not any_failed and not any_skipped

        # 7. Virtual RMU-40 room sensor mirror S1..S4 (optional; skipped for cloud-only myUplink & S-series)
        rmu_res = evaluation.get("rmu40", {})
        if rmu_res.get("enabled") and model_supports_rmu40(config.get("pump_profile", {})):
            rmu_cfg = config.get("rmu40", {})
            if rmu_res.get("mode") == "nibegw_udp":
                host = str(rmu_cfg.get("nibegw_host") or "").strip()
                if host:
                    default_ports = {1: 9999, 2: 10000, 3: 10001, 4: 10002}
                    for sys_idx in (1, 2, 3, 4):
                        t_rmu = rmu_res.get(f"s{sys_idx}_temp")
                        if rmu_res.get(f"s{sys_idx}_enabled") and t_rmu is not None:
                            raw_port = rmu_cfg.get(f"udp_port_s{sys_idx}", default_ports[sys_idx])
                            self._send_rmu40_nibegw_udp(host, raw_port, t_rmu)
            else:
                for sys_idx in (1, 2, 3, 4):
                    e_key = f"rmu40_sensor_s{sys_idx}"
                    eid = ent.get(e_key, "")
                    t_rmu = rmu_res.get(f"s{sys_idx}_temp")
                    if (
                        rmu_res.get(f"s{sys_idx}_enabled")
                        and t_rmu is not None
                        and SafetyValidator.entity_target_allowed(
                            e_key, eid, config=config, entity_obj=self._last_states_cache.get(eid)
                        )
                    ):
                        v_rmu = round(float(t_rmu), 1)
                        await _try_write(
                            eid,
                            str(v_rmu),
                            lambda target=eid, val=v_rmu: self._set_number_if_changed(target, val, tol=0.1),
                            entity_key=e_key,
                        )

        if not any_failed and not self._write_fail_backoff:
            self.last_write_error = None

        # P1-2 (v1.9.13): report partial cycles to main.py so it can
        # withhold _last_write_ts and retry next cycle despite the
        # write interval. Reset at the start of the next call via the
        # assignment below (this line runs on every HA-connected path).
        self.last_apply_any_failed = bool(any_failed or any_skipped)

        return actions

    async def capture_pump_backup_snapshot(self, config: Dict[str, Any]) -> Dict[str, Any]:
        """Capture the heat pump's current baseline settings so NibePilot can restore them later."""
        ent = config.get("entities", {})
        ps = config.get("pump_settings", {})
        systems = max(1, min(4, int(config.get("pump_profile", {}).get("climate_systems", 1))))
        now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")

        if not self.is_connected_to_ha:
            snap: Dict[str, Any] = {
                "captured_at": now_iso,
                "source": "simulator",
                "heat_curve_s1": float(ps.get("heat_curve_s1", 7.0)),
                "base_offset_s1": float(self._sim_offset_s1),
                "hotwater_demand_mode": str(self._sim_hw_mode or "normal"),
                "hotwater_period": 20.0,
                "allow_heating": "on",
                "stop_heating_outdoor_c": float(ps.get("stop_heating_outdoor_c", 17.0)),
                "stop_additive_outdoor_c": float(ps.get("stop_additive_outdoor_c", 5.0)),
            }
            if systems >= 2:
                snap["base_offset_s2"] = float(self._sim_offset_s2)
            _record_snapshot_profile(snap, config)
            return snap

        keys_to_read = backup_read_plan(config)

        eids_needed = sorted({str(ent.get(ek) or "").strip() for _, ek, _ in keys_to_read if str(ent.get(ek) or "").strip()})
        fetched: Dict[str, Dict[str, Any]] = {}
        if eids_needed:
            results = await asyncio.gather(*(self._fetch_single_entity(eid) for eid in eids_needed))
            for eid, st_obj, _err in results:
                if st_obj is not None:
                    fetched[eid] = st_obj

        snap = {"captured_at": now_iso, "source": "home_assistant"}
        _record_snapshot_profile(snap, config)
        for snap_key, ent_key, kind in keys_to_read:
            eid = str(ent.get(ent_key) or "").strip()
            if not eid or eid not in fetched:
                continue
            raw_state = fetched[eid].get("state")
            if raw_state is None or str(raw_state).strip().lower() in ("", "unknown", "unavailable", "none"):
                continue
            if kind == "float":
                val = _parse_float(raw_state)
                if val is not None:
                    snap[snap_key] = round(val, 2)
            else:
                snap[snap_key] = str(raw_state).strip()

        logger.info("Captured original pump backup snapshot: %s", snap)
        return snap

    async def restore_safe_defaults(
        self,
        config: Dict[str, Any],
        *,
        require_active: bool = False,
        telemetry: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, str]]:
        """Failsafe restore: return pump to saved original backup snapshot (or safe defaults)."""
        self.restore_failures = []
        # P2 (v1.9.7): when the current profile is unverified but the snapshot
        # records a last verified profile for the same pump, validate/write
        # the restore against that profile — otherwise every target check
        # below would fail closed and the pump would be left changed. The
        # effective config is used for validation only, never persisted.
        if not resolve_mapping_profile(config).get("verified"):
            snapshot_profile = SafetyValidator.restore_snapshot_profile(config)
            if snapshot_profile is not None:
                logger.warning(
                    "Failsafe/backup restore: current profile unverified, "
                    "restoring via last verified snapshot profile '%s'",
                    snapshot_profile.get("id"),
                )
        config = SafetyValidator.restore_effective_config(config)
        block = SafetyValidator.restore_write_block_reason(
            config,
            require_active=require_active,
            telemetry=telemetry,
        )
        if block:
            if self.is_connected_to_ha:
                logger.warning("Failsafe/backup restore blocked by central safety validator: %s", block)
            return []

        actions: List[Dict[str, str]] = []
        ent = config.get("entities", {})
        ps = config.get("pump_settings", {})
        snap = config.get("pump_backup_snapshot") or {}
        systems = max(1, min(4, int(config.get("pump_profile", {}).get("climate_systems", 1))))
        has_backup = bool(backup_value_keys(snap))

        if not self.is_connected_to_ha:
            if has_backup and "base_offset_s1" in snap:
                self._sim_offset_s1 = float(snap["base_offset_s1"])
            elif not has_backup:
                self._sim_offset_s1 = float(ps.get("base_offset_s1", 0.0))
            if has_backup and "base_offset_s2" in snap:
                self._sim_offset_s2 = float(snap["base_offset_s2"])
            elif not has_backup:
                self._sim_offset_s2 = float(ps.get("base_offset_s2", 0.0))
            if has_backup and "hotwater_demand_mode" in snap:
                self._sim_hw_mode = str(snap["hotwater_demand_mode"])
            elif not has_backup:
                self._sim_hw_mode = "normal"
            self._sim_temp_lux = False
            self.restore_failures = []
            return [{"target": "simulator", "value": f"restored_base={self._sim_offset_s1},hw={self._sim_hw_mode}"}]

        self.restore_failures = []

        async def _attempt(target: str, call: Any, *, entity_key: Optional[str] = None) -> bool:
            token = _WRITE_CTX.set((entity_key, config)) if entity_key else None
            try:
                return bool(await call())
            except Exception as exc:
                self.restore_failures.append({"target": target, "error": str(exc)})
                logger.warning("Restore step failed for %s: %s", target, exc)
                return False
            finally:
                if token is not None:
                    _WRITE_CTX.reset(token)

        try:
            for sys_idx in range(1, systems + 1):
                e_key = f"curve_offset_s{sys_idx}"
                snap_key = f"base_offset_s{sys_idx}"
                if has_backup and snap_key not in snap:
                    continue
                base_val = float(snap[snap_key] if snap_key in snap else ps.get(snap_key, 0.0))
                c_eid = ent.get(e_key, "")
                if SafetyValidator.entity_target_allowed(
                    e_key, c_eid, config=config, entity_obj=self._last_states_cache.get(c_eid)
                ):
                    if await _attempt(c_eid, lambda eid=c_eid, val=base_val: self._set_number_if_changed(eid, val), entity_key=e_key):
                        actions.append({"target": c_eid, "value": str(base_val)})

            hw_p_eid = ent.get("hotwater_period", "")
            if (not has_backup or "hotwater_period" in snap) and SafetyValidator.entity_target_allowed(
                "hotwater_period", hw_p_eid, config=config, entity_obj=self._last_states_cache.get(hw_p_eid)
            ):
                period_val = float(snap["hotwater_period"] if "hotwater_period" in snap else 20.0)
                if await _attempt(hw_p_eid, lambda val=period_val, target=hw_p_eid: self._set_number_if_changed(target, val), entity_key="hotwater_period"):
                    actions.append({"target": hw_p_eid, "value": str(period_val)})

            hw_m_eid = ent.get("hotwater_demand_mode", "")
            if (not has_backup or "hotwater_demand_mode" in snap) and SafetyValidator.entity_target_allowed(
                "hotwater_demand_mode", hw_m_eid, config=config, entity_obj=self._last_states_cache.get(hw_m_eid)
            ):
                hw_target = str(snap["hotwater_demand_mode"] if "hotwater_demand_mode" in snap else "normal")
                if await _attempt(hw_m_eid, lambda target=hw_target, eid=hw_m_eid: self._select_option_fuzzy_if_changed(eid, target), entity_key="hotwater_demand_mode"):
                    actions.append({"target": hw_m_eid, "value": hw_target})

            allow_eid = ent.get("allow_heating_switch") or ""
            if (not has_backup or "allow_heating" in snap) and SafetyValidator.entity_target_allowed(
                "allow_heating_switch", allow_eid, config=config, entity_obj=self._last_states_cache.get(allow_eid)
            ):
                if allow_eid.startswith("select."):
                    allow_opt = str(snap["allow_heating"] if "allow_heating" in snap else "auto")
                    if await _attempt(allow_eid, lambda opt=allow_opt: self._select_option_fuzzy_if_changed(allow_eid, opt), entity_key="allow_heating_switch"):
                        actions.append({"target": allow_eid, "value": allow_opt})
                else:
                    allow_raw = str(snap["allow_heating"] if "allow_heating" in snap else "on").strip().lower()
                    allow_bool = allow_raw not in ("off", "false", "0")
                    if await _attempt(allow_eid, lambda turn=allow_bool: self._trigger_entity_if_changed(allow_eid, turn), entity_key="allow_heating_switch"):
                        actions.append({"target": allow_eid, "value": "on" if allow_bool else "off"})

            # Also restore optional pump parameters if they were recorded in the original backup snapshot
            optional_num_restores = [
                ("heat_curve_s1", "heat_curve_write_s1"),
                ("stop_heating_outdoor_c", "stop_heating_write"),
                ("stop_additive_outdoor_c", "stop_additive_write"),
                ("min_supply_s1_c", "min_supply_s1_write"),
                ("max_supply_s1_c", "max_supply_s1_write"),
            ]
            for snap_k, ent_k in optional_num_restores:
                opt_eid = ent.get(ent_k, "")
                if snap_k in snap and SafetyValidator.entity_target_allowed(
                    ent_k, opt_eid, config=config, entity_obj=self._last_states_cache.get(opt_eid)
                ):
                    v = float(snap[snap_k])
                    if await _attempt(ent[ent_k], lambda eid=ent[ent_k], val=v: self._set_number_if_changed(eid, val), entity_key=ent_k):
                        actions.append({"target": ent[ent_k], "value": str(v)})
        except Exception as exc:
            self.restore_failures.append({"target": "restore", "error": str(exc)})
            logger.warning("Failsafe restore_safe_defaults encountered an error: %s", exc)

        if actions:
            logger.info("Failsafe restored safe pump defaults: %s", actions)
        return actions

    MANUAL_LABELS = {
        "heat_curve_write_s1": ("Värmekurva S1", "Heating curve S1", ""),
        "heat_curve_write_s2": ("Värmekurva S2", "Heating curve S2", ""),
        "heat_curve_write_s3": ("Värmekurva S3", "Heating curve S3", ""),
        "heat_curve_write_s4": ("Värmekurva S4", "Heating curve S4", ""),
        "stop_heating_write": ("Stopp värme", "Stop heating", " °C"),
        "stop_additive_write": ("Stopp tillsats", "Stop additional heat", " °C"),
        "min_supply_s1_write": ("Min framledning S1", "Min supply S1", " °C"),
        "max_supply_s1_write": ("Max framledning S1", "Max supply S1", " °C"),
    }

    async def apply_manual_pump_setting(
        self,
        config: Dict[str, Any],
        entity_key: str,
        value: Any,
        telemetry: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """v1.9.18: one pump setting changed by the person, after confirming.

        F-series via NibeGW only. Same safety as automation (entity check,
        entity range, never clamped, read-back verification), plus a
        limit on how far one change may go. Returns ok, from, to and a
        bilingual message for the log and the UI.
        """
        def fail(sv: str, en: str) -> Dict[str, Any]:
            return {"ok": False, "message_sv": sv, "message_en": en}

        if entity_key not in MANUAL_WRITE_KEYS:
            return fail("Den inställningen kan inte ändras från NibePilot.", "That setting cannot be changed from NibePilot.")
        ok_p, why_p = manual_write_profile_ok(resolve_mapping_profile(config))
        if not ok_p:
            return fail(f"Ändringen gjordes inte: {why_p}.", "Not changed: manual changes are only available on F-series via NibeGW.")
        block = SafetyValidator.manual_write_block_reason(config, telemetry)
        if block:
            return fail(f"Ändringen gjordes inte: {block}.", f"Not changed: {block}.")
        if not self.is_connected_to_ha:
            return fail("Ändringen gjordes inte: ingen anslutning till Home Assistant.", "Not changed: no connection to Home Assistant.")
        eid = str((config.get("entities") or {}).get(entity_key) or "").strip()
        if not eid:
            return fail("Ändringen gjordes inte: entiteten är inte kopplad.", "Not changed: the entity is not mapped.")
        try:
            new_v = float(value)
        except (TypeError, ValueError):
            return fail("Ogiltigt värde.", "Invalid value.")
        if not math.isfinite(new_v):
            return fail("Ogiltigt värde.", "Invalid value.")
        await self._ensure_entity_cached(eid)
        cur = self._cached_float(eid)
        if cur is None:
            return fail("Ändringen gjordes inte: pumpens nuvarande värde kunde inte läsas.", "Not changed: the pump's current value could not be read.")
        max_delta = MANUAL_WRITE_MAX_DELTA[entity_key]
        if abs(new_v - cur) > max_delta + 1e-9:
            return fail(
                f"Ändringen gjordes inte: högst {max_delta:g} åt gången (nu {cur:g}).",
                f"Not changed: at most {max_delta:g} per change (now {cur:g}).",
            )
        label_sv, label_en, unit = self.MANUAL_LABELS.get(entity_key, (entity_key, entity_key, ""))
        token = _WRITE_CTX.set((entity_key, config))
        try:
            with manual_write_scope():
                if not SafetyValidator.entity_target_allowed(entity_key, eid, config=config, entity_obj=self._last_states_cache.get(eid)):
                    return fail("Ändringen gjordes inte: entiteten klarade inte säkerhetskontrollen.", "Not changed: the entity failed the safety check.")
                prev_err = self.last_error
                changed = await self._set_number_if_changed(eid, new_v)
        except Exception as exc:
            return fail(f"Skrivningen misslyckades: {exc}", f"The write failed: {exc}")
        finally:
            _WRITE_CTX.reset(token)
        if not changed:
            if self.last_error and self.last_error != prev_err:
                return fail(self.last_error, self.last_error)
            return {"ok": True, "changed": False, "from": cur, "to": cur,
                    "message_sv": f"{label_sv} är redan {cur:g}{unit}.", "message_en": f"{label_en} is already {cur:g}{unit}."}
        written = self._cached_float(eid)
        self._record_daily_write(eid, entity_key, cur, written)
        self._queue_verify(eid, entity_key)
        return {
            "ok": True, "changed": True, "from": cur, "to": written, "entity_id": eid,
            "message_sv": f"Du ändrade {label_sv} från {cur:g} till {written:g}{unit} i NibePilot. Pumpens värde kontrolleras om en minut.",
            "message_en": f"You changed {label_en} from {cur:g} to {written:g}{unit} in NibePilot. The pump's value is checked in a minute.",
        }

    async def apply_direct_pump_settings(
        self,
        config: Dict[str, Any],
        changed_ps: Dict[str, Any],
        telemetry: Optional[Dict[str, Any]] = None,
    ) -> List[str]:
        """Write user-initiated direct dial adjustments (curve, offset, stop limits) immediately when in active mode."""
        written: List[str] = []
        ps = config.get("pump_settings", {})
        if "base_offset_s1" in changed_ps:
            self._sim_offset_s1 = float(ps.get("base_offset_s1", 0.0))
        if "base_offset_s2" in changed_ps:
            self._sim_offset_s2 = float(ps.get("base_offset_s2", 0.0))
        if "base_offset_s3" in changed_ps:
            self._sim_offset_s3 = float(ps.get("base_offset_s3", 0.0))
        if "base_offset_s4" in changed_ps:
            self._sim_offset_s4 = float(ps.get("base_offset_s4", 0.0))
        block = SafetyValidator.manual_write_block_reason(config, telemetry)
        if block or not self.is_connected_to_ha:
            if block and self.is_connected_to_ha:
                logger.info("Direct pump write blocked: %s", block)
            return written

        ent = config.get("entities", {})
        direct_map = [
            ("heat_curve_s1", "heat_curve_write_s1"),
            ("heat_curve_s2", "heat_curve_write_s2"),
            ("heat_curve_s3", "heat_curve_write_s3"),
            ("heat_curve_s4", "heat_curve_write_s4"),
            ("base_offset_s1", "curve_offset_s1"),
            ("base_offset_s2", "curve_offset_s2"),
            ("base_offset_s3", "curve_offset_s3"),
            ("base_offset_s4", "curve_offset_s4"),
            ("stop_heating_outdoor_c", "stop_heating_write"),
            ("stop_additive_outdoor_c", "stop_additive_write"),
            ("min_supply_s1_c", "min_supply_s1_write"),
            ("max_supply_s1_c", "max_supply_s1_write"),
        ]
        for ps_key, ent_key in direct_map:
            target_eid = ent.get(ent_key, "")
            if ps_key in changed_ps and SafetyValidator.entity_target_allowed(
                ent_key, target_eid, config=config, entity_obj=self._last_states_cache.get(target_eid)
            ):
                token = _WRITE_CTX.set((ent_key, config))
                try:
                    if await self._set_number_if_changed(ent[ent_key], float(ps[ps_key])):
                        written.append(f"{ps_key}={ps[ps_key]}")
                except Exception as exc:
                    self.last_error = f"Direct write failed ({ent[ent_key]}): {exc}"
                    logger.error("Failed direct write %s -> %s: %s", ps_key, ent[ent_key], exc)
                finally:
                    _WRITE_CTX.reset(token)
        return written

    def _send_rmu40_nibegw_udp(self, host: str, port: Any, temp_c: Any) -> None:
        """Send RMU-40 temperature reading to NibeGW UDP listener (signed 16-bit tenths of °C)."""
        host_clean = str(host or "").strip()
        if isinstance(port, bool) or isinstance(temp_c, bool):
            logger.warning("Invalid RMU-40 UDP port or temperature (%r, %r) — skipping", port, temp_c)
            return
        if isinstance(port, float) and (not math.isfinite(port) or not port.is_integer()):
            logger.warning("Invalid non-integer RMU-40 UDP port (%r) — skipping", port)
            return
        try:
            port_int = int(port)
            temp_val = float(temp_c)
        except (TypeError, ValueError):
            logger.warning("Invalid RMU-40 UDP port or temperature (%r, %r) — skipping", port, temp_c)
            return
        if not host_clean:
            return
        host_ok = False
        try:
            ipaddress.ip_address(host_clean)
            host_ok = True
        except ValueError:
            host_ok = bool(re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,252}$", host_clean))
        if not host_ok or not math.isfinite(temp_val) or not (1 <= port_int <= 65535) or not (-20.0 <= temp_val <= 50.0):
            logger.warning("Invalid RMU-40 UDP target or temperature (%s:%s, %s) — skipping", host_clean, port_int, temp_val)
            return
        try:
            raw_val = int(round(temp_val * 10.0))
            payload = raw_val.to_bytes(2, byteorder="big", signed=True)
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.sendto(payload, (host_clean, port_int))
        except Exception as exc:
            logger.warning("Failed sending RMU-40 UDP frame to %s:%s: %s", host_clean, port_int, exc)

    async def sync_quick_modes_to_ha(
        self,
        config: Dict[str, Any],
        changed_qm: Dict[str, Any],
        telemetry: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Immediately mirror the Bortaläge switch to Home Assistant when in active mode."""
        if SafetyValidator.manual_write_block_reason(config, telemetry) or not self.is_connected_to_ha:
            return
        ent = config.get("entities", {})
        if "away_mode_enabled" in changed_qm and ent.get("away_mode_entity"):
            away_eid = ent["away_mode_entity"]
            if away_eid.startswith(("switch.", "input_boolean.")):
                try:
                    await self._sync_away_mode_switch_if_changed(away_eid, bool(changed_qm["away_mode_enabled"]))
                except Exception as exc:
                    logger.warning("Failed syncing away_mode_entity %s: %s", away_eid, exc)

    async def trigger_manual_hotwater_boost(
        self,
        config: Dict[str, Any],
        telemetry: Optional[Dict[str, Any]] = None,
    ) -> bool:
        block = SafetyValidator.manual_write_block_reason(config, telemetry)
        if block:
            if self.is_connected_to_ha:
                logger.info("Manual hot water boost blocked: %s", block)
                return False
        self._sim_temp_lux = True
        self._sim_hw_boost_until = time.time() + 180.0
        if config.get("operation_mode") == "active" and self.is_connected_to_ha:
            ent = config.get("entities", {})
            lux_eid = ent.get("hotwater_temp_lux", "")
            if not SafetyValidator.entity_target_allowed(
                "hotwater_temp_lux", lux_eid, config=config, entity_obj=self._last_states_cache.get(lux_eid)
            ):
                logger.info("Manual hot water boost blocked: otillåten målentitet")
                return False
            if lux_eid:
                token = _WRITE_CTX.set(("hotwater_temp_lux", config))
                try:
                    if lux_eid.startswith("number."):
                        await self._set_number_if_changed(lux_eid, 4.0)
                    elif lux_eid.startswith("select."):
                        await self._select_option_fuzzy_if_changed(lux_eid, "one_time")
                    else:
                        await self._trigger_entity_if_changed(lux_eid, True, force_button=True)
                except Exception as exc:
                    self.last_error = f"Boost write failed ({lux_eid}): {exc}"
                    logger.error("Manual hotwater boost failed on %s: %s", lux_eid, exc)
                    return False
                finally:
                    _WRITE_CTX.reset(token)
        return True

    async def publish_status_sensors(self, config: Dict[str, Any], evaluation: Dict[str, Any]) -> None:
        """Publish NibePilot status entities back into Home Assistant via Core API ONLY when changed."""
        if not self.is_connected_to_ha or not config.get("ha_publish", {}).get("enabled", True):
            return
        # P3-6 (v1.9.13): only publish when the mapping profile is
        # verified. Previously status sensors were POSTed to HA every
        # cycle even in simulation with an unverified profile. Simulation
        # with a verified profile still publishes (unchanged behaviour);
        # these are status sensors, never pump writes.
        if not resolve_mapping_profile(config).get("verified"):
            logger.debug("Skipping status sensor publish: unverified mapping profile")
            return
        prefix = re.sub(r"[^a-z0-9_]", "_", str(config["ha_publish"].get("entity_prefix", "nibepilot")).lower())
        comb = evaluation.get("combined", {})
        price = evaluation.get("price", {})
        hw = evaluation.get("hotwater", {})

        sensors = [
            (
                f"sensor.{prefix}_status",
                evaluation.get("mode", "simulation"),
                {
                    "friendly_name": "NibePilot Status",
                    "icon": "mdi:heat-pump",
                    "summary_sv": evaluation.get("summary_sv", ""),
                    "summary_en": evaluation.get("summary_en", ""),
                    "heater_guard_active": comb.get("heater_guard_active", False),
                },
            ),
            (
                f"sensor.{prefix}_offset_s1",
                comb.get("offset_s1", 0.0),
                {
                    "friendly_name": "NibePilot Kurvjustering S1",
                    "unit_of_measurement": "K",
                    "icon": "mdi:chart-bell-curve-cumulative",
                    "indoor_component": evaluation.get("indoor", {}).get("offset_s1", 0.0),
                    "weather_component": evaluation.get("weather", {}).get("offset", 0.0),
                    "price_component": price.get("offset", 0.0),
                },
            ),
            (
                f"sensor.{prefix}_hotwater_mode",
                hw.get("demand_mode", "normal"),
                {
                    "friendly_name": "NibePilot Varmvattenläge",
                    "icon": "mdi:water-boiler",
                    "temp_lux": hw.get("trigger_temp_lux", False),
                },
            ),
        ]
        # v1.9.15: publish the price NibePilot actually uses, with its source
        # and the plan, so it shows up in Home Assistant too.
        if price.get("current_price") is not None:
            sensors.append((
                f"sensor.{prefix}_elpris",
                price.get("current_price"),
                {
                    "friendly_name": "NibePilot Elpris",
                    "unit_of_measurement": "SEK/kWh",
                    "icon": "mdi:cash-clock",
                    "level": price.get("level", ""),
                    "source": price.get("source", ""),
                    "avg_price": price.get("avg_price"),
                    "min_price": price.get("min_price"),
                    "max_price": price.get("max_price"),
                },
            ))
        for eid, state_val, attrs in sensors:
            try:
                await self._http("POST", f"/states/{eid}", {"state": str(state_val), "attributes": attrs})
            except Exception as exc:
                logger.debug("Status sensor publish failed for %s: %s", eid, exc)

    async def _ensure_entity_cached(self, entity_id: str, max_age_sec: float = 300.0) -> Optional[Dict[str, Any]]:
        if entity_id in self._last_states_cache:
            fetched_at = self._cache_fetched_at.get(entity_id)
            if fetched_at is None or (time.monotonic() - fetched_at) <= max_age_sec:
                return self._last_states_cache[entity_id]
        if not self.is_connected_to_ha:
            return None
        _, fetched, _ = await self._fetch_single_entity(entity_id)
        if fetched is not None:
            self._last_states_cache[entity_id] = fetched
            self._cache_fetched_at[entity_id] = time.monotonic()
            return fetched
        self._last_states_cache.pop(entity_id, None)
        self._cache_fetched_at.pop(entity_id, None)
        return None

    def _is_entity_unavailable(self, entity_id: str) -> bool:
        st = self._last_states_cache.get(entity_id)
        if not st:
            return False
        return str(st.get("state", "")).strip().lower() in ("unavailable", "unknown")

    async def _set_number_if_changed(self, entity_id: str, value: float, tol: float = 0.05) -> bool:
        domain = entity_id.split(".")[0] if "." in entity_id else ""
        if domain not in ("number", "input_number", "climate") or not math.isfinite(float(value)):
            logger.warning("Skipping write to %s: incompatible numeric domain or value", entity_id)
            return False
        st = await self._ensure_entity_cached(entity_id)
        if self.is_connected_to_ha and st is None:
            logger.warning("Skipping write to %s: entity state could not be fetched from HA", entity_id)
            return False
        if self._is_entity_unavailable(entity_id):
            return False
        ctx = _WRITE_CTX.get()
        if ctx is None:
            logger.warning("Skipping write to %s: missing Nibe write safety context", entity_id)
            return False
        w_key, w_cfg = ctx
        if not SafetyValidator.entity_target_allowed(w_key, entity_id, config=w_cfg, entity_obj=st):
            logger.warning("Skipping write to %s (%s): failed live HA state safety/semantic check", entity_id, w_key)
            return False
        attrs = (self._last_states_cache.get(entity_id) or {}).get("attributes") or {}
        if "min" in attrs and attrs["min"] is not None and _parse_float(attrs["min"]) is None:
            logger.warning("Skipping write to %s: unparseable min attribute (%r)", entity_id, attrs["min"])
            return False
        if "max" in attrs and attrs["max"] is not None and _parse_float(attrs["max"]) is None:
            logger.warning("Skipping write to %s: unparseable max attribute (%r)", entity_id, attrs["max"])
            return False
        min_v = _parse_float(attrs.get("min"))
        max_v = _parse_float(attrs.get("max"))
        if min_v is not None and max_v is not None and min_v > max_v:
            logger.warning("Skipping write to %s: invalid min/max range (%s > %s)", entity_id, min_v, max_v)
            return False
        if "step" in attrs and attrs["step"] is not None:
            step_v = _parse_float(attrs["step"])
            if step_v is None or step_v <= 0:
                logger.warning("Skipping write to %s: invalid step attribute (%r)", entity_id, attrs["step"])
                return False
        else:
            step_v = None
        # v1.9.15: never clamp. A value outside the entity's own range means
        # the wrong entity or a wrong calculation, and clamping turned that
        # into a real write (S735: max supply S1 ended at its 20 °C minimum).
        if (min_v is not None and value < min_v - 1e-9) or (max_v is not None and value > max_v + 1e-9):
            logger.warning(
                "Refusing write to %s (%s): %s is outside the entity range %s..%s",
                entity_id, w_key, value, min_v, max_v,
            )
            self.last_error = f"Skrivning avvisad: {entity_id} = {value} ligger utanför {min_v}..{max_v}"
            return False
        if step_v is not None and step_v > 0:
            base = min_v if min_v is not None else 0.0
            value = base + round((value - base) / step_v) * step_v
            step_str = f"{step_v:.6f}".rstrip("0").rstrip(".")
            decimals = len(step_str.split(".", 1)[1]) if "." in step_str else 0
            value = round(value, min(4, decimals))
            if min_v is not None:
                value = max(min_v, value)
            if max_v is not None:
                value = min(max_v, value)
        cur = self._cached_float(entity_id)
        if cur is not None and abs(cur - value) < tol:
            return False
        service = "set_value" if domain in ("number", "input_number") else "set_temperature"
        payload_key = "value" if service == "set_value" else "temperature"
        await self._http("POST", f"/services/{domain}/{service}", {"entity_id": entity_id, payload_key: value})
        self._last_states_cache.setdefault(entity_id, {"entity_id": entity_id, "attributes": {}})["state"] = str(value)
        self._cache_fetched_at[entity_id] = time.monotonic()
        # Every write of ours (cycle, base-offset dial, failsafe restore)
        # is the new baseline, so it is never mistaken for an outside change.
        self._known_values[entity_id] = str(value)
        logger.info("Wrote %s = %s (was %s)", entity_id, value, cur)
        return True

    async def _sync_away_mode_switch_if_changed(self, entity_id: str, turn_on: bool) -> bool:
        """Mirror NibePilot away mode to a user-owned Home Assistant switch/input_boolean helper."""
        domain = entity_id.split(".", 1)[0] if "." in entity_id else ""
        if domain not in ("switch", "input_boolean"):
            return False
        st = await self._ensure_entity_cached(entity_id)
        if self.is_connected_to_ha and st is None:
            logger.warning("Skipping away helper sync %s: entity state could not be fetched from HA", entity_id)
            return False
        if self._is_entity_unavailable(entity_id):
            return False
        cur_str = (self._cached_state_str(entity_id) or "").lower()
        want_str = "on" if turn_on else "off"
        if cur_str == want_str:
            return False
        svc = "turn_on" if turn_on else "turn_off"
        await self._http("POST", f"/services/{domain}/{svc}", {"entity_id": entity_id})
        self._last_states_cache.setdefault(entity_id, {"entity_id": entity_id, "attributes": {}})["state"] = want_str
        self._cache_fetched_at[entity_id] = time.monotonic()
        logger.info("Synced away helper %s -> %s (was %s)", entity_id, want_str, cur_str)
        return True

    async def _trigger_entity_if_changed(
        self, entity_id: str, turn_on: bool, force_button: bool = False
    ) -> bool:
        st = await self._ensure_entity_cached(entity_id)
        if self.is_connected_to_ha and st is None:
            logger.warning("Skipping write to %s: entity state could not be fetched from HA", entity_id)
            return False
        if self._is_entity_unavailable(entity_id):
            return False
        ctx = _WRITE_CTX.get()
        if ctx is None:
            logger.warning("Skipping write to %s: missing Nibe write safety context", entity_id)
            return False
        w_key, w_cfg = ctx
        if not SafetyValidator.entity_target_allowed(w_key, entity_id, config=w_cfg, entity_obj=st):
            logger.warning("Skipping write to %s (%s): failed live HA state safety/semantic check", entity_id, w_key)
            return False
        domain = entity_id.split(".")[0]
        if domain == "button":
            if turn_on or force_button:
                await self._http("POST", "/services/button/press", {"entity_id": entity_id})
                logger.info("Pressed button %s", entity_id)
                return True
            return False
        if domain in ("switch", "input_boolean"):
            cur_str = (self._cached_state_str(entity_id) or "").lower()
            want_str = "on" if turn_on else "off"
            if cur_str == want_str:
                return False
            svc = "turn_on" if turn_on else "turn_off"
            await self._http("POST", f"/services/{domain}/{svc}", {"entity_id": entity_id})
            self._last_states_cache.setdefault(entity_id, {"entity_id": entity_id, "attributes": {}})["state"] = want_str
            self._cache_fetched_at[entity_id] = time.monotonic()
            logger.info("Switched %s -> %s (was %s)", entity_id, want_str, cur_str)
            return True
        return False

    async def _select_option_fuzzy_if_changed(self, entity_id: str, canonical: str) -> bool:
        st = await self._ensure_entity_cached(entity_id)
        if self.is_connected_to_ha and st is None:
            logger.warning("Skipping write to %s: entity state could not be fetched from HA", entity_id)
            return False
        if self._is_entity_unavailable(entity_id):
            return False
        ctx = _WRITE_CTX.get()
        if ctx is None:
            logger.warning("Skipping write to %s: missing Nibe write safety context", entity_id)
            return False
        w_key, w_cfg = ctx
        if not SafetyValidator.entity_target_allowed(w_key, entity_id, config=w_cfg, entity_obj=st):
            logger.warning("Skipping write to %s (%s): failed live HA state safety/semantic check", entity_id, w_key)
            return False
        domain = entity_id.split(".")[0]
        if domain not in ("select", "input_select"):
            return False
        if not st or not st.get("attributes", {}).get("options"):
            _, fetched, _ = await self._fetch_single_entity(entity_id)
            if fetched:
                st = fetched
                self._last_states_cache[entity_id] = fetched
                self._cache_fetched_at[entity_id] = time.monotonic()
        options = (st or {}).get("attributes", {}).get("options", [])
        synonyms = {
            "off": ["off", "av", "från", "0"],
            "one_time": ["one time", "engångs", "3 timmar", "3 hours", "3h", "3", "4", "on"],
            "economy": ["economy", "ekonomi", "small", "liten", "low", "0"],
            "normal": ["normal", "medium", "medel", "1"],
            "luxury": ["luxury", "lyx", "large", "stor", "high", "2"],
            "speed_1": ["1", "speed 1", "hastighet 1", "low"],
            "speed_3": ["3", "speed 3", "hastighet 3", "medium", "high"],
            "speed_4": ["4", "speed 4", "hastighet 4", "boost", "max"],
            "auto": ["auto", "automatic", "automatik"],
            "hot_water_only": ["hot water only", "endast varmvatten", "hot water", "varmvatten"],
        }
        canon_l = str(canonical).strip().lower()
        raw_candidates = synonyms.get(canon_l)
        if raw_candidates is None:
            for vals in synonyms.values():
                lowered = [str(v).lower() for v in vals]
                if canon_l in lowered:
                    raw_candidates = lowered
                    break
        candidates = [str(c).strip().lower() for c in (raw_candidates or [canon_l]) if str(c).strip()]
        lowered = [(opt, str(opt).strip().lower()) for opt in options]
        chosen = None
        for cand in candidates:
            for opt, opt_l in lowered:
                if opt_l == cand:
                    chosen = opt
                    break
            if chosen:
                break
        if not chosen:
            for cand in candidates:
                if len(cand) <= 2:
                    continue
                pattern = re.compile(r"(?<![0-9a-zåäö])" + re.escape(cand) + r"(?![0-9a-zåäö])")
                for opt, opt_l in lowered:
                    if pattern.search(opt_l):
                        chosen = opt
                        break
                if chosen:
                    break
        if not chosen:
            return False
        cur_str = (self._cached_state_str(entity_id) or "").lower()
        if cur_str == str(chosen).strip().lower():
            return False
        await self._http("POST", f"/services/{domain}/select_option", {"entity_id": entity_id, "option": chosen})
        self._last_states_cache.setdefault(entity_id, {"entity_id": entity_id, "attributes": {"options": options}})[
            "state"
        ] = str(chosen)
        self._cache_fetched_at[entity_id] = time.monotonic()
        logger.info("Selected %s = '%s' (was '%s')", entity_id, chosen, cur_str)
        return True

    # ------------------------------------------------------------------
    # Built-in realistic simulator for Demo / Local Dev
    # ------------------------------------------------------------------
    def _generate_demo_telemetry(self, config: Dict[str, Any]) -> Dict[str, Any]:
        t = time.time()
        wave = math.sin(t / 180.0)
        slow_wave = math.cos(t / 600.0)
        pump_type = config.get("pump_profile", {}).get("pump_type", "ground")
        ps = config.get("pump_settings", {})
        curve_slope = float(ps.get("heat_curve_s1", 7.0))
        stop_heat_c = float(ps.get("stop_heating_outdoor_c", 17.0))
        min_sup = float(ps.get("min_supply_s1_c", 20.0))
        max_sup = float(ps.get("max_supply_s1_c", 55.0))

        outdoor = round(-2.4 + 2.8 * slow_wave, 1)
        offset_s1 = self._sim_offset_s1 if config.get("operation_mode") == "active" else float(ps.get("base_offset_s1", 0.0))
        raw_calc = 20.0 + (20.0 - outdoor) * (curve_slope * 0.115) + offset_s1 * ((curve_slope / 10.0) + 1.0)
        calc_sup = round(max(min_sup, min(max_sup, raw_calc)), 1) if outdoor < stop_heat_c else 20.0
        sup_s1 = round(calc_sup + 0.6 * wave, 1)
        ret_temp = round(sup_s1 - 5.4 - 0.5 * abs(wave), 1)
        cpr_type = config.get("pump_profile", {}).get("compressor_type", "on_off")
        hw_active_demo = (t < self._sim_hw_boost_until) or (slow_wave > 0.82)
        is_running = (outdoor < stop_heat_c) or hw_active_demo
        cpr_freq = (
            round((68.0 if hw_active_demo else 48.0 + 14.0 * abs(wave)), 0)
            if (cpr_type == "inverter" and is_running)
            else (0.0 if cpr_type == "inverter" else None)
        )
        gp1_speed = 88.0 if hw_active_demo else (round(64.0 + 8.0 * abs(wave), 0) if is_running else 15.0)
        gp2_speed = round(72.0 + 6.0 * abs(slow_wave), 0) if (pump_type == "ground" and is_running) else (0.0 if pump_type == "ground" else None)
        if hw_active_demo:
            calc_sup = 54.5
            sup_s1 = round(54.2 + 0.4 * wave, 1)
            ret_temp = round(47.8 + 0.3 * wave, 1)

        return {
            "outdoor_temp": outdoor,
            "heat_curve_s1": curve_slope,
            "stop_heating_outdoor_c": stop_heat_c,
            "stop_additive_outdoor_c": float(ps.get("stop_additive_outdoor_c", 5.0)),
            "supply_temp_s1": sup_s1,
            "return_temp": ret_temp,
            "calc_supply_s1": calc_sup,
            "supply_temp_s2": round(sup_s1 - 4.5, 1),
            "calc_supply_s2": round(calc_sup - 4.5, 1),
            "supply_temp_s3": round(sup_s1 - 5.5, 1),
            "calc_supply_s3": round(calc_sup - 5.5, 1),
            "supply_temp_s4": round(sup_s1 - 6.0, 1),
            "calc_supply_s4": round(calc_sup - 6.0, 1),
            "brine_in": round(4.2 + 0.4 * slow_wave, 1) if pump_type == "ground" else None,
            "brine_out": round(0.9 + 0.4 * slow_wave, 1) if pump_type == "ground" else None,
            "brine_in_2": round(3.4 + 0.3 * slow_wave, 1) if pump_type == "ground" and int(config.get("pump_profile", {}).get("boreholes", 1) or 1) >= 2 else None,
            "brine_out_2": round(0.4 + 0.3 * slow_wave, 1) if pump_type == "ground" and int(config.get("pump_profile", {}).get("boreholes", 1) or 1) >= 2 else None,
            "exhaust_temp": round(21.1 + 0.2 * wave, 1) if pump_type == "exhaust" else None,
            "extract_temp": round(4.8 - 1.2 * abs(wave), 1) if pump_type == "exhaust" else None,
            "evaporator_temp": round(outdoor - 3.6, 1) if pump_type == "air_water" else None,
            "hotwater_top": round(50.8 + 2.2 * slow_wave, 1),
            "hotwater_charging": round(47.4 + 2.0 * slow_wave, 1),
            "degree_minutes": round(self._sim_dm + 35.0 * wave, 0),
            "degree_minutes_is_measured": True,
            "dm_start_heating": -90.0,
            "compressor_freq": cpr_freq,
            "compressor_running": is_running,
            "compressor_state_text": "running" if is_running else "stopped",
            "supply_pump_speed": gp1_speed,
            "brine_pump_speed": gp2_speed,
            "heater_power": 0.0,
            "house_power_kw": round(3.4 + 1.2 * abs(wave), 2),
            "pump_power_kw": round(1.78 + 0.12 * abs(wave), 2) if is_running else 0.06,
            "priority_mode": ("hotwater" if hw_active_demo else ("heating" if is_running else "standby")),
            "alarm_entity": "",
            "pump_operating_mode": "auto",
            "alarm_active": False,
            "alarm_acknowledged": False,
            "alarm_can_acknowledge": False,
            "acknowledged_alarm_code": "",
            "acknowledged_alarm_text": "",
            "alarm_code": 0,
            "alarm_text": "",
            "current_offset_s1": offset_s1,
            "current_offset_s2": self._sim_offset_s2,
            "current_offset_s3": self._sim_offset_s3,
            "current_offset_s4": self._sim_offset_s4,
            "indoor_temp_s1": round(21.1 + 0.35 * slow_wave, 1),
            "indoor_temp_s2": round(20.6 + 0.25 * slow_wave, 1),
            "indoor_temp_s3": round(20.1 + 0.20 * slow_wave, 1),
            "indoor_temp_s4": round(19.8 + 0.20 * slow_wave, 1),
            "extra_room_1": round(20.4 + 0.25 * slow_wave, 1),
            "extra_room_2": round(19.6 + 0.15 * slow_wave, 1),
            "co2_ppm": round(690 + 180 * abs(wave), 0),
            "humidity_rh": round(46 + 10 * abs(slow_wave), 0),
            "away_mode": False,
        }

    def _demo_entity_catalog(self) -> List[Dict[str, Any]]:
        demo_items = [
            ("sensor.nibe_bt1_outdoor_temperature_40004", "BT1 Utetemperatur (40004)", "-2.4", "°C"),
            ("sensor.nibe_bt2_supply_temp_s1_40008", "BT2 Framledning S1 (40008)", "36.8", "°C"),
            ("sensor.nibe_bt3_return_temp_40012", "BT3 Returledning (40012)", "31.2", "°C"),
            ("sensor.nibe_calculated_supply_43009", "Beräknad framledning S1 (43009)", "36.5", "°C"),
            ("sensor.nibe_bt10_brine_in_40015", "BT10 Köldbärare in (40015)", "4.2", "°C"),
            ("sensor.nibe_bt11_brine_out_40016", "BT11 Köldbärare ut (40016)", "0.9", "°C"),
            ("sensor.nibe_bt7_hot_water_top_40013", "BT7 Varmvatten topp (40013)", "51.2", "°C"),
            ("sensor.nibe_bt6_hot_water_charging_40014", "BT6 Varmvatten laddning (40014)", "47.8", "°C"),
            ("sensor.nibe_degree_minutes_43005", "Gradminuter (43005)", "-145", "GM"),
            ("number.nibe_dm_start_heating_47206", "Start kompressor GM (47206)", "-90", "GM"),
            ("sensor.nibe_compressor_state_43427", "Kompressorstatus EP14 (43427)", "running", ""),
            ("sensor.nibe_compressor_frequency_43136", "Kompressorfrekvens (43136)", "54", "Hz"),
            ("sensor.nibe_gp1_supply_pump_speed_43437", "GP1 Värmebärarpump hastighet (43437)", "68", "%"),
            ("sensor.nibe_gp2_brine_pump_speed_43439", "GP2 Köldbärarpump hastighet (43439)", "75", "%"),
            ("sensor.nibe_additional_heat_power_43084", "Tillsatseffekt (43084)", "0.0", "kW"),
            ("sensor.nibe_alarm_45001", "Larmstatus / Alarm (45001)", "0", ""),
            ("number.nibe_heat_curve_s1_47007", "Värmekurva S1 (47007)", "7", ""),
            ("number.nibe_offset_s1_47011", "Kurvjustering S1 (47011)", "0", "K"),
            ("number.nibe_offset_s2_47010", "Kurvjustering S2 (47010)", "0", "K"),
            ("number.nibe_stop_heating_47375", "Stopptemperatur Värme (47375)", "17", "°C"),
            ("number.nibe_stop_additive_47376", "Stopptemperatur Tillsats (47376)", "5", "°C"),
            ("number.nibe_degree_minutes_43005", "Gradminuter Skrivbar (43005)", "-145", "GM"),
            ("select.nibe_hot_water_demand_47041", "Varmvattenbehov (47041)", "normal", ""),
            ("switch.nibe_temporary_lux_48132", "Tillfällig Lyx (48132)", "off", ""),
            ("switch.nibe_allow_heating_47371", "Tillåt värme (47371)", "on", ""),
            ("select.nibe_operational_mode_47137", "Driftläge (47137)", "Auto", ""),
            ("number.nibe_rmu40_s1_10060", "RMU-40 Rumsgivare S1 (10060)", "21.2", "°C"),
            ("select.nibe_fan_speed_47260", "Fläkthastighet (47260)", "normal", ""),
            ("sensor.vardagsrum_temperatur", "Vardagsrum Temperatur", "21.2", "°C"),
            ("sensor.aqara_vardagsrum_temperature", "Aqara Vardagsrum Temperatur", "21.4", "°C"),
            ("sensor.overvaning_temperatur", "Övervåning Temperatur", "20.6", "°C"),
            ("sensor.shelly_3em_vp_innedel_total_active_power", "Shelly 3EM VP Innedel Total Active Power", "1250", "W"),
            ("sensor.shelly_3em_vp_utedel_total_active_power", "Shelly 3EM VP Utedel Total Active Power", "680", "W"),
            ("sensor.nordpool_kwh_se3_sek", "Nord Pool SE3 (SEK/kWh)", "0.84", "SEK/kWh"),
            ("weather.smhi_hem", "SMHI Hem", "cloudy", ""),
            ("sensor.vardagsrum_co2", "Vardagsrum CO2", "720", "ppm"),
            ("sensor.badrum_luftfuktighet", "Badrum Luftfuktighet", "48", "%"),
            ("input_boolean.bortalage", "Bortaläge / Semester", "off", ""),
        ]
        out = []
        for eid, name, val, unit in demo_items:
            dc = ""
            if unit == "°C":
                dc = "temperature"
            elif unit in ("W", "kW"):
                dc = "power"
            elif unit == "ppm":
                dc = "carbon_dioxide"
            elif unit == "%":
                dc = "humidity"
            out.append({
                "entity_id": eid,
                "domain": eid.split(".")[0],
                "friendly_name": name,
                "state": val,
                "unit": unit,
                "device_class": dc,
                "attributes": {
                    "friendly_name": name,
                    "unit_of_measurement": unit,
                    **({"device_class": dc} if dc else {}),
                },
            })
        return out
