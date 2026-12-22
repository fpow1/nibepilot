"""Central catalog of supported Nibe heat pump models and F/S-series register hints."""

from __future__ import annotations

import copy
import re
from typing import Any, Dict, List, Optional


PUMP_MODELS: List[Dict[str, Any]] = [
    # --- Bergvärme F-serie ---
    {
        "id": "f1245",
        "name": "Nibe F1245",
        "group": "ground_f",
        "series": "f_series",
        "pump_type": "ground",
        "compressor_type": "on_off",
        "integrated_hw": True,
        "has_ventilation": False,
        "supports_rmu40": True,
        "default_connection": "nibegw",
        "typical_compressor_kw": 1.8,
        "recommended_heater_drop_block": False,
        "recommended_balance_temp_c": None,
        "dual_compressor": False,
    },
    {
        "id": "f1145",
        "name": "Nibe F1145",
        "group": "ground_f",
        "series": "f_series",
        "pump_type": "ground",
        "compressor_type": "on_off",
        "integrated_hw": False,
        "has_ventilation": False,
        "supports_rmu40": True,
        "default_connection": "nibegw",
        "typical_compressor_kw": 2.0,
        "recommended_heater_drop_block": False,
        "recommended_balance_temp_c": None,
        "dual_compressor": False,
    },
    {
        "id": "f1255",
        "name": "Nibe F1255",
        "group": "ground_f",
        "series": "f_series",
        "pump_type": "ground",
        "compressor_type": "inverter",
        "integrated_hw": True,
        "has_ventilation": False,
        "supports_rmu40": True,
        "default_connection": "nibegw",
        "typical_compressor_kw": 2.2,
        "recommended_heater_drop_block": False,
        "recommended_balance_temp_c": None,
        "dual_compressor": False,
    },
    {
        "id": "f1155",
        "name": "Nibe F1155",
        "group": "ground_f",
        "series": "f_series",
        "pump_type": "ground",
        "compressor_type": "inverter",
        "integrated_hw": False,
        "has_ventilation": False,
        "supports_rmu40": True,
        "default_connection": "nibegw",
        "typical_compressor_kw": 2.2,
        "recommended_heater_drop_block": False,
        "recommended_balance_temp_c": None,
        "dual_compressor": False,
    },
    {
        "id": "f1345",
        "name": "Nibe F1345",
        "group": "ground_f",
        "series": "f_series",
        "pump_type": "ground",
        "compressor_type": "on_off",
        "integrated_hw": False,
        "has_ventilation": False,
        "supports_rmu40": True,
        "default_connection": "nibegw",
        "typical_compressor_kw": 5.0,
        "recommended_heater_drop_block": False,
        "recommended_balance_temp_c": None,
        "dual_compressor": True,
    },
    {
        "id": "f1355",
        "name": "Nibe F1355",
        "group": "ground_f",
        "series": "f_series",
        "pump_type": "ground",
        "compressor_type": "inverter",
        "integrated_hw": False,
        "has_ventilation": False,
        "supports_rmu40": True,
        "default_connection": "nibegw",
        "typical_compressor_kw": 5.0,
        "recommended_heater_drop_block": False,
        "recommended_balance_temp_c": None,
        "dual_compressor": True,
    },
    # --- Bergvärme S-serie ---
    {
        "id": "s1255",
        "name": "Nibe S1255",
        "group": "ground_s",
        "series": "s_series",
        "pump_type": "ground",
        "compressor_type": "inverter",
        "integrated_hw": True,
        "has_ventilation": False,
        "supports_rmu40": False,
        "default_connection": "modbus_tcp",
        "typical_compressor_kw": 2.2,
        "recommended_heater_drop_block": False,
        "recommended_balance_temp_c": None,
        "dual_compressor": False,
    },
    {
        "id": "s1155",
        "name": "Nibe S1155",
        "group": "ground_s",
        "series": "s_series",
        "pump_type": "ground",
        "compressor_type": "inverter",
        "integrated_hw": False,
        "has_ventilation": False,
        "supports_rmu40": False,
        "default_connection": "modbus_tcp",
        "typical_compressor_kw": 2.2,
        "recommended_heater_drop_block": False,
        "recommended_balance_temp_c": None,
        "dual_compressor": False,
    },
    {
        "id": "s1256",
        "name": "Nibe S1256",
        "group": "ground_s",
        "series": "s_series",
        "pump_type": "ground",
        "compressor_type": "inverter",
        "integrated_hw": True,
        "has_ventilation": False,
        "supports_rmu40": False,
        "default_connection": "modbus_tcp",
        "typical_compressor_kw": 2.2,
        "recommended_heater_drop_block": False,
        "recommended_balance_temp_c": None,
        "dual_compressor": False,
    },
    {
        "id": "s1156",
        "name": "Nibe S1156",
        "group": "ground_s",
        "series": "s_series",
        "pump_type": "ground",
        "compressor_type": "inverter",
        "integrated_hw": False,
        "has_ventilation": False,
        "supports_rmu40": False,
        "default_connection": "modbus_tcp",
        "typical_compressor_kw": 2.2,
        "recommended_heater_drop_block": False,
        "recommended_balance_temp_c": None,
        "dual_compressor": False,
    },
    # --- Frånluft F- & S-serie ---
    {
        "id": "f370",
        "name": "Nibe F370",
        "group": "exhaust",
        "series": "f_series",
        "pump_type": "exhaust",
        "compressor_type": "on_off",
        "integrated_hw": True,
        "has_ventilation": True,
        "supports_rmu40": True,
        "default_connection": "nibegw",
        "typical_compressor_kw": 0.6,
        "recommended_heater_drop_block": True,
        "recommended_balance_temp_c": 0.0,
        "dual_compressor": False,
    },
    {
        "id": "f470",
        "name": "Nibe F470",
        "group": "exhaust",
        "series": "f_series",
        "pump_type": "exhaust",
        "compressor_type": "on_off",
        "integrated_hw": True,
        "has_ventilation": True,
        "supports_rmu40": True,
        "default_connection": "nibegw",
        "typical_compressor_kw": 0.7,
        "recommended_heater_drop_block": True,
        "recommended_balance_temp_c": 0.0,
        "dual_compressor": False,
    },
    {
        "id": "f730",
        "name": "Nibe F730",
        "group": "exhaust",
        "series": "f_series",
        "pump_type": "exhaust",
        "compressor_type": "inverter",
        "integrated_hw": True,
        "has_ventilation": True,
        "supports_rmu40": True,
        "default_connection": "nibegw",
        "typical_compressor_kw": 1.5,
        "recommended_heater_drop_block": True,
        "recommended_balance_temp_c": -5.0,
        "dual_compressor": False,
    },
    {
        "id": "f750",
        "name": "Nibe F750",
        "group": "exhaust",
        "series": "f_series",
        "pump_type": "exhaust",
        "compressor_type": "inverter",
        "integrated_hw": True,
        "has_ventilation": True,
        "supports_rmu40": True,
        "default_connection": "nibegw",
        "typical_compressor_kw": 1.5,
        "recommended_heater_drop_block": True,
        "recommended_balance_temp_c": -5.0,
        "dual_compressor": False,
    },
    {
        "id": "s735",
        "name": "Nibe S735",
        "group": "exhaust",
        "series": "s_series",
        "pump_type": "exhaust",
        "compressor_type": "inverter",
        "integrated_hw": True,
        "has_ventilation": True,
        "supports_rmu40": False,
        "default_connection": "modbus_tcp",
        "typical_compressor_kw": 1.5,
        "recommended_heater_drop_block": True,
        "recommended_balance_temp_c": -5.0,
        "dual_compressor": False,
    },
    # --- Luft / Vatten F- & S-serie ---
    {
        "id": "f2040_vvm",
        "name": "Nibe F2040 + VVM 310/320/325/500",
        "group": "air_water",
        "series": "f_series",
        "pump_type": "air_water",
        "compressor_type": "inverter",
        "integrated_hw": True,
        "has_ventilation": False,
        "supports_rmu40": True,
        "default_connection": "nibegw",
        "typical_compressor_kw": 2.5,
        "recommended_heater_drop_block": True,
        "recommended_balance_temp_c": -10.0,
        "dual_compressor": False,
    },
    {
        "id": "f2050_vvm",
        "name": "Nibe F2050 + VVM 310/320/325/500",
        "group": "air_water",
        "series": "f_series",
        "pump_type": "air_water",
        "compressor_type": "inverter",
        "integrated_hw": True,
        "has_ventilation": False,
        "supports_rmu40": True,
        "default_connection": "nibegw",
        "typical_compressor_kw": 2.4,
        "recommended_heater_drop_block": True,
        "recommended_balance_temp_c": -10.0,
        "dual_compressor": False,
    },
    {
        "id": "f2120_vvm",
        "name": "Nibe F2120 + VVM 310/320/325/500",
        "group": "air_water",
        "series": "f_series",
        "pump_type": "air_water",
        "compressor_type": "inverter",
        "integrated_hw": True,
        "has_ventilation": False,
        "supports_rmu40": True,
        "default_connection": "nibegw",
        "typical_compressor_kw": 2.8,
        "recommended_heater_drop_block": True,
        "recommended_balance_temp_c": -12.0,
        "dual_compressor": False,
    },
    {
        "id": "f_smo",
        "name": "Nibe SMO 20/40 (+ F2040/F2050/F2120)",
        "group": "air_water",
        "series": "f_series",
        "pump_type": "air_water",
        "compressor_type": "inverter",
        "integrated_hw": False,
        "has_ventilation": False,
        "supports_rmu40": True,
        "default_connection": "nibegw",
        "typical_compressor_kw": 2.8,
        "recommended_heater_drop_block": True,
        "recommended_balance_temp_c": -12.0,
        "dual_compressor": False,
    },
    {
        "id": "f2050_vvm_s",
        "name": "Nibe F2050 + VVM S320/S325/S500",
        "group": "air_water",
        "series": "s_series",
        "pump_type": "air_water",
        "compressor_type": "inverter",
        "integrated_hw": True,
        "has_ventilation": False,
        "supports_rmu40": False,
        "default_connection": "modbus_tcp",
        "typical_compressor_kw": 2.4,
        "recommended_heater_drop_block": True,
        "recommended_balance_temp_c": -10.0,
        "dual_compressor": False,
    },
    {
        "id": "s2125_vvm_s",
        "name": "Nibe S2125 + VVM S320/S325/S500",
        "group": "air_water",
        "series": "s_series",
        "pump_type": "air_water",
        "compressor_type": "inverter",
        "integrated_hw": True,
        "has_ventilation": False,
        "supports_rmu40": False,
        "default_connection": "modbus_tcp",
        "typical_compressor_kw": 2.8,
        "recommended_heater_drop_block": True,
        "recommended_balance_temp_c": -12.0,
        "dual_compressor": False,
    },
    {
        "id": "smo_s40",
        "name": "Nibe SMO S40 (+ S2125/F2120/F2050)",
        "group": "air_water",
        "series": "s_series",
        "pump_type": "air_water",
        "compressor_type": "inverter",
        "integrated_hw": False,
        "has_ventilation": False,
        "supports_rmu40": False,
        "default_connection": "modbus_tcp",
        "typical_compressor_kw": 2.8,
        "recommended_heater_drop_block": True,
        "recommended_balance_temp_c": -12.0,
        "dual_compressor": False,
    },
    # --- Custom fallback ---
    {
        "id": "custom",
        "name": "Annan / Anpassad Nibe-modell",
        "group": "custom",
        "series": "auto",
        "pump_type": "ground",
        "compressor_type": "inverter",
        "integrated_hw": True,
        "has_ventilation": False,
        "supports_rmu40": True,
        "default_connection": "auto",
        "typical_compressor_kw": 2.0,
        "recommended_heater_drop_block": False,
        "recommended_balance_temp_c": None,
        "dual_compressor": False,
    },
]

