"""Configuration schema and persistent storage for NibePilot."""

from __future__ import annotations

import copy
import json
import logging
import math
import os
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.entity_specs import (
    ENTITY_GATE_REQUIREMENTS,
    ENTITY_SPECS,
    detect_myuplink_config_entities,
    entity_key_active,
    gate_context_from_config,
    is_grid_co2_entity_id,
    resolve_mapping_profile,
    validate_entity_mapping_domain,
    validate_write_target,
)
from backend.pump_models import get_model_spec, infer_model_id, infer_pump_series
from backend.tz_util import is_valid_timezone

logger = logging.getLogger("nibepilot.config")


DEFAULT_CONFIG: Dict[str, Any] = {
    "wizard_completed": False,
    "language": "auto",  # "auto", "sv", "en"
    "operation_mode": "simulation",  # "simulation", "active", "paused"
    # v1.9.16: energy/cost windows count from this day ("YYYY-MM-DD");
    # "" = all history. Set by the "Nollställ" button; history is kept.
    "energy_counter_since": "",
    # v1.9.17: version whose beta notice the user has acknowledged.
    "beta_notice_ack": "",
    # v1.9.22: summer mode was removed. When an older config had it ON,
    # NibePilot may have left Allow heating (47371) OFF in the pump; this
    # flag turns it back ON once, then clears itself.
    "allow_heating_restore_pending": False,
    # v1.9.55: one-time migration marker for shortening default
    # safety.foreign_change_pause_hours from 6.0 h to 0.75 h (45 min).
    "foreign_pause_migrated_1955": True,
    # v1.9.22: weekly summary as a Home Assistant notification (Monday
    # 08:00 local). weekly_report_last_week is the ISO week last sent.
    # v1.9.23: "off", "weekly" or "monthly" (replaces weekly_report_enabled).
    "report_frequency": "weekly",
    "weekly_report_last_week": "",
    "other_heat_name": "",
    "pump_backup_snapshot": {},  # Auto-captured original pump values before first Active Control write
    "pump_profile": {
        "model_id": "f1245",
        "pump_series": "f_series",  # "f_series", "s_series", "auto"
        "pump_type": "ground",  # "ground", "exhaust", "air_water"
        "connection_type": "nibegw",  # "nibegw" (NibeGW/Modbus local), "myuplink" (HA myUplink cloud/remote), "auto" (any)
        "model_name": "Nibe F1245",
        "compressor_type": "on_off",  # "on_off" (F1145/F1245/F370/F470) or "inverter" (F1155/F1255/F750/S-series)
        "emitter_type": "radiators",  # "radiators", "floor", "combo" (floor + radiators)
        "climate_systems": 1,  # 1 to 4
        "boreholes": 1,  # 1 or 2 collector circuits on a ground-source pump
        "has_flm": False,
        # v1.9.17: opt-in S-series control beta (Modbus TCP, offset S1 only).
        "s_control_beta": False,
        # v1.9.21: opt-in myUplink control beta (offset S1 only).
        "myuplink_control_beta": False,
    },
    "pump_settings": {
        "heat_curve_s1": 7.0,
        "base_offset_s1": 0.0,
        "heat_curve_s2": 5.0,
        "base_offset_s2": 0.0,
        "heat_curve_s3": 5.0,
        "base_offset_s3": 0.0,
        "heat_curve_s4": 5.0,
        "base_offset_s4": 0.0,
        "stop_heating_outdoor_c": 17.0,
        "stop_additive_outdoor_c": 5.0,
        "min_supply_s1_c": 20.0,
        "max_supply_s1_c": 55.0,
    },
    "location": {
        "latitude": 59.3293,
        "longitude": 18.0686,
        "price_area": "SE3",  # SE1, SE2, SE3, SE4, NO1..NO5, DK1, DK2, FI
        "time_zone": "Europe/Stockholm",
    },
    "entities": {
        "outdoor_temp": "",
        "heat_curve_s1": "",
        "supply_temp_s1": "",
        "return_temp": "",
        "calc_supply_s1": "",
        "supply_temp_s2": "",
        "calc_supply_s2": "",
        "supply_temp_s3": "",
        "calc_supply_s3": "",
        "supply_temp_s4": "",
        "calc_supply_s4": "",
        "brine_in": "",
        "brine_out": "",
        "brine_in_2": "",
        "brine_out_2": "",
        "exhaust_temp": "",
        "extract_temp": "",
        "evaporator_temp": "",
        "hotwater_top": "",
        "hotwater_charging": "",
        "hw_stop_eco": "",
        "hw_stop_normal": "",
        "hw_stop_lux": "",
        "degree_minutes": "",
        "dm_start_heating": "",
        "dm_diff_start_additive": "",
        "compressor_freq": "",
        "compressor_state": "",
        "supply_pump_speed": "",
        "brine_pump_speed": "",
        "heater_power": "",
        "priority_mode": "",
        "alarm_number": "",
        "alarm_class1": "",
        "pump_operating_mode": "",
        "compressor_starts_total": "",
        "compressor_hours_total": "",
        "compressor_hours_hw": "",
        "hot_gas_temp": "",
        "suction_gas_temp": "",
        "condenser_out_temp": "",
        "defrosting": "",
        "curve_offset_s1": "",
        "curve_offset_s2": "",
        "curve_offset_s3": "",
        "curve_offset_s4": "",
        "heat_curve_write_s1": "",
        "heat_curve_write_s2": "",
        "heat_curve_write_s3": "",
        "heat_curve_write_s4": "",
        "stop_heating_write": "",
        "stop_additive_write": "",
        "min_supply_s1_write": "",
        "max_supply_s1_write": "",
        "degree_minutes_write": "",
        "hotwater_demand_mode": "",
        "hotwater_temp_lux": "",
        "hotwater_period": "",
        "fan_speed_mode": "",
        "indoor_temp_s1": "",
        "indoor_target_s1": "",
        "indoor_temp_s2": "",
        "indoor_temp_s3": "",
        "indoor_temp_s4": "",
        "extra_room_1": "",
        "extra_room_2": "",
        "price_sensor": "",
        "house_power_sensor": "",
        "pump_power_sensor": "",
        "pump_power_sensor_2": "",
        "other_heat_power_sensor": "",
        "weather_entity": "",
        "co2_sensor": "",
        "humidity_sensor": "",
        "away_mode_entity": "",
        "allow_heating_switch": "",
        "room_sensor_use_s1": "",
        "room_sensor_use_s2": "",
        "room_sensor_use_s3": "",
        "room_sensor_use_s4": "",
        "room_sensor_factor_s1": "",
        "room_sensor_factor_s2": "",
        "room_sensor_factor_s3": "",
        "room_sensor_factor_s4": "",
    },
    "quick_modes": {
        "away_mode_enabled": False,
        "away_curve_drop_k": 2.0,
        "away_hw_mode": "economy",  # "economy", "blocked", "unchanged"
        "away_return_at": "",
        "away_preheat_enabled": True,
    },
    "house_profile": {
        "energy_class": "B",  # "A", "B", "C", "D", "E", "F", "G", "unknown"
        "thermal_mass": "normal",  # "heavy" (tegel/betong/timmer), "normal", "light"
        "floors": "2",  # "1", "1.5", "2", "3" (2-plan + källare)
        "emitter_sizing": "modern_rad",  # "floor", "combo", "modern_rad", "older_rad"
        "heated_area_m2": 150,
        "compressor_kw": 1.8,  # Typical electrical power of compressor (e.g. 1.8 kW for F1245-6)
        "extra_room_1_label": "Övervåning",
        "extra_room_2_label": "Källare / Sovrum",
    },
    "indoor": {
        "enabled": False,
        "target_s1": 21.0,
        "target_s2": 20.5,
        "target_s3": 20.0,
        "target_s4": 20.0,
        "gain_s1": 2.0,
        "gain_s2": 2.0,
        "gain_s3": 2.0,
        "gain_s4": 2.0,
        "deadband_c": 0.2,
        "max_indoor_offset": 3.0,
        "away_drop_c": 2.0,
        "draft_guard_enabled": False,
        "draft_drop_c": 0.6,
        "draft_hold_min": 45,
        "dm_brake_enabled": False,
        "dm_slow_diff_c": 0.4,
        "dm_slow_target": -60.0,
        "dm_reset_value": -200.0,
        "dm_reset_enabled": False,
        "dm_stop_diff_c": 0.8,
        "dm_stop_target": 100.0,
    },
    "weather": {
        "enabled": False,
        "source": "auto",  # "auto" (SMHI/Open-Meteo + HA fallback), "ha_entity", "coordinates"
        "lookahead_hours": 6,
        "heat_curve_fallback": 7.0,
        "forecast_adjust": True,
        "temp_factor": 1.0,
        "wind_enabled": False,
        "wind_threshold_ms": 5.0,
        "wind_factor": 1.0,
        "wind_max_outdoor_c": 10.0,
        "sun_enabled": False,
        "solar_threshold_wm2": 180.0,
        "sun_factor": 0.006,
        "max_sun_reduction": 2.5,
        "max_weather_offset": 3.0,
    },
    "price": {
        "enabled": False,
        "source": "auto",  # "auto" (HA sensor -> Tibber API -> spot API), "ha_sensor", "tibber_api", "spot_api"
        "pricing_mode": "trading",  # "trading" (relative), "fixed" (user SEK/kWh thresholds), "hybrid" (trading + fixed overrides)
        "fixed_very_cheap_sek": 0.30,
        "fixed_cheap_sek": 0.70,
        "fixed_expensive_sek": 1.80,
        "fixed_very_expensive_sek": 2.80,
        "tibber_api_token": "",
        "window_hours": 14,
        "window_hours_hw": 7,
        "min_spread_sek": 0.25,
        "max_boost_offset": 2.0,
        "max_cut_offset": 2.5,
        "cheap_percentile": 30,
        "expensive_percentile": 75,
        "extra_fee_sek_kwh": 0.0,
        "include_vat": False,
        "grid_tariff_enabled": False,
        "grid_high_fee_sek_kwh": 0.45,
        "grid_high_start_hour": 6,
        "grid_high_end_hour": 22,
        "grid_high_weekdays_only": True,
        "peak_shaving_enabled": False,
        "peak_limit_kw": 6.0,
        "peak_start_hour": 7,
        "peak_end_hour": 21,
        "peak_weekdays_only": False,
        "peak_curve_drop_k": 2.0,
        "peak_pause_hw": True,
        "min_indoor_guard_enabled": False,
        "min_indoor_offset_c": -0.5,
        # v1.9.44: no price boost when the room is already this far above
        # target (mirror of the floor, own on/off switch)
        "max_indoor_guard_enabled": True,
        "max_indoor_offset_c": 0.5,
        "fast_start_dm_enabled": False,
        # v1.9.39: heating follows an hourly price plan (clear peaks and
        # valleys only). aggressiveness: auto (active for ground source,
        # cautious for exhaust air, air/water and unknown models),
        # cautious, normal or active.
        "hourly_plan_enabled": True,
        "aggressiveness": "auto",
        # Hour price (SEK/kWh, after fees) from which an hour counts as an
        # extreme spike: it may only lower the offset.
        "spike_sek": 4.0,
    },
    "solar": {
        "enabled": False,
        # Meter power going out to the grid (Tibber Pulse / P1, negative W). Not inverter production.
        "start_w": 1000.0,
        "release_w": 300.0,
        "hold_on_min": 10,
        "hold_off_min": 10,
        "boost_k": 1.0,
        "charge_hotwater": True,
    },
    "safety": {
        "min_total_offset": -4.0,
        "max_total_offset": 4.0,
        "offset_step": 1.0,
        "min_write_interval_min": 10,
        "max_offset_change_per_write": 1.0,  # K per write; 0 is treated as 1.0 (v1.9.15)
        "external_controller_active": False,  # Single-writer protection (e.g. True while NibePi is active)
        "block_writes_on_stale_data": True,
        "acknowledged_alarm_codes": [],  # Per-code alarm acknowledgements (new codes still trigger safety stop)
        "heater_guard_enabled": False,
        "heater_start_dm": -400.0,
        "heater_start_from_pump": True,
        "heater_margin_dm": 90.0,
        "allow_heater_below_outdoor_c": -20.0,
        "heater_guard_indoor_drop_c": 1.0,
        "heater_guard_block_price_drop": True,
        "heater_guard_no_drop_below_c": -5.0,
        "vb_dt_warn_high": 10.0,
        "vb_dt_warn_low": 2.5,
        "kb_dt_warn_high": 5.5,
        # P2-7 (v1.9.13): stale-sensor watchdog limit (minutes) — was read
        # by ha_client with a hardcoded 150 min default but missing from
        # the schema, so it could not be set via UI/API.
        "stale_sensor_max_min": 150.0,
        # v1.9.17: daily write caps (per entity and total curve change).
        "max_writes_per_entity_per_day": 48,
        # v1.9.39: 48 writes / 40 K is a bug backstop only (normal days stay
        # far below it). Hold time and hunting guard live in the governor.
        "max_offset_kelvin_per_day": 40.0,
        # v1.9.39: no new offset target while the wanted value is within
        # this share of a step from the current target (0.5-0.9).
        "deadband_factor": 0.55,
        # v1.9.17: house watchdog (never lower the curve on a cold house).
        "watchdog_enabled": True,
        "watchdog_cold_margin_c": 1.5,
        # v1.9.17 / v1.9.55: when something else (pump display, myUplink, an HA
        # automation) changes the curve offset, NibePilot pauses its own
        # writes there this many hours (default 45 min = 0.75 h). 0 = do not pause.
        "foreign_change_pause_hours": 0.75,
        # v1.9.51 (#1): optional notification after a confirmed pump write.
        "write_notify_enabled": False,
        "write_notify_target": "",
        "write_notify_max_per_hour": 6,
        # v1.9.54: alert-only watchdog when degree minutes stay low and supply
        # stays cold without compressor/heater activity for 2 hours.
        "heat_stop_alert_enabled": True,
    },
    "hotwater": {
        "enabled": False,
        "strategy": "vv_ai",  # "vv_ai" (168h learning + pre-peak price) or "price_levels" (5-level NibePi price modes)
        "auto_luxury_enabled": False,
        "shower_drop_c": 6.0,
        "shower_window_min": 10,
        "emergency_lux_below_c": 38.0,
        "min_comfort_temp_c": 42.0,
        # VV-AI parameters (from fnordpojk lib/vvai.js)
        "vv_ai_learning_enabled": False,
        "vv_ai_learning_rate": 10,
        "vv_ai_min_drop_c": 3.0,
        "vv_ai_use_price": False,
        "vv_ai_price_window_hours": 7,
        "vv_ai_preheat_hours": 1,
        "vv_ai_cycle_weeks": 1,  # 1 = 168h weekly, 2 = 336h biweekly (even/odd ISO weeks)
        "vv_ai_day_small_c": 1.0,
        "vv_ai_day_medium_c": 3.0,
        "vv_ai_day_large_c": 6.0,
        "vv_ai_peak_threshold_c": 3.0,
        "stop_temp_eco_c": 48.0,
        "stop_temp_normal_c": 52.0,
        "stop_temp_lux_c": 58.0,
        # 5-level Price-Mode mapping (0=Blocked/Stopp, 1=Economy, 2=Normal, 3=Luxury)
        "hw_mode_very_cheap": "luxury",
        "hw_mode_cheap": "normal",
        "hw_mode_normal": "normal",
        "hw_mode_expensive": "economy",
        "hw_mode_very_expensive": "blocked",
        # Legacy fields kept for compatibility
        "price_boost_enabled": False,
        "boost_cheapest_hours": 3,
        "boost_target_c": 54.0,
        "peak_economy_enabled": False,
    },
    "fan": {
        "enabled": False,
        "normal_speed": "normal",
        "co2_enabled": False,
        "co2_med_ppm": 800,
        "co2_high_ppm": 1100,
        "humidity_enabled": False,
        "humidity_high_rh": 68,
        "humidity_spike_rh": 8.0,
        "humidity_hold_min": 20,
        "low_cpr_enabled": False,
        "low_cpr_freq_hz": 35.0,
        "cold_outdoor_limit_c": -5.0,
    },
    "ha_publish": {
        "enabled": True,
        "entity_prefix": "nibepilot",
    },
}


