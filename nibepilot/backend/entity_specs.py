"""Shared entity mapping specification for NibePilot.

Single source of truth used across auto-discovery, UI entity picker,
configuration validation, SafetyValidator write gating, and runtime telemetry.
"""

from __future__ import annotations

import math
import re
from contextvars import ContextVar
from typing import Any, Dict, FrozenSet, Iterable, Optional, Tuple

from backend.pump_models import get_model_spec

ENTITY_ID_RE = re.compile(r"^[a-z0-9_]+\.[a-z0-9_]+$")

NON_DM_UNITS: FrozenSet[str] = frozenset({
    "hz", "°c", "c", "°f", "f", "k", "w", "kw", "wh", "kwh", "%", "ppm",
    "bar", "kpa", "pa", "s", "sec", "min", "h", "hr", "hrs", "hours",
    "l/min", "kr", "sek", "eur", "nok", "dkk", "kr/kwh", "sek/kwh", "eur/kwh",
    "öre/kwh", "ore/kwh", "a", "v", "va", "var",
})

NON_TEMP_UNITS: FrozenSet[str] = frozenset({
    "dm", "gm", "°min", "gradmin", "hz", "w", "kw", "wh", "kwh", "%",
    "ppm", "bar", "kpa", "pa", "kr", "sek", "eur", "nok", "dkk",
    "kr/kwh", "sek/kwh", "a", "v", "va", "var", "h", "hrs", "hours",
})

DM_UNITS: FrozenSet[str] = frozenset({"dm", "gm", "°min", "gradmin", "gm/min"})

TEMP_UNITS: FrozenSet[str] = frozenset({"°c", "c", "°f", "f", "k"})

POWER_UNITS: FrozenSet[str] = frozenset({"w", "kw"})

NON_POWER_UNITS: FrozenSet[str] = frozenset({
    "wh", "kwh", "mwh", "°c", "c", "°f", "f", "k", "hz", "dm", "gm",
    "°min", "gradmin", "%", "ppm", "bar", "h", "hr", "hrs", "hours", "s", "min",
    "kr", "sek", "eur", "kr/kwh", "sek/kwh", "v", "a",
})

FORBIDDEN_NON_DM_DEVICE_CLASSES: FrozenSet[str] = frozenset({
    "frequency", "temperature", "power", "apparent_power", "reactive_power",
    "energy", "current", "voltage", "humidity", "carbon_dioxide",
    "monetary", "timestamp", "duration", "pressure", "power_factor",
})

_NON_TOTAL_POWER_PATTERN = (
    r"apparent|reactive|power_factor|power factor|channel[_ ]?[abc123]|phase[_ ]?[abc123]"
    r"|(?<![a-z0-9])[abc]_active_power(?![a-z0-9])|(?<![a-z0-9])l[123][_ ]?(?:active_)?power(?![a-z0-9])"
)
_DM_START_EXCLUDE_PATTERN = (
    r"freq|frekvens|(?<![a-z0-9])hz(?![a-z0-9])|additional.*heat|step.*controlled|tillsats|accessory|elpatron"
    r"|cooling|kyl|current.?value|aktuellt.?v.rde|degree.?minutes?_(?:16|32|43005|40012|40018)"
)
_DM_CURRENT_EXCLUDE_PATTERN = r"cooling|kyl|start|stop|add|tillsats|compressor|kompressor|aux|diff|hot.?gas|hetgas|bt14"
_RETURN_TEMP_EXCLUDE_PATTERN = r"degree.*minute|gradminut"
_CURVE_OFFSET_EXCLUDE_PATTERN = (
    r"(?<![a-z0-9])bt\d+(?![a-z0-9])|cooling|kyl|sensor|givare|outdoor|utetemp|utomhus|supply|framledning|return|retur"
    r"|brine|k.ldb.rare|condenser|kondensor|hot.?water|varmvatten|exhaust|fr.nluft|extract|avluft|evaporator|f.r.ngare"
)
_HEAT_CURVE_EXCLUDE_PATTERN = r"offset|f.rskjutning|kurvjustering|change in curve|cooling|kyl"
_ALARM_EXCLUDE_PATTERN = (
    r"condensor|condenser|level|reset|lower|brine|ground.*water|aa23|45171"
    r"|action|delay|time|count|history|log|limit|temp|high|low|min|max|setpoint|threshold"
    r"|smoke|battery|clock|next|phone|mobile|siren|burglar|security|panel|zone|armed"
)

_DM_START_EXPLICIT_RE = re.compile(
    r"(?:(?<![0-9])47206(?![0-9])|dm.*start|start.*dm|start.*gm|degree.*minute.*start"
    r"|start.*(?:heating|compressor|kompressor).*(?:dm|gm|gradminut|degree))",
    re.IGNORECASE,
)
_DM_DIFF_ADD_EXCLUDE_PATTERN = (
    r"freq|frekvens|(?<![a-z0-9])hz(?![a-z0-9])|cooling|kyl|current.?value|aktuellt.?v.rde"
    r"|(?<![0-9])(?:43005|47206|40012|40018)(?![0-9])|hot.?gas|hetgas"
)
_DM_DIFF_ADD_EXPLICIT_RE = re.compile(
    r"(?:(?<![0-9])48072(?![0-9])|dm.*diff.*add|diff.*start.*add|startdifferens.*tillsats|add.*heat.*diff)",
    re.IGNORECASE,
)


def _spec(
    *,
    access: str,
    domains: Iterable[str],
    write_domains: Iterable[str] = (),
    semantic_kind: str = "generic",
    profile_scoped: bool = True,
    expected_units: Iterable[str] = (),
    forbidden_units: Iterable[str] = (),
    expected_device_classes: Iterable[str] = (),
    forbidden_device_classes: Iterable[str] = (),
    value_range: Optional[Tuple[float, float]] = None,
    exclude_pattern: str = "",
    verified_registers: Optional[Dict[str, Tuple[str, ...]]] = None,
) -> Dict[str, Any]:
    return {
        "access": access,
        "domains": tuple(domains),
        "write_domains": tuple(write_domains),
        "semantic_kind": semantic_kind,
        "profile_scoped": profile_scoped,
        "expected_units": frozenset(u.lower() for u in expected_units),
        "forbidden_units": frozenset(u.lower() for u in forbidden_units),
        "expected_device_classes": frozenset(dc.lower() for dc in expected_device_classes),
        "forbidden_device_classes": frozenset(dc.lower() for dc in forbidden_device_classes),
        "value_range": value_range,
        "exclude_pattern": exclude_pattern,
        "exclude_re": re.compile(exclude_pattern, re.IGNORECASE) if exclude_pattern else None,
        "verified_registers": verified_registers or {},
    }


def _temp_spec(
    *,
    access: str = "read",
    domains: Iterable[str] = ("sensor",),
    write_domains: Iterable[str] = (),
    profile_scoped: bool = True,
    value_range: Tuple[float, float] = (-50.0, 110.0),
    exclude_pattern: str = "",
    verified_registers: Optional[Dict[str, Tuple[str, ...]]] = None,
) -> Dict[str, Any]:
    return _spec(
        access=access,
        domains=domains,
        write_domains=write_domains,
        semantic_kind="temperature",
        profile_scoped=profile_scoped,
        expected_units=TEMP_UNITS,
        forbidden_units=NON_TEMP_UNITS,
        expected_device_classes=("temperature",),
        forbidden_device_classes=("frequency", "power", "energy", "humidity", "carbon_dioxide", "monetary"),
        value_range=value_range,
        exclude_pattern=exclude_pattern,
        verified_registers=verified_registers,
    )


