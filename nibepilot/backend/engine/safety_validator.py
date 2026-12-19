"""Central Safety Validator & Write Gate for NibePilot.

Every write operation from NibePilot to Home Assistant / NibeGW passes through
this single validator so simulation mode, single-writer protection, register
whitelisting, alarm blocking, stale-sensor blocking, and per-write offset step
limits are enforced server-side independently of the UI.
"""

from __future__ import annotations

import copy
import logging
from typing import Any, Dict, Optional, Tuple

from backend.entity_specs import (
    CONNECTION_PROFILES,
    get_writable_entity_domains,
    physical_write_allowed,
    resolve_mapping_profile,
    validate_write_target,
)

logger = logging.getLogger("nibepilot.safety")


# Home Assistant domain a mapped entity must have before NibePilot may write it.
WRITABLE_ENTITY_DOMAINS = get_writable_entity_domains()


# Whitelist of NibePilot entity keys permitted to be written to Home Assistant
WRITABLE_ENTITY_KEYS = frozenset(WRITABLE_ENTITY_DOMAINS.keys())


class SafetyValidator:
    """Central server-side safety validator for all Nibe register writes."""

    @staticmethod
    def is_register_whitelisted(entity_key: str) -> bool:
        return entity_key in WRITABLE_ENTITY_KEYS

    @staticmethod
    def entity_target_allowed(
        entity_key: str,
        entity_id: str,
        config: Optional[Dict[str, Any]] = None,
        entity_obj: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """The mapped target is whitelisted, matches write domain & profile, and passes write semantics."""
        if entity_key not in WRITABLE_ENTITY_KEYS:
            return False
        eid = str(entity_id or "").strip()
        if not any(eid.startswith(prefix) for prefix in WRITABLE_ENTITY_DOMAINS.get(entity_key, ())):
            return False
        if config is None:
            # v1.9.15: no config means no profile, and no profile means no write.
            return False
        profile = resolve_mapping_profile(config)
        target_obj = entity_obj if entity_obj is not None else {"entity_id": eid}
        ok, _reason = validate_write_target(entity_key, target_obj, profile)
        if not ok:
            return False
        ok_gate, reason_gate = physical_write_allowed(entity_key, target_obj, profile)
        if not ok_gate:
            logger.info("Write gate: %s", reason_gate)
        return ok_gate

    @staticmethod
    def manual_write_block_reason(config: Dict[str, Any], telemetry: Optional[Dict[str, Any]] = None) -> str:
        """Why a deliberate button or dial must not reach the pump. Empty when the write may proceed.

        The routine write interval does not apply here. The user asked for this change now.
        Active mode, single-writer, an active Nibe alarm and a verified connection profile still apply.
        """
        op_mode = str(config.get("operation_mode", "simulation"))
        if op_mode != "active":
            return f"driftläge är '{op_mode}'"
        if bool(config.get("safety", {}).get("external_controller_active", False)):
            return "single-writer-skydd"
        if bool((telemetry or {}).get("alarm_active")):
            return "aktivt Nibe-larm"
        if bool((telemetry or {}).get("alarm_unknown")):
            return "larmstatus okänd"
        profile = resolve_mapping_profile(config)
        if not profile.get("verified"):
            return "anslutningsprofil okänd eller overifierad"
        return ""

    # Snapshot keys that describe the backup itself, not saved pump values.
    _SNAPSHOT_META_KEYS: frozenset = frozenset({
        "captured_at", "source", "profile_id", "connection_type", "pump_series", "model_id",
    })

    @staticmethod
    def restore_snapshot_profile(config: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """Last verified connection profile recorded in the pump backup snapshot.

        The snapshot is captured before the first Active Control write, i.e.
        while the profile was verified, so its recorded profile is the last
        known-good one for exactly these saved targets. Returns None when
        there is no snapshot with saved values, no recorded profile, the
        recorded profile does not resolve as verified, or the snapshot belongs
        to a different pump model/series than the current config (stale).
        """
        snap = (config or {}).get("pump_backup_snapshot") or {}
        if not isinstance(snap, dict):
            return None
        if not any(key not in SafetyValidator._SNAPSHOT_META_KEYS for key in snap):
            return None
        profile_id = str(snap.get("profile_id") or snap.get("connection_type") or "").strip().lower()
        if profile_id not in CONNECTION_PROFILES:
            return None
        prof_now = (config or {}).get("pump_profile") or {}
        snap_model = str(snap.get("model_id") or "").strip().lower()
        now_model = str(prof_now.get("model_id") or "").strip().lower()
        if (
            snap_model and now_model
            and snap_model != "custom" and now_model != "custom"
            and snap_model != now_model
        ):
            return None
        snap_series = str(snap.get("pump_series") or "").strip().lower()
        now_series = str(prof_now.get("pump_series") or "auto").strip().lower()
        if (
            snap_series in ("f_series", "s_series")
            and now_series in ("f_series", "s_series")
            and snap_series != now_series
        ):
            return None
        candidate = resolve_mapping_profile({"pump_profile": {
            "connection_type": profile_id,
            "pump_series": snap_series or now_series,
            "model_id": snap_model or now_model,
            "climate_systems": prof_now.get("climate_systems", 1),
        }})
        return candidate if candidate.get("verified") else None

    @staticmethod
    def restore_effective_config(config: Dict[str, Any]) -> Dict[str, Any]:
        """Config copy for a restore, using the snapshot's last verified profile.

        Returns the config unchanged when the current profile is already
        verified or no usable snapshot profile exists. The returned config is
        only used to validate restore targets — it is never persisted.
        """
        if resolve_mapping_profile(config).get("verified"):
            return config
        if SafetyValidator.restore_snapshot_profile(config) is None:
            return config
        effective = copy.deepcopy(config or {})
        snap = effective.get("pump_backup_snapshot") or {}
        prof = effective.setdefault("pump_profile", {})
        snap_profile = SafetyValidator.restore_snapshot_profile(config)
        prof["connection_type"] = str(snap_profile["id"])
        prof["pump_series"] = str(snap_profile.get("effective_series") or prof.get("pump_series", "auto"))
        if snap.get("model_id"):
            prof["model_id"] = str(snap.get("model_id"))
        return effective

    @staticmethod
    def restore_write_block_reason(
        config: Dict[str, Any],
        *,
        require_active: bool = False,
        telemetry: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Why backup/failsafe restore writes must be blocked. Empty when allowed.

        Policy: both manual /api/backup/restore and failsafe restores (mode exit,
        config reset, shutdown) enforce single-writer protection and block physical
        pump writes while an alarm is active, alarm status is unknown, or the
        connection profile is unknown/unverified. Manual /api/backup/restore also sets
        require_active=True so simulation/paused mode never performs HA writes or
        switches into active mode.

        P2 (v1.9.7): a restore is NOT blocked merely because the *current*
        profile is unverified when the backup snapshot records a last verified
        profile for the same pump model/series — leaving the pump in its
        changed state would be worse than restoring its own saved values to
        its own saved targets. Single-writer and alarm gates still apply.
        """
        if bool(config.get("safety", {}).get("external_controller_active", False)):
            return "single-writer-skydd"
        if bool((telemetry or {}).get("alarm_active")):
            return "aktivt Nibe-larm"
        if bool((telemetry or {}).get("alarm_unknown")):
            return "larmstatus okänd"
        profile = resolve_mapping_profile(config)
        snapshot_profile = SafetyValidator.restore_snapshot_profile(config)
        if not profile.get("verified") and snapshot_profile is None:
            return "anslutningsprofil okänd eller overifierad"
        if not profile.get("verified") and snapshot_profile is not None:
            logger.warning(
                "Backup/failsafe restore: current profile unverified (%s), "
                "restoring via last verified snapshot profile '%s'",
                profile.get("reason") or "unknown",
                snapshot_profile.get("id"),
            )
        if require_active:
            if snapshot_profile is not None and profile.get("verified"):
                return SafetyValidator.manual_write_block_reason(config, telemetry)
            if snapshot_profile is not None:
                op_mode = str(config.get("operation_mode", "simulation"))
                if op_mode != "active":
                    return f"driftläge är '{op_mode}'"
                return ""
            return SafetyValidator.manual_write_block_reason(config, telemetry)
        return ""

    @staticmethod
    def validate_cycle_writes(
        config: Dict[str, Any],
        telemetry: Dict[str, Any],
        evaluation: Dict[str, Any],
        now_ts: float,
        last_write_ts: float,
        force_write: bool = False,
    ) -> Tuple[bool, str, str, Dict[str, Any]]:
        """Validate whether automatic control writes are permitted this cycle.

        Returns:
            (approved, reason_sv, reason_en, sanitized_overrides)
        """
        op_mode = str(config.get("operation_mode", "simulation"))
        saf = config.get("safety", {})
        comb = evaluation.get("combined", {})

        # 1. Hard server-side simulation / paused lock
        if op_mode != "active":
            return (
                False,
                f"Skrivning blockerad: driftläge är '{op_mode}' (endast aktivt i Skarp drift).",
                f"Writes blocked: operation mode is '{op_mode}' (Active Control required).",
                {},
            )

        # 2. Single-Writer Protection (e.g., NibePi is still active master)
        if bool(saf.get("external_controller_active", False)):
            return (
                False,
                "Single-writer-skydd: Annan styrning (t.ex. NibePi) är markerad som aktiv master.",
                "Single-writer protection: External controller (e.g. NibePi) is marked active.",
                {},
            )

        # 3. Active Nibe Alarm
        if bool(telemetry.get("alarm_active")) or bool(comb.get("alarm_paused")):
            atext = str(telemetry.get("alarm_text") or telemetry.get("alarm_code") or "alarm")
            aeid = str(telemetry.get("alarm_entity") or "").strip()
            detail = f"{atext}, {aeid}" if aeid else atext
            return (
                False,
                f"Blockerad p.g.a. aktivt Nibe-larm ({detail}).",
                f"Blocked due to active Nibe alarm ({detail}).",
                {},
            )
        if bool(telemetry.get("alarm_unknown")):
            if bool(telemetry.get("alarm_startup_grace")):
                # v1.9.38: just after start; same block, calm wording, not logged.
                return (
                    False,
                    "Väntar på larmstatus från pumpen efter start. Inget skrivs under tiden.",
                    "Waiting for the pump's alarm status after start. Nothing is written meanwhile.",
                    {},
                )
            return (
                False,
                "Blockerad: larmstatus är okänd (givaren saknas, unknown eller unavailable).",
                "Blocked: alarm status is unknown (sensor missing, unknown or unavailable).",
                {},
            )

        # 4. Connection / mapping profile verification
        profile = resolve_mapping_profile(config)
        if not profile.get("verified"):
            if profile.get("reason") == "unknown_pump_series":
                return (
                    False,
                    "Blockerad: pumpserien är okänd för vald lokal anslutningsprofil (välj F- eller S-serie eller konkret modell).",
                    "Blocked: pump series is unknown for the selected local connection profile (select F- or S-series or a concrete model).",
                    {},
                )
            return (
                False,
                "Blockerad: anslutningsprofilen är okänd eller passar inte vald pumpserie (overifierad mappning).",
                "Blocked: connection profile is unknown or incompatible with pump series (unverified mapping).",
                {},
            )

        # 5. Block on stale/invalid critical sensors if configured
        stale_list = telemetry.get("_stale_entities") or []
        if bool(saf.get("block_writes_on_stale_data", True)) and stale_list:
            # Only block if outdoor_temp itself is stale (stale indoor sensor is already safely zeroed)
            ent = config.get("entities", {})
            out_eid = str(ent.get("outdoor_temp") or "")
            matched = next((s for s in stale_list if out_eid and out_eid in s), None)
            if matched:
                if "saknas eller ogiltig" in matched:
                    return (
                        False,
                        f"Blockerad: kritisk utegivare saknas eller är otillgänglig ({matched}).",
                        f"Blocked: critical outdoor sensor is missing or unavailable ({matched}).",
                        {},
                    )
                return (
                    False,
                    f"Blockerad: kritisk utegivare är föråldrad ({matched}).",
                    f"Blocked: critical outdoor sensor is stale ({matched}).",
                    {},
                )

        # 6. Minimum write interval guard (DM brake/reset respects min_write_interval_min too!)
        # In myUplink cloud mode, enforce at least 15 min between routine writes to respect cloud API rate limits.
        hw = evaluation.get("hotwater", {})
        urgent = (
            bool(comb.get("heater_guard_active"))
            or bool(comb.get("peak_shaving_active"))
            or bool(hw.get("trigger_temp_lux"))
        )
        conn_type = str(profile.get("id") or "nibegw")
        configured_min = float(saf.get("min_write_interval_min", 10.0))
        effective_min = max(float(profile.get("min_write_interval_min", 1.0)), configured_min)
        min_int_sec = effective_min * 60.0
        if not force_write and not urgent and last_write_ts > 0 and (now_ts - last_write_ts) < min_int_sec:
            rem_min = max(1, int(round((min_int_sec - (now_ts - last_write_ts)) / 60.0)))
            suffix_sv = " (myUplink molnskydd)" if conn_type == "myuplink" else ""
            suffix_en = " (myUplink cloud guard)" if conn_type == "myuplink" else ""
            return (
                False,
                f"Skrivintervallskydd{suffix_sv}: väntar {rem_min} min till nästa skrivning.",
                f"Write rate limit{suffix_en}: waiting {rem_min} min until next write.",
                {},
            )

        # 6. Per-write max offset step clamping across ALL climate systems S1..S4
        overrides: Dict[str, Any] = {}
        # v1.9.15: 0 no longer means "unlimited". The pump never gets more
        # than 1 K per write unless the user sets a different step.
        max_step = float(saf.get("max_offset_change_per_write", 1.0) or 0.0)
        if max_step <= 0.0:
            max_step = 1.0
        if profile.get("s_control_beta") or profile.get("myuplink_control_beta"):
            max_step = min(max_step, 1.0)
        if bool(comb.get("auto_heating_enabled")):
            ent = config.get("entities", {})
            blocked_zones = {int(z) for z in (comb.get("curve_blocked_zones") or [])}
            for sys_idx in (1, 2, 3, 4):
                cur_v = telemetry.get(f"current_offset_s{sys_idx}")
                prop_v = comb.get(f"offset_s{sys_idx}")
                if prop_v is None or sys_idx in blocked_zones or not str(ent.get(f"curve_offset_s{sys_idx}") or "").strip():
                    continue
                if cur_v is None:
                    return (
                        False,
                        f"Blockerad: kan inte läsa aktuell kurvjustering S{sys_idx}, så steggränsen kan inte kontrolleras.",
                        f"Blocked: current curve offset S{sys_idx} is unreadable, so the step limit cannot be checked.",
                        {},
                    )
                if cur_v is not None and prop_v is not None:
                    delta = float(prop_v) - float(cur_v)
                    if abs(delta) > max_step:
                        overrides[f"offset_s{sys_idx}"] = round(
                            float(cur_v) + (max_step if delta > 0 else -max_step), 2
                        )

        return (True, "Godkänd av säkerhetsmotorn.", "Approved by safety validator.", overrides)

    @staticmethod
    def build_simulation_comparison(
        config: Dict[str, Any],
        telemetry: Dict[str, Any],
        evaluation: Dict[str, Any],
        safety_approved: bool,
        safety_reason_sv: str,
        safety_reason_en: str,
        physical_write_performed: bool,
    ) -> Dict[str, Any]:
        """Structured comparison between current pump/NibePi offset and NibePilot's proposal."""
        comb = evaluation.get("combined", {})
        ind = evaluation.get("indoor", {})
        wea = evaluation.get("weather", {})
        pri = evaluation.get("price", {})
        actual_off = telemetry.get("current_offset_s1")
        proposed_off = comb.get("offset_s1")
        diff = (
            round(float(proposed_off) - float(actual_off), 2)
            if (actual_off is not None and proposed_off is not None)
            else None
        )
        ext_active = bool(config.get("safety", {}).get("external_controller_active", False))
        return {
            "mode": config.get("operation_mode", "simulation"),
            "active_controller": "Extern (t.ex. NibePi)" if ext_active else (
                "NibePilot" if config.get("operation_mode") == "active" else "Ingen / Extern (Simulering)"
            ),
            "write_access": "Aktiv" if (config.get("operation_mode") == "active" and not ext_active) else "Inaktiv",
            "actual_offset_s1": actual_off,
            "proposed_offset_s1": proposed_off,
            "offset_diff_s1": diff,
            "components": {
                "base": comb.get("base_offset_s1", 0.0),
                "indoor": ind.get("offset_s1", 0.0),
                "weather": wea.get("offset", 0.0),
                "price": pri.get("offset", 0.0),
            },
            "safety_approved": safety_approved,
            "safety_reason_sv": safety_reason_sv,
            "safety_reason_en": safety_reason_en,
            "physical_write_performed": physical_write_performed,
        }