# price.max_indoor_guard_enabled (v1.9.44) is deliberately not a child of
# price.enabled: it only ever removes a boost, so it stays at its default (on)
# while price control is off and is already on the day the user enables it.
PARENT_CHILD_TOGGLES = {
    "indoor": ("enabled", ["dm_brake_enabled", "dm_reset_enabled"]),
    "weather": ("enabled", ["wind_enabled", "sun_enabled"]),
    "price": ("enabled", ["include_vat", "min_indoor_guard_enabled", "fast_start_dm_enabled"]),
    "hotwater": (
        "enabled",
        [
            "auto_luxury_enabled",
            "vv_ai_learning_enabled",
            "vv_ai_use_price",
            "price_boost_enabled",
            "peak_economy_enabled",
        ],
    ),
    "fan": ("enabled", ["co2_enabled", "humidity_enabled", "low_cpr_enabled"]),
}


def enforce_parent_child_toggles(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Ensure that whenever a master module toggle is False, all its sub-toggles are False."""
    for section, (master_key, child_keys) in PARENT_CHILD_TOGGLES.items():
        sec_dict = cfg.get(section)
        if isinstance(sec_dict, dict) and not bool(sec_dict.get(master_key, False)):
            for ck in child_keys:
                if ck in sec_dict:
                    sec_dict[ck] = False
    return cfg


def _normalize_pump_profile(
    cfg: Dict[str, Any],
    raw_override: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Keep pump_profile model_id and pump_series consistent across upgrades and edits."""
    prof = cfg.setdefault("pump_profile", {})
    if not isinstance(prof, dict):
        raise ValueError("Invalid type for 'pump_profile': expected object")
    raw_prof = (raw_override or {}).get("pump_profile")
    if isinstance(raw_prof, dict) and "model_name" in raw_prof and "model_id" not in raw_prof:
        inferred = infer_model_id(
            str(raw_prof.get("model_name") or ""),
            str(prof.get("pump_type") or ""),
            str(prof.get("compressor_type") or ""),
        )
        prof["model_id"] = inferred
        if "pump_series" not in raw_prof:
            if inferred != "custom":
                spec = get_model_spec(inferred)
                prof["pump_series"] = str((spec or {}).get("series") or "auto")
            else:
                prof["pump_series"] = infer_pump_series("", str(raw_prof.get("model_name") or ""))

    mid = str(prof.get("model_id") or "custom").strip().lower()
    spec = get_model_spec(mid)
    if not spec:
        mid = infer_model_id(
            str(prof.get("model_name") or ""),
            str(prof.get("pump_type") or ""),
            str(prof.get("compressor_type") or ""),
        )
        spec = get_model_spec(mid)
    prof["model_id"] = mid

    if spec and mid != "custom":
        prof["pump_series"] = str(spec.get("series") or "auto")
    else:
        ps = str(prof.get("pump_series") or "auto").strip().lower()
        if ps not in ("f_series", "s_series", "auto"):
            ps = infer_pump_series("", str(prof.get("model_name") or ""))
        prof["pump_series"] = ps if ps in ("f_series", "s_series", "auto") else "auto"

    # P1 (v1.9.7): legacy connection_type "auto" silently blocked ALL writes
    # because resolve_mapping_profile() reports it as unverified. Migrate it at
    # load/update time to the pump model's default local connection
    # (F1245 -> nibegw, S1256 -> modbus_tcp) so existing configs do not stay
    # stuck in a fail-closed state. Only concrete catalog models migrate:
    # a custom/unknown model keeps "auto" (fail-closed, ambiguous).
    # v1.9.9: do NOT migrate blindly to the model default — a myUplink user
    # with "auto" (e.g. F2050 + VVM S325) would flip to modbus_tcp and lose
    # every entity, because myUplink ids fail modbus_tcp validation. If the
    # already-configured entities carry myUplink traces, migrate to
    # "myuplink" instead so the add-on keeps working directly after upgrade.
    if str(prof.get("connection_type") or "").strip().lower() == "auto":
        default_conn = ""
        if spec and mid != "custom":
            default_conn = str(spec.get("default_connection") or "").strip().lower()
        if default_conn in ("nibegw", "modbus_tcp", "myuplink"):
            is_myuplink, myuplink_reason = detect_myuplink_config_entities(
                cfg.get("entities") or {}
            )
            if is_myuplink:
                logger.info(
                    "Migrating connection_type 'auto' -> 'myuplink' for model %s "
                    "(myUplink traces in configured entities: %s; v1.9.8 regression fix)",
                    mid,
                    myuplink_reason,
                )
                prof["connection_type"] = "myuplink"
            else:
                logger.info(
                    "Migrating connection_type 'auto' -> %r for model %s "
                    "(v1.9.7 P1 fix; %s)",
                    default_conn,
                    mid,
                    myuplink_reason,
                )
                prof["connection_type"] = default_conn
    return cfg


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    result = copy.deepcopy(base)
    for key, val in (override or {}).items():
        if isinstance(val, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], val)
        else:
            result[key] = copy.deepcopy(val)
    return result