ENTITY_SPECS: Dict[str, Dict[str, Any]] = {
    # Read-only Nibe & house temperature sensors
    "outdoor_temp": _temp_spec(
        verified_registers={"f_series": ("40004",), "s_series": ("30002",)},
    ),
    "supply_temp_s1": _temp_spec(
        verified_registers={"f_series": ("40008", "40047"), "s_series": ("30006", "31691")},
    ),
    "return_temp": _temp_spec(
        exclude_pattern=_RETURN_TEMP_EXCLUDE_PATTERN,
        verified_registers={"f_series": ("40012", "40048"), "s_series": ("30008",)},
    ),
    "calc_supply_s1": _temp_spec(verified_registers={"f_series": ("43009",), "s_series": ("31018",)}),
    "supply_temp_s2": _temp_spec(verified_registers={"f_series": ("40007",)}),
    "calc_supply_s2": _temp_spec(verified_registers={"f_series": ("43008",)}),
    "supply_temp_s3": _temp_spec(verified_registers={"f_series": ("40006",)}),
    "calc_supply_s3": _temp_spec(verified_registers={"f_series": ("43007",)}),
    "supply_temp_s4": _temp_spec(verified_registers={"f_series": ("40005",)}),
    "calc_supply_s4": _temp_spec(verified_registers={"f_series": ("43006",)}),
    "brine_in": _temp_spec(verified_registers={"f_series": ("40015",), "s_series": ("30011",)}),
    "brine_out": _temp_spec(verified_registers={"f_series": ("40016",), "s_series": ("30012",)}),
    "brine_in_2": _temp_spec(),
    "brine_out_2": _temp_spec(),
    "exhaust_temp": _temp_spec(verified_registers={"f_series": ("40025",), "s_series": ("30020",)}),
    "extract_temp": _temp_spec(verified_registers={"f_series": ("40026",), "s_series": ("30021",)}),
    "evaporator_temp": _temp_spec(verified_registers={"f_series": ("40020", "44363"), "s_series": ("31623", "31625", "31627")}),
    "hotwater_top": _temp_spec(verified_registers={"f_series": ("40013",), "s_series": ("30009",)}),
    "hotwater_charging": _temp_spec(verified_registers={"f_series": ("40014",), "s_series": ("30010",)}),
    "indoor_temp_s1": _temp_spec(profile_scoped=False),
    "indoor_temp_s2": _temp_spec(profile_scoped=False),
    "indoor_temp_s3": _temp_spec(profile_scoped=False),
    "indoor_temp_s4": _temp_spec(profile_scoped=False),
    "extra_room_1": _temp_spec(profile_scoped=False),
    "extra_room_2": _temp_spec(profile_scoped=False),
    "hw_stop_eco": _temp_spec(
        domains=("number", "sensor"),
        value_range=(25.0, 80.0),
        verified_registers={"f_series": ("47049",)},
    ),
    "hw_stop_normal": _temp_spec(
        domains=("number", "sensor"),
        value_range=(25.0, 80.0),
        verified_registers={"f_series": ("47048",)},
    ),
    "hw_stop_lux": _temp_spec(
        domains=("number", "sensor"),
        value_range=(25.0, 80.0),
        verified_registers={"f_series": ("47047",), "s_series": ("40063",)},
    ),

    # Degree minutes & compressor / runtime
    "heat_curve_s1": _spec(
        access="read",
        domains=("number", "sensor"),
        semantic_kind="heat_curve",
        forbidden_units=NON_TEMP_UNITS | {"°c", "c", "°f", "f"},
        forbidden_device_classes=FORBIDDEN_NON_DM_DEVICE_CLASSES,
        value_range=(0.0, 20.0),
        exclude_pattern=_HEAT_CURVE_EXCLUDE_PATTERN,
        verified_registers={"f_series": ("47007",), "s_series": ("40027",)},
    ),
    "degree_minutes": _spec(
        access="read",
        domains=("sensor", "number"),
        semantic_kind="degree_minutes",
        expected_units=DM_UNITS,
        forbidden_units=NON_DM_UNITS,
        forbidden_device_classes=FORBIDDEN_NON_DM_DEVICE_CLASSES,
        value_range=(-5000.0, 2000.0),
        exclude_pattern=_DM_CURRENT_EXCLUDE_PATTERN,
        verified_registers={"f_series": ("43005",), "s_series": ("40012",)},
    ),
    "dm_start_heating": _spec(
        access="read",
        domains=("number", "sensor"),
        semantic_kind="dm_start_heating",
        expected_units=DM_UNITS,
        forbidden_units=NON_DM_UNITS,
        forbidden_device_classes=FORBIDDEN_NON_DM_DEVICE_CLASSES,
        value_range=(-1000.0, 0.0),
        exclude_pattern=_DM_START_EXCLUDE_PATTERN,
        verified_registers={"f_series": ("47206",)},
    ),
    "dm_diff_start_additive": _spec(
        access="read",
        domains=("number", "sensor"),
        semantic_kind="dm_diff_start_additive",
        expected_units=DM_UNITS,
        forbidden_units=NON_DM_UNITS,
        forbidden_device_classes=FORBIDDEN_NON_DM_DEVICE_CLASSES,
        value_range=(10.0, 2000.0),
        exclude_pattern=_DM_DIFF_ADD_EXCLUDE_PATTERN,
        verified_registers={"f_series": ("48072",)},
    ),
    "compressor_freq": _spec(
        access="read",
        domains=("sensor",),
        semantic_kind="compressor_freq",
        expected_units=("hz",),
        forbidden_units=("°c", "c", "°f", "f", "k", "w", "kw", "wh", "kwh", "dm", "gm", "%", "ppm", "bar"),
        expected_device_classes=("frequency",),
        forbidden_device_classes=("temperature", "power", "energy", "humidity", "carbon_dioxide", "monetary"),
        value_range=(0.0, 180.0),
        verified_registers={"f_series": ("43136", "41778"), "s_series": ("31047", "31804")},
    ),
    "compressor_state": _spec(
        access="read",
        domains=("sensor", "binary_sensor"),
        semantic_kind="compressor_state",
        forbidden_units=NON_DM_UNITS - {"%"},
        forbidden_device_classes=("temperature", "frequency", "power", "energy", "monetary"),
        verified_registers={"f_series": ("43427",)},
    ),
    "supply_pump_speed": _spec(
        access="read",
        domains=("sensor",),
        semantic_kind="pump_speed",
        expected_units=("%",),
        forbidden_units=("°c", "c", "hz", "w", "kw", "kwh", "dm", "gm", "ppm", "bar"),
        forbidden_device_classes=("temperature", "frequency", "power", "energy", "monetary"),
        value_range=(0.0, 100.0),
        exclude_pattern=r"gp12|eb10\d.*gp12",
        verified_registers={"f_series": ("43437", "43181"), "s_series": ("31103", "31637")},  # 43181 = F730/F750 (#61); 31637 = VVM S320/S325/S2125 (#58)
    ),
    "brine_pump_speed": _spec(
        access="read",
        domains=("sensor",),
        semantic_kind="pump_speed",
        expected_units=("%",),
        forbidden_units=("°c", "c", "hz", "w", "kw", "kwh", "dm", "gm", "ppm", "bar"),
        forbidden_device_classes=("temperature", "frequency", "power", "energy", "monetary"),
        value_range=(0.0, 100.0),
        verified_registers={"f_series": ("43439",), "s_series": ("31105",)},
    ),
    "heater_power": _spec(
        access="read",
        domains=("sensor",),
        semantic_kind="heater_power",
        expected_units=POWER_UNITS,
        forbidden_units=NON_POWER_UNITS,
        expected_device_classes=("power",),
        forbidden_device_classes=("temperature", "frequency", "energy", "humidity", "carbon_dioxide", "monetary"),
        value_range=(0.0, 50000.0),
        exclude_pattern=r"including|includ|kwh|of which|varav|(?<![a-z0-9])bt63(?![a-z0-9])",
        verified_registers={"f_series": ("43084",), "s_series": ("31028",)},
    ),
    "priority_mode": _spec(
        access="read",
        domains=("sensor",),
        semantic_kind="priority_mode",
        forbidden_units=("°c", "c", "hz", "w", "kw", "kwh", "dm", "gm", "%", "ppm", "bar"),
        forbidden_device_classes=("temperature", "frequency", "power", "energy", "monetary"),
        exclude_pattern=r"sub.?unit|all.?sub",
        verified_registers={"f_series": ("43086",), "s_series": ("31029",)},
    ),
    "alarm_number": _spec(
        access="read",
        domains=("binary_sensor", "sensor"),
        semantic_kind="alarm",
        forbidden_units=NON_DM_UNITS | DM_UNITS,
        forbidden_device_classes=FORBIDDEN_NON_DM_DEVICE_CLASSES,
        exclude_pattern=_ALARM_EXCLUDE_PATTERN,
        verified_registers={"f_series": ("45001",), "s_series": ("31976",)},
    ),

    # v1.9.22: compressor log for the health check (read only, never
    # written). EB100-EP14 on F11xx/F12xx/F13xx/F370/F470/F730/F750
    # (yozik04/nibe), EB101-EP14 on VVM/SMO with an F2040/F2120 outdoor unit.
    "compressor_starts_total": _spec(
        access="read",
        domains=("sensor",),
        forbidden_units=("°c", "c", "hz", "w", "kw", "kwh", "dm", "gm", "%", "h"),
        forbidden_device_classes=("temperature", "frequency", "power", "energy", "monetary"),
        value_range=(0.0, 10_000_000.0),
        verified_registers={"f_series": ("43416", "44069")},
    ),
    "compressor_hours_total": _spec(
        access="read",
        domains=("sensor",),
        forbidden_units=("°c", "c", "hz", "w", "kw", "kwh", "dm", "gm", "%"),
        forbidden_device_classes=("temperature", "frequency", "power", "energy", "monetary"),
        value_range=(0.0, 1_000_000.0),
        verified_registers={"f_series": ("43420", "44071")},
    ),
    "compressor_hours_hw": _spec(
        access="read",
        domains=("sensor",),
        forbidden_units=("°c", "c", "hz", "w", "kw", "kwh", "dm", "gm", "%"),
        forbidden_device_classes=("temperature", "frequency", "power", "energy", "monetary"),
        value_range=(0.0, 1_000_000.0),
        verified_registers={"f_series": ("43424", "44073")},
    ),
    "hot_gas_temp": _temp_spec(value_range=(-50.0, 180.0), verified_registers={"f_series": ("40018", "44059")}),
    "suction_gas_temp": _temp_spec(verified_registers={"f_series": ("40022", "44061")}),
    "condenser_out_temp": _temp_spec(verified_registers={"f_series": ("40017", "44058")}),

    # v1.9.22: F-series 47137 "Operational mode" (Auto / Manual / Add. heat
    # only). READ ONLY: NibePilot never writes it. Used to tell whether
    # Allow Heating (47371) has any effect: per NIBE's register
    # list it only acts in Manual or Add. heat only.
    "pump_operating_mode": _spec(
        access="read",
        domains=("select", "sensor"),
        semantic_kind="generic",
        forbidden_units=NON_DM_UNITS | DM_UNITS,
        forbidden_device_classes=FORBIDDEN_NON_DM_DEVICE_CLASSES,
        verified_registers={"f_series": ("47137",)},
    ),

    # v1.9.22: S-series alarm model. 32196 "Class 1 alarm" (0/1) is the
    # pump's own "is there a real alarm" flag; 31976 "Alarm number" also
    # carries notices (Nibe: the lamp flashes white for a notice, red for
    # an alarm). 31820 "Defrosting (EB100-EP14)" tells defrost from alarm.
    "alarm_class1": _spec(
        access="read",
        domains=("binary_sensor", "sensor"),
        semantic_kind="generic",
        forbidden_units=NON_DM_UNITS | DM_UNITS,
        forbidden_device_classes=FORBIDDEN_NON_DM_DEVICE_CLASSES,
        verified_registers={"s_series": ("32196",)},
    ),
    "defrosting": _spec(
        access="read",
        domains=("binary_sensor", "sensor"),
        semantic_kind="generic",
        forbidden_units=NON_DM_UNITS | DM_UNITS,
        forbidden_device_classes=FORBIDDEN_NON_DM_DEVICE_CLASSES,
        exclude_pattern=r"time|tid|index|count|antal|allow|air.?flow|passive|eb10[1-8]|ep15|start|manuell|manual",
        verified_registers={"s_series": ("31820",)},
    ),

    # Writable control registers
    "curve_offset_s1": _spec(
        access="read_write",
        domains=("number",),
        write_domains=("number.",),
        semantic_kind="curve_offset",
        forbidden_units=("°f", "f", "hz", "w", "kw", "wh", "kwh", "dm", "gm", "%", "ppm"),
        forbidden_device_classes=FORBIDDEN_NON_DM_DEVICE_CLASSES - {"temperature"},
        value_range=(-15.0, 15.0),
        exclude_pattern=_CURVE_OFFSET_EXCLUDE_PATTERN,
        verified_registers={"f_series": ("47011",), "s_series": ("40031",)},
    ),
    "curve_offset_s2": _spec(
        access="read_write",
        domains=("number",),
        write_domains=("number.",),
        semantic_kind="curve_offset",
        forbidden_units=("°f", "f", "hz", "w", "kw", "wh", "kwh", "dm", "gm", "%", "ppm"),
        forbidden_device_classes=FORBIDDEN_NON_DM_DEVICE_CLASSES - {"temperature"},
        value_range=(-15.0, 15.0),
        exclude_pattern=_CURVE_OFFSET_EXCLUDE_PATTERN,
        verified_registers={"f_series": ("47010",)},
    ),
    "curve_offset_s3": _spec(
        access="read_write",
        domains=("number",),
        write_domains=("number.",),
        semantic_kind="curve_offset",
        forbidden_units=("°f", "f", "hz", "w", "kw", "wh", "kwh", "dm", "gm", "%", "ppm"),
        forbidden_device_classes=FORBIDDEN_NON_DM_DEVICE_CLASSES - {"temperature"},
        value_range=(-15.0, 15.0),
        exclude_pattern=_CURVE_OFFSET_EXCLUDE_PATTERN,
        verified_registers={"f_series": ("47009",)},
    ),
    "curve_offset_s4": _spec(
        access="read_write",
        domains=("number",),
        write_domains=("number.",),
        semantic_kind="curve_offset",
        forbidden_units=("°f", "f", "hz", "w", "kw", "wh", "kwh", "dm", "gm", "%", "ppm"),
        forbidden_device_classes=FORBIDDEN_NON_DM_DEVICE_CLASSES - {"temperature"},
        value_range=(-15.0, 15.0),
        exclude_pattern=_CURVE_OFFSET_EXCLUDE_PATTERN,
        verified_registers={"f_series": ("47008",)},
    ),
    "heat_curve_write_s1": _spec(
        access="read_write",
        domains=("number",),
        write_domains=("number.",),
        semantic_kind="heat_curve",
        forbidden_units=("°c", "c", "°f", "f", "hz", "w", "kw", "wh", "kwh", "dm", "gm", "%", "ppm"),
        forbidden_device_classes=FORBIDDEN_NON_DM_DEVICE_CLASSES,
        value_range=(0.0, 20.0),
        exclude_pattern=_HEAT_CURVE_EXCLUDE_PATTERN,
        verified_registers={"f_series": ("47007",), "s_series": ("40027",)},
    ),
    "heat_curve_write_s2": _spec(
        access="read_write",
        domains=("number",),
        write_domains=("number.",),
        semantic_kind="heat_curve",
        forbidden_units=("°c", "c", "°f", "f", "hz", "w", "kw", "wh", "kwh", "dm", "gm", "%", "ppm"),
        forbidden_device_classes=FORBIDDEN_NON_DM_DEVICE_CLASSES,
        value_range=(0.0, 20.0),
        exclude_pattern=_HEAT_CURVE_EXCLUDE_PATTERN,
        verified_registers={"f_series": ("47006",)},
    ),
    "heat_curve_write_s3": _spec(
        access="read_write",
        domains=("number",),
        write_domains=("number.",),
        semantic_kind="heat_curve",
        forbidden_units=("°c", "c", "°f", "f", "hz", "w", "kw", "wh", "kwh", "dm", "gm", "%", "ppm"),
        forbidden_device_classes=FORBIDDEN_NON_DM_DEVICE_CLASSES,
        value_range=(0.0, 20.0),
        exclude_pattern=_HEAT_CURVE_EXCLUDE_PATTERN,
        verified_registers={"f_series": ("47005",)},
    ),
    "heat_curve_write_s4": _spec(
        access="read_write",
        domains=("number",),
        write_domains=("number.",),
        semantic_kind="heat_curve",
        forbidden_units=("°c", "c", "°f", "f", "hz", "w", "kw", "wh", "kwh", "dm", "gm", "%", "ppm"),
        forbidden_device_classes=FORBIDDEN_NON_DM_DEVICE_CLASSES,
        value_range=(0.0, 20.0),
        exclude_pattern=_HEAT_CURVE_EXCLUDE_PATTERN,
        verified_registers={"f_series": ("47004",)},
    ),
    "stop_heating_write": _temp_spec(
        access="read_write",
        domains=("number",),
        write_domains=("number.",),
        value_range=(-10.0, 40.0),
        verified_registers={"f_series": ("47375",)},
    ),
    "stop_additive_write": _temp_spec(
        access="read_write",
        domains=("number",),
        write_domains=("number.",),
        value_range=(-30.0, 30.0),
        verified_registers={"f_series": ("47376",)},
    ),
    "min_supply_s1_write": _temp_spec(
        access="read_write",
        domains=("number",),
        write_domains=("number.",),
        value_range=(10.0, 50.0),
        verified_registers={"f_series": ("47015",)},
    ),
    "max_supply_s1_write": _temp_spec(
        access="read_write",
        domains=("number",),
        write_domains=("number.",),
        value_range=(25.0, 80.0),
        verified_registers={"f_series": ("47019",)},
    ),
    "degree_minutes_write": _spec(
        access="read_write",
        domains=("number",),
        write_domains=("number.",),
        semantic_kind="degree_minutes_write",
        expected_units=DM_UNITS,
        forbidden_units=NON_DM_UNITS,
        forbidden_device_classes=FORBIDDEN_NON_DM_DEVICE_CLASSES,
        value_range=(-5000.0, 2000.0),
        exclude_pattern=_DM_CURRENT_EXCLUDE_PATTERN,
        verified_registers={"f_series": ("43005",)},
    ),
    "hotwater_demand_mode": _spec(
        access="read_write",
        domains=("select",),
        write_domains=("select.",),
        semantic_kind="select",
        exclude_pattern=r"schedul|schema|mandag|tisdag|onsdag|torsdag|fredag|lordag|sondag|måndag|lördag|söndag|monday|tuesday|wednesday|thursday|friday|saturday|sunday",
        verified_registers={"f_series": ("47041",), "s_series": ("40057",)},
    ),
    "hotwater_temp_lux": _spec(
        access="write",
        domains=("number", "select", "switch", "button", "input_boolean"),
        write_domains=("number.", "select.", "switch.", "button.", "input_boolean."),
        semantic_kind="hw_lux",
        forbidden_units=("°c", "c", "w", "kw", "kwh", "hz", "dm", "gm", "%"),
        verified_registers={"f_series": ("48132",), "s_series": ("40698",)},
    ),
    "hotwater_period": _spec(
        access="read_write",
        domains=("number",),
        write_domains=("number.",),
        semantic_kind="hw_period",
        forbidden_units=("°c", "c", "hz", "w", "kw", "kwh", "%", "ppm"),
        forbidden_device_classes=("temperature", "frequency", "power", "energy"),
        value_range=(0.0, 200.0),
        verified_registers={"f_series": ("47134",)},
    ),
    "fan_speed_mode": _spec(
        access="write",
        domains=("select", "number"),
        write_domains=("select.", "number."),
        semantic_kind="fan_speed",
        forbidden_units=("°c", "c", "w", "kw", "kwh", "hz", "dm", "gm"),
        # S-series 40105 "Ventilation mode" (0 normal, 1-4 speed) is the
        # counterpart of F 47260; 401xx "fan speed N" are % per step.
        verified_registers={"f_series": ("47260",), "s_series": ("40105",)},
    ),
    "allow_heating_switch": _spec(
        access="read_write",
        domains=("switch", "select", "input_boolean"),
        write_domains=("switch.", "select.", "input_boolean."),
        semantic_kind="allow_heating",
        verified_registers={"f_series": ("47371",)},
    ),
    "rmu40_sensor_s1": _temp_spec(
        access="write",
        domains=("number",),
        write_domains=("number.",),
        value_range=(-20.0, 50.0),
        verified_registers={"f_series": ("10060",)},
    ),
    "rmu40_sensor_s2": _temp_spec(
        access="write",
        domains=("number",),
        write_domains=("number.",),
        value_range=(-20.0, 50.0),
        verified_registers={"f_series": ("10160",)},
    ),
    "rmu40_sensor_s3": _temp_spec(
        access="write",
        domains=("number",),
        write_domains=("number.",),
        value_range=(-20.0, 50.0),
        verified_registers={"f_series": ("10260",)},
    ),
    "rmu40_sensor_s4": _temp_spec(
        access="write",
        domains=("number",),
        write_domains=("number.",),
        value_range=(-20.0, 50.0),
        verified_registers={"f_series": ("10360",)},
    ),

    # House sensors & external entities
    "indoor_target_s1": _spec(
        access="read",
        domains=("input_number", "number", "sensor"),
        semantic_kind="temperature",
        profile_scoped=False,
        expected_units=TEMP_UNITS,
        forbidden_units=NON_TEMP_UNITS | frozenset({"°f", "f"}),
        expected_device_classes=("temperature",),
        forbidden_device_classes=("power", "energy", "frequency", "humidity", "carbon_dioxide", "monetary", "pressure"),
        value_range=(15.0, 25.0),
    ),
    "price_sensor": _spec(
        access="read",
        domains=("sensor",),
        semantic_kind="price",
        profile_scoped=False,
        forbidden_device_classes=("temperature", "frequency", "power", "energy", "humidity", "carbon_dioxide"),
    ),
    "house_power_sensor": _spec(
        access="read",
        domains=("sensor",),
        semantic_kind="power_total",
        profile_scoped=False,
        expected_units=POWER_UNITS,
        forbidden_units=NON_POWER_UNITS,
        expected_device_classes=("power",),
        forbidden_device_classes=("temperature", "frequency", "energy", "humidity", "carbon_dioxide", "monetary", "apparent_power", "reactive_power", "power_factor"),
        value_range=(-150.0, 200.0),
        exclude_pattern=_NON_TOTAL_POWER_PATTERN,
    ),
    "pump_power_sensor": _spec(
        access="read",
        domains=("sensor",),
        semantic_kind="power_total",
        profile_scoped=False,
        expected_units=POWER_UNITS,
        forbidden_units=NON_POWER_UNITS,
        expected_device_classes=("power",),
        forbidden_device_classes=("temperature", "frequency", "energy", "humidity", "carbon_dioxide", "monetary", "apparent_power", "reactive_power", "power_factor"),
        value_range=(0.0, 60.0),
        exclude_pattern=_NON_TOTAL_POWER_PATTERN,
    ),
    "pump_power_sensor_2": _spec(
        access="read",
        domains=("sensor",),
        semantic_kind="power_total",
        profile_scoped=False,
        expected_units=POWER_UNITS,
        forbidden_units=NON_POWER_UNITS,
        expected_device_classes=("power",),
        forbidden_device_classes=("temperature", "frequency", "energy", "humidity", "carbon_dioxide", "monetary", "apparent_power", "reactive_power", "power_factor"),
        value_range=(0.0, 60.0),
        exclude_pattern=_NON_TOTAL_POWER_PATTERN,
    ),
    "weather_entity": _spec(
        access="read",
        domains=("weather",),
        semantic_kind="weather",
        profile_scoped=False,
    ),
    "co2_sensor": _spec(
        access="read",
        domains=("sensor",),
        semantic_kind="co2",
        profile_scoped=False,
        expected_units=("ppm",),
        forbidden_units=("°c", "c", "hz", "w", "kw", "kwh", "dm", "gm"),
        expected_device_classes=("carbon_dioxide",),
        value_range=(200.0, 10000.0),
    ),
    "humidity_sensor": _spec(
        access="read",
        domains=("sensor",),
        semantic_kind="humidity",
        profile_scoped=False,
        expected_units=("%",),
        forbidden_units=("°c", "c", "hz", "w", "kw", "kwh", "dm", "gm", "ppm"),
        expected_device_classes=("humidity",),
        value_range=(0.0, 100.0),
    ),
    "away_mode_entity": _spec(
        access="read_write",
        domains=("input_boolean", "switch", "binary_sensor", "person", "select"),
        semantic_kind="away_mode",
        profile_scoped=False,
    ),

    # Nibe room-sensor guard registers (not room thermometers!)
    "room_sensor_use_s1": _spec(
        access="read",
        domains=("switch", "select", "number", "binary_sensor", "sensor"),
        semantic_kind="room_guard",
        forbidden_units=TEMP_UNITS | {"°c", "°f"},
        forbidden_device_classes=("temperature",),
        exclude_pattern=r"factor|faktor|setpoint|b.rv|bt50",
        verified_registers={"f_series": ("47394",)},
    ),
    "room_sensor_use_s2": _spec(
        access="read",
        domains=("switch", "select", "number", "binary_sensor", "sensor"),
        semantic_kind="room_guard",
        forbidden_units=TEMP_UNITS | {"°c", "°f"},
        forbidden_device_classes=("temperature",),
        exclude_pattern=r"factor|faktor|setpoint|b.rv|bt50",
        verified_registers={"f_series": ("47393",)},
    ),
    "room_sensor_use_s3": _spec(
        access="read",
        domains=("switch", "select", "number", "binary_sensor", "sensor"),
        semantic_kind="room_guard",
        forbidden_units=TEMP_UNITS | {"°c", "°f"},
        forbidden_device_classes=("temperature",),
        exclude_pattern=r"factor|faktor|setpoint|b.rv|bt50",
        verified_registers={"f_series": ("47392",)},
    ),
    "room_sensor_use_s4": _spec(
        access="read",
        domains=("switch", "select", "number", "binary_sensor", "sensor"),
        semantic_kind="room_guard",
        forbidden_units=TEMP_UNITS | {"°c", "°f"},
        forbidden_device_classes=("temperature",),
        exclude_pattern=r"factor|faktor|setpoint|b.rv|bt50",
        verified_registers={"f_series": ("47391",)},
    ),
    "room_sensor_factor_s1": _spec(
        access="read",
        domains=("number", "sensor"),
        semantic_kind="room_guard",
        forbidden_units=TEMP_UNITS | {"°c", "°f"},
        forbidden_device_classes=("temperature",),
        exclude_pattern=r"setpoint|b.rv|bt50|use room|inst.llning|setting",
        verified_registers={"f_series": ("47402",)},
    ),
    "room_sensor_factor_s2": _spec(
        access="read",
        domains=("number", "sensor"),
        semantic_kind="room_guard",
        forbidden_units=TEMP_UNITS | {"°c", "°f"},
        forbidden_device_classes=("temperature",),
        exclude_pattern=r"setpoint|b.rv|bt50|use room|inst.llning|setting",
        verified_registers={"f_series": ("47401",)},
    ),
    "room_sensor_factor_s3": _spec(
        access="read",
        domains=("number", "sensor"),
        semantic_kind="room_guard",
        forbidden_units=TEMP_UNITS | {"°c", "°f"},
        forbidden_device_classes=("temperature",),
        exclude_pattern=r"setpoint|b.rv|bt50|use room|inst.llning|setting",
        verified_registers={"f_series": ("47400",)},
    ),
    "room_sensor_factor_s4": _spec(
        access="read",
        domains=("number", "sensor"),
        semantic_kind="room_guard",
        forbidden_units=TEMP_UNITS | {"°c", "°f"},
        forbidden_device_classes=("temperature",),
        exclude_pattern=r"setpoint|b.rv|bt50|use room|inst.llning|setting",
        verified_registers={"f_series": ("47399",)},
    ),
}


