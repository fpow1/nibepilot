"""Shared entity mapping specification for NibePilot.

Single source of truth used across auto-discovery, UI entity picker,
configuration validation, SafetyValidator write gating, and runtime telemetry.
"""

from __future__ import annotations

import math
import re
from typing import Any, Dict, FrozenSet, Iterable, Optional, Tuple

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
        verified_registers={"f_series": ("40004",), "s_series": ("30001",)},
    ),
    "supply_temp_s1": _temp_spec(
        verified_registers={"f_series": ("40008",), "s_series": ("30005",)},
    ),
    "return_temp": _temp_spec(
        exclude_pattern=_RETURN_TEMP_EXCLUDE_PATTERN,
        verified_registers={"f_series": ("40012",), "s_series": ("30007",)},
    ),
    "calc_supply_s1": _temp_spec(verified_registers={"f_series": ("43009",)}),
    "supply_temp_s2": _temp_spec(verified_registers={"f_series": ("40007",)}),
    "calc_supply_s2": _temp_spec(verified_registers={"f_series": ("43008",)}),
    "supply_temp_s3": _temp_spec(verified_registers={"f_series": ("40006",)}),
    "calc_supply_s3": _temp_spec(verified_registers={"f_series": ("43007",)}),
    "supply_temp_s4": _temp_spec(verified_registers={"f_series": ("40005",)}),
    "calc_supply_s4": _temp_spec(verified_registers={"f_series": ("43006",)}),
    "brine_in": _temp_spec(verified_registers={"f_series": ("40015",), "s_series": ("30010",)}),
    "brine_out": _temp_spec(verified_registers={"f_series": ("40016",), "s_series": ("30011",)}),
    "brine_in_2": _temp_spec(),
    "brine_out_2": _temp_spec(),
    "exhaust_temp": _temp_spec(verified_registers={"f_series": ("40025",), "s_series": ("30020",)}),
    "extract_temp": _temp_spec(verified_registers={"f_series": ("40026",), "s_series": ("30021",)}),
    "evaporator_temp": _temp_spec(verified_registers={"f_series": ("40020",)}),
    "hotwater_top": _temp_spec(verified_registers={"f_series": ("40013",), "s_series": ("30008",)}),
    "hotwater_charging": _temp_spec(verified_registers={"f_series": ("40014",), "s_series": ("30009",)}),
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
        verified_registers={"f_series": ("47047",)},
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
        verified_registers={"f_series": ("47007",), "s_series": ("40026",)},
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
        verified_registers={"f_series": ("43005",)},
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
    "compressor_freq": _spec(
        access="read",
        domains=("sensor",),
        semantic_kind="compressor_freq",
        expected_units=("hz",),
        forbidden_units=("°c", "c", "°f", "f", "k", "w", "kw", "wh", "kwh", "dm", "gm", "%", "ppm", "bar"),
        expected_device_classes=("frequency",),
        forbidden_device_classes=("temperature", "power", "energy", "humidity", "carbon_dioxide", "monetary"),
        value_range=(0.0, 180.0),
        verified_registers={"f_series": ("43136", "41778")},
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
        verified_registers={"f_series": ("43437",)},
    ),
    "brine_pump_speed": _spec(
        access="read",
        domains=("sensor",),
        semantic_kind="pump_speed",
        expected_units=("%",),
        forbidden_units=("°c", "c", "hz", "w", "kw", "kwh", "dm", "gm", "ppm", "bar"),
        forbidden_device_classes=("temperature", "frequency", "power", "energy", "monetary"),
        value_range=(0.0, 100.0),
        verified_registers={"f_series": ("43439",)},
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
        verified_registers={"f_series": ("43084",)},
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
        verified_registers={"f_series": ("45001",), "s_series": ("31976", "1975")},
    ),

    # Writable control registers
    "curve_offset_s1": _spec(
        access="read_write",
        domains=("number",),
        write_domains=("number.",),
        semantic_kind="curve_offset",
        forbidden_units=("°c", "c", "°f", "f", "hz", "w", "kw", "wh", "kwh", "dm", "gm", "%", "ppm"),
        forbidden_device_classes=FORBIDDEN_NON_DM_DEVICE_CLASSES - {"temperature"},
        value_range=(-15.0, 15.0),
        exclude_pattern=_CURVE_OFFSET_EXCLUDE_PATTERN,
        verified_registers={"f_series": ("47011",), "s_series": ("40030",)},
    ),
    "curve_offset_s2": _spec(
        access="read_write",
        domains=("number",),
        write_domains=("number.",),
        semantic_kind="curve_offset",
        forbidden_units=("°c", "c", "°f", "f", "hz", "w", "kw", "wh", "kwh", "dm", "gm", "%", "ppm"),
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
        forbidden_units=("°c", "c", "°f", "f", "hz", "w", "kw", "wh", "kwh", "dm", "gm", "%", "ppm"),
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
        forbidden_units=("°c", "c", "°f", "f", "hz", "w", "kw", "wh", "kwh", "dm", "gm", "%", "ppm"),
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
        verified_registers={"f_series": ("47007",), "s_series": ("40026",)},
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
        verified_registers={"f_series": ("47041",), "s_series": ("40056",)},
    ),
    "hotwater_temp_lux": _spec(
        access="write",
        domains=("number", "select", "switch", "button", "input_boolean"),
        write_domains=("number.", "select.", "switch.", "button.", "input_boolean."),
        semantic_kind="hw_lux",
        forbidden_units=("°c", "c", "w", "kw", "kwh", "hz", "dm", "gm", "%"),
        verified_registers={"f_series": ("48132",), "s_series": ("40697",)},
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
        verified_registers={"f_series": ("47260",)},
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

_NIBEGW_VERIFIED_REGISTERS: Dict[str, Tuple[str, ...]] = {
    "outdoor_temp": ("40004",),
    "supply_temp_s1": ("40008",),
    "return_temp": ("40012",),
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
    "evaporator_temp": ("40020",),
    "hotwater_top": ("40013",),
    "hotwater_charging": ("40014",),
    "hw_stop_eco": ("47049",),
    "hw_stop_normal": ("47048",),
    "hw_stop_lux": ("47047",),
    "heat_curve_s1": ("47007",),
    "degree_minutes": ("43005",),
    "dm_start_heating": ("47206",),
    "compressor_freq": ("43136", "41778"),
    "compressor_state": ("43427",),
    "supply_pump_speed": ("43437",),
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
    "allow_heating_switch": ("47371", "47137"),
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
    "outdoor_temp": ("30001",),
    "supply_temp_s1": ("30005",),
    "return_temp": ("30007",),
    "hotwater_top": ("30008",),
    "hotwater_charging": ("30009",),
    "brine_in": ("30010",),
    "brine_out": ("30011",),
    "exhaust_temp": ("30020",),
    "extract_temp": ("30021",),
    "priority_mode": ("31029",),
    "alarm_number": ("31976", "1975"),
    "heat_curve_s1": ("40026",),
    "heat_curve_write_s1": ("40026",),
    "curve_offset_s1": ("40030",),
    "hotwater_demand_mode": ("40056",),
    "hotwater_temp_lux": ("40697",),
}

_NIBEGW_ONLY_REGISTERS: FrozenSet[str] = frozenset({
    reg for regs in _NIBEGW_VERIFIED_REGISTERS.values() for reg in regs
}) - frozenset({"40012", "40026"})  # 40012=BT3 on F vs DM on S; 40026=BT21 on F vs Heat Curve on S

_S_SERIES_ONLY_REGISTERS: FrozenSet[str] = frozenset({
    "40056", "40697", "40940", "40159", "40063",
})
_UNVERIFIED_BARE_REGISTERS: FrozenSet[str] = frozenset({"40159", "40063"})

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
        "climate_systems": climate_systems,
        "verified": True,
        "reason": "",
        "supports_rmu40": bool(prof_def["supports_rmu40"]),
        "supports_hw_period": bool(prof_def["supports_hw_period"]),
        "min_write_interval_min": float(prof_def["min_write_interval_min"]),
        "writable_keys": prof_def["writable_keys"],
        "alarm_domains": prof_def["alarm_domains"],
        "verified_registers": prof_def["verified_registers"],
    }


_MYUPLINK_FORBIDDEN_REGS: FrozenSet[str] = frozenset({
    "10060", "10160", "10260", "10360", "47134", "40159", "40063",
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
    "allow_heating_switch": re.compile(r"allow.*heat|till.t.*v.rme|operational.*mode|driftl.ge", re.IGNORECASE),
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
        if entity_key.startswith("curve_offset_") and "40030" in reg5_hits:
            return False, f"S-series register 40030 in '{eid}' is not valid for nibegw"
        if entity_key.startswith("heat_curve") and "40026" in reg5_hits:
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
        if any(r in _NIBEGW_ONLY_REGISTERS for r in reg5_hits) or any(r in _UNVERIFIED_BARE_REGISTERS for r in reg5_hits):
            return False, f"NibeGW/F-series register in '{eid}' is not valid for modbus_tcp"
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
            if entity_key.startswith("curve_offset_") and "40030" in reg5_hits:
                return False, f"S-series register 40030 in '{eid}' is not valid for F-series myuplink"
            if entity_key.startswith("heat_curve") and "40026" in reg5_hits:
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