_ENUM_RULES: Dict[Tuple[str, ...], frozenset[str]] = {
    ("operation_mode",): frozenset({"simulation", "active", "paused"}),
    ("language",): frozenset({"auto", "sv", "en"}),
    ("report_frequency",): frozenset({"off", "weekly", "monthly"}),
    ("pump_profile", "pump_series"): frozenset({"f_series", "s_series", "auto"}),
    ("pump_profile", "pump_type"): frozenset({"ground", "exhaust", "air_water"}),
    ("pump_profile", "connection_type"): frozenset({"nibegw", "modbus_tcp", "myuplink", "auto"}),
    ("pump_profile", "compressor_type"): frozenset({"on_off", "inverter"}),
    ("pump_profile", "emitter_type"): frozenset({"radiators", "floor", "combo"}),
    ("quick_modes", "away_hw_mode"): frozenset({"economy", "blocked", "unchanged"}),
    ("weather", "source"): frozenset({"auto", "ha_entity", "coordinates"}),
    ("price", "source"): frozenset({"auto", "ha_sensor", "tibber_api", "spot_api"}),
    ("price", "pricing_mode"): frozenset({"trading", "fixed", "hybrid"}),
    ("price", "aggressiveness"): frozenset({"auto", "cautious", "normal", "active"}),
    ("hotwater", "strategy"): frozenset({"vv_ai", "price_levels"}),
    ("hotwater", "hw_mode_very_cheap"): frozenset({"blocked", "economy", "normal", "luxury"}),
    ("hotwater", "hw_mode_cheap"): frozenset({"blocked", "economy", "normal", "luxury"}),
    ("hotwater", "hw_mode_normal"): frozenset({"blocked", "economy", "normal", "luxury"}),
    ("hotwater", "hw_mode_expensive"): frozenset({"blocked", "economy", "normal", "luxury"}),
    ("hotwater", "hw_mode_very_expensive"): frozenset({"blocked", "economy", "normal", "luxury"}),
}