_MODEL_BY_ID: Dict[str, Dict[str, Any]] = {m["id"]: m for m in PUMP_MODELS}


_NIBEGW_HINTS: Dict[str, str] = {
    "outdoor_temp": "40004",
    "supply_temp_s1": "40008",
    "return_temp": "40012",
    "calc_supply_s1": "43009",
    "supply_temp_s2": "40007",
    "calc_supply_s2": "43008",
    "supply_temp_s3": "40006",
    "calc_supply_s3": "43007",
    "supply_temp_s4": "40005",
    "calc_supply_s4": "43006",
    "brine_in": "40015",
    "brine_out": "40016",
    "exhaust_temp": "40025",
    "extract_temp": "40026",
    "evaporator_temp": "40020",
    "hotwater_top": "40013",
    "hotwater_charging": "40014",
    "degree_minutes": "43005",
    "degree_minutes_write": "43005",
    "dm_start_heating": "47206",
    "dm_diff_start_additive": "48072",
    "supply_pump_speed": "43437",
    "brine_pump_speed": "43439",
    "compressor_state": "43427",
    "compressor_freq": "43136",
    "heater_power": "43084",
    "priority_mode": "43086",
    "alarm_number": "45001",
    "curve_offset_s1": "47011",
    "curve_offset_s2": "47010",
    "curve_offset_s3": "47009",
    "curve_offset_s4": "47008",
    "heat_curve_write_s1": "47007",
    "heat_curve_write_s2": "47006",
    "heat_curve_write_s3": "47005",
    "heat_curve_write_s4": "47004",
    "stop_heating_write": "47375",
    "stop_additive_write": "47376",
    "min_supply_s1_write": "47015",
    "max_supply_s1_write": "47019",
    "allow_heating_switch": "47371",
    "pump_operating_mode": "47137",
    "compressor_starts_total": "43416",
    "compressor_hours_total": "43420",
    "compressor_hours_hw": "43424",
    "hot_gas_temp": "40018 BT14",
    "suction_gas_temp": "40022 BT17",
    "condenser_out_temp": "40017 BT12",
    "hotwater_demand_mode": "47041",
    "hotwater_temp_lux": "48132",
    "hotwater_period": "47134",
    "hw_stop_eco": "47049",
    "hw_stop_normal": "47048",
    "hw_stop_lux": "47047",
    "fan_speed_mode": "47260",
    "rmu40_sensor_s1": "10060",
    "rmu40_sensor_s2": "10160",
    "rmu40_sensor_s3": "10260",
    "rmu40_sensor_s4": "10360",
    "room_sensor_use_s1": "47394",
    "room_sensor_use_s2": "47393",
    "room_sensor_use_s3": "47392",
    "room_sensor_use_s4": "47391",
    "room_sensor_factor_s1": "47402",
    "room_sensor_factor_s2": "47401",
    "room_sensor_factor_s3": "47400",
    "room_sensor_factor_s4": "47399",
}

