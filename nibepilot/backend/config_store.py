"""Configuration schema and persistent storage for NibePilot."""

from __future__ import annotations

import copy
import ipaddress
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
    detect_myuplink_config_entities,
    entity_key_active,
    gate_context_from_config,
    is_grid_co2_entity_id,
    validate_entity_mapping_domain,
)
from backend.pump_models import get_model_spec, infer_model_id, infer_pump_series

logger = logging.getLogger("nibepilot.config")


DEFAULT_CONFIG: Dict[str, Any] = {
    "wizard_completed": False,
    "language": "auto",  # "auto", "sv", "en"
    "operation_mode": "simulation",  # "simulation", "active", "paused"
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
        "compressor_freq": "",
        "compressor_state": "",
        "supply_pump_speed": "",
        "brine_pump_speed": "",
        "heater_power": "",
        "priority_mode": "",
        "alarm_number": "",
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
        "indoor_temp_s2": "",
        "indoor_temp_s3": "",
        "indoor_temp_s4": "",
        "extra_room_1": "",
        "extra_room_2": "",
        "price_sensor": "",
        "house_power_sensor": "",
        "pump_power_sensor": "",
        "pump_power_sensor_2": "",
        "weather_entity": "",
        "co2_sensor": "",
        "humidity_sensor": "",
        "away_mode_entity": "",
        "allow_heating_switch": "",
        "rmu40_sensor_s1": "",
        "rmu40_sensor_s2": "",
        "rmu40_sensor_s3": "",
        "rmu40_sensor_s4": "",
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
        "summer_mode_enabled": False,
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
    "rmu40": {
        "enabled": False,
        "mode": "ha_register",  # "ha_register" or "nibegw_udp"
        "s1_enabled": False,
        "s2_enabled": False,
        "s3_enabled": False,
        "s4_enabled": False,
        "nibegw_host": "",
        "udp_port_s1": 9999,
        "udp_port_s2": 10000,
        "udp_port_s3": 10001,
        "udp_port_s4": 10002,
        "sensor_timeout_min": 30,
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
        "fast_start_dm_enabled": False,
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
        "max_offset_change_per_write": 0.0,  # 0 = unlimited; set e.g. 1.0 to clamp max ±1 K per write
        "external_controller_active": False,  # Single-writer protection (e.g. True while NibePi is active)
        "block_writes_on_stale_data": True,
        "acknowledged_alarm_codes": [],  # Per-code alarm acknowledgements (new codes still trigger safety stop)
        "heater_guard_enabled": False,
        "heater_start_dm": -400.0,
        "heater_margin_dm": 90.0,
        "allow_heater_below_outdoor_c": -10.0,
        "heater_guard_block_price_drop": True,
        "heater_guard_no_drop_below_c": -5.0,
        "vb_dt_warn_high": 10.0,
        "vb_dt_warn_low": 2.5,
        "kb_dt_warn_high": 5.5,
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
        "vv_ai_preheat_hours": 2,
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
    "rmu40": ("enabled", ["s1_enabled", "s2_enabled", "s3_enabled", "s4_enabled"]),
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


_SAFE_HOSTNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,252}$")

_ENUM_RULES: Dict[Tuple[str, ...], frozenset[str]] = {
    ("operation_mode",): frozenset({"simulation", "active", "paused"}),
    ("language",): frozenset({"auto", "sv", "en"}),
    ("pump_profile", "pump_series"): frozenset({"f_series", "s_series", "auto"}),
    ("pump_profile", "pump_type"): frozenset({"ground", "exhaust", "air_water"}),
    ("pump_profile", "connection_type"): frozenset({"nibegw", "modbus_tcp", "myuplink", "auto"}),
    ("pump_profile", "compressor_type"): frozenset({"on_off", "inverter"}),
    ("pump_profile", "emitter_type"): frozenset({"radiators", "floor", "combo"}),
    ("quick_modes", "away_hw_mode"): frozenset({"economy", "blocked", "unchanged"}),
    ("rmu40", "mode"): frozenset({"ha_register", "nibegw_udp"}),
    ("weather", "source"): frozenset({"auto", "ha_entity", "coordinates"}),
    ("price", "source"): frozenset({"auto", "ha_sensor", "tibber_api", "spot_api"}),
    ("price", "pricing_mode"): frozenset({"trading", "fixed", "hybrid"}),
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
    ("rmu40", "udp_port_s1"): (1, 65535),
    ("rmu40", "udp_port_s2"): (1, 65535),
    ("rmu40", "udp_port_s3"): (1, 65535),
    ("rmu40", "udp_port_s4"): (1, 65535),
    ("rmu40", "sensor_timeout_min"): (1, 1440),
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
    ("safety", "heater_guard_no_drop_below_c"): (-40.0, 20.0),
    ("safety", "vb_dt_warn_high"): (0.5, 30.0),
    ("safety", "vb_dt_warn_low"): (0.5, 30.0),
    ("safety", "kb_dt_warn_high"): (0.5, 30.0),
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


def _is_valid_host(host: str) -> bool:
    if not host:
        return True
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return bool(_SAFE_HOSTNAME_RE.match(host))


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

    rmu_host = str(merged_cfg.get("rmu40", {}).get("nibegw_host") or "").strip()
    if rmu_host and not _is_valid_host(rmu_host):
        raise ValueError("Invalid rmu40.nibegw_host: expected IP address or hostname")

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
# safety — write targets, connection profile, control gains/setpoints, RMU-40
# UDP target or the safety section itself. Warnings outside these paths
# (location, language, price source, house profile, ...) are sanitized to
# defaults but must NOT force the whole add-on into simulation mode.
_SAFETY_RELEVANT_LOAD_PATH_PREFIXES: Tuple[str, ...] = (
    "safety.",
    "pump_profile.",
    "entities.",
    "rmu40.",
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
    if "rmu40" in text or "safety" in text or "Corrupt JSON" in text:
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
    harmless cleanup as safety-relevant (RMU-40 keys stay
    safety-relevant, matching the existing rmu40 rule).
    """
    warnings: List[str] = []
    entities = config.get("entities")
    if not isinstance(entities, dict):
        return warnings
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


def _is_cleanup_warning(text: str) -> bool:
    """True for warnings produced by _clear_stale_entity_mappings (v1.9.11).

    Those are the only load warnings starting with "Rensad ".
    """
    return isinstance(text, str) and text.startswith("Rensad ")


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

    rmu_host = str(sanitized.get("rmu40", {}).get("nibegw_host") or "").strip()
    if rmu_host and not _is_valid_host(rmu_host):
        sanitized["rmu40"]["nibegw_host"] = ""
        warnings.append(f"Invalid rmu40.nibegw_host {rmu_host!r} — cleared")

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


class ConfigStore:
    """Thread-safe JSON configuration store."""

    def __init__(self, data_dir: str | None = None) -> None:
        default_dir = "/data" if os.path.isdir("/data") and os.access("/data", os.W_OK) else "/tmp/nibepilot_demo"
        base_dir = Path(data_dir or os.environ.get("NIBEPILOT_DATA_DIR", default_dir))
        base_dir.mkdir(parents=True, exist_ok=True)
        self.path = base_dir / "config.json"
        self.corrupt_backup_path: Optional[str] = None
        self.load_warnings: List[str] = []
        self._lock = threading.RLock()
        self._config = self._load()

    def _backup_corrupt_file(self) -> None:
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
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    raise ValueError("config.json root must be a JSON object")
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
                # v1.9.11: _sanitize_loaded_config only runs on the
                # exception path below, so clear stale mappings here too
                # -- otherwise a stored grid-CO2 / disabled-function
                # mapping would survive every normal restart.
                cleanup_warnings = _clear_stale_entity_mappings(loaded)
                self.load_warnings = cleanup_warnings
                # v1.9.12: persist the cleaned config, otherwise the
                # stale values are read from disk again at the next
                # start and the warnings recur forever.
                if cleanup_warnings:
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
                # v1.9.12: persist when the cleanup removed something on
                # this path too, so the warnings do not recur.
                if any(_is_cleanup_warning(w) for w in warnings):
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
            return copy.deepcopy(self._config)

    def reset(self) -> Dict[str, Any]:
        with self._lock:
            self._config = copy.deepcopy(DEFAULT_CONFIG)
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
        to_write = self._config if config is None else config
        tmp_path = self.path.with_suffix(".tmp")
        tmp_path.write_text(
            json.dumps(to_write, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        tmp_path.replace(self.path)