_RANGE_RULES: Dict[Tuple[str, ...], Tuple[float, float]] = {
    ("pump_profile", "climate_systems"): (1, 4),
    ("pump_profile", "boreholes"): (1, 2),
    ("pump_settings", "heat_curve_s1"): (0.0, 15.0),
    ("pump_settings", "heat_curve_s2"): (0.0, 15.0),
    ("pump_settings", "heat_curve_s3"): (0.0, 15.0),
    ("pump_settings", "heat_curve_s4"): (0.0, 15.0),
    ("pump_settings", "base_offset_s1"): (-10.0, 10.0),
    ("pump_settings", "base_offset_s2"): (-10.0, 10.0),
    ("pump_settings", "base_offset_s3"): (-10.0, 10.0),
    ("pump_settings", "base_offset_s4"): (-10.0, 10.0),
    ("pump_settings", "stop_heating_outdoor_c"): (-10.0, 40.0),
    ("pump_settings", "stop_additive_outdoor_c"): (-30.0, 30.0),
    ("pump_settings", "min_supply_s1_c"): (10.0, 50.0),
    ("pump_settings", "max_supply_s1_c"): (25.0, 80.0),
    ("location", "latitude"): (-90.0, 90.0),
    ("location", "longitude"): (-180.0, 180.0),
    ("quick_modes", "away_curve_drop_k"): (0.0, 10.0),
    ("house_profile", "heated_area_m2"): (10, 2000),
    ("house_profile", "compressor_kw"): (0.2, 30.0),
    ("indoor", "target_s1"): (5.0, 35.0),
    ("indoor", "target_s2"): (5.0, 35.0),
    ("indoor", "target_s3"): (5.0, 35.0),
    ("indoor", "target_s4"): (5.0, 35.0),
    ("indoor", "gain_s1"): (0.0, 10.0),
    ("indoor", "gain_s2"): (0.0, 10.0),
    ("indoor", "gain_s3"): (0.0, 10.0),
    ("indoor", "gain_s4"): (0.0, 10.0),
    ("indoor", "deadband_c"): (0.0, 5.0),
    ("indoor", "max_indoor_offset"): (0.0, 10.0),
    ("indoor", "away_drop_c"): (0.0, 10.0),
    ("indoor", "draft_drop_c"): (0.3, 2.0),
    ("indoor", "draft_hold_min"): (15, 120),
    ("indoor", "dm_slow_diff_c"): (0.0, 5.0),
    ("indoor", "dm_slow_target"): (-1000.0, 0.0),
    ("indoor", "dm_reset_value"): (-2000.0, 0.0),
    ("indoor", "dm_stop_diff_c"): (0.0, 5.0),
    ("indoor", "dm_stop_target"): (0.0, 1000.0),
    ("weather", "lookahead_hours"): (1, 36),
    ("weather", "heat_curve_fallback"): (0.0, 15.0),
    ("weather", "temp_factor"): (0.0, 5.0),
    ("weather", "wind_threshold_ms"): (0.0, 50.0),
    ("weather", "wind_factor"): (0.0, 5.0),
    ("weather", "wind_max_outdoor_c"): (-30.0, 30.0),
    ("weather", "solar_threshold_wm2"): (0.0, 1500.0),
    ("weather", "sun_factor"): (0.0, 0.1),
    ("weather", "max_sun_reduction"): (0.0, 10.0),
    ("weather", "max_weather_offset"): (0.0, 10.0),
    ("safety", "min_total_offset"): (-10.0, 0.0),
    ("safety", "max_total_offset"): (0.0, 10.0),
    ("safety", "offset_step"): (0.1, 5.0),
    ("safety", "min_write_interval_min"): (1, 1440),
    ("safety", "max_offset_change_per_write"): (0.0, 10.0),
    ("safety", "heater_start_dm"): (-2000.0, -50.0),
    ("safety", "heater_margin_dm"): (0.0, 500.0),
    ("safety", "allow_heater_below_outdoor_c"): (-40.0, 20.0),
    ("safety", "heater_guard_indoor_drop_c"): (0.2, 4.0),
    ("safety", "heater_guard_no_drop_below_c"): (-40.0, 20.0),
    ("safety", "vb_dt_warn_high"): (0.5, 30.0),
    ("safety", "vb_dt_warn_low"): (0.5, 30.0),
    ("safety", "kb_dt_warn_high"): (0.5, 30.0),
    ("safety", "stale_sensor_max_min"): (1, 1440),
    ("safety", "max_writes_per_entity_per_day"): (1, 288),
    ("safety", "max_offset_kelvin_per_day"): (1.0, 64.0),
    ("safety", "deadband_factor"): (0.5, 0.9),
    ("price", "spike_sek"): (1.0, 20.0),
    ("safety", "watchdog_cold_margin_c"): (0.5, 5.0),
    ("safety", "foreign_change_pause_hours"): (0.0, 48.0),
    ("safety", "write_notify_max_per_hour"): (1, 30),
    ("price", "fixed_very_cheap_sek"): (-10.0, 50.0),
    ("price", "fixed_cheap_sek"): (-10.0, 50.0),
    ("price", "fixed_expensive_sek"): (-10.0, 50.0),
    ("price", "fixed_very_expensive_sek"): (-10.0, 50.0),
    ("price", "min_spread_sek"): (0.0, 20.0),
    ("price", "max_boost_offset"): (0.0, 10.0),
    ("price", "max_cut_offset"): (0.0, 10.0),
    ("price", "cheap_percentile"): (0, 100),
    ("price", "expensive_percentile"): (0, 100),
    ("price", "window_hours"): (1, 48),
    ("price", "window_hours_hw"): (1, 48),
    ("price", "extra_fee_sek_kwh"): (-5.0, 20.0),
    ("price", "grid_high_fee_sek_kwh"): (-5.0, 20.0),
    ("price", "grid_high_start_hour"): (0, 24),
    ("price", "grid_high_end_hour"): (0, 24),
    ("price", "peak_limit_kw"): (0.5, 100.0),
    ("price", "peak_start_hour"): (0, 24),
    ("price", "peak_end_hour"): (0, 24),
    ("price", "peak_curve_drop_k"): (0.0, 10.0),
    ("price", "min_indoor_offset_c"): (-10.0, 5.0),
    ("price", "max_indoor_offset_c"): (0.0, 3.0),
    ("solar", "start_w"): (0.0, 50000.0),
    ("solar", "release_w"): (0.0, 50000.0),
    ("solar", "hold_on_min"): (0, 240),
    ("solar", "hold_off_min"): (0, 240),
    ("solar", "boost_k"): (0.0, 10.0),
    ("hotwater", "shower_drop_c"): (0.5, 30.0),
    ("hotwater", "shower_window_min"): (1, 120),
    ("hotwater", "emergency_lux_below_c"): (20.0, 60.0),
    ("hotwater", "min_comfort_temp_c"): (25.0, 65.0),
    ("hotwater", "vv_ai_learning_rate"): (1, 100),
    ("hotwater", "vv_ai_min_drop_c"): (0.5, 25.0),
    ("hotwater", "vv_ai_price_window_hours"): (1, 48),
    ("hotwater", "vv_ai_preheat_hours"): (1, 12),
    ("hotwater", "vv_ai_cycle_weeks"): (1, 2),
    ("hotwater", "vv_ai_day_small_c"): (0.1, 20.0),
    ("hotwater", "vv_ai_day_medium_c"): (0.1, 20.0),
    ("hotwater", "vv_ai_day_large_c"): (0.1, 30.0),
    ("hotwater", "vv_ai_peak_threshold_c"): (0.1, 20.0),
    ("hotwater", "stop_temp_eco_c"): (30.0, 70.0),
    ("hotwater", "stop_temp_normal_c"): (30.0, 70.0),
    ("hotwater", "stop_temp_lux_c"): (35.0, 75.0),
    ("hotwater", "boost_cheapest_hours"): (1, 24),
    ("hotwater", "boost_target_c"): (30.0, 75.0),
    ("fan", "co2_med_ppm"): (300, 5000),
    ("fan", "co2_high_ppm"): (300, 5000),
    ("fan", "humidity_high_rh"): (20, 100),
    ("fan", "humidity_spike_rh"): (1.0, 50.0),
    ("fan", "humidity_hold_min"): (0, 240),
    ("fan", "low_cpr_freq_hz"): (0.0, 150.0),
    ("fan", "cold_outdoor_limit_c"): (-40.0, 20.0),
}


def _validate_against_schema(
    patch: Any,
    schema: Any,
    path_prefix: Tuple[str, ...] = (),
    reject_unknown: bool = False,
) -> None:
    if not isinstance(patch, dict):
        raise ValueError(f"Expected object at '{'.'.join(path_prefix) or 'root'}'")
    for key, val in patch.items():
        cur_path = path_prefix + (str(key),)
        if cur_path == ("pump_backup_snapshot",):
            if not isinstance(val, dict):
                raise ValueError("Invalid type for 'pump_backup_snapshot': expected object")
            continue
        if key not in schema:
            if reject_unknown:
                raise ValueError(f"Unknown configuration key: '{'.'.join(cur_path)}'")
            continue
        expected = schema[key]
        path_str = ".".join(cur_path)
        if isinstance(expected, dict):
            if not isinstance(val, dict):
                raise ValueError(f"Invalid type for '{path_str}': expected object")
            _validate_against_schema(val, expected, cur_path, reject_unknown=reject_unknown)
        elif isinstance(expected, bool):
            if not isinstance(val, bool):
                raise ValueError(f"Invalid type for '{path_str}': expected boolean")
        elif isinstance(expected, int):
            if (
                isinstance(val, bool)
                or not isinstance(val, (int, float))
                or not math.isfinite(float(val))
                or float(val) != int(val)
            ):
                raise ValueError(f"Invalid type for '{path_str}': expected integer")
        elif isinstance(expected, float):
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
                raise ValueError(f"Invalid type for '{path_str}': expected finite number")
        elif isinstance(expected, str):
            if not isinstance(val, str):
                raise ValueError(f"Invalid type for '{path_str}': expected string")
        elif isinstance(expected, list):
            if not isinstance(val, list):
                raise ValueError(f"Invalid type for '{path_str}': expected list")
            if cur_path == ("safety", "acknowledged_alarm_codes") and any(not isinstance(item, str) for item in val):
                raise ValueError(f"Invalid item type in '{path_str}': expected strings")