_MODBUS_TCP_HINTS: Dict[str, str] = {
    "outdoor_temp": "30001 / 30002 / BT1",
    "supply_temp_s1": "30005 / 30006 / BT2",
    "return_temp": "30007 / 30008 / BT3",
    "calc_supply_s1": "S-serie / BT2 ber.",
    "brine_in": "30010 / 30011 / BT10",
    "brine_out": "30011 / 30012 / BT11",
    "exhaust_temp": "30020 / BT20",
    "extract_temp": "30021 / BT21",
    "evaporator_temp": "BT16 / S-serie",
    "hotwater_top": "30008 / 30009 / BT7",
    "hotwater_charging": "30009 / 30010 / BT6",
    "degree_minutes": "DM/GM (modellberoende: 40012 / 40018 / 40940)",
    "degree_minutes_write": "DM/GM skrivbar (modellberoende)",
    "dm_start_heating": "GM start (valfri, overifierat Modbus TCP-reg.)",
    "dm_diff_start_additive": "Startdiff tillsats GM (overifierat S-reg.)",
    "supply_pump_speed": "GP1 %",
    "brine_pump_speed": "GP2 %",
    "compressor_freq": "Hz / Modbus TCP",
    "heater_power": "Elpatron kW",
    "priority_mode": "31029",
    "alarm_number": "31976 / 1975",
    "curve_offset_s1": "40030 / 40031",
    "heat_curve_write_s1": "40026 / 40027",
    "stop_heating_write": "Stopp värme",
    "min_supply_s1_write": "40035 Min supply S1",
    "max_supply_s1_write": "40039 Max supply S1",
    "stop_additive_write": "Stopp tillsats",
    "allow_heating_switch": "Tillåt värme",
    "hotwater_demand_mode": "40056 / 40057",
    "hotwater_temp_lux": "40698 / More hot water",
    "hw_stop_eco": "VV stopp Liten (overifierat reg.)",
    "hw_stop_normal": "VV stopp Medel (overifierat reg.)",
    "hw_stop_lux": "VV stopp Stor (overifierat reg.)",
    "fan_speed_mode": "Fläkt / GQ2 (overifierat reg.)",
}