def get_writable_entity_domains() -> Dict[str, Tuple[str, ...]]:
    return {
        k: spec["write_domains"]
        for k, spec in ENTITY_SPECS.items()
        if spec.get("write_domains")
    }


# ---------------------------------------------------------------------------
# v1.9.11: activation gating for entity fields.
#
# The UI (frontend/js/forms.js getActiveEntityDefs) only shows a field when
# its function is enabled: ventilation (exhaust air / FLM) for CO2, humidity
# and exhaust-air fields, climate system N for S2-S4 fields, ground source
# for brine fields, and so on. Auto-discovery and stored mappings must use
# the SAME conditions, otherwise a field that is hidden in the UI can still
# be (re)mapped behind the user's back -- e.g. Freddie's F1245 (ground
# source, no FLM) kept a co2_sensor mapping to the Electricity Maps grid
# intensity sensor that he could not even see in the UI, let alone clear:
# clearing all visible fields left the hidden value in the draft, discovery
# only fills empty keys, and saving re-persisted it.
# ---------------------------------------------------------------------------

#: Shared exclusion for indoor-CO2 candidates: grid CO2-intensity sensors
#: (Electricity Maps, "elnatets CO2-intensitet") are not indoor air CO2.
#: Same pattern as backend _DISCOVERY_EXCLUDE["co2_sensor"] (v1.9.10) and
#: the frontend entity picker filter.
GRID_CO2_EXCLUDE_RE = re.compile(r"electricity_maps|intensit|grid|eln.t", re.IGNORECASE)


def is_grid_co2_entity_id(entity_id: str) -> bool:
    """True when an entity id looks like a grid CO2-intensity sensor."""
    return bool(GRID_CO2_EXCLUDE_RE.search(str(entity_id or "")))


#: Short Swedish prerequisite for every gated entity key, shown in the UI
#: hint and in load warnings when a stored mapping is cleared.
ENTITY_GATE_REQUIREMENTS: Dict[str, str] = {
    "supply_temp_s2": "kräver klimatsystem 2",
    "calc_supply_s2": "kräver klimatsystem 2",
    "curve_offset_s2": "kräver klimatsystem 2",
    "heat_curve_write_s2": "kräver klimatsystem 2",
    "room_sensor_use_s2": "kräver klimatsystem 2",
    "room_sensor_factor_s2": "kräver klimatsystem 2",
    "indoor_temp_s2": "kräver klimatsystem 2",
    "supply_temp_s3": "kräver klimatsystem 3",
    "calc_supply_s3": "kräver klimatsystem 3",
    "curve_offset_s3": "kräver klimatsystem 3",
    "heat_curve_write_s3": "kräver klimatsystem 3",
    "room_sensor_use_s3": "kräver klimatsystem 3",
    "room_sensor_factor_s3": "kräver klimatsystem 3",
    "indoor_temp_s3": "kräver klimatsystem 3",
    "supply_temp_s4": "kräver klimatsystem 4",
    "calc_supply_s4": "kräver klimatsystem 4",
    "curve_offset_s4": "kräver klimatsystem 4",
    "heat_curve_write_s4": "kräver klimatsystem 4",
    "room_sensor_use_s4": "kräver klimatsystem 4",
    "room_sensor_factor_s4": "kräver klimatsystem 4",
    "indoor_temp_s4": "kräver klimatsystem 4",
    "brine_in": "kräver bergvärme",
    "brine_out": "kräver bergvärme",
    "brine_pump_speed": "kräver bergvärme",
    "brine_in_2": "kräver bergvärme, 2 borrhål",
    "brine_out_2": "kräver bergvärme, 2 borrhål",
    "exhaust_temp": "kräver ventilation (frånluft/FLM)",
    "extract_temp": "kräver ventilation (frånluft/FLM)",
    "fan_speed_mode": "kräver ventilation (frånluft/FLM)",
    "co2_sensor": "kräver ventilation (frånluft/FLM)",
    "humidity_sensor": "kräver ventilation (frånluft/FLM)",
    "evaporator_temp": "kräver luft/vatten eller frånluft",
    "pump_power_sensor_2": "kräver luft/vatten",
    "compressor_state": "kräver on/off-kompressor",
    "compressor_freq": "kräver inverterkompressor",
    "dm_start_heating": "kräver on/off-kompressor, snabbstart eller elpatronvakt",
    "dm_diff_start_additive": "kräver elpatronvakt + NibeGW",
    "rmu40_sensor_s1": "kräver RMU-40 aktiverad",
    "rmu40_sensor_s2": "kräver RMU-40 aktiverad + klimatsystem 2",
    "rmu40_sensor_s3": "kräver RMU-40 aktiverad + klimatsystem 3",
    "rmu40_sensor_s4": "kräver RMU-40 aktiverad + klimatsystem 4",
    "hotwater_period": "kräver NibeGW",
    "hw_stop_eco": "kräver VV-AI",
    "hw_stop_normal": "kräver VV-AI",
    "hw_stop_lux": "kräver VV-AI",
}


