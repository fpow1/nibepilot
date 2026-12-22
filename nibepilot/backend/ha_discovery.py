"""Home Assistant entity discovery: auto_discover and the inactive-entities banner (split from ha_client in v1.9.22)."""

from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional

from backend.entity_specs import (
    ENTITY_GATE_REQUIREMENTS,
    ENTITY_SPECS,
    OPTIONAL_ENTITY_KEYS,
    entity_key_active,
    gate_context_from_config,
    resolve_mapping_profile,
    validate_entity_candidate,
    validate_entity_for_profile,
)
from backend.pump_models import get_model_spec, infer_model_id, infer_pump_series
from backend.ha_common import (  # noqa: F401
    _COMMON_HOUSE_DISCOVERY_RULES,
    _DISCOVERY_EXCLUDE,
    _DISCOVERY_RULES_BY_PROFILE,
    _SENSOR_ONLY_DISCOVERY_KEYS,
    _parse_float,
    logger,
)


class DiscoveryMixin:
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
                r"(?<![0-9])(45001|47011|47007|47041|43084|43086|43005|43009|43427|43437|43439|47206|48072)(?![0-9])"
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
            r"(?<![0-9])(30001|30002|30005|30006|30007|30008|30009|30010|30011|30012|30020|30021|31029|31047|31103|31637|31976|31977|40027|40030|40031|40056|40057|40697|40698|40019|40940)(?![0-9])"
        )
        _f_nibegw_sig_re = re.compile(
            r"(?<![0-9])(40004|40008|40013|40014|40015|40016|43005|43009|43084|43086|43136|43181|43427|43437|43439|45001|47007|47011|47041|47134|47206|47371|48072|48132|10060)(?![0-9])"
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
        is_f750 = str((concrete_spec or {}).get("id") or model_id or "").strip().lower() == "f750"
        is_f7x0 = str((concrete_spec or {}).get("id") or model_id or "").strip().lower() in ("f730", "f750")
        is_vvm_s = str((concrete_spec or {}).get("id") or model_id or "").strip().lower() in ("f2050_vvm_s", "s2125_vvm_s")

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
            key_patterns = list(patterns)
            if is_f750 and key == "supply_temp_s1":
                excl = re.compile(
                    r"bt62|bt63|eb101|cooling|kyl|maximum|minimum|allowable|limit|(?<![a-z0-9])(max|min)(?![a-z0-9])",
                    re.IGNORECASE,
                )
                key_patterns = [r"(?<![0-9])40047(?![0-9])", r"(?<![a-z0-9])bt61(?![a-z0-9])"] + key_patterns
            elif is_f750 and key == "return_temp":
                key_patterns = [r"(?<![0-9])40048(?![0-9])", r"(?<![a-z0-9])bt62(?![a-z0-9])"] + key_patterns
            elif is_f7x0 and key == "supply_pump_speed":
                # v1.9.38 (#61): GP1 on F730/F750 is the charge pump, 43181.
                key_patterns = [r"(?<![0-9])43181(?![0-9])", r"charge.?pump.*speed", r"laddpump"] + key_patterns
            elif is_vvm_s and key == "supply_pump_speed":
                # v1.9.50 (#58): on VVM S320/S325 (+ F2050/S2125), 31103 often
                # reads only 0/100 % while 31637 reports live GP1 speed.
                key_patterns = [r"(?<![0-9])31637(?![0-9])"] + key_patterns
            for pat in key_patterns:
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