_MYUPLINK_HINTS: Dict[str, str] = {
    "outdoor_temp": "Current outd temp (BT1)",
    "supply_temp_s1": "Supply line (BT2)",
    "return_temp": "Return temp (BT3)",
    "calc_supply_s1": "Calculated supply climate system 1",
    "brine_in": "Brine in (BT10)",
    "brine_out": "Brine out (BT11)",
    "exhaust_temp": "Exhaust air (BT20)",
    "extract_temp": "Extract air (BT21)",
    "evaporator_temp": "Evaporator (BT16)",
    "hotwater_top": "Hot water top (BT7)",
    "hotwater_charging": "Hot water charging (BT6)",
    "degree_minutes": "Degree minutes (sensor)",
    "degree_minutes_write": "current value (DM, number)",
    "dm_start_heating": "Start compressor DM (valfri)",
    "dm_diff_start_additive": "DM diff start add. (valfri)",
    "supply_pump_speed": "GP1 %",
    "brine_pump_speed": "GP2 %",
    "compressor_state": "Status compressor",
    "compressor_freq": "Compressor frequency (Hz)",
    "heater_power": "Int. add. heat (kW)",
    "priority_mode": "Priority / Operating mode",
    "alarm_number": "binary_sensor.*_alarm",
    "curve_offset_s1": "Heating offset climate system 1",
    "curve_offset_s2": "Heating offset climate system 2",
    "heat_curve_write_s1": "Heating curve",
    "stop_heating_write": "Stop heating",
    "min_supply_s1_write": "Min supply climate system 1",
    "max_supply_s1_write": "Max supply climate system 1",
    "stop_additive_write": "Stop additional heat",
    "allow_heating_switch": "Allow heating",
    "hotwater_demand_mode": "Comfort mode",
    "hotwater_temp_lux": "More hot water / Temp lux",
    "hw_stop_eco": "Stop temp Economy",
    "hw_stop_normal": "Stop temp Normal",
    "hw_stop_lux": "Stop temp Luxury",
    "fan_speed_mode": "Fan speed / Ventilation",
}

