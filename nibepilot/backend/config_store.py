"""Configuration schema and persistent storage for NibePilot."""

from __future__ import annotations

import copy
import json
import os
import threading
from pathlib import Path
from typing import Any, Dict, Optional

from backend.pump_models import get_model_spec, infer_model_id, infer_pump_series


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
    return cfg


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    result = copy.deepcopy(base)
    for key, val in (override or {}).items():
        if isinstance(val, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], val)
        else:
            result[key] = copy.deepcopy(val)
    return result


class ConfigStore:
    """Thread-safe JSON configuration store."""

    def __init__(self, data_dir: str | None = None) -> None:
        default_dir = "/data" if os.path.isdir("/data") and os.access("/data", os.W_OK) else "/tmp/nibepilot_demo"
        base_dir = Path(data_dir or os.environ.get("NIBEPILOT_DATA_DIR", default_dir))
        base_dir.mkdir(parents=True, exist_ok=True)
        self.path = base_dir / "config.json"
        self._lock = threading.RLock()
        self._config = self._load()

    def _load(self) -> Dict[str, Any]:
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                return _normalize_pump_profile(_deep_merge(DEFAULT_CONFIG, raw), raw_override=raw)
            except Exception:
                return copy.deepcopy(DEFAULT_CONFIG)
        return copy.deepcopy(DEFAULT_CONFIG)

    def get(self) -> Dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._config)

    def update(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            self._config = _normalize_pump_profile(
                enforce_parent_child_toggles(_deep_merge(self._config, patch))
            )
            self._save_locked()
            return copy.deepcopy(self._config)

    def reset(self) -> Dict[str, Any]:
        with self._lock:
            self._config = copy.deepcopy(DEFAULT_CONFIG)
            self._save_locked()
            return copy.deepcopy(self._config)

    def _save_locked(self) -> None:
        tmp_path = self.path.with_suffix(".tmp")
        tmp_path.write_text(
            json.dumps(self._config, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        tmp_path.replace(self.path)