# Keys that are genuinely optional extras: an empty slot with no discovery
# candidate is normal, not an error. The inactive-entities banner lists
# them muted as "valfri plats", never as a warning. A key NOT in this set
# with no candidate is left out of the banner entirely: a missing core
# sensor (e.g. outdoor_temp) is a setup matter, not something to "turn
# on", and the empty field itself already shows it. Gated-off keys (e.g.
# S4 fields with one climate system) never appear here at all.
OPTIONAL_ENTITY_KEYS: FrozenSet[str] = frozenset({
    "dm_start_heating",       # valfri, on/off-kompressor, snabbstart eller elpatronvakt
    "dm_diff_start_additive", # valfri, elpatronvakt + NibeGW (saknas på F370/F470)
    "price_sensor",           # valfri
    "house_power_sensor",     # extern elmätare, additiv
    "pump_power_sensor",      # extern elmätare, additiv
    "pump_power_sensor_2",    # valfri
    "weather_entity",         # valfri
    "extra_room_1", "extra_room_2",
    "away_mode_entity",
    "co2_sensor", "humidity_sensor",
    "indoor_temp_s2", "indoor_temp_s3", "indoor_temp_s4",
    "hotwater_temp_lux",
    "fan_speed_mode",
    "alarm_class1", "defrosting",  # v1.9.22, S-series / myUplink
    "pump_operating_mode",              # v1.9.22, F-series 47137, read only
    "compressor_starts_total", "compressor_hours_total", "compressor_hours_hw",  # v1.9.22 health
    "hot_gas_temp", "suction_gas_temp", "condenser_out_temp",
})


def gate_context_from_config(
    config: Optional[Dict[str, Any]],
    *,
    model_spec: Optional[Dict[str, Any]] = None,
    model_id: Optional[str] = None,
    climate_systems: Optional[int] = None,
    connection_type: Optional[str] = None,
    pump_series: Optional[str] = None,
) -> Dict[str, Any]:
    """Build the activation-gate context for a config.

    Same inputs as the UI field conditions in frontend/js/forms.js
    (getActiveEntityDefs): pump type / compressor type from the stored
    profile with the pump-model catalog as fallback, climate systems,
    boreholes, FLM flag, hot-water strategy, fast-start flag and the
    RMU-40 toggle. Explicit overrides win (used by /api/discover, where
    the request may ask for another model/connection than stored).
    """
    cfg = config if isinstance(config, dict) else {}
    prof = cfg.get("pump_profile") if isinstance(cfg.get("pump_profile"), dict) else {}
    mid = str(model_id or prof.get("model_id") or "custom").strip().lower()
    spec = model_spec if isinstance(model_spec, dict) else get_model_spec(mid)
    # The "custom" catalog entry is a template, not a real pump: it must
    # not dictate pump/compressor type (its compressor_type is "inverter").
    if not isinstance(spec, dict) or spec.get("id") == "custom":
        spec = {}
    spec = spec or {}

    def _clamped_int(raw: Any, lo: int, hi: int, default: int) -> int:
        try:
            return max(lo, min(hi, int(raw)))
        except (TypeError, ValueError):
            return default

    hw = cfg.get("hotwater") if isinstance(cfg.get("hotwater"), dict) else {}
    price = cfg.get("price") if isinstance(cfg.get("price"), dict) else {}
    saf = cfg.get("safety") if isinstance(cfg.get("safety"), dict) else {}
    rmu = cfg.get("rmu40") if isinstance(cfg.get("rmu40"), dict) else {}
    return {
        "pump_type": str(
            prof.get("pump_type") or spec.get("pump_type") or "ground"
        ).strip().lower(),
        "compressor_type": str(
            prof.get("compressor_type") or spec.get("compressor_type") or "on_off"
        ).strip().lower(),
        "climate_systems": _clamped_int(
            climate_systems if climate_systems is not None else prof.get("climate_systems"),
            1, 4, 1,
        ),
        "boreholes": _clamped_int(prof.get("boreholes"), 1, 2, 1),
        "has_flm": bool(prof.get("has_flm", False)),
        "hw_strategy": str(hw.get("strategy") or "vv_ai").strip().lower(),
        "fast_start_dm_enabled": bool(price.get("fast_start_dm_enabled", False)),
        "heater_guard_enabled": bool(saf.get("heater_guard_enabled", False)),
        "rmu_enabled": bool(rmu.get("enabled", False)),
        "connection_type": str(
            connection_type or prof.get("connection_type") or "auto"
        ).strip().lower(),
        "pump_series": str(
            pump_series or prof.get("pump_series") or "auto"
        ).strip().lower(),
        "supports_rmu40": True if not spec else bool(spec.get("supports_rmu40", True)),
    }


def entity_key_active(entity_key: str, gate_ctx: Optional[Dict[str, Any]] = None) -> bool:
    """True when the function behind entity_key is enabled.

    Mirrors the field-visibility conditions in frontend/js/forms.js
    (getActiveEntityDefs). Unknown keys are active: never block or clear
    a mapping for a key whose activation condition is unknown.
    """
    ctx = gate_ctx or {}
    key = str(entity_key or "")
    ptype = str(ctx.get("pump_type") or "ground").strip().lower()
    cpr = str(ctx.get("compressor_type") or "on_off").strip().lower()
    try:
        systems = max(1, min(4, int(ctx.get("climate_systems") or 1)))
    except (TypeError, ValueError):
        systems = 1
    try:
        boreholes = max(1, min(2, int(ctx.get("boreholes") or 1)))
    except (TypeError, ValueError):
        boreholes = 1
    # Same as UI hasVent: exhaust-air pump, or ground source with FLM.
    has_vent = ptype == "exhaust" or (ptype == "ground" and bool(ctx.get("has_flm")))
    # Same as UI rmuEnabled: RMU-40 toggled on, local NibeGW, F-series,
    # and a model that supports RMU-40.
    rmu_ok = (
        bool(ctx.get("rmu_enabled"))
        and str(ctx.get("connection_type") or "").strip().lower() == "nibegw"
        and str(ctx.get("pump_series") or "").strip().lower() != "s_series"
        and ctx.get("supports_rmu40", True) is not False
    )
    hw_vv_ai = str(ctx.get("hw_strategy") or "vv_ai").strip().lower() == "vv_ai"
    conn = str(ctx.get("connection_type") or "").strip().lower()

    if key == "rmu40_sensor_s1":
        return rmu_ok
    if key == "rmu40_sensor_s2":
        return rmu_ok and systems >= 2
    if key == "rmu40_sensor_s3":
        return rmu_ok and systems >= 3
    if key == "rmu40_sensor_s4":
        return rmu_ok and systems >= 4
    if key in {
        "supply_temp_s2", "calc_supply_s2", "curve_offset_s2",
        "heat_curve_write_s2", "room_sensor_use_s2",
        "room_sensor_factor_s2", "indoor_temp_s2",
    }:
        return systems >= 2
    if key in {
        "supply_temp_s3", "calc_supply_s3", "curve_offset_s3",
        "heat_curve_write_s3", "room_sensor_use_s3",
        "room_sensor_factor_s3", "indoor_temp_s3",
    }:
        return systems >= 3
    if key in {
        "supply_temp_s4", "calc_supply_s4", "curve_offset_s4",
        "heat_curve_write_s4", "room_sensor_use_s4",
        "room_sensor_factor_s4", "indoor_temp_s4",
    }:
        return systems >= 4
    if key in {"brine_in", "brine_out", "brine_pump_speed"}:
        return ptype == "ground"
    if key in {"brine_in_2", "brine_out_2"}:
        return ptype == "ground" and boreholes >= 2
    if key in {"exhaust_temp", "extract_temp", "fan_speed_mode", "co2_sensor", "humidity_sensor"}:
        return has_vent
    if key == "evaporator_temp":
        # v1.9.22 (#29): exhaust-air pumps (F370/F470/F730/F750, S735) have
        # an evaporator BT16 (40020) too, not only air/water outdoor units.
        return ptype in ("air_water", "exhaust")
    if key == "pump_power_sensor_2":
        return ptype == "air_water"
    if key == "compressor_state":
        return cpr == "on_off"
    if key == "compressor_freq":
        return cpr == "inverter"
    if key == "dm_start_heating":
        return (
            cpr == "on_off"
            or bool(ctx.get("fast_start_dm_enabled"))
            or bool(ctx.get("heater_guard_enabled"))
        )
    if key == "dm_diff_start_additive":
        return (
            bool(ctx.get("heater_guard_enabled"))
            and conn == "nibegw"
            and str(ctx.get("pump_series") or "").strip().lower() != "s_series"
        )
    if key == "hotwater_period":
        return conn == "nibegw"
    if key in {"hw_stop_eco", "hw_stop_normal", "hw_stop_lux"}:
        return hw_vv_ai
    return True


def _extract_meta(entity_obj: Dict[str, Any]) -> Tuple[str, str, str, str, str, str, Dict[str, Any]]:
    eid = str(entity_obj.get("entity_id") or "").strip()
    domain = str(entity_obj.get("domain") or (eid.split(".", 1)[0] if "." in eid else "")).strip().lower()
    attrs = entity_obj.get("attributes") if isinstance(entity_obj.get("attributes"), dict) else {}
    fname = str(entity_obj.get("friendly_name") or attrs.get("friendly_name") or eid).strip()
    unit = str(entity_obj.get("unit") if entity_obj.get("unit") is not None else attrs.get("unit_of_measurement", "")).strip().lower()
    dc = str(entity_obj.get("device_class") if entity_obj.get("device_class") is not None else attrs.get("device_class", "")).strip().lower()
    state = str(entity_obj.get("state") if entity_obj.get("state") is not None else "").strip()
    return eid, domain, fname, unit, dc, state, attrs


def validate_entity_id_format(entity_id: str) -> bool:
    return bool(ENTITY_ID_RE.match(str(entity_id or "").strip()))


def validate_entity_mapping_domain(entity_key: str, entity_id: Any) -> Tuple[bool, str]:
    """Validate format and HA domain of a configured entity mapping value."""
    if not isinstance(entity_id, str):
        return False, f"Invalid type for 'entities.{entity_key}': expected string"
    eid = entity_id.strip()
    if not eid:
        return True, ""
    if not validate_entity_id_format(eid):
        return False, f"Invalid entity_id format for 'entities.{entity_key}': {eid!r}"
    spec = ENTITY_SPECS.get(entity_key)
    if not spec:
        return True, ""
    domain = eid.split(".", 1)[0].lower()
    allowed = spec.get("domains") or ()
    if allowed and domain not in allowed:
        expected = "/".join(f"{d}.*" for d in allowed)
        return False, f"Incompatible domain '{domain}' for 'entities.{entity_key}' (expected {expected})"
    return True, ""