REGISTER_HINTS: Dict[str, Dict[str, str]] = {
    "nibegw": dict(_NIBEGW_HINTS),
    "modbus_tcp": dict(_MODBUS_TCP_HINTS),
    "myuplink": dict(_MYUPLINK_HINTS),
    "f_series": dict(_NIBEGW_HINTS),
    "s_series": dict(_MODBUS_TCP_HINTS),
}

_MODBUS_TCP_UNVERIFIED = [
    "degree_minutes",
    "degree_minutes_write",
    "dm_start_heating",
    "dm_diff_start_additive",
    "calc_supply_s1",
    "evaporator_temp",
    "compressor_freq",
    "supply_pump_speed",
    "brine_pump_speed",
    "heater_power",
    "stop_heating_write",
    "stop_additive_write",
    "hotwater_period",
    "hw_stop_eco",
    "hw_stop_normal",
    "hw_stop_lux",
    "fan_speed_mode",
    "allow_heating_switch",
]

UNVERIFIED_REGISTER_HINTS: Dict[str, List[str]] = {
    "nibegw": [
        "brine_in_2",
        "brine_out_2",
    ],
    "modbus_tcp": list(_MODBUS_TCP_UNVERIFIED),
    "myuplink": [
        "hotwater_period",
        "rmu40_sensor_s1",
        "rmu40_sensor_s2",
        "rmu40_sensor_s3",
        "rmu40_sensor_s4",
    ],
    "s_series": list(_MODBUS_TCP_UNVERIFIED),
    "f_series": [
        "brine_in_2",
        "brine_out_2",
    ],
}


