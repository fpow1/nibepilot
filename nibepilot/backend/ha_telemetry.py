"""Reading pump telemetry from Home Assistant (split from ha_client in v1.9.22)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import math
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from backend.entity_specs import (
    ENTITY_SPECS,
    resolve_mapping_profile,
    validate_entity_candidate,
    validate_entity_for_profile,
    validate_runtime_entity_value,
    validate_write_target,
)
from backend.ha_common import (  # noqa: F401
    NON_ACKABLE_ALARM_CODES,
    _TEMPERATURE_TELEMETRY_KEYS,
    _parse_float,
    logger,
    validate_temperature,
)


def _compressor_text_running(raw: str) -> bool:
    """v1.9.43 (#49): read a compressor status text word by word.

    The old substring test missed myUplink's "Operating" (F370) and also
    took "Inactive" as running (it contains "active"). Words are matched
    from their start, so "Running", "Start-up" and "Operating" count, but
    "Stopping", "Inactive" and "Off" do not.
    """
    words = [w for w in re.split(r"[^a-z0-9åäö]+", str(raw or "").lower()) if w]
    for w in words:
        if w in ("on", "till", "igång"):
            return True
        if w.startswith(("run", "start", "operat", "activ", "kör")):
            return True
    return False

def _entity_freshest_dt(state_item: Optional[Dict[str, Any]]) -> Optional[datetime]:
    if not isinstance(state_item, dict):
        return None
    parsed_dts: List[datetime] = []
    for ts_field in ("last_reported", "last_updated", "last_changed"):
        raw_ts = str(state_item.get(ts_field) or "").strip()
        if not raw_ts:
            continue
        try:
            ts_dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
            if ts_dt.tzinfo is None:
                ts_dt = ts_dt.replace(tzinfo=timezone.utc)
            parsed_dts.append(ts_dt)
        except ValueError:
            continue
    return max(parsed_dts) if parsed_dts else None


# The pump's own BT1 by register: 40004 (F via NibeGW), 30002 (S via Modbus TCP).
_PUMP_OUTDOOR_RE = re.compile(r"(?<![0-9])(40004|30002)(?![0-9])")


def _is_pump_outdoor_entity(eid: str, pump_eids: List[str], device_of: Optional[Dict[str, str]] = None) -> bool:
    """v1.9.38: True only when the outdoor entity is verifiably the heat
    pump's own BT1: its register (40004 / 30002) is in the id, or HA's
    entity registry puts it on the same device (device_id) as a fresh pump
    heartbeat entity. Names, prefixes and models are never enough: without
    a verifiable link there is no exemption and the stale check blocks
    (fail-safe)."""
    if _PUMP_OUTDOOR_RE.search(eid.lower()):
        return True
    devs = device_of or {}
    dev = devs.get(eid)
    if not dev:
        return False
    return any(devs.get(other) == dev for other in pump_eids if other != eid)


ENTITY_DEVICE_REFRESH_SEC = 1800.0
ENTITY_DEVICE_RETRY_SEC = 300.0


_PUMP_HEARTBEAT_KEYS = (
    "supply_temp_s1",
    "return_temp",
    "calc_supply_s1",
    "degree_minutes",
    "hotwater_top",
    "hotwater_charging",
    "brine_in",
    "brine_out",
    "exhaust_temp",
    "extract_temp",
    "evaporator_temp",
    "compressor_freq",
    "supply_pump_speed",
    "brine_pump_speed",
    "heater_power",
    "priority_mode",
)


class TelemetryMixin:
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

    async def _live_last_reported(self, eid: str) -> Optional[datetime]:
        """v1.9.43 (#78): the live ``last_reported`` of one entity.

        ``GET /api/states/<id>`` serialises a cached copy of the state, and
        HA updates ``last_reported`` in place without clearing that cache,
        so an unchanged value keeps its old time there. A template reads the
        State object itself. None when HA cannot answer (then the REST time
        is used as before, so the check never gets weaker than 1.9.42).
        """
        if not re.fullmatch(r"[a-z0-9_]+\.[a-z0-9_]+", eid or ""):
            return None
        tpl = (
            "{% set s = states." + eid + " %}"
            "{{ (s.last_reported.isoformat() if s is not none and s.last_reported is defined else '') | tojson }}"
        )
        try:
            raw = await self._http("POST", "/template", {"template": tpl})
        except Exception as exc:
            logger.debug("Could not read live last_reported for %s: %s", eid, exc)
            return None
        if not isinstance(raw, str) or not raw.strip():
            return None
        try:
            dt_val = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
        if dt_val.tzinfo is None:
            dt_val = dt_val.replace(tzinfo=timezone.utc)
        return dt_val

    async def _entity_device_map(self) -> Dict[str, str]:
        """v1.9.38: entity_id -> device_id from HA's entity registry (read-only
        WebSocket), cached 30 min. On failure the last map is kept (empty at
        first), so an unverifiable outdoor sensor is simply not exempted."""
        now = time.monotonic()
        cached = getattr(self, "_entity_device_ids", None)
        next_at = getattr(self, "_entity_device_next_at", 0.0)
        if cached is not None and now < next_at:
            return cached
        if cached is None:
            cached = {}
        if not getattr(self, "is_connected_to_ha", False):
            self._entity_device_ids = cached
            self._entity_device_next_at = now + ENTITY_DEVICE_RETRY_SEC
            return cached
        try:
            from backend import ha_ws
            entries = await asyncio.to_thread(ha_ws.fetch_entity_registry, self.base_url, self.token, 6.0)
            fresh: Dict[str, str] = {}
            for e in entries or []:
                if isinstance(e, dict) and e.get("entity_id") and e.get("device_id"):
                    fresh[str(e["entity_id"])] = str(e["device_id"])
            self._entity_device_ids = fresh
            self._entity_device_next_at = now + ENTITY_DEVICE_REFRESH_SEC
            return fresh
        except Exception as exc:
            logger.info("Could not read HA entity registry for device links: %s", exc)
            self._entity_device_ids = cached
            self._entity_device_next_at = now + ENTITY_DEVICE_RETRY_SEC
            return cached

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
            "dm_diff_start_additive",
            "compressor_freq",
            "supply_pump_speed",
            "brine_pump_speed",
            "heater_power",
            "curve_offset_s1",
            "curve_offset_s2",
            "curve_offset_s3",
            "curve_offset_s4",
            "indoor_temp_s1",
            "indoor_target_s1",
            "indoor_temp_s2",
            "indoor_temp_s3",
            "indoor_temp_s4",
            "extra_room_1",
            "extra_room_2",
            "co2_sensor",
            "humidity_sensor",
            "compressor_starts_total",
            "compressor_hours_total",
            "compressor_hours_hw",
            "hot_gas_temp",
            "suction_gas_temp",
            "condenser_out_temp",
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
            if k in ("curve_offset_s1", "curve_offset_s2", "curve_offset_s3", "curve_offset_s4"):
                step_key = f"curve_offset_step_s{k[-1]}"
                step_val = (
                    _parse_float((by_id[eid].get("attributes") or {}).get("step"))
                    if eid and eid in by_id
                    else None
                )
                tel[step_key] = (
                    step_val if (step_val is not None and math.isfinite(step_val) and step_val > 0) else None
                )

        # Stale Sensor Watchdog: detect frozen/dead battery sensors via HA `last_reported`
        # (HA 2024.4+ updates `last_reported` even when temperature holds steady; fall back to
        # `last_updated` / `last_changed` for older HA versions or mocked states).
        # Hardwired pump outdoor (BT1) and Nibe room (BT50/RMU) sensors can sit on an exact
        # tenth of a degree overnight without emitting `last_reported`; if other live pump
        # telemetry is actively updating within stale_max_sec, the pump connection is alive.
        stale_max_min = float(config.get("safety", {}).get("stale_sensor_max_min", 150.0))
        stale_max_sec = max(15.0, stale_max_min) * 60.0
        now_utc = datetime.now(timezone.utc)
        pump_heartbeat_fresh = False
        fresh_hb_eids: List[str] = []
        for hb_key in _PUMP_HEARTBEAT_KEYS:
            hb_eid = ent_map.get(hb_key, "")
            if not hb_eid or hb_eid not in by_id:
                continue
            hb_item = by_id[hb_eid]
            hb_state = str(hb_item.get("state") or "").strip().lower()
            if hb_state in ("", "unknown", "unavailable", "none"):
                continue
            hb_dt = _entity_freshest_dt(hb_item)
            if hb_dt is not None and (now_utc - hb_dt).total_seconds() <= stale_max_sec:
                pump_heartbeat_fresh = True
                fresh_hb_eids.append(hb_eid)

        stale_entities: List[str] = []
        for skey in ("indoor_temp_s1", "indoor_temp_s2", "indoor_temp_s3", "indoor_temp_s4", "outdoor_temp"):
            eid = ent_map.get(skey, "")
            if not eid:
                continue
            if eid not in by_id or tel.get(skey) is None:
                if eid in by_id:
                    raw_st = str(by_id[eid].get("state") or "").strip().lower()
                    detail = f"saknas eller ogiltig: {raw_st}" if raw_st else "saknas eller ogiltig"
                else:
                    detail = "saknas eller ogiltig"
                stale_entities.append(f"{eid} ({detail})")
                if skey.startswith("indoor_temp_"):
                    tel[skey] = None
                continue
            if eid in by_id and tel.get(skey) is not None:
                freshest_dt = _entity_freshest_dt(by_id[eid])
                if freshest_dt is not None:
                    age_sec = (now_utc - freshest_dt).total_seconds()
                    if age_sec > stale_max_sec:
                        is_wired_nibe_room = skey.startswith("indoor_temp_") and bool(
                            re.search(r"(?:^|[._-])(bt50|40033|30027|rmu)(?:$|[._-])", eid.lower())
                        )
                        # v1.9.38: only the pump's own outdoor sensor (BT1) gets the
                        # heartbeat exemption, not any mapped outdoor sensor; a frozen
                        # battery sensor outside must still block.
                        is_pump_outdoor = False
                        if skey == "outdoor_temp" and pump_heartbeat_fresh:
                            is_pump_outdoor = _is_pump_outdoor_entity(eid, fresh_hb_eids)
                            if not is_pump_outdoor:
                                device_of = await self._entity_device_map()
                                is_pump_outdoor = _is_pump_outdoor_entity(eid, fresh_hb_eids, device_of)
                        if pump_heartbeat_fresh and (is_pump_outdoor or is_wired_nibe_room):
                            logger.debug(
                                "Skipping stale flag for hardwired pump sensor %s (%s): unchanged for %d min while pump heartbeat is fresh",
                                skey,
                                eid,
                                int(age_sec // 60),
                            )
                            continue
                        # v1.9.43 (#78): HA's REST state keeps a cached
                        # last_reported; a steady value (e.g. a median of room
                        # sensors) looks frozen there although HA still gets
                        # reports. Ask HA's template engine for the live one.
                        live_dt = await self._live_last_reported(eid)
                        if live_dt is not None and (now_utc - live_dt).total_seconds() <= stale_max_sec:
                            logger.debug("Sensor %s unchanged for %d min but still reported (last_reported %s)", eid, int(age_sec // 60), live_dt.isoformat())
                            continue
                        stale_mins = int(age_sec // 60)
                        stale_entities.append(f"{eid} ({stale_mins} min)")
                        # Reset frozen indoor sensor to None so indoor module falls back to 0.0
                        if skey.startswith("indoor_temp_"):
                            tel[skey] = None
        if stale_entities:
            tel["_stale_entities"] = stale_entities
        # v1.9.43 (#78): say in the log when a sensor is dropped as stale and
        # when it comes back, once per change (it used to happen silently).
        stale_now = {item.split(" (", 1)[0]: item for item in stale_entities}
        stale_before = getattr(self, "_stale_logged", set())
        for eid_s in sorted(set(stale_now) - stale_before):
            logger.warning(
                "Givare %s används inte (inaktuell eller ogiltig: %s); styrningen räknar utan den / sensor dropped as stale",
                eid_s,
                stale_now[eid_s],
            )
        for eid_s in sorted(stale_before - set(stale_now)):
            logger.info("Givare %s används igen / sensor %s is fresh again", eid_s, eid_s)
        self._stale_logged = set(stale_now)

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
        # v1.9.58 (L5): optional separate heat pump meter — NEVER summed into pump_power_kw.
        other_eid = str(ent_map.get("other_heat_power_sensor", "") or "").strip()
        tel["other_heat_power_kw"] = (
            _read_power_kw("other_heat_power_sensor", other_eid, non_negative=True) if other_eid else None
        )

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
        tel["compressor_state_running"] = None
        if raw_cpr_st and raw_cpr_st not in ("unknown", "unavailable", "none", "null"):
            num_st = _parse_float(raw_cpr_st)
            is_run = (
                (num_st is not None and num_st in (1.0, 40.0, 60.0))
                or _compressor_text_running(raw_cpr_st)
            )
            tel["compressor_state_running"] = is_run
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
        if getattr(self, "_last_curve_write", None):
            tel["_last_curve_write"] = dict(self._last_curve_write)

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