def _get_nested(cfg: Dict[str, Any], path: Tuple[str, ...]) -> Any:
    cur: Any = cfg
    for part in path:
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def validate_config_patch(
    patch: Dict[str, Any],
    merged_cfg: Dict[str, Any],
    reject_unknown: bool = False,
) -> None:
    """Validate config patch types and merged config enums/ranges; raise ValueError on invalid input."""
    if not isinstance(patch, dict):
        raise ValueError("Config patch must be a JSON object")
    _validate_against_schema(patch, DEFAULT_CONFIG, reject_unknown=reject_unknown)

    for path, allowed in _ENUM_RULES.items():
        val = _get_nested(merged_cfg, path)
        if val not in allowed:
            raise ValueError(f"Invalid value for '{'.'.join(path)}': {val!r}")

    for path, (lo, hi) in _RANGE_RULES.items():
        val = _get_nested(merged_cfg, path)
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
            raise ValueError(f"Invalid number for '{'.'.join(path)}'")
        if float(val) < lo or float(val) > hi:
            raise ValueError(f"Value out of range for '{'.'.join(path)}': {val} (expected {lo}..{hi})")

    min_off = float(merged_cfg.get("safety", {}).get("min_total_offset", -4.0))
    max_off = float(merged_cfg.get("safety", {}).get("max_total_offset", 4.0))
    if min_off > max_off:
        raise ValueError("Invalid safety offsets: min_total_offset must be <= max_total_offset")

    notify_target = str((merged_cfg.get("safety") or {}).get("write_notify_target") or "").strip()
    if notify_target and not re.fullmatch(r"(?:script|notify)\.[a-z0-9_]+", notify_target):
        raise ValueError(
            f"Invalid safety.write_notify_target: {notify_target!r} (expected 'notify.<service>' or 'script.<name>')"
        )

    other_name = str(merged_cfg.get("other_heat_name") or "").strip()
    if len(other_name) > 60:
        raise ValueError("Invalid other_heat_name: maximum 60 characters")

    # P3-4 (v1.9.13): an invalid time_zone used to fall back to the system
    # timezone silently, shifting daily history boundaries without warning.
    tz_name = str((merged_cfg.get("location") or {}).get("time_zone") or "").strip()
    if tz_name and not is_valid_timezone(tz_name):
        raise ValueError(f"Invalid location.time_zone: {tz_name!r} (expected an IANA timezone, e.g. 'Europe/Stockholm')")

    entities = merged_cfg.get("entities")
    if isinstance(entities, dict):
        if reject_unknown and isinstance(patch.get("entities"), dict):
            check_keys = [k for k in patch["entities"].keys() if k in DEFAULT_CONFIG["entities"]]
        else:
            check_keys = [k for k in entities.keys() if k in DEFAULT_CONFIG["entities"]]
        for ent_key in check_keys:
            ok_ent, ent_err = validate_entity_mapping_domain(ent_key, entities.get(ent_key, ""))
            if not ok_ent:
                raise ValueError(ent_err)


def _set_nested(cfg: Dict[str, Any], path: Tuple[str, ...], value: Any) -> None:
    cur: Any = cfg
    for part in path[:-1]:
        if not isinstance(cur.get(part), dict):
            cur[part] = {}
        cur = cur[part]
    cur[path[-1]] = copy.deepcopy(value)


def _sanitize_section(
    raw_sec: Dict[str, Any],
    def_sec: Dict[str, Any],
    path_prefix: Tuple[str, ...],
    warnings: List[str],
) -> Dict[str, Any]:
    out = copy.deepcopy(def_sec)
    for key, val in raw_sec.items():
        cur_path = path_prefix + (str(key),)
        path_str = ".".join(cur_path)
        if cur_path == ("pump_backup_snapshot",):
            if isinstance(val, dict):
                out[key] = copy.deepcopy(val)
            else:
                warnings.append(f"Invalid type for '{path_str}' — reverted to empty")
            continue
        if key not in def_sec:
            # P3-3 (v1.9.13): an unknown key in a hand-edited config.json
            # used to disappear silently at load. Warn so a typo is visible.
            # The key is dropped (out starts as a copy of the defaults).
            warnings.append(f"Okänd konfigurationsnyckel '{path_str}' — ignoreras")
            continue
        expected = def_sec[key]
        if isinstance(expected, dict):
            if isinstance(val, dict):
                out[key] = _sanitize_section(val, expected, cur_path, warnings)
            else:
                warnings.append(f"Invalid type for '{path_str}' — reverted to defaults")
        elif isinstance(expected, bool):
            if isinstance(val, bool):
                out[key] = val
            else:
                warnings.append(f"Invalid boolean for '{path_str}' — reverted to {expected!r}")
        elif isinstance(expected, int):
            if (
                not isinstance(val, bool)
                and isinstance(val, (int, float))
                and math.isfinite(float(val))
                and float(val) == int(val)
            ):
                out[key] = int(val)
            else:
                warnings.append(f"Invalid integer for '{path_str}' — reverted to {expected!r}")
        elif isinstance(expected, float):
            if not isinstance(val, bool) and isinstance(val, (int, float)) and math.isfinite(float(val)):
                out[key] = float(val)
            else:
                warnings.append(f"Invalid number for '{path_str}' — reverted to {expected!r}")
        elif isinstance(expected, str):
            if isinstance(val, str):
                out[key] = val
            else:
                warnings.append(f"Invalid string for '{path_str}' — reverted to default")
        elif isinstance(expected, list):
            if isinstance(val, list) and not (
                cur_path == ("safety", "acknowledged_alarm_codes") and any(not isinstance(x, str) for x in val)
            ):
                out[key] = copy.deepcopy(val)
            else:
                warnings.append(f"Invalid list for '{path_str}' — reverted to default")
    return out


# P2 (v1.9.7): load-warning paths whose sanitized value can affect pump
# safety — write targets, connection profile, control gains/setpoints or
# the safety section itself. Warnings outside these paths
# (location, language, price source, house profile, ...) are sanitized to
# defaults but must NOT force the whole add-on into simulation mode.
_SAFETY_RELEVANT_LOAD_PATH_PREFIXES: Tuple[str, ...] = (
    "safety.",
    "pump_profile.",
    "entities.",
    "pump_settings.",
    "indoor.",
    "operation_mode",
    "pump_backup_snapshot",
)


def _is_safety_relevant_load_warning(warning: str) -> bool:
    """True when a config-load warning concerns a safety-relevant field.

    Unknown/unparseable warnings are treated as safety-relevant (fail-closed)
    so a future warning format cannot silently keep Active Control running.
    """
    text = str(warning or "")
    if "safety" in text or "Corrupt JSON" in text:
        return True
    # Check EVERY quoted token: the dotted config path is not always the
    # first one (e.g. "Incompatible domain 'sensor' for
    # 'entities.curve_offset_s1' ...").
    tokens = re.findall(r"'([A-Za-z0-9_.]+)'", text)
    if not tokens:
        return True
    return any(
        token == prefix.rstrip(".") or token.startswith(prefix)
        for token in tokens
        for prefix in _SAFETY_RELEVANT_LOAD_PATH_PREFIXES
    )


def _clear_stale_entity_mappings(config: Dict[str, Any]) -> List[str]:
    """Clear stored entity mappings that discovery must never produce.

    (a) A co2_sensor pointing at a grid CO2-intensity sensor (e.g.
    Electricity Maps) is a wrong-type mapping from an older discovery
    run: indoor CO2 is ppm, grid intensity is g/kWh. (b) A mapping for
    a function that is currently disabled (same activation conditions
    as the UI field list) can no longer be seen or cleared in the UI,
    because the field is hidden -- it used to survive "clear all" and
    reappear on save. Clearing is logged and reported via a visible
    load warning, never silent. Warning texts deliberately quote only
    the bare entity key, so the safety classifier does not treat a
    harmless cleanup as safety-relevant.
    """
    warnings: List[str] = []
    entities = config.get("entities")
    if not isinstance(entities, dict):
        return warnings
    # P1-1 (v1.9.13): the failsafe restore needs hotwater_period when the
    # backup snapshot holds a value for it, even when the current profile
    # is unverified (snapshot-profile restore). Never clear it in that
    # case — clearing it here used to make a blocked VV period (47134=0)
    # permanent after exit/restart, with the step silently skipped.
    snap = config.get("pump_backup_snapshot")
    raw_snap_hp = snap.get("hotwater_period") if isinstance(snap, dict) else None
    try:
        snap_hp_val = None if isinstance(raw_snap_hp, bool) or raw_snap_hp is None else float(raw_snap_hp)
    except (TypeError, ValueError):
        snap_hp_val = None
    snapshot_has_hw_period = snap_hp_val is not None and math.isfinite(snap_hp_val) and snap_hp_val > 0
    gate_ctx = gate_context_from_config(
        config,
        model_spec=get_model_spec(
            str(config.get("pump_profile", {}).get("model_id") or "custom")
        ),
    )
    for ent_key in list(DEFAULT_CONFIG["entities"].keys()):
        raw_eid = entities.get(ent_key, "")
        eid = raw_eid.strip() if isinstance(raw_eid, str) else ""
        if not eid:
            continue
        if ent_key == "co2_sensor" and is_grid_co2_entity_id(eid):
            entities[ent_key] = ""
            warnings.append(
                f"Rensad felaktig CO₂-mappning: '{ent_key}' pekade på en "
                f"elnätsensor ({eid}) — mappa om till en inomhusgivare i ppm"
            )
            logger.warning(
                "Cleared stored co2_sensor mapping %r: grid CO2-intensity "
                "sensor, not indoor ppm (v1.9.11)",
                eid,
            )
            continue
        requirement = ENTITY_GATE_REQUIREMENTS.get(ent_key)
        if requirement is not None and not entity_key_active(ent_key, gate_ctx):
            if ent_key == "hotwater_period" and snapshot_has_hw_period:
                logger.info(
                    "Keeping stored mapping hotwater_period=%r although its "
                    "function gate is off: the pump backup snapshot holds a "
                    "value for it and failsafe restore needs it (v1.9.13 P1-1)",
                    eid,
                )
                continue
            entities[ent_key] = ""
            warnings.append(
                f"Rensad mappning för avstängd funktion: '{ent_key}' {requirement} "
                f"— mappa om när funktionen slås på"
            )
            logger.warning(
                "Cleared stored mapping %s=%r: function disabled (%s) (v1.9.11)",
                ent_key,
                eid,
                requirement,
            )
    return warnings