# Ordered longest/most-specific patterns first to prevent e.g. "smo s40" matching "smo"
# or "vvm s320" matching generic F-series "vvm".
_INFER_PATTERNS: List[tuple[re.Pattern[str], str]] = [
    (re.compile(r"smo\s*[-_]?\s*s\s*40", re.IGNORECASE), "smo_s40"),
    (
        re.compile(
            r"(?:f\s*2050.*(?:vvm\s*[-_]?\s*s|(?<![a-z0-9])s\s*(?:320|325|500)(?![0-9]))"
            r"|(?:vvm\s*[-_]?\s*s|(?<![a-z0-9])s\s*(?:320|325|500)(?![0-9])).*f\s*2050)",
            re.IGNORECASE,
        ),
        "f2050_vvm_s",
    ),
    (
        re.compile(
            r"(?:f\s*2050.*(?<![a-z0-9])vvm(?:\s*[-_]?\s*(?:310|320|325|500))?(?!\s*[-_]?\s*s)(?![a-z0-9])"
            r"|(?<![a-z0-9])vvm(?:\s*[-_]?\s*(?:310|320|325|500))?(?!\s*[-_]?\s*s)(?![a-z0-9]).*f\s*2050)",
            re.IGNORECASE,
        ),
        "f2050_vvm",
    ),
    (re.compile(r"(?<![a-z0-9])s\s*2125(?![0-9])", re.IGNORECASE), "s2125_vvm_s"),
    (re.compile(r"vvm\s*[-_]?\s*s\s*(?:320|325|500)?(?![0-9])", re.IGNORECASE), "s2125_vvm_s"),
    (re.compile(r"(?<![a-z0-9])s\s*1256(?![0-9])", re.IGNORECASE), "s1256"),
    (re.compile(r"(?<![a-z0-9])s\s*1156(?![0-9])", re.IGNORECASE), "s1156"),
    (re.compile(r"(?<![a-z0-9])s\s*1255(?![0-9])", re.IGNORECASE), "s1255"),
    (re.compile(r"(?<![a-z0-9])s\s*1155(?![0-9])", re.IGNORECASE), "s1155"),
    (re.compile(r"(?<![a-z0-9])s\s*735(?![0-9])", re.IGNORECASE), "s735"),
    (re.compile(r"(?<![a-z0-9])f\s*1355(?![0-9])", re.IGNORECASE), "f1355"),
    (re.compile(r"(?<![a-z0-9])f\s*1345(?![0-9])", re.IGNORECASE), "f1345"),
    (re.compile(r"(?<![a-z0-9])f\s*1255(?![0-9])", re.IGNORECASE), "f1255"),
    (re.compile(r"(?<![a-z0-9])f\s*1155(?![0-9])", re.IGNORECASE), "f1155"),
    (re.compile(r"(?<![a-z0-9])f\s*1245(?![0-9])", re.IGNORECASE), "f1245"),
    (re.compile(r"(?<![a-z0-9])f\s*1145(?![0-9])", re.IGNORECASE), "f1145"),
    (re.compile(r"(?<![a-z0-9])f\s*750(?![0-9])", re.IGNORECASE), "f750"),
    (re.compile(r"(?<![a-z0-9])f\s*730(?![0-9])", re.IGNORECASE), "f730"),
    (re.compile(r"(?<![a-z0-9])f\s*470(?![0-9])", re.IGNORECASE), "f470"),
    (re.compile(r"(?<![a-z0-9])f\s*370(?![0-9])", re.IGNORECASE), "f370"),
    (re.compile(r"(?<![a-z0-9])f\s*2120(?![0-9])", re.IGNORECASE), "f2120_vvm"),
    (re.compile(r"(?<![a-z0-9])f\s*2040(?![0-9])", re.IGNORECASE), "f2040_vvm"),
    (re.compile(r"(?<![a-z0-9])smo(?:\s*[-_]?\s*(?:20|40))?(?![a-z0-9])", re.IGNORECASE), "f_smo"),
    (re.compile(r"(?<![a-z0-9])vvm(?:\s*[-_]?\s*(?:310|320|325|500))?(?![a-z0-9])", re.IGNORECASE), "f2120_vvm"),
]


def get_model_spec(model_id: str) -> Optional[Dict[str, Any]]:
    key = str(model_id or "").strip().lower()
    spec = _MODEL_BY_ID.get(key)
    return copy.deepcopy(spec) if spec else None


def infer_model_id(
    model_name: str = "",
    pump_type: str = "",
    compressor_type: str = "",
) -> str:
    txt = str(model_name or "").strip()
    if txt:
        low = txt.lower()
        if low in _MODEL_BY_ID:
            return low
        for pat, mid in _INFER_PATTERNS:
            if pat.search(txt):
                return mid
    return "custom"


def infer_pump_series(model_id: str = "", model_name: str = "") -> str:
    mid = str(model_id or "").strip().lower()
    if mid and mid != "custom":
        spec = _MODEL_BY_ID.get(mid)
        if spec:
            return str(spec.get("series") or "auto")
    inferred = infer_model_id(model_name=model_name)
    if inferred != "custom":
        spec = _MODEL_BY_ID.get(inferred)
        if spec:
            return str(spec.get("series") or "auto")
    low = str(model_name or "").lower()
    if re.search(r"(?<![a-z0-9])s\s*(?:320|325|500|735|1155|1156|1255|1256|2125|40)(?![0-9])|smo\s*s\s*40|vvm\s*s", low):
        return "s_series"
    if re.search(r"(?<![a-z0-9])f\s*(?:370|470|730|750|1145|1155|1245|1255|1345|1355|2040|2120)(?![0-9])", low):
        return "f_series"
    return "auto"


