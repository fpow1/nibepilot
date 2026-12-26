"""Writing to the pump: automatic control cycle, backups, restore and manual settings (split from ha_client in v1.9.22)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import math
import re
import time
from typing import Any, Dict, List, Optional

from backend.engine.safety_validator import SafetyValidator
from backend.engine.status_text import _hw_mode_label
from backend.entity_specs import (
    MYUPLINK_BETA_VERIFY_GIVE_UP_SEC,
    MANUAL_WRITE_KEYS,
    MANUAL_WRITE_MAX_DELTA,
    can_control_hotwater,
    manual_write_profile_ok,
    manual_write_scope,
    resolve_mapping_profile,
)
from backend.ha_common import (  # noqa: F401
    _WRITE_CTX,
    _is_connection_write_error,
    _parse_float,
    _record_snapshot_profile,
    backup_read_plan,
    backup_value_keys,
    has_full_backup_snapshot,
    logger,
    valid_backup_hw_period,
)


class ControlsMixin:
    async def apply_controls(self, config: Dict[str, Any], evaluation: Dict[str, Any]) -> List[Dict[str, str]]:
        """Write calculated control targets to Home Assistant ONLY when values actually change (State-Diff Guard)."""
        # P1-2 (v1.9.13): reset the partial-cycle flag; the HA-connected
        # path below sets it again when a write fails or is skipped.
        self.last_apply_any_failed = False
        self.last_apply_curve_block_sv = ""
        self.last_apply_curve_block_en = ""
        self.last_apply_curve_block_info: Optional[Dict[str, Any]] = None
        actions: List[Dict[str, str]] = []
        op_mode = config.get("operation_mode", "simulation")
        # Hard server-side lock: NEVER write to Home Assistant outside Active Control or when external controller is active
        if op_mode != "active" or bool(config.get("safety", {}).get("external_controller_active", False)):
            return actions
        mapping_profile = resolve_mapping_profile(config)
        if not mapping_profile.get("verified"):
            logger.warning("Writes blocked: connection profile is unknown or unverified (%s)", mapping_profile.get("reason"))
            return actions
        ent = config.get("entities", {})
        comb = evaluation.get("combined", {})
        hw = evaluation.get("hotwater", {})
        fan = evaluation.get("fan", {})

        auto_heat = bool(comb.get("auto_heating_enabled", False))
        target_s1 = comb.get("offset_s1")
        target_s2 = comb.get("offset_s2")
        target_s3 = comb.get("offset_s3")
        target_s4 = comb.get("offset_s4")
        dm_override = comb.get("dm_override")

        if op_mode != "active":
            return actions

        if not self.is_connected_to_ha:
            blocked_zones = {int(z) for z in (comb.get("curve_blocked_zones") or [])}
            if auto_heat and 1 not in blocked_zones and target_s1 is not None and abs(self._sim_offset_s1 - float(target_s1)) >= 0.05:
                self._sim_offset_s1 = float(target_s1)
                actions.append({"target": "curve_offset_s1", "value": str(target_s1), "key": "curve_offset_s1"})
            if auto_heat and 2 not in blocked_zones and target_s2 is not None and abs(self._sim_offset_s2 - float(target_s2)) >= 0.05:
                self._sim_offset_s2 = float(target_s2)
                actions.append({"target": "curve_offset_s2", "value": str(target_s2), "key": "curve_offset_s2"})
            if auto_heat and 3 not in blocked_zones and target_s3 is not None and abs(self._sim_offset_s3 - float(target_s3)) >= 0.05:
                self._sim_offset_s3 = float(target_s3)
                actions.append({"target": "curve_offset_s3", "value": str(target_s3), "key": "curve_offset_s3"})
            if auto_heat and 4 not in blocked_zones and target_s4 is not None and abs(self._sim_offset_s4 - float(target_s4)) >= 0.05:
                self._sim_offset_s4 = float(target_s4)
                actions.append({"target": "curve_offset_s4", "value": str(target_s4), "key": "curve_offset_s4"})
            if dm_override is not None and abs(self._sim_dm - float(dm_override)) >= 0.5:
                self._sim_dm = float(dm_override)
                actions.append({"target": "degree_minutes", "value": str(dm_override), "key": "degree_minutes_write"})
            if hw.get("enabled"):
                self._sim_hw_mode = hw.get("demand_mode", "normal")
                self._sim_temp_lux = bool(hw.get("trigger_temp_lux", False))
            if fan.get("enabled") and fan.get("applicable"):
                self._sim_fan = fan.get("target_speed", "normal")
            return actions

        now_mono = time.monotonic()
        any_failed = False
        any_skipped = False
        any_policy_block = False
        # v1.9.38: entities that failed or were backoff-skipped this cycle.
        # main.py retries ONLY these past the write interval (retry_only_eids),
        # so one failing hot-water entity no longer lets the curve offset be
        # rewritten every minute.
        retry_eids: set = set()
        retry_only = getattr(self, "retry_only_eids", None)
        curve_written = False

        async def _try_write(eid: str, value_desc: str, coro_fn, record_action: bool = True, *, entity_key: Optional[str] = None) -> bool:
            nonlocal any_failed, any_skipped, any_policy_block, curve_written
            if retry_only is not None and eid not in retry_only:
                return False  # retry cycle past the write interval: only entities that failed
            backoff = self._write_fail_backoff.get(eid)
            if backoff and now_mono < backoff[0]:
                # P1-2 (v1.9.13): a transient backoff-skipped write is
                # an incomplete cycle and must retry; an intentional pause
                # (foreign_change / verify failure) must NOT force retries
                # or spam failure logs every minute.
                if not self._is_intentional_write_pause(backoff):
                    any_skipped = True
                    retry_eids.add(eid)
                    if entity_key == "curve_offset_s1":
                        self.last_apply_curve_block_info = {"scope": "curve", "code": "write_failed", "args": {}}
                elif entity_key == "curve_offset_s1":
                    reason = str(backoff[2] or "")
                    if reason == "foreign_change":
                        hold = getattr(self, "_foreign_hold", {}).get(eid)
                        if hold and now_mono < float(hold.get("until", 0.0)):
                            rem_min = max(1, int(round((float(hold["until"]) - now_mono) / 60.0)))
                        else:
                            try:
                                cfg_ph = float((config.get("safety") or {}).get("foreign_change_pause_hours", 0.75))
                            except (TypeError, ValueError):
                                cfg_ph = 0.75
                            rem_min = max(1, int(round(cfg_ph * 60.0)))
                        self.last_apply_curve_block_info = {
                            "scope": "curve",
                            "code": "foreign",
                            "args": {"minutes": rem_min},
                        }
                        self.last_apply_curve_block_sv = (
                            "Pausad p.g.a. extern ändring av kurvjusteringen (spara inställningarna för att återuppta direkt)."
                        )
                        self.last_apply_curve_block_en = (
                            "Paused due to external curve offset change (save settings to resume immediately)."
                        )
                    else:
                        self.last_apply_curve_block_info = {"scope": "curve", "code": "verify", "args": {}}
                        self.last_apply_curve_block_sv = f"Pausad efter verifieringsfel ({reason})."
                        self.last_apply_curve_block_en = f"Paused after verification failure ({reason})."
                return False
            new_num = _parse_float(value_desc)
            if self.awaiting_readback(eid, value_desc):
                # v1.9.38 (#60): the same value was sent moments ago and the
                # pump has not reported it back yet (NibeGW lag). Do not send
                # it again; the read-back check confirms or flags it.
                return False
            is_myuplink_beta = resolve_mapping_profile(config).get("control_beta") == "myuplink"
            if is_myuplink_beta:
                sp = self.smart_price_adaption_on()
                if sp:
                    msg = f"myUplink-beta: Smart prisanpassning är på ({sp}). Stäng av den i pumpen eller myUplink, annars styr två system."
                    if self.last_write_error != msg:
                        logger.warning(msg)
                    self.last_write_error = msg
                    if entity_key == "curve_offset_s1":
                        self.last_apply_curve_block_info = {"scope": "curve", "code": "smart_price", "args": {}}
                        self.last_apply_curve_block_sv = msg
                        self.last_apply_curve_block_en = (
                            f"myUplink beta: Smart Price Adaption is active ({sp}). Disable it in pump or myUplink."
                        )
                    any_policy_block = True
                    return False
            cap_reason = self.daily_cap_only_block_reason(eid, entity_key, new_num, config)
            if cap_reason:
                caps = self._caps_today()
                if eid not in caps["logged"]:
                    caps["logged"].add(eid)
                    logger.warning("Skrivning stoppad av dygnstak: %s", cap_reason)
                self.last_write_error = f"Dygnstak: {cap_reason}"
                if entity_key and entity_key.startswith("curve_offset_s"):
                    fb_write = await self.cap_fallback_to_base(eid, entity_key, config, cap_reason)
                    if fb_write:
                        actions.append(fb_write)
                        curve_written = True
                    elif eid in self._write_fail_backoff and eid not in (self._caps_today().get("fallback") or {}):
                        retry_eids.add(eid)  # fallback to base failed: retry after its backoff
                fb_txt = self.cap_fallback_text(eid, config) if entity_key and entity_key.startswith("curve_offset_s") else None
                if entity_key == "curve_offset_s1":
                    self.last_apply_curve_block_sv = fb_txt[0] if fb_txt else f"Dygnstak nått: {cap_reason}"
                    self.last_apply_curve_block_en = fb_txt[1] if fb_txt else f"Daily write cap reached: {cap_reason}"
                    ps_base = float((config.get("pump_settings") or {}).get("base_offset_s1", 0.0))
                    fb_val = (self._caps_today().get("fallback") or {}).get(eid)
                    if fb_val is not None and abs(float(fb_val) - ps_base) < 0.05:
                        self.last_apply_curve_block_info = {"scope": "curve", "code": "cap_base", "args": {"value": ps_base}}
                    else:
                        cur_s = fb_val if fb_val is not None else self._cached_float(eid)
                        self.last_apply_curve_block_info = {"scope": "curve", "code": "cap_stuck", "args": {"value": cur_s if cur_s is not None else ps_base}}
                any_policy_block = True
                return False
            # v1.9.60 (#98): myUplink rolling 6 h window holds the curve in
            # place without falling back to base.
            win_blk = self.myuplink_window_block_info(eid, entity_key, new_num, config)
            if win_blk:
                caps = self._caps_today()
                win_logged = caps.setdefault("window_logged", set())
                log_key = (eid, win_blk["next_hm"])
                if log_key not in win_logged:
                    win_logged.add(log_key)
                    logger.warning("%s / %s", win_blk["reason_sv"], win_blk["reason_en"])
                self.last_write_error = win_blk["reason_sv"]
                if entity_key == "curve_offset_s1":
                    self.last_apply_curve_block_sv = win_blk["reason_sv"]
                    self.last_apply_curve_block_en = win_blk["reason_en"]
                    self.last_apply_curve_block_info = {
                        "scope": "curve",
                        "code": "myuplink_window",
                        "args": {"next_time": win_blk["next_hm"], "value": self._cached_float(eid)},
                    }
                any_policy_block = True
                return False
            prev_num = self._cap_baseline(eid)
            token = _WRITE_CTX.set((entity_key, config)) if entity_key else None
            try:
                changed = bool(await coro_fn())
                self._write_fail_backoff.pop(eid, None)
                self._write_backoff_conn_error.discard(eid)
                written_num = self._cached_float(eid)
                if changed:
                    if entity_key and entity_key.startswith("curve_offset_s"):
                        curve_written = True
                    self._record_daily_write(eid, entity_key, prev_num, written_num)
                    self._queue_verify(eid, entity_key, MYUPLINK_BETA_VERIFY_GIVE_UP_SEC if is_myuplink_beta else None)
                    cached = (self._last_states_cache.get(eid) or {}).get("state")
                    if cached is not None:
                        self._known_values[eid] = str(cached)
                if changed and record_action:
                    logged_val = str(written_num) if (written_num is not None and new_num is not None) else value_desc
                    act: Dict[str, str] = {"target": eid, "value": logged_val}
                    if entity_key:
                        act["key"] = entity_key
                    actions.append(act)
                return changed
            except Exception as exc:
                any_failed = True
                retry_eids.add(eid)
                prev_cnt = backoff[1] if backoff else 0
                fail_count = prev_cnt + 1
                delay = min(900.0, 120.0 * (2 ** (fail_count - 1)))
                err_str = str(exc)
                self._write_fail_backoff[eid] = (now_mono + delay, fail_count, err_str)
                # P3-7 (review): remember whether this backoff came from
                # a connection failure, so read-recovery clears only
                # those (see the P2-2 block in read_telemetry).
                if _is_connection_write_error(exc):
                    self._write_backoff_conn_error.add(eid)
                else:
                    self._write_backoff_conn_error.discard(eid)
                self.last_write_error = f"Write failed ({eid} = {value_desc}): {err_str}"
                if entity_key == "curve_offset_s1":
                    self.last_apply_curve_block_info = {"scope": "curve", "code": "write_failed", "args": {}}
                hint = ""
                if "500" in err_str or "403" in err_str:
                    hint = " [Hint: check HA Core log, entity min/max, NibeGW write port, or myUplink Premium Manage]"
                logger.error(
                    "Failed writing %s = %s to Home Assistant: %s (retrying in %ds)%s",
                    eid,
                    value_desc,
                    err_str,
                    int(delay),
                    hint,
                )
                return False
            finally:
                if token is not None:
                    _WRITE_CTX.reset(token)

        # 1-4. Curve offsets S1..S4 — ONLY written if whitelisted & smart heating modulation is ON!
        if auto_heat:
            blocked_zones = {int(z) for z in (comb.get("curve_blocked_zones") or [])}
            for sys_idx, t_val in ((1, target_s1), (2, target_s2), (3, target_s3), (4, target_s4)):
                if sys_idx in blocked_zones:
                    continue
                e_key = f"curve_offset_s{sys_idx}"
                eid = ent.get(e_key, "")
                if t_val is not None and SafetyValidator.entity_target_allowed(
                    e_key, eid, config=config, entity_obj=self._last_states_cache.get(eid)
                ):
                    # v1.9.38: final check on the value as the pump will store it
                    # (rounded to the entity's step), so rounding can never take
                    # a write past the per-write limit or the daily budget.
                    t_val, step_block = self.final_curve_target(eid, float(t_val), config)
                    if step_block:
                        if self.last_write_error != step_block[0]:
                            logger.warning(step_block[0])
                        self.last_write_error = step_block[0]
                        if sys_idx == 1:
                            self.last_apply_curve_block_sv, self.last_apply_curve_block_en = step_block
                            s_attrs = (self._last_states_cache.get(eid) or {}).get("attributes") or {}
                            s_step = _parse_float(s_attrs.get("step")) or 1.0
                            s_lim = float((config.get("safety") or {}).get("max_offset_change_per_write", 0.5) or 0.5)
                            self.last_apply_curve_block_info = {
                                "scope": "curve",
                                "code": "step",
                                "args": {"step": s_step, "limit": s_lim},
                            }
                        any_policy_block = True
                        continue
                    if await _try_write(
                        eid,
                        str(t_val),
                        lambda target=eid, val=float(t_val): self._set_number_if_changed(target, val),
                        entity_key=e_key,
                    ):
                        written_off = self._cached_float(eid)
                        if written_off is not None:
                            comb[f"offset_s{sys_idx}"] = written_off

        # 3. Degree minutes brake/reset
        dm_eid = ent.get("degree_minutes_write", "")
        if dm_override is not None and SafetyValidator.entity_target_allowed(
            "degree_minutes_write", dm_eid, config=config, entity_obj=self._last_states_cache.get(dm_eid)
        ):
            await _try_write(
                dm_eid,
                str(dm_override),
                lambda target=dm_eid, val=float(dm_override): self._set_number_if_changed(target, val, tol=0.5),
                entity_key="degree_minutes_write",
            )

        # 4. Hot water temporary luxury, period block (47134) & demand mode (47041)
        hw_period_eid = ent.get("hotwater_period", "")
        period_ok = SafetyValidator.entity_target_allowed(
            "hotwater_period", hw_period_eid, config=config, entity_obj=self._last_states_cache.get(hw_period_eid)
        )

        def _snapshot_hw_period() -> Optional[float]:
            return valid_backup_hw_period(config.get("pump_backup_snapshot"))

        async def _maybe_restore_hw_period() -> None:
            if not period_ok:
                return
            snap_period = _snapshot_hw_period()
            if self._hw_period_forced_off:
                restore_period = snap_period if snap_period is not None else 20.0
            else:
                current_period = self._cached_float(hw_period_eid)
                if current_period is None or abs(current_period) >= 1e-9:
                    self._hw_period_zero_no_backup_logged = False
                    return
                if snap_period is None:
                    if not getattr(self, "_hw_period_zero_no_backup_logged", False):
                        logger.warning(
                            "VV Periodtid (47134) står på 0 utanför Minimera utan giltigt backupvärde — "
                            "varmvattnet kan vara minimerat, sätt Period varmvatten i pumpen / "
                            "Hot water period (47134) is 0 outside Minimise with no valid backup value — "
                            "hot water may be minimised, set Hot water period in the pump"
                        )
                        self._hw_period_zero_no_backup_logged = True
                    return
                restore_period = snap_period
            self._hw_period_zero_no_backup_logged = False
            await _try_write(
                hw_period_eid,
                str(restore_period),
                lambda target=hw_period_eid, val=restore_period: self._set_number_if_changed(target, val),
                entity_key="hotwater_period",
            )
            if hw_period_eid not in self._write_fail_backoff:
                self._hw_period_forced_off = False

        has_valid_period_backup = _snapshot_hw_period() is not None
        can_write_stop_period = period_ok and has_valid_period_backup

        if hw.get("enabled"):
            # v1.9.43 (#69): Stop needs the period entity (47134). Without it
            # only the demand mode is written (Economy), which used to happen
            # silently. Log it once per stop episode.
            if hw.get("block_hw") and not period_ok:
                if not getattr(self, "_hw_stop_unmapped_logged", False):
                    logger.warning(
                        "VV Minimera (period 0): VV Periodtid/Blockering (47134) är inte mappad eller tillåten, så bara Ekonomi skrivs. "
                        "Mappa den under System & Entiteter / Hot water Minimise (period 0): period time (47134) not mapped, only Economy is written"
                    )
                    self._hw_stop_unmapped_logged = True
                self._hw_stop_no_backup_logged = False
            elif hw.get("block_hw") and not has_valid_period_backup:
                if not getattr(self, "_hw_stop_no_backup_logged", False):
                    logger.warning(
                        "VV Minimera (period 0): giltigt sparat ursprungsvärde (> 0) för VV Periodtid (47134) saknas — "
                        "skriver inte 0, kör bara Ekonomi / Hot water Minimise (period 0): no valid saved baseline (> 0) "
                        "for Hot water period (47134) — not writing 0, falling back to Economy"
                    )
                    self._hw_stop_no_backup_logged = True
                self._hw_stop_unmapped_logged = False
            elif not hw.get("block_hw"):
                self._hw_stop_unmapped_logged = False
                self._hw_stop_no_backup_logged = False
            if hw.get("block_hw") and can_write_stop_period:
                self._hw_stop_no_backup_logged = False
                self._hw_period_zero_no_backup_logged = False
                await _try_write(
                    hw_period_eid,
                    "0.0",
                    lambda target=hw_period_eid: self._set_number_if_changed(target, 0.0),
                    entity_key="hotwater_period",
                )
                if hw_period_eid not in self._write_fail_backoff:
                    self._hw_period_forced_off = True
            elif not hw.get("block_hw") and period_ok and hw.get("strategy") == "vv_ai":
                await _try_write(
                    hw_period_eid,
                    "20.0",
                    lambda target=hw_period_eid: self._set_number_if_changed(target, 20.0),
                    entity_key="hotwater_period",
                )
                if hw_period_eid not in self._write_fail_backoff:
                    self._hw_period_forced_off = False
            elif not hw.get("block_hw"):
                await _maybe_restore_hw_period()
            lux_eid = ent.get("hotwater_temp_lux", "")
            if SafetyValidator.entity_target_allowed(
                "hotwater_temp_lux", lux_eid, config=config, entity_obj=self._last_states_cache.get(lux_eid)
            ):
                want_lux = bool(hw.get("trigger_temp_lux", False))

                async def _write_lux(target=lux_eid, want=want_lux) -> bool:
                    if target.startswith("number."):
                        return await self._set_number_if_changed(target, 4.0 if want else 0.0)
                    if target.startswith("select."):
                        return await self._select_option_fuzzy_if_changed(
                            target, "one_time" if want else "off"
                        )
                    if want or target.startswith("switch.") or target.startswith("input_boolean."):
                        return await self._trigger_entity_if_changed(target, want)
                    return False

                await _try_write(lux_eid, "startHW=4" if want_lux else "off", _write_lux, record_action=want_lux, entity_key="hotwater_temp_lux")
            demand_mode = str(hw.get("demand_mode", "normal"))
            # v1.9.63 (#107): Minimise always sets Economy too, with or without
            # period 0. The pump still charges below the start temperature of its
            # active mode, so a leftover Normal/Luxury meant a full charge.
            if demand_mode == "blocked":
                demand_mode = "economy"
            hw_mode_eid = ent.get("hotwater_demand_mode", "")
            if SafetyValidator.entity_target_allowed(
                "hotwater_demand_mode", hw_mode_eid, config=config, entity_obj=self._last_states_cache.get(hw_mode_eid)
            ):
                await _try_write(
                    hw_mode_eid,
                    demand_mode,
                    lambda target=hw_mode_eid, mode=demand_mode: self._select_option_fuzzy_if_changed(target, mode),
                    entity_key="hotwater_demand_mode",
                )
        else:
            await _maybe_restore_hw_period()

        # 5. Ventilation fan speed
        fan_eid = ent.get("fan_speed_mode", "")
        if fan.get("applicable") and fan.get("enabled") and SafetyValidator.entity_target_allowed(
            "fan_speed_mode", fan_eid, config=config, entity_obj=self._last_states_cache.get(fan_eid)
        ):
            target_spd = str(fan.get("target_speed", "normal"))
            if fan_eid.startswith("number."):
                step_map = {"normal": 0.0, "speed_1": 1.0, "speed_2": 2.0, "speed_3": 3.0, "speed_4": 4.0}
                step_val = step_map.get(target_spd)
                if step_val is not None:
                    # P2-10 (v1.9.13): record the ACTUAL clamped step.
                    # "normal" (0.0) on a 1..4 entity used to be logged
                    # as "0.0" while the pump really got speed 1.
                    written_val: List[float] = []

                    async def _write_fan_num(target=fan_eid, val=step_val) -> bool:
                        st = await self._ensure_entity_cached(target)
                        if self.is_connected_to_ha and st is None:
                            return False
                        attrs = (st or {}).get("attributes") or {}
                        min_v = _parse_float(attrs.get("min"))
                        max_v = _parse_float(attrs.get("max"))
                        # P2 (v1.9.7): a discrete-step fan entity with min > 0
                        # (e.g. speeds 1..4, no 0/off step) is legitimate. Reject
                        # only unverifiable ranges (missing/negative/inverted
                        # bounds, or max above the 0..4 step scale); clamp the
                        # wanted step into [min, max] instead of skipping the
                        # write entirely (_set_number_if_changed clamps too).
                        if min_v is None or max_v is None or min_v < 0.0 or min_v > max_v or max_v > 4.0:
                            logger.warning(
                                "Skipping write to fan %s: unverified discrete step range (min=%r, max=%r)",
                                target,
                                attrs.get("min"),
                                attrs.get("max"),
                            )
                            return False
                        clamped = min(max(val, min_v), max_v)
                        written_val.append(clamped)
                        return await self._set_number_if_changed(target, clamped, tol=0.2)

                    await _try_write(fan_eid, str(step_val), _write_fan_num, entity_key="fan_speed_mode")
                    if written_val and written_val[0] != step_val:
                        for act in reversed(actions):
                            if act.get("target") == fan_eid:
                                act["value"] = str(written_val[0])
                                break
                        logger.info(
                            "Fan %s: requested step %s clamped to %s (entity min/max)",
                            fan_eid,
                            step_val,
                            written_val[0],
                        )
            else:
                await _try_write(
                    fan_eid,
                    target_spd,
                    lambda target=fan_eid, spd=target_spd: self._select_option_fuzzy_if_changed(target, spd),
                    entity_key="fan_speed_mode",
                )

        # 6. v1.9.22: summer mode is removed and Allow heating (47371) is
        # never turned OFF by the automation. Only a one-time restore: an
        # older version with summer mode ON may have left it OFF, so turn
        # it back ON once (config.allow_heating_restore_pending, set by
        # the config migration) and report it so main can clear the flag.
        self.allow_heating_restored = False
        allow_eid = ent.get("allow_heating_switch") or ""
        if config.get("allow_heating_restore_pending") and not any_failed and not any_skipped and SafetyValidator.entity_target_allowed(
            "allow_heating_switch", allow_eid, config=config, entity_obj=self._last_states_cache.get(allow_eid)
        ):
            if allow_eid.startswith("select."):
                wrote_allow = await _try_write(
                    allow_eid,
                    "auto",
                    lambda target=allow_eid: self._select_option_fuzzy_if_changed(target, "auto"),
                    entity_key="allow_heating_switch",
                )
            else:
                wrote_allow = await _try_write(
                    allow_eid,
                    "on",
                    lambda target=allow_eid: self._trigger_entity_if_changed(target, True),
                    entity_key="allow_heating_switch",
                )
            # Done when the write went through, or the entity was confirmed
            # already ON/Auto in cache (never clear if skipped as unavailable).
            cached_allow = self._last_states_cache.get(allow_eid) or {}
            allow_state = str(cached_allow.get("state", "")).strip().lower()
            already_restored = allow_state in ("on", "true", "1", "auto", "0")
            self.allow_heating_restored = bool(
                wrote_allow
                or (not any_failed and not any_skipped and not any_policy_block and already_restored)
            )

        if not any_failed and not any_policy_block and not self._write_fail_backoff:
            self.last_write_error = None

        # P1-2 (v1.9.13): report partial cycles to main.py so it can
        # withhold _last_write_ts and retry next cycle despite the
        # write interval. Reset at the start of the next call via the
        # assignment below (this line runs on every HA-connected path).
        self.last_apply_any_failed = bool(any_failed or any_skipped)
        self.last_apply_retry_eids = retry_eids
        self.last_apply_curve_written = curve_written

        return actions

    async def capture_pump_backup_snapshot(self, config: Dict[str, Any]) -> Dict[str, Any]:
        """Capture the heat pump's current baseline settings so NibePilot can restore them later."""
        ent = config.get("entities", {})
        ps = config.get("pump_settings", {})
        systems = max(1, min(4, int(config.get("pump_profile", {}).get("climate_systems", 1))))
        now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")

        if not self.is_connected_to_ha:
            snap: Dict[str, Any] = {
                "captured_at": now_iso,
                "source": "simulator",
                "heat_curve_s1": float(ps.get("heat_curve_s1", 7.0)),
                "base_offset_s1": float(self._sim_offset_s1),
                "hotwater_demand_mode": str(self._sim_hw_mode or "normal"),
                "hotwater_period": 20.0,
                "allow_heating": "on",
                "stop_heating_outdoor_c": float(ps.get("stop_heating_outdoor_c", 17.0)),
                "stop_additive_outdoor_c": float(ps.get("stop_additive_outdoor_c", 5.0)),
            }
            if systems >= 2:
                snap["base_offset_s2"] = float(self._sim_offset_s2)
            _record_snapshot_profile(snap, config)
            return snap

        keys_to_read = backup_read_plan(config)

        eids_needed = sorted({str(ent.get(ek) or "").strip() for _, ek, _ in keys_to_read if str(ent.get(ek) or "").strip()})
        fetched: Dict[str, Dict[str, Any]] = {}
        if eids_needed:
            results = await asyncio.gather(*(self._fetch_single_entity(eid) for eid in eids_needed))
            for eid, st_obj, _err in results:
                if st_obj is not None:
                    fetched[eid] = st_obj

        snap = {"captured_at": now_iso, "source": "home_assistant"}
        _record_snapshot_profile(snap, config)
        for snap_key, ent_key, kind in keys_to_read:
            eid = str(ent.get(ent_key) or "").strip()
            if not eid or eid not in fetched:
                continue
            raw_state = fetched[eid].get("state")
            if raw_state is None or str(raw_state).strip().lower() in ("", "unknown", "unavailable", "none"):
                continue
            if kind == "float":
                val = _parse_float(raw_state)
                if val is not None:
                    if snap_key == "hotwater_period" and (not math.isfinite(val) or val <= 0):
                        continue
                    snap[snap_key] = round(val, 2)
            else:
                snap[snap_key] = str(raw_state).strip()

        logger.info("Captured original pump backup snapshot: %s", snap)
        return snap

    async def restore_safe_defaults(
        self,
        config: Dict[str, Any],
        *,
        require_active: bool = False,
        telemetry: Optional[Dict[str, Any]] = None,
        prefer_base_offset: bool = False,
    ) -> List[Dict[str, str]]:
        """Failsafe restore: return pump to saved original backup snapshot (or safe defaults)."""
        self.restore_failures = []
        self.restore_skipped_foreign = []
        # P2 (v1.9.7): when the current profile is unverified but the snapshot
        # records a last verified profile for the same pump, validate/write
        # the restore against that profile — otherwise every target check
        # below would fail closed and the pump would be left changed. The
        # effective config is used for validation only, never persisted.
        if not resolve_mapping_profile(config).get("verified"):
            snapshot_profile = SafetyValidator.restore_snapshot_profile(config)
            if snapshot_profile is not None:
                logger.warning(
                    "Failsafe/backup restore: current profile unverified, "
                    "restoring via last verified snapshot profile '%s'",
                    snapshot_profile.get("id"),
                )
        config = SafetyValidator.restore_effective_config(config)
        block = SafetyValidator.restore_write_block_reason(
            config,
            require_active=require_active,
            telemetry=telemetry,
        )
        if block:
            if self.is_connected_to_ha:
                logger.warning("Failsafe/backup restore blocked by central safety validator: %s", block)
            return []

        actions: List[Dict[str, str]] = []
        ent = config.get("entities", {})
        ps = config.get("pump_settings", {})
        snap = config.get("pump_backup_snapshot") or {}
        systems = max(1, min(4, int(config.get("pump_profile", {}).get("climate_systems", 1))))
        has_backup = has_full_backup_snapshot(snap)

        if not self.is_connected_to_ha:
            if prefer_base_offset:
                if not self.has_active_foreign_hold(ent.get("curve_offset_s1", "")):
                    self._sim_offset_s1 = float(ps.get("base_offset_s1", 0.0))
                if not self.has_active_foreign_hold(ent.get("curve_offset_s2", "")):
                    self._sim_offset_s2 = float(ps.get("base_offset_s2", 0.0))
            else:
                if has_backup and "base_offset_s1" in snap:
                    self._sim_offset_s1 = float(snap["base_offset_s1"])
                elif not has_backup:
                    self._sim_offset_s1 = float(ps.get("base_offset_s1", 0.0))
                if has_backup and "base_offset_s2" in snap:
                    self._sim_offset_s2 = float(snap["base_offset_s2"])
                elif not has_backup:
                    self._sim_offset_s2 = float(ps.get("base_offset_s2", 0.0))
            if has_backup and "hotwater_demand_mode" in snap:
                self._sim_hw_mode = str(snap["hotwater_demand_mode"])
            elif not has_backup:
                self._sim_hw_mode = "normal"
            self._sim_temp_lux = False
            self.restore_failures = []
            return [{"target": "simulator", "value": f"restored_base={self._sim_offset_s1},hw={self._sim_hw_mode}"}]

        self.restore_failures = []

        async def _attempt(target: str, call: Any, *, entity_key: Optional[str] = None) -> bool:
            token = _WRITE_CTX.set((entity_key, config)) if entity_key else None
            try:
                return bool(await call())
            except Exception as exc:
                self.restore_failures.append({"target": target, "error": str(exc)})
                logger.warning("Restore step failed for %s: %s", target, exc)
                return False
            finally:
                if token is not None:
                    _WRITE_CTX.reset(token)

        try:
            for sys_idx in range(1, systems + 1):
                e_key = f"curve_offset_s{sys_idx}"
                snap_key = f"base_offset_s{sys_idx}"
                if not prefer_base_offset and has_backup and snap_key not in snap:
                    continue
                base_val = (
                    float(ps.get(snap_key, 0.0))
                    if prefer_base_offset
                    else float(snap[snap_key] if snap_key in snap else ps.get(snap_key, 0.0))
                )
                c_eid = ent.get(e_key, "")
                if prefer_base_offset and self.has_active_foreign_hold(c_eid):
                    msg_sv = (
                        f"Failsafe vid avstängning: lämnar kurvjustering S{sys_idx} ({c_eid}) orörd "
                        "eftersom paus efter ändring utanför NibePilot är aktiv."
                    )
                    msg_en = (
                        f"Shutdown failsafe: leaving curve offset S{sys_idx} ({c_eid}) untouched "
                        "while foreign-change pause is active."
                    )
                    logger.info("%s / %s", msg_sv, msg_en)
                    self.restore_skipped_foreign.append({
                        "entity_id": c_eid,
                        "key": e_key,
                        "zone": f"S{sys_idx}",
                        "msg_sv": msg_sv,
                        "msg_en": msg_en,
                    })
                    continue
                if SafetyValidator.entity_target_allowed(
                    e_key, c_eid, config=config, entity_obj=self._last_states_cache.get(c_eid)
                ):
                    if await _attempt(c_eid, lambda eid=c_eid, val=base_val: self._set_number_if_changed(eid, val), entity_key=e_key):
                        w_val = self._cached_float(c_eid)
                        actions.append({"target": c_eid, "value": str(w_val if w_val is not None else base_val)})

            hw_p_eid = ent.get("hotwater_period", "")
            snap_hw_period = valid_backup_hw_period(snap)
            if (not has_backup or snap_hw_period is not None or self._hw_period_forced_off) and SafetyValidator.entity_target_allowed(
                "hotwater_period", hw_p_eid, config=config, entity_obj=self._last_states_cache.get(hw_p_eid)
            ):
                period_val = float(snap_hw_period if snap_hw_period is not None else 20.0)
                if await _attempt(hw_p_eid, lambda val=period_val, target=hw_p_eid: self._set_number_if_changed(target, val), entity_key="hotwater_period"):
                    w_hp = self._cached_float(hw_p_eid)
                    actions.append({"target": hw_p_eid, "value": str(w_hp if w_hp is not None else period_val)})
                if not any(f.get("target") == hw_p_eid for f in self.restore_failures):
                    self._hw_period_forced_off = False

            hw_m_eid = ent.get("hotwater_demand_mode", "")
            if (not has_backup or "hotwater_demand_mode" in snap) and SafetyValidator.entity_target_allowed(
                "hotwater_demand_mode", hw_m_eid, config=config, entity_obj=self._last_states_cache.get(hw_m_eid)
            ):
                hw_target = str(snap["hotwater_demand_mode"] if "hotwater_demand_mode" in snap else "normal")
                if await _attempt(hw_m_eid, lambda target=hw_target, eid=hw_m_eid: self._select_option_fuzzy_if_changed(eid, target), entity_key="hotwater_demand_mode"):
                    actions.append({"target": hw_m_eid, "value": hw_target})

            allow_eid = ent.get("allow_heating_switch") or ""
            if (not has_backup or "allow_heating" in snap) and SafetyValidator.entity_target_allowed(
                "allow_heating_switch", allow_eid, config=config, entity_obj=self._last_states_cache.get(allow_eid)
            ):
                if allow_eid.startswith("select."):
                    allow_opt = str(snap["allow_heating"] if "allow_heating" in snap else "auto")
                    if await _attempt(allow_eid, lambda opt=allow_opt: self._select_option_fuzzy_if_changed(allow_eid, opt), entity_key="allow_heating_switch"):
                        actions.append({"target": allow_eid, "value": allow_opt})
                else:
                    allow_raw = str(snap["allow_heating"] if "allow_heating" in snap else "on").strip().lower()
                    allow_bool = allow_raw not in ("off", "false", "0")
                    if await _attempt(allow_eid, lambda turn=allow_bool: self._trigger_entity_if_changed(allow_eid, turn), entity_key="allow_heating_switch"):
                        actions.append({"target": allow_eid, "value": "on" if allow_bool else "off"})

            # Also restore optional pump parameters if they were recorded in the original backup snapshot
            optional_num_restores = [
                ("heat_curve_s1", "heat_curve_write_s1"),
                ("stop_heating_outdoor_c", "stop_heating_write"),
                ("stop_additive_outdoor_c", "stop_additive_write"),
                ("min_supply_s1_c", "min_supply_s1_write"),
                ("max_supply_s1_c", "max_supply_s1_write"),
            ]
            if not prefer_base_offset:
                for snap_k, ent_k in optional_num_restores:
                    opt_eid = ent.get(ent_k, "")
                    if snap_k in snap and SafetyValidator.entity_target_allowed(
                        ent_k, opt_eid, config=config, entity_obj=self._last_states_cache.get(opt_eid)
                    ):
                        v = float(snap[snap_k])
                        if await _attempt(ent[ent_k], lambda eid=ent[ent_k], val=v: self._set_number_if_changed(eid, val), entity_key=ent_k):
                            w_opt = self._cached_float(ent[ent_k])
                            actions.append({"target": ent[ent_k], "value": str(w_opt if w_opt is not None else v)})
        except Exception as exc:
            self.restore_failures.append({"target": "restore", "error": str(exc)})
            logger.warning("Failsafe restore_safe_defaults encountered an error: %s", exc)

        if actions:
            logger.info("Failsafe restored safe pump defaults: %s", actions)
        return actions

    async def apply_manual_pump_setting(
        self,
        config: Dict[str, Any],
        entity_key: str,
        value: Any,
        telemetry: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """v1.9.18: one pump setting changed by the person, after confirming.

        F-series via NibeGW only. Same safety as automation (entity check,
        entity range, never clamped, read-back verification), plus a
        limit on how far one change may go. Returns ok, from, to and a
        bilingual message for the log and the UI.
        """
        def fail(sv: str, en: str) -> Dict[str, Any]:
            return {"ok": False, "message_sv": sv, "message_en": en}

        if entity_key not in MANUAL_WRITE_KEYS:
            return fail("Den inställningen kan inte ändras från NibePilot.", "That setting cannot be changed from NibePilot.")
        ok_p, why_p = manual_write_profile_ok(resolve_mapping_profile(config))
        if not ok_p:
            return fail(f"Ändringen gjordes inte: {why_p}.", "Not changed: manual changes are only available on F-series via NibeGW.")
        block = SafetyValidator.manual_write_block_reason(config, telemetry)
        if block:
            return fail(f"Ändringen gjordes inte: {block}.", f"Not changed: {block}.")
        if not self.is_connected_to_ha:
            return fail("Ändringen gjordes inte: ingen anslutning till Home Assistant.", "Not changed: no connection to Home Assistant.")
        eid = str((config.get("entities") or {}).get(entity_key) or "").strip()
        if not eid:
            return fail("Ändringen gjordes inte: entiteten är inte kopplad.", "Not changed: the entity is not mapped.")
        try:
            new_v = float(value)
        except (TypeError, ValueError):
            return fail("Ogiltigt värde.", "Invalid value.")
        if not math.isfinite(new_v):
            return fail("Ogiltigt värde.", "Invalid value.")
        await self._ensure_entity_cached(eid)
        cur = self._cached_float(eid)
        if cur is None:
            return fail("Ändringen gjordes inte: pumpens nuvarande värde kunde inte läsas.", "Not changed: the pump's current value could not be read.")
        max_delta = MANUAL_WRITE_MAX_DELTA[entity_key]
        if abs(new_v - cur) > max_delta + 1e-9:
            return fail(
                f"Ändringen gjordes inte: högst {max_delta:g} åt gången (nu {cur:g}).",
                f"Not changed: at most {max_delta:g} per change (now {cur:g}).",
            )
        label_sv, label_en, unit = self.MANUAL_LABELS.get(entity_key, (entity_key, entity_key, ""))
        token = _WRITE_CTX.set((entity_key, config))
        try:
            with manual_write_scope():
                if not SafetyValidator.entity_target_allowed(entity_key, eid, config=config, entity_obj=self._last_states_cache.get(eid)):
                    return fail("Ändringen gjordes inte: entiteten klarade inte säkerhetskontrollen.", "Not changed: the entity failed the safety check.")
                prev_err = self.last_error
                changed = await self._set_number_if_changed(eid, new_v)
        except Exception as exc:
            return fail(f"Skrivningen misslyckades: {exc}", f"The write failed: {exc}")
        finally:
            _WRITE_CTX.reset(token)
        if not changed:
            if self.last_error and self.last_error != prev_err:
                return fail(self.last_error, self.last_error)
            return {"ok": True, "changed": False, "from": cur, "to": cur,
                    "message_sv": f"{label_sv} är redan {cur:g}{unit}.", "message_en": f"{label_en} is already {cur:g}{unit}."}
        written = self._cached_float(eid)
        self._record_daily_write(eid, entity_key, cur, written)
        self._queue_verify(eid, entity_key)
        return {
            "ok": True, "changed": True, "from": cur, "to": written, "entity_id": eid,
            "message_sv": f"Du ändrade {label_sv} från {cur:g} till {written:g}{unit} i NibePilot. Pumpens värde kontrolleras om en minut.",
            "message_en": f"You changed {label_en} from {cur:g} to {written:g}{unit} in NibePilot. The pump's value is checked in a minute.",
        }

    async def apply_direct_pump_settings(
        self,
        config: Dict[str, Any],
        changed_ps: Dict[str, Any],
        telemetry: Optional[Dict[str, Any]] = None,
    ) -> List[str]:
        """Write user-initiated direct dial adjustments (curve, offset, stop limits) immediately when in active mode."""
        written: List[str] = []
        ps = config.get("pump_settings", {})
        if "base_offset_s1" in changed_ps:
            self._sim_offset_s1 = float(ps.get("base_offset_s1", 0.0))
        if "base_offset_s2" in changed_ps:
            self._sim_offset_s2 = float(ps.get("base_offset_s2", 0.0))
        if "base_offset_s3" in changed_ps:
            self._sim_offset_s3 = float(ps.get("base_offset_s3", 0.0))
        if "base_offset_s4" in changed_ps:
            self._sim_offset_s4 = float(ps.get("base_offset_s4", 0.0))
        block = SafetyValidator.manual_write_block_reason(config, telemetry)
        if block or not self.is_connected_to_ha:
            if block and self.is_connected_to_ha:
                logger.info("Direct pump write blocked: %s", block)
            return written

        ent = config.get("entities", {})
        profile = resolve_mapping_profile(config)
        is_myuplink_beta = profile.get("control_beta") == "myuplink"
        saf = config.get("safety", {}) or {}
        try:
            max_step = float(saf.get("max_offset_change_per_write", 1.0) or 0.0)
        except (TypeError, ValueError):
            max_step = 1.0
        if max_step <= 0.0:
            max_step = 1.0
        if profile.get("s_control_beta") or profile.get("myuplink_control_beta"):
            max_step = min(max_step, 1.0)
        direct_map = [
            ("heat_curve_s1", "heat_curve_write_s1"),
            ("heat_curve_s2", "heat_curve_write_s2"),
            ("heat_curve_s3", "heat_curve_write_s3"),
            ("heat_curve_s4", "heat_curve_write_s4"),
            ("base_offset_s1", "curve_offset_s1"),
            ("base_offset_s2", "curve_offset_s2"),
            ("base_offset_s3", "curve_offset_s3"),
            ("base_offset_s4", "curve_offset_s4"),
            ("stop_heating_outdoor_c", "stop_heating_write"),
            ("stop_additive_outdoor_c", "stop_additive_write"),
            ("min_supply_s1_c", "min_supply_s1_write"),
            ("max_supply_s1_c", "max_supply_s1_write"),
        ]
        for ps_key, ent_key in direct_map:
            target_eid = ent.get(ent_key, "")
            if ps_key in changed_ps and SafetyValidator.entity_target_allowed(
                ent_key, target_eid, config=config, entity_obj=self._last_states_cache.get(target_eid)
            ):
                target_val = float(ps[ps_key])
                is_offset = ent_key.startswith("curve_offset_s")
                cur_v = self._cached_float(target_eid) if is_offset else None
                if is_offset:
                    if is_myuplink_beta:
                        sp = self.smart_price_adaption_on()
                        if sp:
                            msg = f"myUplink-beta: Smart prisanpassning är på ({sp}). Stäng av den i pumpen eller myUplink, annars styr två system."
                            logger.warning(msg)
                            self.last_write_error = msg
                            continue
                    if cur_v is not None and abs(target_val - cur_v) > max_step:
                        target_val = round(cur_v + (max_step if target_val > cur_v else -max_step), 2)
                    cap_reason = self.daily_cap_block_reason(target_eid, ent_key, target_val, config)
                    if cap_reason:
                        logger.warning("Direktskrivning stoppad av dygnstak: %s", cap_reason)
                        self.last_write_error = f"Dygnstak: {cap_reason}"
                        continue
                token = _WRITE_CTX.set((ent_key, config))
                try:
                    if await self._set_number_if_changed(target_eid, target_val):
                        written_v = self._cached_float(target_eid)
                        actual_str = str(written_v) if written_v is not None else str(target_val)
                        written.append(f"{ps_key}={actual_str}")
                        if is_offset:
                            self._record_daily_write(target_eid, ent_key, cur_v, written_v)
                            self._queue_verify(target_eid, ent_key, MYUPLINK_BETA_VERIFY_GIVE_UP_SEC if is_myuplink_beta else None)
                except Exception as exc:
                    self.last_error = f"Direct write failed ({target_eid}): {exc}"
                    logger.error("Failed direct write %s -> %s: %s", ps_key, target_eid, exc)
                finally:
                    _WRITE_CTX.reset(token)
        return written

    async def sync_quick_modes_to_ha(
        self,
        config: Dict[str, Any],
        changed_qm: Dict[str, Any],
        telemetry: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Immediately mirror the Bortaläge switch to Home Assistant when in active mode."""
        if SafetyValidator.manual_write_block_reason(config, telemetry) or not self.is_connected_to_ha:
            return
        ent = config.get("entities", {})
        if "away_mode_enabled" in changed_qm and ent.get("away_mode_entity"):
            away_eid = ent["away_mode_entity"]
            if away_eid.startswith(("switch.", "input_boolean.")):
                try:
                    await self._sync_away_mode_switch_if_changed(away_eid, bool(changed_qm["away_mode_enabled"]))
                except Exception as exc:
                    logger.warning("Failed syncing away_mode_entity %s: %s", away_eid, exc)

    async def trigger_manual_hotwater_boost(
        self,
        config: Dict[str, Any],
        telemetry: Optional[Dict[str, Any]] = None,
    ) -> bool:
        block = SafetyValidator.manual_write_block_reason(config, telemetry)
        if block:
            if self.is_connected_to_ha:
                logger.info("Manual hot water boost blocked: %s", block)
                return False
        self._sim_temp_lux = True
        self._sim_hw_boost_until = time.time() + 180.0
        if config.get("operation_mode") == "active" and self.is_connected_to_ha:
            ent = config.get("entities", {})
            lux_eid = ent.get("hotwater_temp_lux", "")
            if not SafetyValidator.entity_target_allowed(
                "hotwater_temp_lux", lux_eid, config=config, entity_obj=self._last_states_cache.get(lux_eid)
            ):
                logger.info("Manual hot water boost blocked: otillåten målentitet")
                return False
            if lux_eid:
                token = _WRITE_CTX.set(("hotwater_temp_lux", config))
                try:
                    if lux_eid.startswith("number."):
                        await self._set_number_if_changed(lux_eid, 4.0)
                    elif lux_eid.startswith("select."):
                        await self._select_option_fuzzy_if_changed(lux_eid, "one_time")
                    else:
                        await self._trigger_entity_if_changed(lux_eid, True, force_button=True)
                except Exception as exc:
                    self.last_error = f"Boost write failed ({lux_eid}): {exc}"
                    logger.error("Manual hotwater boost failed on %s: %s", lux_eid, exc)
                    return False
                finally:
                    _WRITE_CTX.reset(token)
        return True

    async def publish_status_sensors(self, config: Dict[str, Any], evaluation: Dict[str, Any]) -> None:
        """Publish NibePilot status entities back into Home Assistant via Core API ONLY when changed."""
        if not self.is_connected_to_ha or not config.get("ha_publish", {}).get("enabled", True):
            return
        # P3-6 (v1.9.13): only publish when the mapping profile is
        # verified. Previously status sensors were POSTed to HA every
        # cycle even in simulation with an unverified profile. Simulation
        # with a verified profile still publishes (unchanged behaviour);
        # these are status sensors, never pump writes.
        mp = resolve_mapping_profile(config)
        if not mp.get("verified"):
            logger.debug("Skipping status sensor publish: unverified mapping profile")
            return
        prefix = re.sub(r"[^a-z0-9_]", "_", str(config["ha_publish"].get("entity_prefix", "nibepilot")).lower())
        comb = evaluation.get("combined", {})
        price = evaluation.get("price", {})
        hw = evaluation.get("hotwater", {})
        hw_ctrl = can_control_hotwater(config, mp)
        status = evaluation.get("status")
        if isinstance(status, dict) and isinstance(status.get("sv"), dict) and isinstance(status.get("en"), dict):
            sv_st = status["sv"]
            en_st = status["en"]
            headline_sv = str(sv_st.get("headline") or "")
            headline_en = str(en_st.get("headline") or "")
            details_sv = str(sv_st.get("details") or "")
            details_en = str(en_st.get("details") or "")
            summary_sv = " ".join(x for x in (headline_sv, str(sv_st.get("why") or ""), str(sv_st.get("hotwater") or "")) if x)
            summary_en = " ".join(x for x in (headline_en, str(en_st.get("why") or ""), str(en_st.get("hotwater") or "")) if x)
            if hw_ctrl:
                raw_hw_mode = str(hw.get("demand_mode", "normal"))
                hw_state = "minimise" if raw_hw_mode == "blocked" else raw_hw_mode
                hw_label_sv = _hw_mode_label(raw_hw_mode, True)
                hw_label_en = _hw_mode_label(raw_hw_mode, False)
                hw_temp_lux = hw.get("trigger_temp_lux", False)
            else:
                hw_state = "pump_controlled"
                hw_label_sv = "Styrs av pumpen"
                hw_label_en = "Controlled by the pump"
                hw_temp_lux = False
        else:
            headline_sv = ""
            headline_en = ""
            details_sv = ""
            details_en = ""
            summary_sv = str(evaluation.get("summary_sv", "") or "")
            summary_en = str(evaluation.get("summary_en", "") or "")
            if hw_ctrl:
                raw_hw_mode = str(hw.get("demand_mode", "normal"))
                hw_state = "minimise" if raw_hw_mode == "blocked" else raw_hw_mode
                hw_label_sv = _hw_mode_label(raw_hw_mode, True)
                hw_label_en = _hw_mode_label(raw_hw_mode, False)
                hw_temp_lux = hw.get("trigger_temp_lux", False)
            else:
                hw_state = "pump_controlled"
                hw_label_sv = "Styrs av pumpen"
                hw_label_en = "Controlled by the pump"
                hw_temp_lux = False
                hw_note_sv = "Varmvatten: styrs av pumpen"
                hw_note_en = "Hot water: controlled by the pump"
                raw_hw_sv = str(hw.get("reason_sv") or "").strip()
                raw_hw_en = str(hw.get("reason_en") or "").strip()
                if raw_hw_sv and raw_hw_sv in summary_sv:
                    summary_sv = summary_sv.replace(raw_hw_sv, hw_note_sv)
                if raw_hw_en and raw_hw_en in summary_en:
                    summary_en = summary_en.replace(raw_hw_en, hw_note_en)
                if hw.get("enabled"):
                    if hw_note_sv not in summary_sv:
                        summary_sv = f"{summary_sv} • {hw_note_sv}" if summary_sv else hw_note_sv
                    if hw_note_en not in summary_en:
                        summary_en = f"{summary_en} • {hw_note_en}" if summary_en else hw_note_en

        status_attrs: Dict[str, Any] = {
            "friendly_name": "NibePilot Status",
            "icon": "mdi:heat-pump",
            "summary_sv": summary_sv,
            "summary_en": summary_en,
            "heater_guard_active": comb.get("heater_guard_active", False),
        }
        if headline_sv or headline_en or details_sv or details_en:
            status_attrs["headline_sv"] = headline_sv
            status_attrs["headline_en"] = headline_en
            status_attrs["details_sv"] = details_sv
            status_attrs["details_en"] = details_en

        sensors = [
            (
                f"sensor.{prefix}_status",
                evaluation.get("mode", "simulation"),
                status_attrs,
            ),
            (
                f"sensor.{prefix}_offset_s1",
                comb.get("offset_s1", 0.0),
                {
                    "friendly_name": "NibePilot Kurvjustering S1",
                    "unit_of_measurement": "K",
                    "icon": "mdi:chart-bell-curve-cumulative",
                    "indoor_component": evaluation.get("indoor", {}).get("offset_s1", 0.0),
                    "weather_component": evaluation.get("weather", {}).get("offset", 0.0),
                    "price_component": price.get("offset", 0.0),
                },
            ),
            (
                f"sensor.{prefix}_hotwater_mode",
                hw_state,
                {
                    "friendly_name": "NibePilot Varmvattenläge",
                    "icon": "mdi:water-boiler",
                    "temp_lux": hw_temp_lux,
                    "label_sv": hw_label_sv,
                    "label_en": hw_label_en,
                },
            ),
        ]
        # v1.9.15: publish the price NibePilot actually uses, with its source
        # and the plan, so it shows up in Home Assistant too.
        if price.get("current_price") is not None:
            sensors.append((
                f"sensor.{prefix}_elpris",
                price.get("current_price"),
                {
                    "friendly_name": "NibePilot Elpris",
                    "unit_of_measurement": "SEK/kWh",
                    "icon": "mdi:cash-clock",
                    "level": price.get("level", ""),
                    "source": price.get("source", ""),
                    "avg_price": price.get("avg_price"),
                    "min_price": price.get("min_price"),
                    "max_price": price.get("max_price"),
                },
            ))
        for eid, state_val, attrs in sensors:
            try:
                await self._http("POST", f"/states/{eid}", {"state": str(state_val), "attributes": attrs})
            except Exception as exc:
                logger.debug("Status sensor publish failed for %s: %s", eid, exc)