def validate_entity_candidate(
    entity_key: str,
    entity_obj: Dict[str, Any],
    *,
    strict_semantic: bool = False,
) -> Tuple[bool, str]:
    """Validate whether a Home Assistant entity state/catalog object fits entity_key."""
    spec = ENTITY_SPECS.get(entity_key)
    if not spec:
        return True, ""
    eid, domain, fname, unit, dc, state_str, attrs = _extract_meta(entity_obj)
    if not eid:
        return False, "missing entity_id"
    allowed_domains = spec.get("domains") or ()
    if allowed_domains and domain not in allowed_domains:
        return False, f"domain '{domain}' not in {allowed_domains}"

    forbidden_dc = spec.get("forbidden_device_classes") or frozenset()
    if dc and dc in forbidden_dc:
        return False, f"incompatible device_class '{dc}'"

    forbidden_units = spec.get("forbidden_units") or frozenset()
    if unit and unit in forbidden_units:
        return False, f"incompatible unit '{unit}'"

    excl = spec.get("exclude_re")
    text = f"{eid} {fname}".lower()
    if excl and excl.search(text):
        return False, f"excluded keyword match in {eid}"

    kind = spec.get("semantic_kind")
    if kind == "dm_start_heating":
        if strict_semantic:
            has_dm_unit = unit in DM_UNITS
            has_explicit_dm_start = bool(_DM_START_EXPLICIT_RE.search(text))
            if not (has_dm_unit or has_explicit_dm_start):
                return False, "lacks DM/GM unit or explicit start-GM wording"
        return True, ""

    if kind == "dm_diff_start_additive":
        if strict_semantic:
            has_dm_unit = unit in DM_UNITS
            has_explicit = bool(_DM_DIFF_ADD_EXPLICIT_RE.search(text))
            if not (has_dm_unit or has_explicit):
                return False, "lacks DM/GM unit or explicit diff-start-add wording"
        return True, ""

    if kind in ("degree_minutes", "degree_minutes_write"):
        if strict_semantic:
            has_dm_unit = unit in DM_UNITS
            has_dm_text = bool(re.search(r"degree.*minute|gradminut|43005|40940", text, re.IGNORECASE))
            if not (has_dm_unit or has_dm_text):
                return False, "lacks DM/GM unit or degree-minute wording"
        return True, ""

    if kind == "alarm":
        if unit:
            return False, f"alarm entity must not have measurement unit '{unit}'"
        return True, ""

    if kind in ("power_total", "heater_power"):
        if "wh" in unit or "°" in unit or unit in {"h", "hr", "hrs", "hours", "hz", "dm", "gm"}:
            return False, f"incompatible power unit '{unit}'"
        if dc and dc != "power":
            return False, f"incompatible power device_class '{dc}'"
        if strict_semantic and not unit and dc != "power":
            if not re.search(r"power|effekt|additional.*heat|elpatron|43084", text):
                return False, "lacks power unit/device_class"
        return True, ""

    if kind == "price":
        has_price_list = any(
            isinstance(attrs.get(ak), list) and len(attrs.get(ak)) > 0
            for ak in ("raw_today", "today", "prices")
        )
        if not has_price_list:
            if dc and dc != "monetary":
                return False, f"incompatible price device_class '{dc}'"
            if re.match(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", state_str):
                return False, "timestamp state is not numeric price"
            if unit and not re.search(r"kr|sek|eur|nok|dkk|öre|ore|cent|kwh|mwh", unit):
                return False, f"incompatible price unit '{unit}'"
        return True, ""

    if kind == "temperature" and strict_semantic:
        if dc == "temperature" or unit in TEMP_UNITS or "°" in unit:
            return True, ""
        if entity_key == "indoor_target_s1":
            return bool(re.search(r"temp|target|m.l|setpoint|b.rv|rum|room|inne|indoor", text)), "lacks temperature metadata"
        if entity_key.startswith(("indoor_temp_", "extra_room_")):
            return bool(re.search(r"temp|aqara|\brum\b|room|\binne\b|indoor", text)), "lacks temperature metadata"
        return bool(
            re.search(
                r"\bbt\d|temp|framledning|retur|supply|return|brine|outdoor|utetemp|hot.*water|varmvatten|stop|rmu|evaporator|f.r.ngare|exhaust|extract|fr.nluft|avluft|calc|ber\.|10[0-3]60|400\d\d|300\d\d|470\d\d|4737\d",
                text,
            )
        ), "lacks temperature metadata"

    if kind == "compressor_freq" and strict_semantic:
        return bool(dc == "frequency" or unit == "hz" or re.search(r"freq|frekvens|hz|43136|41778", text)), "lacks Hz metadata"

    if kind == "room_guard":
        if "°" in unit or unit in TEMP_UNITS or dc == "temperature":
            return False, "temperature sensor mapped to Nibe room-guard setting"

    return True, ""


def validate_runtime_entity_value(
    entity_key: str,
    state_obj: Dict[str, Any],
    parsed_val: Optional[float],
) -> Tuple[Optional[float], Optional[str]]:
    """Validate mapped HA state metadata & physical value bounds at runtime."""
    ok, reason = validate_entity_candidate(entity_key, state_obj, strict_semantic=False)
    if not ok:
        return None, reason
    if parsed_val is None:
        return None, None
    try:
        num = float(parsed_val)
    except (TypeError, ValueError):
        return None, "non-numeric value"
    if not math.isfinite(num):
        return None, "non-finite value"
    spec = ENTITY_SPECS.get(entity_key) or {}
    bounds = spec.get("value_range")
    if bounds is not None:
        lo, hi = bounds
        if num < lo or num > hi:
            return None, f"value {num} outside expected range {lo}..{hi}"
    return num, None


_REG5_RE = re.compile(r"(?<![0-9])[134]\d{4}(?![0-9])")

# v1.9.9: signals that a *stored* entity id comes from the myUplink
# integration rather than local Modbus/NibeGW. myUplink publishes its
# parameters by name (e.g. "number.nibe_f1245_current_value",
# "number.nibe_f1245_heating_offset_climate_system_1",
# "select.nibe_f1245_comfort_mode",
# "sensor.nibe_f1245_calculated_supply_climate_system_1") with NO register
# number in the id, while local Modbus/NibeGW entities carry a 5-digit
# register (30001, 40030, 43005, ...) or "nibegw"/"modbus" in the id.
_MYUPLINK_STRONG_ID_MARKERS: Tuple[str, ...] = (
    "myuplink",
    "climate_system_",
    "current_value",
    "aktuellt_varde",
    "comfort_mode",
    "komfortlage",
)
_MYUPLINK_NAME_SLUGS: Tuple[str, ...] = (
    "supply_line",
    "calculated_supply",
    "degree_minutes",
    "start_compressor",
    "heating_curve",
    "heating_offset",
    "allow_heating",
    "hot_water_demand",
    "status_compressor",
    "current_outd_temp",
    "heating_including",
)

# P2-9 (v1.9.13): name slugs that are specific enough to myUplink
# parameter names that ONE hit (with no local register/marker at all)
# identifies a myUplink config. Generic slugs such as "supply_line" or
# "calculated_supply" stay weak: a single weak hit still needs a second
# one, because those words can appear in local entity names too.
_MYUPLINK_STRONG_NAME_SLUGS: Tuple[str, ...] = (
    "heating_offset",
    "heating_curve",
    "hot_water_demand",
    "start_compressor",
)

# P2-8 (v1.9.13): known myUplink parameter-name fragments per writable
# key. A myUplink write target must carry one of these (or, for
# climate-system keys, the matching climate_system_N marker — see
# check_climate_system_match). Pure semantic wording (e.g. any entity
# whose name contains "offset") is no longer enough for myUplink, where
# there are no verified registers to fall back on: a mis-mapped entity
# (cooling offset, calibration value) used to slip through here. Keys
# without a known myUplink parameter name keep the semantic check.
#
# Audit (review, v1.9.13, P1-1/P2-3): every key in this allowlist was
# checked against the discovery/semantic regexes (_WRITE_SEMANTIC_PATTERNS
# and the frontend WRITE_SEMANTIC_PATTERNS) for names the allowlist would
# reject although discovery accepts them. Findings: hotwater_demand_mode
# missed "comfort_mode"/"comfort"/"komfortlage" (fixed above — Oscar's
# select.nibe_s325_comfort_mode); degree_minutes_write missed the Swedish
# "aktuellt_varde" (fixed above). curve_offset_* deliberately has NO bare
# "offset" slug: a bare "offset" entity has no myUplink parameter evidence
# (cooling offset, calibration) and stays blocked — such a mapping is
# instead surfaced as a config warning at load (config_store:
# _blocked_write_mapping_warnings) so the user sees it. All other
# writable keys (stop_heating_write, hotwater_temp_lux, hotwater_period,
# fan_speed_mode, allow_heating_switch, ...) are not in this allowlist
# and keep the semantic-only check, so the same false-blocking error
# class cannot occur for them.
_MYUPLINK_WRITE_PARAM_SLUGS: Dict[str, Tuple[str, ...]] = {
    "curve_offset_s1": ("heating_offset", "kurvjustering", "forskjutning"),
    "curve_offset_s2": ("heating_offset", "kurvjustering", "forskjutning"),
    "curve_offset_s3": ("heating_offset", "kurvjustering", "forskjutning"),
    "curve_offset_s4": ("heating_offset", "kurvjustering", "forskjutning"),
    "heat_curve_write_s1": ("heating_curve",),
    "heat_curve_write_s2": ("heating_curve",),
    "heat_curve_write_s3": ("heating_curve",),
    "heat_curve_write_s4": ("heating_curve",),
    "degree_minutes_write": ("degree_minutes", "current_value", "aktuellt_varde"),
    # P1 (review, v1.9.13): "comfort_mode"/"comfort" were missing here,
    # so Oscar Sandstedt's own myUplink hot-water entity
    # (select.nibe_s325_comfort_mode) failed validation although the
    # discovery regexes (comfort.*mode) and the frontend write semantics
    # accept it. "komfortlage" is the Swedish myUplink parameter name
    # (cf. _MYUPLINK_STRONG_ID_MARKERS). A bare "comfort" slug is safe
    # here: the semantic-wording check after this one still requires
    # "comfort mode" / hot-water wording for this key.
    "hotwater_demand_mode": ("hot_water_demand", "hot_water_mode", "hotwater_mode", "hw_mode", "hot_water", "comfort_mode", "comfort", "komfortlage"),
}


def detect_myuplink_config_entities(entities: Any) -> Tuple[bool, str]:
    """Detect whether already-configured entity ids come from myUplink.

    Used when migrating a legacy ``connection_type: "auto"``: a myUplink
    user must land on ``"myuplink"``, not on the pump model's default
    local connection (``modbus_tcp`` for S-series). Returns
    ``(is_myuplink, reason)``.

    A bare register id such as ``sensor.degree_minutes_40012`` is
    deliberately NOT a myUplink signal on its own: it is valid under
    both the modbus_tcp and the myuplink profile, so it cannot decide
    the migration. A config whose only filled entities are bare register
    ids therefore still migrates to the model default, and the user has
    to pick myuplink explicitly in the guide.
    """
    if not isinstance(entities, dict):
        return False, "no configured entities"
    strong_hits: list[str] = []
    name_hits: list[str] = []
    local_hits: list[str] = []
    for value in entities.values():
        if not isinstance(value, str) or not value.strip():
            continue
        text = value.strip().lower()
        if "nibegw" in text or "modbus" in text or _REG5_RE.search(text):
            local_hits.append(value.strip())
            continue
        for marker in _MYUPLINK_STRONG_ID_MARKERS:
            if marker in text:
                strong_hits.append(value.strip())
                break
        else:
            for slug in _MYUPLINK_NAME_SLUGS:
                if slug in text:
                    name_hits.append(value.strip())
                    break
    if strong_hits and not local_hits:
        return True, f"explicit myUplink naming in {strong_hits[0]!r}"
    if strong_hits and local_hits:
        return False, "mixed myUplink/local entity ids — ambiguous, keeping model default"
    # P2-9 (v1.9.13): a single STRONG name slug (myUplink-specific
    # parameter wording such as "heating_offset") with no local traces
    # at all is enough — the old ">= 2 name hits" rule missed real
    # single-entity myUplink configs (e.g. only the curve offset was
    # mapped). Weak slugs still need a second hit. Bare register ids
    # and an empty config stay undecidable (fail-closed, model default).
    strong_name_hits = [
        h for h in name_hits
        if any(slug in h.lower() for slug in _MYUPLINK_STRONG_NAME_SLUGS)
    ]
    if strong_name_hits and not local_hits:
        return True, f"myUplink parameter naming in {strong_name_hits[0]!r}, no local registers"
    if len(name_hits) >= 2 and not local_hits:
        return True, f"name-based myUplink parameters ({len(name_hits)} configured, e.g. {name_hits[0]!r}), no local registers"
    if local_hits:
        return False, "configured entities carry local Modbus/NibeGW registers"
    return False, "no myUplink traces in configured entities"


VALID_CONNECTION_TYPES: FrozenSet[str] = frozenset({"nibegw", "modbus_tcp", "myuplink", "auto"})

_COMMON_WRITABLE_KEYS: Tuple[str, ...] = (
    "curve_offset_s1",
    "curve_offset_s2",
    "curve_offset_s3",
    "curve_offset_s4",
    "heat_curve_write_s1",
    "heat_curve_write_s2",
    "heat_curve_write_s3",
    "heat_curve_write_s4",
    "stop_heating_write",
    "stop_additive_write",
    "min_supply_s1_write",
    "max_supply_s1_write",
    "degree_minutes_write",
    "hotwater_demand_mode",
    "hotwater_temp_lux",
    "fan_speed_mode",
    "allow_heating_switch",
)

# v1.9.15 write gate. "writable_keys" above only says which writable
# entities may be MAPPED (and read back) for a profile. What NibePilot may
# physically WRITE is much smaller: only what the optimisation needs, and
# only on the combination verified on a real pump (F-series via NibeGW).
# Heating curve slope, stop temperatures, min/max supply and degree minutes
# are never written: an S735 field report ended with max supply S1 = 20 °C
# and heating stopped. S-series (Modbus TCP) and myUplink are monitor-only
# until a tester confirms the registers on a real pump.
_NIBEGW_AUTO_WRITE_KEYS: Tuple[str, ...] = (
    "curve_offset_s1",
    "curve_offset_s2",
    "curve_offset_s3",
    "curve_offset_s4",
    "hotwater_demand_mode",
    "hotwater_temp_lux",
    "hotwater_period",
    "fan_speed_mode",
    # v1.9.22: only for restoring Allow heating to ON (one-time after the
    # summer-mode removal, and the backup restore when leaving Active
    # control). The automation never turns it OFF.
    "allow_heating_switch",
    "rmu40_sensor_s1",
    "rmu40_sensor_s2",
    "rmu40_sensor_s3",
    "rmu40_sensor_s4",
)

NEVER_WRITTEN_KEYS: FrozenSet[str] = frozenset({
    "heat_curve_write_s1",
    "heat_curve_write_s2",
    "heat_curve_write_s3",
    "heat_curve_write_s4",
    "stop_heating_write",
    "stop_additive_write",
    "min_supply_s1_write",
    "max_supply_s1_write",
    "degree_minutes_write",
})

_NIBEGW_VERIFIED_REGISTERS: Dict[str, Tuple[str, ...]] = {
    "outdoor_temp": ("40004",),
    "supply_temp_s1": ("40008", "40047"),  # 40047 = BT61 after diverter valve on F750 (#6)
    "return_temp": ("40012", "40048"),  # 40048 = BT62 return line S1 on F750 (#6)
    "calc_supply_s1": ("43009",),
    "supply_temp_s2": ("40007",),
    "calc_supply_s2": ("43008",),
    "supply_temp_s3": ("40006",),
    "calc_supply_s3": ("43007",),
    "supply_temp_s4": ("40005",),
    "calc_supply_s4": ("43006",),
    "brine_in": ("40015",),
    "brine_out": ("40016",),
    "exhaust_temp": ("40025",),
    "extract_temp": ("40026",),
    # 40020 = EB100-BT16 on F1x55/F370/F470/F730/F750; 44363 = EB101-EP14-BT16
    # (outdoor unit F2040/F2050/F2120) on VVM and SMO 40 (yozik04/nibe 2.27.0).
    "evaporator_temp": ("40020", "44363"),
    "hotwater_top": ("40013",),
    "hotwater_charging": ("40014",),
    "hw_stop_eco": ("47049",),
    "hw_stop_normal": ("47048",),
    "hw_stop_lux": ("47047",),
    "heat_curve_s1": ("47007",),
    "degree_minutes": ("43005",),
    "dm_start_heating": ("47206",),
    "dm_diff_start_additive": ("48072",),
    "compressor_freq": ("43136", "41778"),
    "compressor_state": ("43427",),
    "supply_pump_speed": ("43437", "43181"),  # 43181 = charge pump GP1 on F730/F750 (#61)
    "brine_pump_speed": ("43439",),
    "heater_power": ("43084",),
    "priority_mode": ("43086",),
    "alarm_number": ("45001",),
    "curve_offset_s1": ("47011",),
    "curve_offset_s2": ("47010",),
    "curve_offset_s3": ("47009",),
    "curve_offset_s4": ("47008",),
    "heat_curve_write_s1": ("47007",),
    "heat_curve_write_s2": ("47006",),
    "heat_curve_write_s3": ("47005",),
    "heat_curve_write_s4": ("47004",),
    "stop_heating_write": ("47375",),
    "stop_additive_write": ("47376",),
    "min_supply_s1_write": ("47015",),
    "max_supply_s1_write": ("47019",),
    "degree_minutes_write": ("43005",),
    "hotwater_demand_mode": ("47041",),
    "hotwater_temp_lux": ("48132",),
    "hotwater_period": ("47134",),
    "fan_speed_mode": ("47260",),
    "allow_heating_switch": ("47371",),
    "pump_operating_mode": ("47137",),
    "compressor_starts_total": ("43416", "44069"),
    "compressor_hours_total": ("43420", "44071"),
    "compressor_hours_hw": ("43424", "44073"),
    "hot_gas_temp": ("40018", "44059"),
    "suction_gas_temp": ("40022", "44061"),
    "condenser_out_temp": ("40017", "44058"),
    "rmu40_sensor_s1": ("10060",),
    "rmu40_sensor_s2": ("10160",),
    "rmu40_sensor_s3": ("10260",),
    "rmu40_sensor_s4": ("10360",),
    "room_sensor_use_s1": ("47394",),
    "room_sensor_use_s2": ("47393",),
    "room_sensor_use_s3": ("47392",),
    "room_sensor_use_s4": ("47391",),
    "room_sensor_factor_s1": ("47402",),
    "room_sensor_factor_s2": ("47401",),
    "room_sensor_factor_s3": ("47400",),
    "room_sensor_factor_s4": ("47399",),
}

_MODBUS_TCP_VERIFIED_REGISTERS: Dict[str, Tuple[str, ...]] = {
    # v1.9.15: checked against yozik04/nibe nibe/data/s1155_s1255.json,
    # s735.json, s320_s325.json and s2125.json (the files Home Assistant's
    # Nibe Heat Pump integration uses). The HA entity suffix is the key in
    # those files. 30005 = EP21-BT2 (accessory), 40026/40030 = climate
    # system 2, 40056 = external adjustment with room sensor S1 and 40940 =
    # EB103/104-GP12 on Modbus TCP, so none of those are accepted for S1.
    "outdoor_temp": ("30002",),
    "supply_temp_s1": ("30006", "31691"),  # 31691 = EB100-BT2 on S-series (#55)
    "return_temp": ("30008",),
    "hotwater_top": ("30009",),
    "hotwater_charging": ("30010",),
    "brine_in": ("30011",),
    "brine_out": ("30012",),
    "exhaust_temp": ("30020",),
    "extract_temp": ("30021",),
    "priority_mode": ("31029",),
    "alarm_number": ("31976",),
    "alarm_class1": ("32196",),
    "defrosting": ("31820",),
    # v1.9.22 mapping audit (yozik04/nibe 2.27.0: s1155_s1255, s1156_s1256,
    # s735, s320_s325): calculated supply, current compressor frequency
    # (31804 on VVM S320/S325 with an outdoor unit), internal additional
    # heat power and the GP1/GP2 pump speeds.
    "calc_supply_s1": ("31018",),
    "compressor_freq": ("31047", "31804"),
    "heater_power": ("31028",),
    "supply_pump_speed": ("31103", "31637"),  # 31637 = GP1 on VVM S320/S325/S2125 (#58)
    "brine_pump_speed": ("31105",),
    # v1.9.22: outdoor-unit / compressor-module BT16 (EB101 on VVM S/SMO S,
    # EP15/EP14 on S735) - never S135 (30363, exhaust-air recovery module);
    # 40105 "Ventilation mode" is the fan mode; 40698 "More hot water" is
    # the mode, 40226 is only its duration in minutes.
    "evaporator_temp": ("31623", "31625", "31627"),
    "fan_speed_mode": ("40105",),
    "hotwater_temp_lux": ("40698",),
    # Oscar's VVM S325 register export (2026-10-10): Nibe ID 11 = Gradminuter
    # (HA 40012), but ID 18 (HA 40019) is "Begränsning GM" (DM limit) on his
    # firmware, although yozik04/nibe calls 40019 "Degree minutes (16 bit)".
    # Only 40012 is accepted until that conflict is settled.
    "degree_minutes": ("40012",),
    "heat_curve_s1": ("40027",),
    "heat_curve_write_s1": ("40027",),
    "curve_offset_s1": ("40031",),
    "hotwater_demand_mode": ("40057",),
    "hw_stop_lux": ("40063",),
}

_NIBEGW_ONLY_REGISTERS: FrozenSet[str] = frozenset({
    reg for regs in _NIBEGW_VERIFIED_REGISTERS.values() for reg in regs
}) - frozenset({"40012", "40026"})  # 40012=BT3 on F vs DM on S; 40026=BT21 on F vs Heat Curve on S

_S_SERIES_ONLY_REGISTERS: FrozenSet[str] = frozenset({
    # NOTE: "40026"/"40030" are deliberately NOT in this set: 40026 is
    # also the F-series (NibeGW) extract-air register, so rejecting it
    # here would break F1245 extract_temp. The new S-only registers
    # 40027/40031/40057/40063 have no F-series use.
    "40027", "40031", "40056", "40057", "40697", "40698", "40940", "40159", "40063",
})
_UNVERIFIED_BARE_REGISTERS: FrozenSet[str] = frozenset({"40159"})
# v1.9.50 (#58): verified against yozik04/nibe nibe/data/*.json:
# s320_s325.json and s2125.json expose 31637 as "Heating medium pump speed (GP1)".
# smos40.json exposes 31637 as "Charge pump speed (EB101-GP12)" (NOT GP1), and
# s1155_s1255/s1156_s1256/s735 do not have 31637 at all (only 31103).
_S_GP1_31637_MODELS: FrozenSet[str] = frozenset({"f2050_vvm_s", "s2125_vvm_s"})

CONNECTION_PROFILES: Dict[str, Dict[str, Any]] = {
    "nibegw": {
        "id": "nibegw",
        "label_sv": "NibeGW / MODBUS40 (F-serie, lokal)",
        "label_en": "NibeGW / MODBUS40 (F-series, local)",
        "supported_series": ("f_series",),
        "supports_rmu40": True,
        "supports_hw_period": True,
        "min_write_interval_min": 1.0,
        "writable_keys": _COMMON_WRITABLE_KEYS + (
            "hotwater_period",
            "rmu40_sensor_s1",
            "rmu40_sensor_s2",
            "rmu40_sensor_s3",
            "rmu40_sensor_s4",
        ),
        "auto_write_keys": _NIBEGW_AUTO_WRITE_KEYS,
        "alarm_domains": ("sensor",),
        "verified_registers": _NIBEGW_VERIFIED_REGISTERS,
    },
    "modbus_tcp": {
        "id": "modbus_tcp",
        "label_sv": "Modbus TCP (S-serie, lokal)",
        "label_en": "Modbus TCP (S-series, local)",
        "supported_series": ("s_series",),
        "supports_rmu40": False,
        "supports_hw_period": False,
        "min_write_interval_min": 1.0,
        "writable_keys": _COMMON_WRITABLE_KEYS,
        "auto_write_keys": (),  # v1.9.15: monitor only until verified on a real S pump
        "alarm_domains": ("sensor",),
        "verified_registers": _MODBUS_TCP_VERIFIED_REGISTERS,
    },
    "myuplink": {
        "id": "myuplink",
        "label_sv": "myUplink (Moln / Distans via HA)",
        "label_en": "myUplink (Cloud / Remote via HA)",
        "supported_series": ("f_series", "s_series"),
        "supports_rmu40": False,
        "supports_hw_period": False,
        "min_write_interval_min": 15.0,
        "writable_keys": _COMMON_WRITABLE_KEYS,
        "auto_write_keys": (),  # v1.9.15: monitor only, myUplink ids differ per model
        "alarm_domains": ("binary_sensor", "sensor"),
        "verified_registers": {},
    },
}


def _parse_explicit_climate_systems_count(raw_val: Any) -> Optional[int]:
    if raw_val is None or isinstance(raw_val, bool):
        return None
    if isinstance(raw_val, float):
        if raw_val != raw_val or raw_val in (float("inf"), float("-inf")) or not raw_val.is_integer():
            return None
        val = int(raw_val)
    elif isinstance(raw_val, int):
        val = raw_val
    else:
        s = str(raw_val).strip()
        if not s or not re.match(r"^\d+$", s):
            return None
        val = int(s)
    return val if 1 <= val <= 4 else None


def resolve_mapping_profile(config: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Resolve the active connection/mapping profile strictly from config.pump_profile."""
    from backend.pump_models import infer_pump_series

    cfg = config if isinstance(config, dict) else {}
    prof = cfg.get("pump_profile")
    if not isinstance(prof, dict):
        return {
            "id": "unknown",
            "connection_type": "unknown",
            "effective_series": "auto",
            "climate_systems": None,
            "verified": False,
            "reason": "missing_pump_profile",
            "supports_rmu40": False,
            "supports_hw_period": False,
            "min_write_interval_min": 15.0,
            "writable_keys": (),
            "alarm_domains": ("binary_sensor", "sensor"),
            "verified_registers": {},
        }

    climate_systems = _parse_explicit_climate_systems_count(prof.get("climate_systems"))
    conn_type = str(prof.get("connection_type") or "").strip().lower()
    raw_series = str(prof.get("pump_series") or "auto").strip().lower()
    mid = str(prof.get("model_id") or "").strip().lower()
    mname = str(prof.get("model_name") or "").strip()
    if raw_series in ("f_series", "s_series"):
        eff_series = raw_series
    else:
        eff_series = infer_pump_series(model_id=mid, model_name=mname)

    if conn_type not in CONNECTION_PROFILES:
        return {
            "id": "unknown",
            "connection_type": conn_type or "auto",
            "effective_series": eff_series,
            "climate_systems": climate_systems,
            "verified": False,
            "reason": "unknown_connection_type",
            "supports_rmu40": False,
            "supports_hw_period": False,
            "min_write_interval_min": 15.0,
            "writable_keys": (),
            "alarm_domains": ("binary_sensor", "sensor"),
            "verified_registers": {},
        }

    prof_def = CONNECTION_PROFILES[conn_type]
    supported = prof_def["supported_series"]
    if len(supported) == 1:
        if eff_series not in supported:
            mismatch_reason = (
                "series_connection_mismatch"
                if eff_series in ("f_series", "s_series")
                else "unknown_pump_series"
            )
            return {
                "id": "unknown",
                "connection_type": conn_type,
                "effective_series": eff_series,
                "climate_systems": climate_systems,
                "verified": False,
                "reason": mismatch_reason,
                "supports_rmu40": False,
                "supports_hw_period": False,
                "min_write_interval_min": 15.0,
                "writable_keys": (),
                "alarm_domains": ("binary_sensor", "sensor"),
                "verified_registers": {},
            }
    elif eff_series in ("f_series", "s_series") and eff_series not in supported:
        return {
            "id": "unknown",
            "connection_type": conn_type,
            "effective_series": eff_series,
            "climate_systems": climate_systems,
            "verified": False,
            "reason": "series_connection_mismatch",
            "supports_rmu40": False,
            "supports_hw_period": False,
            "min_write_interval_min": 15.0,
            "writable_keys": (),
            "alarm_domains": ("binary_sensor", "sensor"),
            "verified_registers": {},
        }

    return {
        "id": conn_type,
        "connection_type": conn_type,
        "effective_series": eff_series,
        "model_id": mid,
        "climate_systems": climate_systems,
        "verified": True,
        "reason": "",
        "supports_rmu40": bool(prof_def["supports_rmu40"]),
        "supports_hw_period": bool(prof_def["supports_hw_period"]),
        "min_write_interval_min": float(prof_def["min_write_interval_min"]),
        "writable_keys": prof_def["writable_keys"],
        "auto_write_keys": _auto_write_keys_for(conn_type, eff_series, prof, prof_def),
        "alarm_domains": prof_def["alarm_domains"],
        "verified_registers": prof_def["verified_registers"],
        "s_control_beta": _s_beta_on(conn_type, eff_series, prof),
        "myuplink_control_beta": _myuplink_beta_on(conn_type, prof),
        "control_beta": (
            "s_modbus" if _s_beta_on(conn_type, eff_series, prof)
            else "myuplink" if _myuplink_beta_on(conn_type, prof)
            else ""
        ),
    }


# v1.9.17: S-series control beta. Opt-in only, Modbus TCP only, and only
# curve offset S1 on register 40031 (confirmed by yozik04/nibe and a real
# VVM S325 register export). Everything else stays monitor-only.
# v1.9.18: pump settings the person may change by hand in NibePilot,
# behind a confirmation, on F-series via NibeGW only. Automation never
# writes these (they stay in NEVER_WRITTEN_KEYS); only a write that runs
# inside manual_write_scope() passes the gate. Degree minutes are never
# written, not even by hand. Max change per write in the key's unit.
MANUAL_WRITE_MAX_DELTA: Dict[str, float] = {
    "heat_curve_write_s1": 3.0,
    "heat_curve_write_s2": 3.0,
    "heat_curve_write_s3": 3.0,
    "heat_curve_write_s4": 3.0,
    "stop_heating_write": 10.0,
    "stop_additive_write": 10.0,
    "min_supply_s1_write": 10.0,
    "max_supply_s1_write": 10.0,
}
MANUAL_WRITE_KEYS: FrozenSet[str] = frozenset(MANUAL_WRITE_MAX_DELTA)
_MANUAL_WRITE: ContextVar[bool] = ContextVar("_nibepilot_manual_write", default=False)


def _parse_float_attr(attrs: Any, key: str) -> Optional[float]:
    try:
        v = float((attrs or {}).get(key))
    except (TypeError, ValueError):
        return None
    return v if v == v else None


class manual_write_scope:
    """Mark the writes inside as started by the person, not automation."""

    def __enter__(self) -> "manual_write_scope":
        self._token = _MANUAL_WRITE.set(True)
        return self

    def __exit__(self, *exc: Any) -> None:
        _MANUAL_WRITE.reset(self._token)


def manual_write_profile_ok(profile: Optional[Dict[str, Any]]) -> Tuple[bool, str]:
    prof = profile or {}
    if not prof.get("verified"):
        return False, "anslutningsprofilen är inte verifierad"
    if str(prof.get("connection_type") or "") != "nibegw" or prof.get("s_control_beta"):
        return False, "manuella ändringar finns bara för F-serien via NibeGW"
    return True, ""


S_BETA_WRITE_KEYS: Tuple[str, ...] = ("curve_offset_s1",)
S_BETA_REQUIRED_REGISTERS: Dict[str, str] = {"curve_offset_s1": "40031"}


def _s_beta_on(conn_type: str, eff_series: str, prof: Any) -> bool:
    return (
        conn_type == "modbus_tcp"
        and eff_series == "s_series"
        and isinstance(prof, dict)
        and prof.get("s_control_beta") is True
    )


# v1.9.21: myUplink control beta. Opt-in only, curve offset S1 only, via
# the number entity Home Assistant's myUplink integration exposes. Some
# pumps accept writes through myUplink without a subscription, others need
# Premium; Home Assistant only creates a number entity when myUplink marks
# the point writable. Tighter caps, a longer read-back window and an
# automatic switch-off on the first failed read-back.
MYUPLINK_BETA_WRITE_KEYS: Tuple[str, ...] = ("curve_offset_s1",)
MYUPLINK_BETA_VERIFY_GIVE_UP_SEC = 600.0
MYUPLINK_BETA_MAX_WRITES_PER_DAY = 12
MYUPLINK_BETA_MAX_KELVIN_PER_DAY = 6.0


def _myuplink_beta_on(conn_type: str, prof: Any) -> bool:
    return conn_type == "myuplink" and isinstance(prof, dict) and prof.get("myuplink_control_beta") is True


def _auto_write_keys_for(conn_type: str, eff_series: str, prof: Any, prof_def: Dict[str, Any]) -> Tuple[str, ...]:
    if _s_beta_on(conn_type, eff_series, prof):
        return S_BETA_WRITE_KEYS
    if _myuplink_beta_on(conn_type, prof):
        return MYUPLINK_BETA_WRITE_KEYS
    return tuple(prof_def.get("auto_write_keys", ()))


_MYUPLINK_FORBIDDEN_REGS: FrozenSet[str] = frozenset({
    "10060", "10160", "10260", "10360", "47134", "40159",
})
_BARE_NIBE_REG5_EID_RE = re.compile(r"^[a-z0-9_]+\.nibe(?:_[sf])?_[134]\d{4}(?:_\d+)?$")

_WRITE_SEMANTIC_PATTERNS: Dict[str, re.Pattern[str]] = {
    "curve_offset_s1": re.compile(r"offset|kurv.*just|f.rskjut|curve.*adj", re.IGNORECASE),
    "curve_offset_s2": re.compile(r"offset|kurv.*just|f.rskjut|curve.*adj", re.IGNORECASE),
    "curve_offset_s3": re.compile(r"offset|kurv.*just|f.rskjut|curve.*adj", re.IGNORECASE),
    "curve_offset_s4": re.compile(r"offset|kurv.*just|f.rskjut|curve.*adj", re.IGNORECASE),
    "heat_curve_write_s1": re.compile(r"heat.*curve|v.rmekurva|(?<![a-z0-9])curve[_ ]?s?1(?![a-z0-9])", re.IGNORECASE),
    "heat_curve_write_s2": re.compile(r"heat.*curve|v.rmekurva|(?<![a-z0-9])curve[_ ]?s?2(?![a-z0-9])", re.IGNORECASE),
    "heat_curve_write_s3": re.compile(r"heat.*curve|v.rmekurva|(?<![a-z0-9])curve[_ ]?s?3(?![a-z0-9])", re.IGNORECASE),
    "heat_curve_write_s4": re.compile(r"heat.*curve|v.rmekurva|(?<![a-z0-9])curve[_ ]?s?4(?![a-z0-9])", re.IGNORECASE),
    "stop_heating_write": re.compile(r"stop.*heat|heat.*stop|stopp.*v.rme|sommargr.ns", re.IGNORECASE),
    "stop_additive_write": re.compile(r"stop.*add|stopp.*tillsats|add.*stop", re.IGNORECASE),
    "min_supply_s1_write": re.compile(r"min.*supply|min.*framledning", re.IGNORECASE),
    "max_supply_s1_write": re.compile(r"max.*supply|max.*framledning", re.IGNORECASE),
    "degree_minutes_write": re.compile(r"degree.*minute|gradminut|(?<![a-z0-9])dm(?![a-z0-9])|current.?value|aktuellt.?v.rde", re.IGNORECASE),
    "hotwater_demand_mode": re.compile(r"hot.*water|varmvatten|comfort.*mode|komfortl.ge|hw.*mode|hw.*demand", re.IGNORECASE),
    "hotwater_temp_lux": re.compile(r"lux|lyx|more.*hot.*water|extra.*varmvatten|hw.*boost|more_?hw", re.IGNORECASE),
    "hotwater_period": re.compile(r"period.*hw|hw.*period|period.*varmvatten|periodic.*interval", re.IGNORECASE),
    "fan_speed_mode": re.compile(r"fan|fl.kt|ventilation|(?<![a-z0-9])gq2(?![a-z0-9])", re.IGNORECASE),
    "allow_heating_switch": re.compile(r"allow.*heat|till.t.*v.rme", re.IGNORECASE),
    "rmu40_sensor_s1": re.compile(r"rmu", re.IGNORECASE),
    "rmu40_sensor_s2": re.compile(r"rmu", re.IGNORECASE),
    "rmu40_sensor_s3": re.compile(r"rmu", re.IGNORECASE),
    "rmu40_sensor_s4": re.compile(r"rmu", re.IGNORECASE),
}


_FIELD_CLIMATE_SYSTEM_RE = re.compile(r"_s([1-4])(?:_write)?$")
_ENTITY_CLIMATE_SYSTEM_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"(?<![a-z0-9])c?s[_-]?([1-4])(?![a-z0-9])", re.IGNORECASE),
    re.compile(
        r"(?<![a-z0-9])(?:climate[\s_-]*system|klimatsystem|heating[\s_-]*system|v.rmesystem|system|zone|zon|circuit|krets)[\s_-]*([1-4])(?![a-z0-9])",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?<![a-z0-9])(?:offset|v.rmekurva?|heat(?:ing)?[\s_-]*curve|kurva?|kurvjustering|f.rskjutning|rmu(?:40)?|supply|framledning)[\s_-]+([1-4])(?![a-z0-9])",
        re.IGNORECASE,
    ),
)


def extract_field_climate_system(entity_key: str) -> Optional[str]:
    """Return '1'..'4' if entity_key targets a specific climate system, else None."""
    m = _FIELD_CLIMATE_SYSTEM_RE.search(str(entity_key or "").strip().lower())
    return m.group(1) if m else None


def extract_entity_climate_systems(entity_obj: Any) -> FrozenSet[str]:
    """Extract explicit climate-system numbers ('1'..'4') from entity_id and friendly_name."""
    if isinstance(entity_obj, str):
        obj: Dict[str, Any] = {"entity_id": entity_obj}
    elif isinstance(entity_obj, dict):
        obj = entity_obj
    else:
        return frozenset()
    eid, _dom, fname, _unit, _dc, _state, _attrs = _extract_meta(obj)
    text = f"{eid} {fname}".lower()
    found: set[str] = set()
    for pat in _ENTITY_CLIMATE_SYSTEM_PATTERNS:
        for m in pat.finditer(text):
            found.add(m.group(1))
    return frozenset(found)


def check_climate_system_match(
    entity_key: str,
    entity_obj: Any,
    *,
    climate_systems: Optional[int] = None,
    profile: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, str]:
    """Reject a write entity on system mismatch, or when multi-system pump lacks S1..S4/circuit register."""
    expected = extract_field_climate_system(entity_key)
    if not expected:
        return True, ""
    found = extract_entity_climate_systems(entity_obj)
    if found and (found - {expected}):
        specs = ", ".join(f"S{s}" for s in sorted(found))
        return False, f"climate system mismatch for '{entity_key}': expected S{expected}, entity specifies {specs}"
    raw_cs = climate_systems if climate_systems is not None else (
        profile.get("climate_systems") if isinstance(profile, dict) else None
    )
    systems_count = _parse_explicit_climate_systems_count(raw_cs)
    if systems_count is None:
        return False, f"missing climate_systems context for '{entity_key}'"
    if systems_count > 1 and expected not in found:
        if isinstance(entity_obj, str):
            obj: Dict[str, Any] = {"entity_id": entity_obj}
        elif isinstance(entity_obj, dict):
            obj = entity_obj
        else:
            obj = {}
        eid, _dom, fname, _unit, _dc, _state, _attrs = _extract_meta(obj)
        text = f"{eid} {fname}".lower()
        allowed_regs = ((profile or {}).get("verified_registers") or {}).get(entity_key) or ()
        reg5_hits = _REG5_RE.findall(text)
        if allowed_regs and any(r in allowed_regs for r in reg5_hits):
            return True, ""
        return (
            False,
            f"ambiguous climate system for '{entity_key}' with {systems_count} climate systems: "
            f"entity lacks explicit S{expected} marker or verified circuit register",
        )
    return True, ""


def _check_write_semantic_wording(entity_key: str, text: str, eid: str, unit: str) -> bool:
    pat = _WRITE_SEMANTIC_PATTERNS.get(entity_key)
    if not pat or not pat.search(text):
        return False
    if entity_key == "degree_minutes_write":
        has_dm_word = bool(re.search(r"degree.*minute|gradminut|(?<![a-z0-9])dm(?![a-z0-9])", text, re.IGNORECASE))
        if not has_dm_word:
            # "current value" / "aktuellt värde" is only accepted with DM/GM unit (or uncached myUplink *_current_value)
            if unit and unit not in DM_UNITS:
                return False
            if unit not in DM_UNITS and not re.search(r"current_value$", eid.lower()):
                return False
    return True


def validate_entity_for_profile(
    entity_key: str,
    entity_obj: Any,
    profile: Optional[Dict[str, Any]],
) -> Tuple[bool, str]:
    """Validate that a mapped entity matches the active connection profile without cross-profile mixing."""
    spec = ENTITY_SPECS.get(entity_key)
    if not spec or not spec.get("profile_scoped", True):
        return True, ""

    prof = profile or {}
    if not prof.get("verified"):
        reason = prof.get("reason") or "unknown"
        return False, f"unverified connection profile ({reason})"

    prof_id = str(prof.get("id") or "unknown")
    if spec.get("write_domains") and entity_key not in (prof.get("writable_keys") or ()):
        return False, f"'{entity_key}' is not supported/writable in profile '{prof_id}'"

    if isinstance(entity_obj, str):
        obj: Dict[str, Any] = {"entity_id": entity_obj}
    elif isinstance(entity_obj, dict):
        obj = entity_obj
    else:
        return False, "invalid entity object"

    eid, domain, fname, unit, dc, _state, _attrs = _extract_meta(obj)
    if not eid:
        return True, ""
    if spec.get("write_domains"):
        ok_sys, err_sys = check_climate_system_match(entity_key, obj, profile=prof)
        if not ok_sys:
            return False, err_sys
    text = f"{eid} {fname}".lower()
    reg5_hits = _REG5_RE.findall(text)

    if prof_id == "nibegw":
        if "myuplink" in text or "modbus_tcp" in text:
            return False, f"entity '{eid}' belongs to another integration, not nibegw"
        if entity_key == "alarm_number" and domain not in ("sensor",):
            return False, f"alarm domain '{domain}' is not NibeGW register 45001"
        if any(r.startswith("3") for r in reg5_hits) or any(r in _S_SERIES_ONLY_REGISTERS for r in reg5_hits):
            return False, f"S-series/unverified register in '{eid}' is not valid for nibegw"
        if entity_key.startswith("curve_offset_") and ("40030" in reg5_hits or "40031" in reg5_hits):
            return False, f"S-series register 40030 in '{eid}' is not valid for nibegw"
        if entity_key.startswith("heat_curve") and ("40026" in reg5_hits or "40027" in reg5_hits):
            return False, f"S-series register 40026 in '{eid}' is not valid for nibegw"
        if entity_key.startswith("degree_minutes") and ("40012" in reg5_hits or "40018" in reg5_hits):
            return False, f"S-series DM register in '{eid}' is not valid for nibegw"
        allowed_regs = (prof.get("verified_registers") or {}).get(entity_key) or ()
        if reg5_hits and allowed_regs and not any(r in allowed_regs for r in reg5_hits):
            return False, f"register {reg5_hits[0]} in '{eid}' does not match nibegw '{entity_key}'"
        return True, ""

    if prof_id == "modbus_tcp":
        if "myuplink" in text or "nibegw" in text:
            return False, f"entity '{eid}' belongs to another integration, not modbus_tcp"
        if entity_key == "alarm_number" and domain not in ("sensor",):
            return False, f"alarm domain '{domain}' is not Modbus TCP alarm sensor"
        if any(r in _NIBEGW_ONLY_REGISTERS for r in reg5_hits):
            return False, f"NibeGW/F-series register in '{eid}' is not valid for modbus_tcp"
        if any(r in _UNVERIFIED_BARE_REGISTERS for r in reg5_hits):
            return False, f"unverified register in '{eid}' is not valid for modbus_tcp"
        if entity_key == "supply_pump_speed" and "31637" in reg5_hits:
            if "gp12" in text:
                return False, f"register 31637 in '{eid}' is GP12 charge pump, not GP1"
            prof_model = str(prof.get("model_id") or "").strip().lower()
            if prof_model and prof_model != "custom" and prof_model not in _S_GP1_31637_MODELS:
                return False, f"register 31637 is not GP1 on model '{prof_model}'"
        allowed_regs = (prof.get("verified_registers") or {}).get(entity_key) or ()
        if reg5_hits and allowed_regs and not any(r in allowed_regs for r in reg5_hits):
            return False, f"register {reg5_hits[0]} in '{eid}' does not match modbus_tcp '{entity_key}'"
        return True, ""

    if prof_id == "myuplink":
        if "nibegw" in text or "modbus" in text:
            return False, f"entity '{eid}' belongs to local Modbus/NibeGW, not myuplink"
        if any(r in _MYUPLINK_FORBIDDEN_REGS for r in reg5_hits):
            return False, f"NibeGW/unverified register in '{eid}' is not valid for myuplink"
        if _BARE_NIBE_REG5_EID_RE.match(eid.lower()):
            return False, f"bare Modbus register entity '{eid}' is not valid for myuplink"
        eff_series = str(prof.get("effective_series") or "auto")
        if eff_series == "s_series":
            if any(r in _NIBEGW_ONLY_REGISTERS for r in reg5_hits):
                return False, f"F-series register in '{eid}' is not valid for S-series myuplink"
        elif eff_series == "f_series":
            if any(r.startswith("3") for r in reg5_hits) or any(r in _S_SERIES_ONLY_REGISTERS for r in reg5_hits):
                return False, f"S-series register in '{eid}' is not valid for F-series myuplink"
            if entity_key.startswith("curve_offset_") and ("40030" in reg5_hits or "40031" in reg5_hits):
                return False, f"S-series register 40030 in '{eid}' is not valid for F-series myuplink"
            if entity_key.startswith("heat_curve") and ("40026" in reg5_hits or "40027" in reg5_hits):
                return False, f"S-series register 40026 in '{eid}' is not valid for F-series myuplink"
            if entity_key.startswith("degree_minutes") and ("40012" in reg5_hits or "40018" in reg5_hits):
                return False, f"S-series DM register in '{eid}' is not valid for F-series myuplink"
        ok_cand, err_cand = validate_entity_candidate(entity_key, obj, strict_semantic=False)
        if not ok_cand:
            return False, err_cand
        if reg5_hits:
            slug_part = _REG5_RE.sub("", eid.split(".", 1)[1] if "." in eid else eid).strip("_ ") or "param"
            clean_obj = {
                **obj,
                "entity_id": f"{domain}.{slug_part}",
                "domain": domain,
                "friendly_name": _REG5_RE.sub(" ", fname).strip(),
            }
            ok_sem, err_sem = validate_entity_candidate(entity_key, clean_obj, strict_semantic=True)
            if not ok_sem:
                return False, err_sem
            clean_txt = f"{clean_obj['entity_id']} {clean_obj['friendly_name']}".lower()
            if spec.get("write_domains") and not _check_write_semantic_wording(entity_key, clean_txt, eid, unit):
                return False, f"unverified register entity '{eid}' lacks semantic wording for myuplink"
        return True, ""

    return False, f"unknown connection profile '{prof_id}'"


def _check_myuplink_write_evidence(entity_key: str, entity_obj: Any) -> Tuple[bool, str]:
    """P2-8 (v1.9.13): myUplink write targets need positive evidence.

    myUplink has no verified registers (verified_registers is {}), so a
    write target was accepted on semantic wording alone — a mis-mapped
    entity (cooling offset, calibration value) slipped through. Require
    a known myUplink parameter name for the key, or the matching
    climate_system_N marker for climate-system keys. Keys with no known
    myUplink parameter name keep the semantic-wording check only.
    """
    known = _MYUPLINK_WRITE_PARAM_SLUGS.get(entity_key)
    if known is None:
        return True, ""
    eid, _dom, fname, _unit, _dc, _state, _attrs = _extract_meta(
        entity_obj if isinstance(entity_obj, dict) else {"entity_id": str(entity_obj)}
    )
    # Normalize separators so a friendly name ("Degree minutes current
    # value") matches the same slug as an entity id
    # ("..._degree_minutes_..."): collapse every non-alphanumeric run to
    # a single underscore before substring matching.
    text = re.sub(r"[^a-z0-9]+", "_", f"{eid} {fname}".lower()).strip("_")
    if any(slug in text for slug in known):
        return True, ""
    expected = extract_field_climate_system(entity_key)
    if expected and f"climate_system_{expected}" in text:
        return True, ""
    if entity_key.startswith("curve_offset_") and isinstance(entity_obj, dict):
        attrs = entity_obj.get("attributes")
        if isinstance(attrs, dict) and re.search(r"(?:^|_)offset(?:_|$)", text):
            tokens = set(text.split("_"))
            bad_substrings = (
                "cool", "kyl", "calibrat", "kalibrer", "room", "rum",
                "sensor", "givare", "pool", "hot_water", "varmvatten",
                "fan", "flakt", "brine", "compressor", "kompressor",
            )
            if not any(b in text for b in bad_substrings) and not any(t in ("hw", "temp", "dhw") for t in tokens):
                min_raw, max_raw, step_raw = attrs.get("min"), attrs.get("max"), attrs.get("step")
                if min_raw is not None and max_raw is not None:
                    try:
                        min_f = float(min_raw)
                        max_f = float(max_raw)
                        step_ok = step_raw is None or (
                            math.isfinite(float(step_raw)) and abs(float(step_raw) - 1.0) < 1e-6
                        )
                        if (
                            math.isfinite(min_f)
                            and math.isfinite(max_f)
                            and abs(min_f + 10.0) < 1e-6
                            and abs(max_f - 10.0) < 1e-6
                            and step_ok
                        ):
                            return True, ""
                    except (TypeError, ValueError):
                        pass
    marker = f" or climate_system_{expected} marker" if expected else ""
    return False, (
        f"myUplink write target '{eid}' lacks a known myUplink parameter "
        f"name ({'/'.join(known)}){marker} for '{entity_key}'"
    )


def validate_write_target(
    entity_key: str,
    entity_obj: Any,
    profile: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, str]:
    """Fail-closed server-side validation for any physical write target."""
    spec = ENTITY_SPECS.get(entity_key)
    if not spec or not spec.get("write_domains"):
        return False, f"'{entity_key}' is not a writable entity key"

    if isinstance(entity_obj, str):
        obj: Dict[str, Any] = {"entity_id": entity_obj}
    elif isinstance(entity_obj, dict):
        obj = entity_obj
    else:
        return False, "invalid entity object"

    eid, domain, fname, unit, dc, _state, _attrs = _extract_meta(obj)
    if not eid or not validate_entity_id_format(eid):
        return False, f"invalid entity_id '{eid}'"

    if not any(eid.startswith(prefix) for prefix in spec.get("write_domains", ())):
        return False, f"incompatible write domain '{domain}' for '{entity_key}'"

    ok_cand, err_cand = validate_entity_candidate(entity_key, obj, strict_semantic=False)
    if not ok_cand:
        return False, err_cand

    ok_sys, err_sys = check_climate_system_match(entity_key, obj, profile=profile)
    if not ok_sys:
        return False, err_sys

    if profile is not None:
        ok_prof, err_prof = validate_entity_for_profile(entity_key, obj, profile)
        if not ok_prof:
            return False, err_prof

    text = f"{eid} {fname}".lower()
    if profile is not None:
        allowed_regs = (profile.get("verified_registers") or {}).get(entity_key) or ()
        reg5_hits = _REG5_RE.findall(text)
        if allowed_regs and any(r in allowed_regs for r in reg5_hits):
            return True, ""

    # P2-8 (v1.9.13): myUplink writes need a known parameter name or
    # climate-system marker — semantic wording alone is not enough
    # when there is no register to verify against.
    if profile is not None and str(profile.get("id") or "").strip().lower() == "myuplink":
        ok_my, err_my = _check_myuplink_write_evidence(entity_key, obj)
        if not ok_my:
            return False, err_my

    if not _check_write_semantic_wording(entity_key, text, eid, unit):
        return False, f"unverified write target '{eid}' lacks semantic match for '{entity_key}'"

    return True, ""


def export_connection_profiles_for_client() -> Dict[str, Any]:
    """Export connection-type mapping profile metadata for the frontend."""
    return {
        pid: {
            "id": p["id"],
            "label_sv": p["label_sv"],
            "label_en": p["label_en"],
            "supported_series": list(p["supported_series"]),
            "supports_rmu40": bool(p["supports_rmu40"]),
            "supports_hw_period": bool(p["supports_hw_period"]),
            "min_write_interval_min": float(p["min_write_interval_min"]),
            "writable_keys": list(p["writable_keys"]),
            "alarm_domains": list(p["alarm_domains"]),
        }
        for pid, p in CONNECTION_PROFILES.items()
    }


def export_entity_specs_for_client() -> Dict[str, Any]:
    """Export compact serializable entity specs for /api/bootstrap and frontend picker."""
    out: Dict[str, Any] = {}
    for key, spec in ENTITY_SPECS.items():
        vr = spec.get("value_range")
        out[key] = {
            "access": spec["access"],
            "domains": list(spec["domains"]),
            "write_domains": [d.rstrip(".") for d in spec["write_domains"]],
            "semantic_kind": spec["semantic_kind"],
            "profile_scoped": bool(spec.get("profile_scoped", True)),
            "expected_units": sorted(spec["expected_units"]),
            "forbidden_units": sorted(spec["forbidden_units"]),
            "forbidden_device_classes": sorted(spec["forbidden_device_classes"]),
            "exclude_pattern": spec["exclude_pattern"],
            "value_range": list(vr) if vr is not None else None,
            "verified_registers": {
                series: list(regs)
                for series, regs in (spec.get("verified_registers") or {}).items()
            },
        }
    return out


def physical_write_allowed(
    entity_key: str,
    entity_obj: Any,
    profile: Optional[Dict[str, Any]],
) -> Tuple[bool, str]:
    """v1.9.15 write gate: may NibePilot physically write this entity now?

    Runs after validate_write_target. Fail-closed:
    - a resolved, verified connection profile is required;
    - the key must be in the profile's auto_write_keys (empty for
      S-series Modbus TCP and myUplink) and never in NEVER_WRITTEN_KEYS;
    - when the entity_id or name carries a register number, it must be
      the verified register for the key (a renamed entity without a
      number still relies on validate_write_target's semantic checks).
    """
    prof = profile or {}
    manual = bool(_MANUAL_WRITE.get()) and entity_key in MANUAL_WRITE_KEYS
    if manual:
        ok_m, why_m = manual_write_profile_ok(prof)
        if not ok_m:
            return False, why_m
    else:
        if entity_key in NEVER_WRITTEN_KEYS:
            return False, f"'{entity_key}' is never written by NibePilot"
        if not prof.get("verified"):
            return False, f"unverified connection profile ({prof.get('reason') or 'unknown'})"
        if entity_key not in (prof.get("auto_write_keys") or ()):
            return False, f"'{entity_key}' is monitor-only for profile '{prof.get('id') or 'unknown'}'"
    if isinstance(entity_obj, str):
        obj: Dict[str, Any] = {"entity_id": entity_obj}
    elif isinstance(entity_obj, dict):
        obj = entity_obj
    else:
        return False, "invalid entity object"
    eid, _domain, fname, _unit, _dc, _state, _attrs = _extract_meta(obj)
    if prof.get("s_control_beta"):
        # Beta: the register number MUST be present and be the confirmed one.
        need = S_BETA_REQUIRED_REGISTERS.get(entity_key)
        hits = _REG5_RE.findall(f"{eid} {fname}".lower())
        if not need or need not in hits:
            return False, f"S-beta: '{eid}' must be register {need or '?'} for '{entity_key}'"
    if prof.get("myuplink_control_beta"):
        # Beta: a number entity whose own range is the curve offset range
        # (-10..10). Anything wider is not an offset and is refused.
        if not eid.startswith("number."):
            return False, f"myUplink-beta: '{eid}' is not a number entity"
        mn, mx = _parse_float_attr(_attrs, "min"), _parse_float_attr(_attrs, "max")
        if mn is None or mx is None or mn < -10.0 or mx > 10.0:
            return False, f"myUplink-beta: '{eid}' range {mn}..{mx} is not a curve offset (-10..10)"
    allowed_regs = (prof.get("verified_registers") or {}).get(entity_key) or ()
    if allowed_regs:
        hits = _REG5_RE.findall(f"{eid} {fname}".lower())
        if hits and not any(r in allowed_regs for r in hits):
            return False, f"'{eid}' carries register {'/'.join(hits)}, expected {'/'.join(allowed_regs)} for '{entity_key}'"
    return True, ""