def model_supports_rmu40(profile: Dict[str, Any]) -> bool:
    """Return True only when the pump model/series & connection support NibeGW/F-series RMU-40."""
    prof = profile or {}
    conn_type = str(prof.get("connection_type") or "").strip().lower()
    if conn_type != "nibegw":
        return False
    mid = str(prof.get("model_id") or "").strip().lower()
    spec = _MODEL_BY_ID.get(mid)
    if spec and mid != "custom":
        if not bool(spec.get("supports_rmu40", False)):
            return False
    eff_series = str(prof.get("pump_series") or "auto").strip().lower()
    if eff_series == "auto" or (spec and mid != "custom"):
        eff_series = infer_pump_series(model_id=mid, model_name=str(prof.get("model_name") or ""))
    if eff_series != "f_series":
        return False
    return True


# ----------------------------------------------------------------------
# What each pump can measure itself (v1.9.13) — E4 investigation
# ----------------------------------------------------------------------
# Design principle: gating, warnings and available functions follow what
# the PUMP itself can do — never an external meter. External meters are
# purely additive: when mapped values exist the function activates and
# shows; when they do not exist the function is silently off, with no
# warning and no requirement text. Only the pump's own measurements may
# warn when unmapped.
#
# Verified per model/connection (live HA on F1245 + NibeGW; everything
# S-series/myUplink is mock-tested only):
# - F1245 (and F-series generally, NibeGW): aux-heater power YES —
#   register 43084 (heater_power, kW, verified in entity_specs). Own
#   electrical-consumption measurement NO — the F-series has no
#   electrical input-power/energy register in the NibeGW map; registers
#   44300/44308 and 43230 are DELIVERED HEAT (thermal kWh), not
#   electrical input, so they must never be used as consumption.
# - S-series (Modbus TCP / myUplink): NO verified own-consumption
#   measurement in NibePilot. Candidates found in third-party register
#   lists (NOT Nibe-official docs, NOT verified against a live HA
#   entity list): S-series register 2166 "instantaneous used power"
#   (u32, /10 W) and energy registers 1575-1585 (u32, /10 kWh, most
#   likely delivered heat, not electrical input). myUplink parameter
#   names for these are unverified.
# - Compressor starts / run hours as own entities: NOT implemented
#   (E4). Candidates: F-series 43416 (starts, s32), 43420 (run hours,
#   s32, h), 43081 (total add-heat run time, h), 43091 (add-heat state);
#   S-series 1083 (starts), 1087 (run hours), 1029 (add-heat steps).
#   Still missing for verification: (1) Nibe's official Modbus docs
#   (M12676EN S-series / MODBUS 40 F-series) confirming semantics and
#   units — the above comes from third-party summaries (openHAB binding
#   docs, ModbusCloud/ModbusManager guides) and Nibe's own S-series PDF
#   index only; (2) real HA entity lists per model/connection showing
#   these registers actually exposed (NibeGW telegrams must enable them
#   in ModbusManager; myUplink parameter names unknown); (3) whether
#   43230/44300/1575-1585 are thermal or electrical. Do NOT add a model
#   to SELF_MEASURING_CONSUMPTION_MODELS or a new entity spec until
#   (1)+(2) are confirmed on live hardware.
SELF_MEASURING_CONSUMPTION_MODELS: frozenset = frozenset({
    # Intentionally empty (v1.9.13): no pump model has a VERIFIED
    # built-in electrical-consumption measurement in NibePilot yet.
    # F1245 = False (no such register). S-series candidates (2166)
    # are unverified — see the E4 note above.
})


def pump_self_measures_consumption(config: Optional[Dict[str, Any]]) -> bool:
    """True only when the configured pump model verifiably measures its
    own electrical consumption (no external meter needed).

    The frontend warns about a missing pump-consumption value ONLY when
    this is True AND the value is unmapped/missing. When False (e.g.
    F1245, which has no such measurement) the consumption section is
    simply hidden silently — a missing external meter is normal, never
    a warning or a requirement.
    """
    prof = (config or {}).get("pump_profile") or {}
    mid = str(prof.get("model_id") or "").strip().lower()
    return mid in SELF_MEASURING_CONSUMPTION_MODELS