def _blocked_write_mapping_warnings(config: Dict[str, Any]) -> List[str]:
    """Warn (never clear) for stored write mappings the myUplink
    parameter-name tightening blocks (P2-3, review v1.9.13).

    The P2-8 allowlist can turn a previously working mapping into a
    silently skipped write (e.g. a curve-offset entity named just
    "offset", which carries no known myUplink parameter name). The
    mapping is kept — the user may still want it, and only the backend
    write gate may block a write — but the block must be visible, so
    each failing mapping is reported as a load warning (surfaced in
    the UI via config_warnings) and logged. Only the myuplink profile
    is checked: it is the only profile the P2-8 tightening applies
    to, so no other profile can false-positive here. Validation uses
    the entity id only (no HA state exists at load). Warning texts
    quote only the bare entity key, so the safety classifier does not
    treat them as safety-relevant (same convention as
    _clear_stale_entity_mappings); a blocked mapping never forces
    simulation on its own. The warning recurs at every start until
    the user re-maps the entity — the block itself persists too.
    """
    warnings: List[str] = []
    profile = resolve_mapping_profile(config)
    if str(profile.get("id") or "").strip().lower() != "myuplink":
        return warnings
    entities = config.get("entities")
    if not isinstance(entities, dict):
        return warnings
    for ent_key, spec in ENTITY_SPECS.items():
        if not spec.get("write_domains"):
            continue
        raw_eid = entities.get(ent_key, "")
        eid = raw_eid.strip() if isinstance(raw_eid, str) else ""
        if not eid:
            continue
        ok, reason = validate_write_target(ent_key, {"entity_id": eid}, profile)
        if not ok:
            warnings.append(
                f"Blockerad skrivmappning: '{ent_key}' pekar på {eid} men "
                f"skrivningar dit blockeras ({reason}) — mappa om entiteten"
            )
            logger.warning(
                "Stored write mapping %s=%r is blocked under the myuplink "
                "profile (%s); writes to it are skipped (v1.9.13 review P2-3)",
                ent_key,
                eid,
                reason,
            )
    return warnings


def _migrate_report_frequency(raw: Dict[str, Any]) -> None:
    """v1.9.23: weekly_report_enabled (bool) became report_frequency."""
    if "weekly_report_enabled" in raw:
        was = raw.pop("weekly_report_enabled")
        if "report_frequency" not in raw:
            raw["report_frequency"] = "off" if was is False else "weekly"


def _migrate_write_governor(raw: Dict[str, Any]) -> None:
    """v1.9.39: the 30 min reversal hold is replaced by the governor's hold
    time and hunting guard, and the kelvin cap is a 40 K bug backstop."""
    saf = raw.get("safety")
    if not isinstance(saf, dict):
        return
    # The old key is only present in configs saved by 1.9.37/1.9.38, so the
    # cap is raised once; a lower cap set later on purpose stays.
    if "curve_reversal_hold_min" not in saf:
        return
    saf.pop("curve_reversal_hold_min", None)
    try:
        cap = float(saf.get("max_offset_kelvin_per_day", 40.0))
    except (TypeError, ValueError):
        cap = 40.0
    if cap < 40.0:
        logger.info("v1.9.39: dygnstaket för kurvändring höjs från %g K till 40 K (nödbroms mot buggar)", cap)
        saf["max_offset_kelvin_per_day"] = 40.0


RMU40_REMOVED_NOTICE = (
    "RMU-40-spegling är borttagen ur NibePilot och har stängts av. Inomhusregleringen "
    "använder fortfarande din rumsgivare. Kontrollera att pumpens egen rumsgivare "
    "(BT50 / meny 5.2) och eventuell NibeGW-inställning för RMU-40 står som du vill. / "
    "The RMU-40 mirror was removed from NibePilot and has been turned off. Indoor control "
    "still uses your room sensor. Please check that the pump's own room sensor "
    "(BT50 / menu 5.2) and any NibeGW RMU-40 setting are configured as you want."
)


def _migrate_removed_rmu40(raw: Dict[str, Any]) -> Tuple[bool, bool]:
    """Drop the removed virtual RMU-40 mirror without an unknown-key warning.

    Returns (changed, was_enabled). changed means the file must be saved
    again so this runs only once; was_enabled means the user had it on and
    gets a one-time notice.
    """
    changed = False
    was_enabled = False
    rmu = raw.pop("rmu40", None)
    if rmu is not None:
        changed = True
        was_enabled = isinstance(rmu, dict) and rmu.get("enabled") is True
    ents = raw.get("entities")
    if isinstance(ents, dict):
        for idx in (1, 2, 3, 4):
            if ents.pop(f"rmu40_sensor_s{idx}", None) is not None:
                changed = True
    return changed, was_enabled


def _migrate_removed_summer_mode(raw: Dict[str, Any]) -> None:
    """v1.9.22: drop quick_modes.summer_mode_enabled without a load warning.
    If it was ON, ask for a one-time restore of Allow heating."""
    qm = raw.get("quick_modes")
    if isinstance(qm, dict) and "summer_mode_enabled" in qm:
        was_on = qm.pop("summer_mode_enabled") is True
        if was_on:
            raw["allow_heating_restore_pending"] = True


def _migrate_foreign_change_pause(raw: Dict[str, Any]) -> bool:
    """v1.9.55: migrate saved default 6.0 h foreign-change pause to 0.75 h once.

    Uses foreign_pause_migrated_1955 so a user who later sets 6.0 h keeps it.
    Returns True only when the file on disk actually changed and must be saved.
    """
    if raw.get("foreign_pause_migrated_1955") is True:
        return False
    saf = raw.get("safety")
    if isinstance(saf, dict) and "foreign_change_pause_hours" in saf:
        val = saf.get("foreign_change_pause_hours")
        if not isinstance(val, bool) and isinstance(val, (int, float)) and float(val) == 6.0:
            saf["foreign_change_pause_hours"] = 0.75
            raw["foreign_pause_migrated_1955"] = True
            logger.info("v1.9.55: paus vid ändring utanför NibePilot ändras från 6 h till 45 min (0.75 h)")
            return True
    return False


