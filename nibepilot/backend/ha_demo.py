"""Built-in demo simulator used when no Home Assistant token is present (split from ha_client in v1.9.22)."""

from __future__ import annotations

import math
import time
from typing import Any, Dict, List



class DemoMixin:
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
            "dm_diff_start_additive": 700.0,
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
            ("number.nibe_dm_diff_start_add_48072", "Startdifferens tillsats GM (48072)", "700", "GM"),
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