# ----------------------------------------------------------------------
# COP — produced heat / electrical input (v1.9.13 investigation)
# ----------------------------------------------------------------------
# COP = produced heat (kWh) / pump electrical input (kWh). There is no
# direct COP register on F- or S-series; it must be computed from a
# heat-delivered counter and an electrical-input measurement.
#
# What third-party register maps say (NOT Nibe-official docs read
# directly here, NOT verified against a live HA entity list):
# - F-series (NibeGW / MODBUS 40): 44300 "Accumulated Energy Heat Cpr
#   and Add" (u32, /10 kWh), 44308 "Heat Cpr" (comp only); also 44302
#   cooling, 44304 pool, 44306 hot water. Listed as channels for F1x45
#   (incl. F1245) in the openHAB Nibe Heatpump binding and confirmed in
#   the ModbusCloud MODBUS 40 guide (44300/44308). Electrical input has
#   NO F-series register — the COP denominator must come from the
#   mapped pump power sensor. The heat registers are cumulative
#   counters, so a window COP needs delta computation — only meaningful
#   once a verified mapped entity exists.
# - S-series (Modbus TCP): 1577 (heat comp+aux), 1585 (comp only),
#   u32 /10 kWh, per ModbusCloud; HA community users confirm 1585 as
#   "total energy leaving the pump". The HA Nibe integration also
#   exposes per-hour in/out energy sensors for some models (e.g.
#   heating_compressor_only_31586 / heating_including_int_add_heat_31578
#   as out-energy). Register 2166 "Instantaneous used power" (W) is
#   cited as Nibe's official M12676EN doc, but users report it missing
#   on some models (S320 export lacks it; added by firmware ~2.14.8 on
#   S1255) — availability varies by model/firmware. myUplink parameter
#   names for all of these are unverified.
#
# Still missing for verification (same bar as E4): (1) Nibe's official
# Modbus docs (M12676EN S-series / MODBUS 40 F-series) read directly,
# confirming semantics, units and scaling; (2) a real HA entity list
# per model/connection showing the heat registers actually exposed
# (NibeGW telegrams hold max 20 registers, configured in ModbusManager
# — 44300/44308 are NOT in the default telegram; for S-series the
# registers present vary by model/firmware); (3) myUplink parameter
# names for the heat/energy values. Until (1)+(2) are confirmed on live
# hardware, NO model is added to COP_HEAT_MODELS and cop_available is
# False everywhere: COP is simply hidden silently, with no warning.
# Display only in 1.9.13 — no control-logic change.
COP_HEAT_MODELS: frozenset = frozenset({
    # Intentionally empty (v1.9.13): no model has a VERIFIED produced-
    # heat entity in NibePilot yet. See the investigation note above.
})


def cop_available(config: Optional[Dict[str, Any]]) -> bool:
    """True only when the configured pump verifiably reports produced
    heat AND its electrical input is available (mapped pump power
    sensor, or the pump's own measurement). False everywhere in
    1.9.13 — see COP_HEAT_MODELS — so the frontend hides COP silently.
    """
    prof = (config or {}).get("pump_profile") or {}
    mid = str(prof.get("model_id") or "").strip().lower()
    if mid not in COP_HEAT_MODELS:
        return False
    ent = (config or {}).get("entities") or {}
    elec_ok = bool(str(ent.get("pump_power_sensor") or "").strip()
                   or str(ent.get("pump_power_sensor_2") or "").strip())
    return elec_ok


# v1.9.38 (#61): NibeGW registers that differ per model. F730/F750 run GP1
# (charge pump) on 43181 "Chargepump speed"; 43437 "Supply Pump Speed EP14"
# reads ~1 % there. Confirmed on a live F750; F730 shares the register file.
MODEL_REGISTER_OVERRIDES: Dict[str, Dict[str, str]] = {
    "f730": {"supply_pump_speed": "43181"},
    "f750": {"supply_pump_speed": "43181"},
    "f2050_vvm_s": {"supply_pump_speed": "31637 / 31103"},
    "s2125_vvm_s": {"supply_pump_speed": "31637 / 31103"},
}


def export_catalog_for_client() -> Dict[str, Any]:
    return copy.deepcopy({
        "models": PUMP_MODELS,
        "registers": REGISTER_HINTS,
        "model_registers": MODEL_REGISTER_OVERRIDES,
        "unverified_register_keys": UNVERIFIED_REGISTER_HINTS,
    })