def _sanitize_loaded_config(raw: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    warnings: List[str] = []
    sanitized = _sanitize_section(raw, DEFAULT_CONFIG, (), warnings)
    raw_prof = raw.get("pump_profile") if isinstance(raw.get("pump_profile"), dict) else {}
    sanitized = _normalize_pump_profile(
        enforce_parent_child_toggles(sanitized),
        raw_override={"pump_profile": raw_prof},
    )

    for path, allowed in _ENUM_RULES.items():
        val = _get_nested(sanitized, path)
        if val not in allowed:
            default_val = _get_nested(DEFAULT_CONFIG, path)
            _set_nested(sanitized, path, default_val)
            warnings.append(f"Invalid value {val!r} for '{'.'.join(path)}' — reverted to {default_val!r}")

    for path, (lo, hi) in _RANGE_RULES.items():
        val = _get_nested(sanitized, path)
        if (
            isinstance(val, bool)
            or not isinstance(val, (int, float))
            or not math.isfinite(float(val))
            or float(val) < lo
            or float(val) > hi
        ):
            default_val = _get_nested(DEFAULT_CONFIG, path)
            _set_nested(sanitized, path, default_val)
            warnings.append(f"Out-of-range value {val!r} for '{'.'.join(path)}' — reverted to {default_val!r}")

    min_off = float(sanitized.get("safety", {}).get("min_total_offset", -4.0))
    max_off = float(sanitized.get("safety", {}).get("max_total_offset", 4.0))
    if min_off > max_off:
        sanitized["safety"]["min_total_offset"] = DEFAULT_CONFIG["safety"]["min_total_offset"]
        sanitized["safety"]["max_total_offset"] = DEFAULT_CONFIG["safety"]["max_total_offset"]
        warnings.append("Invalid safety offsets (min_total_offset > max_total_offset) — reverted to defaults")

    # P3-4 (v1.9.13): invalid time_zone is reset to the default with a
    # warning instead of silently falling back to the system timezone.
    tz_name = str(sanitized.get("location", {}).get("time_zone") or "").strip()
    if tz_name and not is_valid_timezone(tz_name):
        sanitized["location"]["time_zone"] = DEFAULT_CONFIG["location"]["time_zone"]
        warnings.append(
            f"Invalid location.time_zone {tz_name!r} — reverted to "
            f"{DEFAULT_CONFIG['location']['time_zone']!r}"
        )

    entities = sanitized.get("entities")
    if isinstance(entities, dict):
        for ent_key in list(DEFAULT_CONFIG["entities"].keys()):
            ok_ent, ent_err = validate_entity_mapping_domain(ent_key, entities.get(ent_key, ""))
            if not ok_ent:
                entities[ent_key] = ""
                warnings.append(f"{ent_err} — cleared")

    # v1.9.11: clear stored mappings that discovery must never produce
    # (grid CO2 sensor, mappings for currently disabled functions).
    # Runs here too so the exception path below clears them as well.
    warnings.extend(_clear_stale_entity_mappings(sanitized))

    # P2 (v1.9.7): only safety-relevant warnings force simulation. A harmless
    # field error that was sanitized to its default (e.g. location or price
    # source) keeps the configured operation mode; the warning itself stays
    # visible via load_warnings/config_warnings either way.
    if any(_is_safety_relevant_load_warning(w) for w in warnings):
        sanitized["operation_mode"] = "simulation"
        warnings.append(
            "Safety-relevant config warning(s) — forced operation_mode to 'simulation'"
        )
    return sanitized, warnings


def _find_unknown_keys(raw: Any, schema: Any, prefix: Tuple[str, ...] = ()) -> List[str]:
    """Dotted paths of keys in raw config that are not in the schema (P3-3).

    pump_backup_snapshot contents are free-form saved pump values, not
    schema keys, so they are never reported.
    """
    found: List[str] = []
    if not isinstance(raw, dict) or not isinstance(schema, dict):
        return found
    for key, val in raw.items():
        cur_path = prefix + (str(key),)
        if cur_path == ("pump_backup_snapshot",):
            continue
        if key not in schema:
            found.append(".".join(cur_path))
            continue
        if isinstance(val, dict) and isinstance(schema[key], dict):
            found.extend(_find_unknown_keys(val, schema[key], cur_path))
    return found


def _strip_unknown_keys(cfg: Dict[str, Any], schema: Any) -> None:
    """Drop keys not in the schema in place (P3-3, v1.9.13).

    _deep_merge keeps unknown keys from a hand-edited config.json in
    memory, so without stripping, a warned-about "ignored" key would
    silently survive and be re-saved. pump_backup_snapshot is free-form
    and kept as-is.
    """
    if not isinstance(cfg, dict) or not isinstance(schema, dict):
        return
    for key in list(cfg.keys()):
        if key == "pump_backup_snapshot":
            continue
        if key not in schema:
            del cfg[key]
            continue
        if isinstance(cfg[key], dict) and isinstance(schema[key], dict):
            _strip_unknown_keys(cfg[key], schema[key])


class ConfigStore:
    """Thread-safe JSON configuration store."""

    def __init__(self, data_dir: str | None = None) -> None:
        default_dir = "/data" if os.path.isdir("/data") and os.access("/data", os.W_OK) else "/tmp/nibepilot_demo"
        base_dir = Path(data_dir or os.environ.get("NIBEPILOT_DATA_DIR", default_dir))
        base_dir.mkdir(parents=True, exist_ok=True)
        self.path = base_dir / "config.json"
        # P2-6 (v1.9.13): the Tibber API token lives in this separate file
        # (mode 0600), never in config.json. See _read/_write_stored_token.
        self._token_path = base_dir / "tibber_token.json"
        self.corrupt_backup_path: Optional[str] = None
        self.load_warnings: List[str] = []
        self.rmu40_removed_notice = False
        self._lock = threading.RLock()
        self._config = self._load()

    # -- Tibber token storage (P2-6, v1.9.13) -------------------------
    def _read_stored_token(self) -> str:
        """Token from the separate 0600 file; '' when none is stored."""
        try:
            raw = json.loads(self._token_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return str(raw.get("tibber_api_token") or "").strip()
        except Exception:
            return ""
        return ""

    def _write_stored_token(self, token: str) -> None:
        """Write (or remove, when empty) the separate token file, mode 0600.

        Never raises: a failed write must not break config saving — the
        token stays in memory for this run and is re-written on next save.
        """
        token = str(token or "").strip()
        try:
            if not token:
                try:
                    self._token_path.unlink()
                except FileNotFoundError:
                    pass
                return
            fd = os.open(str(self._token_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                os.write(fd, json.dumps({"tibber_api_token": token}, ensure_ascii=False).encode("utf-8"))
            finally:
                os.close(fd)
            try:
                os.chmod(self._token_path, 0o600)
            except OSError:
                pass
        except Exception as exc:
            logger.error(
                "Failed to store Tibber token in %s (%s) — token kept in memory only",
                self._token_path,
                exc,
            )

    def _apply_token_storage(self, cfg: Dict[str, Any], raw: Dict[str, Any]) -> None:
        """Keep the in-memory token while moving it out of config.json.

        Migration is transparent for existing installations: a plaintext
        token found in config.json is moved to tibber_token.json (0600)
        and config.json is re-persisted without it. When the separate file
        already holds a token it wins; a differing plaintext token in
        config.json is dropped from disk (with a warning in the log).
        """
        stored = self._read_stored_token()
        raw_price = raw.get("price") if isinstance(raw, dict) else None
        raw_token = ""
        if isinstance(raw_price, dict):
            raw_token = str(raw_price.get("tibber_api_token") or "").strip()
        price_sec = cfg.setdefault("price", {})
        if stored:
            price_sec["tibber_api_token"] = stored
            if raw_token and raw_token != stored:
                logger.warning(
                    "Tibber token in config.json differs from tibber_token.json — "
                    "keeping the separate file and dropping the plaintext copy"
                )
                self._persist_cleaned_config(cfg)
            return
        if raw_token:
            self._write_stored_token(raw_token)
            price_sec["tibber_api_token"] = raw_token
            self._persist_cleaned_config(cfg)
            logger.info(
                "Migrated Tibber API token from config.json to tibber_token.json (0600)"
            )

    def _backup_corrupt_file(self) -> None:
        # P3-2 (documented, deliberate, v1.9.13): this backup is also made
        # when only a single field is invalid (see _load below), even
        # though the valid values are preserved via sanitize. The name
        # "corrupt" is then misleading and files can accumulate, but the
        # behaviour is kept on purpose — the backup is the only copy of
        # the pre-sanitize file — and existing tests assert it.
        ts = int(time.time())
        backup = self.path.with_name(f"config.corrupt.{ts}.json")
        suffix = 1
        while backup.exists():
            backup = self.path.with_name(f"config.corrupt.{ts}.{suffix}.json")
            suffix += 1
        try:
            shutil.copy2(self.path, backup)
            self.corrupt_backup_path = str(backup)
            logger.error("Backed up corrupt config.json to %s", backup)
        except Exception as exc:
            logger.error("Failed to back up corrupt config.json at %s: %s", self.path, exc)

    def _load(self) -> Dict[str, Any]:
        self.load_warnings = []
        self.rmu40_removed_notice = False
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    raise ValueError("config.json root must be a JSON object")
                _migrate_removed_summer_mode(raw)
                _migrate_report_frequency(raw)
                _migrate_write_governor(raw)
                rmu_changed, rmu_was_on = _migrate_removed_rmu40(raw)
                foreign_pause_changed = _migrate_foreign_change_pause(raw)
            except Exception as exc:
                logger.error("Corrupt config.json at %s (%s) — resetting to defaults", self.path, exc)
                self._backup_corrupt_file()
                self.load_warnings = [f"Corrupt JSON in config.json ({exc}) — reset to defaults"]
                return copy.deepcopy(DEFAULT_CONFIG)
            try:
                loaded = _normalize_pump_profile(
                    enforce_parent_child_toggles(_deep_merge(DEFAULT_CONFIG, raw)),
                    raw_override=raw,
                )
                validate_config_patch(raw, loaded, reject_unknown=False)
                # P3-3 (v1.9.13): unknown keys are warned about and dropped
                # instead of disappearing silently (and surviving in memory
                # via _deep_merge, to be re-saved later).
                unknown_keys = _find_unknown_keys(raw, DEFAULT_CONFIG)
                if unknown_keys:
                    for uk in unknown_keys:
                        self.load_warnings.append(
                            f"Okänd konfigurationsnyckel '{uk}' — ignoreras"
                        )
                    _strip_unknown_keys(loaded, DEFAULT_CONFIG)
                # v1.9.11: _sanitize_loaded_config only runs on the
                # exception path below, so clear stale mappings here too
                # -- otherwise a stored grid-CO2 / disabled-function
                # mapping would survive every normal restart.
                cleanup_warnings = _clear_stale_entity_mappings(loaded)
                self.load_warnings.extend(cleanup_warnings)
                # P2-3 (review, v1.9.13): surface stored write mappings
                # the myUplink parameter-name tightening blocks, so a
                # previously working mapping never becomes silently
                # unplayable. Warnings only — nothing is cleared here.
                self.load_warnings.extend(_blocked_write_mapping_warnings(loaded))
                # P2-6 (v1.9.13): migrate a plaintext Tibber token out of
                # config.json into tibber_token.json (0600).
                self._apply_token_storage(loaded, raw)
                # v1.9.12: persist the cleaned config, otherwise the
                # stale values are read from disk again at the next
                # start and the warnings recur forever.
                # P2-5 (v1.9.13): also persist when unknown keys were
                # stripped (P3-3) — otherwise the warning recurs at
                # every restart until someone saves in the UI.
                if rmu_was_on:
                    self.load_warnings.append(RMU40_REMOVED_NOTICE)
                    self.rmu40_removed_notice = True
                if cleanup_warnings or unknown_keys or rmu_changed or foreign_pause_changed:
                    self._persist_cleaned_config(loaded)
                return loaded
            except Exception as exc:
                logger.error(
                    "Invalid field(s) in config.json at %s (%s) — preserving valid settings and reverting invalid fields",
                    self.path,
                    exc,
                )
                self._backup_corrupt_file()
                sanitized, warnings = _sanitize_loaded_config(raw)
                self.load_warnings = warnings or [f"Invalid config.json value ({exc}) — reverted to safe defaults"]
                # P2-6 (v1.9.13): migrate a plaintext Tibber token out of
                # config.json here too.
                self._apply_token_storage(sanitized, raw)
                # P2-5 (v1.9.13): persist whenever sanitizing changed
                # anything, not only when a mapping was cleared. Before,
                # a safety-relevant field sanitized to its default (and
                # forcing simulation in memory) stayed invalid on disk,
                # so the warning + simulation forcing recurred at every
                # restart until someone saved in the UI.
                if rmu_was_on:
                    self.load_warnings.append(RMU40_REMOVED_NOTICE)
                    self.rmu40_removed_notice = True
                if warnings or rmu_changed or foreign_pause_changed:
                    self._persist_cleaned_config(sanitized)
                return sanitized
        return copy.deepcopy(DEFAULT_CONFIG)

    def get(self) -> Dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._config)

    def update(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            if not isinstance(patch, dict):
                raise ValueError("Config patch must be a JSON object")
            _validate_against_schema(patch, DEFAULT_CONFIG, reject_unknown=True)
            candidate = _normalize_pump_profile(
                enforce_parent_child_toggles(_deep_merge(self._config, patch))
            )
            validate_config_patch(patch, candidate, reject_unknown=True)
            # v1.9.12: clear stale mappings here too, so a save from the
            # UI cannot re-persist one (e.g. a frontend draft that still
            # holds the old value). Logging happens inside the helper,
            # like on load; no load_warnings entry (this is not a load).
            _clear_stale_entity_mappings(candidate)
            self._config = candidate
            self._save_locked()
            self._refresh_load_warnings_locked()
            return copy.deepcopy(self._config)

    def _refresh_load_warnings_locked(self) -> None:
        """v1.9.43 (#80): recompute start-up warnings after a save.

        They used to stay until the next restart, so a mapping the user had
        just fixed was still reported as blocked or cleared. Blocked write
        mappings are checked again against the saved config; "cleared
        mapping" notes go once the key is mapped again; unknown keys are
        gone once the cleaned config is saved. Other notes stay.
        """
        ents = self._config.get("entities") or {}
        kept: List[str] = []
        for warn in self.load_warnings:
            if warn.startswith("Blockerad skrivmappning:") or warn.startswith("Okänd konfigurationsnyckel"):
                continue
            if warn.startswith("Rensad "):
                m_key = re.search(r"'([a-z0-9_]+)'", warn)
                if m_key and str(ents.get(m_key.group(1)) or "").strip():
                    continue
            kept.append(warn)
        kept.extend(_blocked_write_mapping_warnings(self._config))
        self.load_warnings = kept

    def reset(self) -> Dict[str, Any]:
        # P3-6 (review, v1.9.13): a factory reset used to delete the
        # stored Tibber token — reset() replaced the config with
        # defaults (empty token), and _save_locked() then wrote an
        # empty token, which removes tibber_token.json. Price control
        # silently fell back to the spot API afterwards, with no
        # mention anywhere. The token is a credential, not a control
        # setting, so reset preserves it: it is read back from the
        # separate 0600 file (or the in-memory config) and restored
        # into the fresh config before saving, so _save_locked()
        # re-writes the stored file instead of deleting it. The user
        # can still remove the token explicitly by clearing the
        # Tibber-token field and saving. Documented in CHANGELOG.
        with self._lock:
            token = self._read_stored_token() or str(
                (self._config.get("price") or {}).get("tibber_api_token") or ""
            ).strip()
            self._config = copy.deepcopy(DEFAULT_CONFIG)
            if token:
                self._config.setdefault("price", {})["tibber_api_token"] = token
            self._save_locked()
            return copy.deepcopy(self._config)

    def _persist_cleaned_config(self, config: Dict[str, Any]) -> None:
        """Write a load-cleaned config back to disk (v1.9.12).

        The 1.9.11 cleanup only cleared stale mappings in memory, so the
        stale values were read from config.json again at every restart
        and the warnings recurred forever. Persisting here makes the
        warnings appear once (the start that performs the cleanup) and
        disappear at the next start. Never raises: a failed write must
        not break startup -- the in-memory config is already cleaned,
        so only the warnings recur until a later save succeeds.
        """
        try:
            with self._lock:
                self._save_locked(config)
        except Exception as exc:
            logger.error(
                "Failed to persist cleaned config.json at %s (%s) -- "
                "load warnings will recur until a later save succeeds",
                self.path,
                exc,
            )

    def _save_locked(self, config: Optional[Dict[str, Any]] = None) -> None:
        # P2-6 (v1.9.13): the Tibber token is never written to config.json.
        # It lives in tibber_token.json (0600); the in-memory config keeps
        # it so the price provider can use it, and the live-config save
        # below writes the separate file. Cleaned-config saves (explicit
        # config argument, e.g. at load) only strip the token from disk —
        # the separate file is written explicitly by the migration path,
        # so a load-time cleanup can never delete a stored token.
        to_write = copy.deepcopy(self._config if config is None else config)
        token = ""
        if isinstance(to_write.get("price"), dict):
            token = str(to_write["price"].get("tibber_api_token") or "").strip()
            to_write["price"]["tibber_api_token"] = ""
        if config is None and token:
            self._write_stored_token(token)
        elif config is None and not token:
            # Saving the live config with an empty token clears the stored
            # token (e.g. after the user removed it). A factory reset does
            # NOT clear it: reset() restores the token first (P3-6).
            self._write_stored_token("")
        tmp_path = self.path.with_suffix(".tmp")
        tmp_path.write_text(
            json.dumps(to_write, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        tmp_path.replace(self.path)


_CLIENT_DEFAULT_SECTIONS = (
    "quick_modes",
    "house_profile",
    "indoor",
    "weather",
    "price",
    "solar",
    "safety",
    "hotwater",
    "fan",
    "ha_publish",
)
_CLIENT_DEFAULT_EXCLUDED_KEYS = {
    "quick_modes": frozenset({"away_mode_enabled", "away_return_at"}),
    "house_profile": frozenset({"extra_room_1_label", "extra_room_2_label"}),
    "price": frozenset({"tibber_api_token"}),
    "safety": frozenset({"acknowledged_alarm_codes", "write_notify_target"}),
}


def export_config_defaults_for_client() -> Dict[str, Any]:
    """Return non-secret setting defaults from DEFAULT_CONFIG for per-field UI reset (#72)."""
    out: Dict[str, Any] = {}
    for sec in _CLIENT_DEFAULT_SECTIONS:
        src = DEFAULT_CONFIG.get(sec)
        if not isinstance(src, dict):
            continue
        skip = _CLIENT_DEFAULT_EXCLUDED_KEYS.get(sec, frozenset())
        out[sec] = {k: copy.deepcopy(v) for k, v in src.items() if k not in skip}
    return out
