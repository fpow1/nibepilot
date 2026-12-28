"""NibePilot Async HTTP/Ingress Server & Background Control Loop.

Zero external Python dependencies (pure Python 3.9+ stdlib) for instant
multi-arch Home Assistant builds and rock-solid reliability.
"""

from __future__ import annotations

import asyncio
import re
import hmac
import json
import math
import mimetypes
import os
import signal
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_APP_ROOT = Path(__file__).resolve().parent.parent
if str(_APP_ROOT) not in sys.path:
    sys.path.insert(0, str(_APP_ROOT))

from backend.config_store import ConfigStore, export_config_defaults_for_client
from backend.engine.advisor import evaluate_advisor
from backend.engine.controller import ControlEngine, parse_local_return_ts
from backend.engine.explain import explain_cycle_split
from backend.engine.heat_stop_watch import NOTIFICATION_ID as HEAT_STOP_NOTIFICATION_ID, HeatStopWatch
from backend.engine.safety_validator import SafetyValidator
from backend.engine.status_text import _priority_kind, build_status, classify_safety_block
from backend.entity_specs import (
    can_control_hotwater,
    export_connection_profiles_for_client,
    export_entity_specs_for_client,
    gate_context_from_config,
    resolve_mapping_profile,
)
from backend.ha_common import _parse_float, has_full_backup_snapshot, valid_backup_hw_period
from backend.ha_client import (
    NON_ACKABLE_ALARM_CODES,
    HomeAssistantClient,
    backup_snapshot_needs_fill,
    merge_backup_snapshot,
)
from backend.history_store import HistoryStore
from backend.pump_models import cop_available, export_catalog_for_client, pump_self_measures_consumption
from backend.providers.price_provider import PriceProvider
from backend.providers.weather_provider import WeatherProvider
from backend.tz_util import configure_logging, local_dt, set_default_timezone
from backend import weekly_report
from backend.engine import compressor_health
from backend.engine.write_governor import compressor_starts_signal

logger = configure_logging()

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
_VERSION_RE = re.compile(r'^\s*version\s*:\s*["\']?([^"\'\s#]+)')


def _read_addon_version() -> str:
    """Read the add-on version string from config.yaml without YAML dependencies."""
    cfg_path = _APP_ROOT / "config.yaml"
    try:
        for line in cfg_path.read_text(encoding="utf-8").splitlines():
            m = _VERSION_RE.match(line)
            if m:
                return m.group(1).strip()
    except OSError:
        pass
    return "unknown"


APP_VERSION = _read_addon_version()
MAX_HEADER_BYTES = 16 * 1024
MAX_BODY_BYTES = 1024 * 1024  # 1 MB safety cap
MAX_TRAILER_LINES = 32
MAX_TRAILER_BYTES = 8 * 1024
REQUEST_TOTAL_TIMEOUT_S = 15.0


class HttpRequestError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class NibePilotApp:
    """Coordinates configuration, HA communication, control cycles, and API requests."""

    def __init__(self, data_dir: Optional[str] = None) -> None:
        self.config_store = ConfigStore(data_dir=data_dir)
        resolved_data_dir = str(self.config_store.path.parent)
        self.history_store = HistoryStore(data_dir=resolved_data_dir)
        self.ha = HomeAssistantClient()
        self.weather_provider = WeatherProvider()
        self.price_provider = PriceProvider()
        self.engine = ControlEngine(data_dir=resolved_data_dir, seed_demo=not self.ha.is_connected_to_ha)

        self.ha_info: Dict[str, Any] = {}
        self.latest_telemetry: Dict[str, Any] = {}
        self.latest_evaluation: Dict[str, Any] = {}
        self._last_write_ts: float = 0.0
        self._last_cycle_ts: float = 0.0
        # P1-2 (v1.9.13): a cycle with a failed/skipped write retries on
        # the next cycle despite the write interval (passed as force_write
        # to the validator until one full cycle succeeds).
        self._write_retry_pending: bool = False
        self._retry_eids: set = set()
        self._last_stale_block_sig: str = ""
        self._last_curve_block_sig: str = ""
        # v1.9.38: after an add-on or HA start the Nibe alarm entity is often
        # unavailable for a minute or two. Writes stay blocked, but the
        # "alarm status unknown" block is only logged if it outlasts this grace.
        self._alarm_grace_from: float = time.monotonic()
        # v1.9.51 (#76/#1): external target fallback log gate & notify rate limit.
        self._ext_target_fallback_logged: bool = False
        self._write_notify_sent_ts: List[float] = []
        self._pending_notify_tasks: set = set()
        # v1.9.54: alert-only heat-stop watchdog (in memory, resets on restart).
        self.heat_stop_watch = HeatStopWatch()
        self._heat_stop_user_notified: bool = False
        # v1.9.55: foreign-change persistent notification state per zone (1..4).
        self._foreign_notify_state: Dict[int, Dict[str, Any]] = {}
        self._foreign_seen_seq: int = 0
        # v1.9.60: transition trackers for away-off log (#97) and HW charging under Minimise.
        self._prev_away_active: Optional[bool] = None
        self._hw_charge_during_minimise: bool = False
        # Created lazily by _get_eval_lock(): asyncio.Lock() binds the
        # running event loop at creation on Python 3.9, and __init__ runs
        # without one (tests construct the app synchronously). Creating
        # it here raised RuntimeError on 3.9 while 3.10+ silently worked.
        self._eval_lock: Optional[asyncio.Lock] = None

        init_tz = self.config_store.get().get("location", {}).get("time_zone")
        if init_tz:
            set_default_timezone(init_tz)
        self.ha.set_state_dir(resolved_data_dir)
        # v1.9.55: remember active foreign-change holds loaded from disk so
        # already-sent alerts are dismissed without duplicates, while alerts
        # that never succeeded before restart are retried on the next cycle.
        _is_en_boot = str(self.config_store.get().get("language") or "sv").strip().lower() == "en"
        for _hold in getattr(self.ha, "_foreign_hold", {}).values():
            _key = str(_hold.get("key") or "")
            if _key.startswith("curve_offset_s") and _key[-1:].isdigit():
                _sys_idx = int(_key[-1])
                if 1 <= _sys_idx <= 4:
                    if _hold.get("notified", True):
                        self._foreign_notify_state[_sys_idx] = {
                            "notification_id": f"nibepilot_foreign_change_s{_sys_idx}",
                            "title": "",
                            "message": "",
                            "sent": True,
                            "last_attempt_ts": None,
                            "user_notified": True,
                            "_seq": 0,
                        }
                    else:
                        _title, _msg = self._format_foreign_change_notification(
                            _sys_idx,
                            _hold.get("ours"),
                            _hold.get("to"),
                            float(_hold.get("pause_h", 0.75)),
                            _is_en_boot,
                            ours_v=_hold.get("ours"),
                        )
                        self._foreign_notify_state[_sys_idx] = {
                            "notification_id": f"nibepilot_foreign_change_s{_sys_idx}",
                            "title": _title,
                            "message": _msg,
                            "sent": False,
                            "last_attempt_ts": None,
                            "user_notified": False,
                            "_seq": 0,
                        }

        if not self.ha.is_connected_to_ha:
            self.history_store.seed_demo_if_empty()

        # The virtual RMU-40 mirror was removed. Users who had it on get the
        # notice once in the decision log; the cleaned config is already saved.
        if getattr(self.config_store, "rmu40_removed_notice", False):
            self.history_store.log_decision(
                self.config_store.get().get("operation_mode", "simulation"),
                "safety",
                "RMU-40-spegling är borttagen ur NibePilot och har stängts av. Inomhusregleringen använder fortfarande din rumsgivare. Kontrollera att pumpens egen rumsgivare (BT50 / meny 5.2) och eventuell NibeGW-inställning för RMU-40 står som du vill.",
                "The RMU-40 mirror was removed from NibePilot and has been turned off. Indoor control still uses your room sensor. Please check that the pump's own room sensor (BT50 / menu 5.2) and any NibeGW RMU-40 setting are configured as you want.",
            )

    async def initialize(self) -> None:
        self.ha_info = await self.ha.fetch_ha_config()
        cfg = self.config_store.get()
        if self.ha_info.get("connected"):
            loc_patch: Dict[str, Any] = {}
            if self.ha_info.get("time_zone"):
                loc_patch["time_zone"] = self.ha_info["time_zone"]
                set_default_timezone(self.ha_info["time_zone"])
            cur_loc = cfg.get("location") or {}
            try:
                cur_lat = float(cur_loc.get("latitude", 59.3293))
                cur_lon = float(cur_loc.get("longitude", 18.0686))
                cur_is_default = abs(cur_lat - 59.3293) < 1e-4 and abs(cur_lon - 18.0686) < 1e-4
            except (TypeError, ValueError):
                cur_is_default = True
            raw_ha_lat = self.ha_info.get("latitude")
            raw_ha_lon = self.ha_info.get("longitude")
            try:
                ha_lat = None if isinstance(raw_ha_lat, bool) or raw_ha_lat is None else float(raw_ha_lat)
                ha_lon = None if isinstance(raw_ha_lon, bool) or raw_ha_lon is None else float(raw_ha_lon)
            except (TypeError, ValueError):
                ha_lat = None
                ha_lon = None
            ha_coords_valid = (
                ha_lat is not None
                and ha_lon is not None
                and math.isfinite(ha_lat)
                and math.isfinite(ha_lon)
                and -90.0 <= ha_lat <= 90.0
                and -180.0 <= ha_lon <= 180.0
            )
            ha_differs_from_default = ha_coords_valid and (
                abs(ha_lat - 59.3293) >= 1e-4 or abs(ha_lon - 18.0686) >= 1e-4
            )
            if ha_coords_valid and (not cfg.get("wizard_completed") or (cur_is_default and ha_differs_from_default)):
                loc_patch["latitude"] = ha_lat
                loc_patch["longitude"] = ha_lon
            if loc_patch:
                self.config_store.update({"location": loc_patch})
        await self.run_cycle(force_write=False)

    def _sync_pump_readbacks_into_config(self, cfg: Dict[str, Any], tel: Dict[str, Any]) -> Dict[str, Any]:
        """Two-way sync: reflect physical Nibe dial/menu changes back into pump_settings."""
        if not self.ha.is_connected_to_ha:
            return cfg

        ps = cfg.get("pump_settings", {})
        qm = cfg.get("quick_modes", {})
        auto_heat_on = (
            bool(cfg.get("indoor", {}).get("enabled"))
            or bool(cfg.get("weather", {}).get("enabled"))
            or bool(cfg.get("price", {}).get("enabled"))
            or bool(cfg.get("solar", {}).get("enabled"))
            or bool(cfg.get("price", {}).get("peak_shaving_enabled"))
            or bool(qm.get("away_mode_enabled"))
            or bool(tel.get("away_mode"))
        )
        ps_patch: Dict[str, Any] = {}

        # Always mirror physical curve slope & stop temperatures when readable from HA
        for tel_key, ps_key in (
            ("heat_curve_s1", "heat_curve_s1"),
            ("heat_curve_s2", "heat_curve_s2"),
            ("heat_curve_s3", "heat_curve_s3"),
            ("heat_curve_s4", "heat_curve_s4"),
            ("stop_heating_outdoor_c", "stop_heating_outdoor_c"),
            ("stop_additive_outdoor_c", "stop_additive_outdoor_c"),
        ):
            v = tel.get(tel_key)
            if v is not None and abs(float(v) - float(ps.get(ps_key, v))) >= 0.1:
                ps_patch[ps_key] = float(v)
        # v1.9.18: min/max supply S1 are not telemetry, but the mapped
        # entities are read every cycle; mirror them so the settings page
        # shows the pump's real values.
        ents = cfg.get("entities", {}) or {}
        for ent_key, ps_key in (("min_supply_s1_write", "min_supply_s1_c"), ("max_supply_s1_write", "max_supply_s1_c")):
            eid = str(ents.get(ent_key) or "").strip()
            v = self.ha._cached_float(eid) if eid and hasattr(self.ha, "_cached_float") else None
            if v is not None and abs(float(v) - float(ps.get(ps_key, v))) >= 0.1:
                ps_patch[ps_key] = float(v)

        # When automatic curve modulation is OFF, also mirror physical curve offset changes from the pump!
        if not auto_heat_on:
            for tel_key, ps_key in (
                ("current_offset_s1", "base_offset_s1"),
                ("current_offset_s2", "base_offset_s2"),
                ("current_offset_s3", "base_offset_s3"),
                ("current_offset_s4", "base_offset_s4"),
            ):
                v = tel.get(tel_key)
                if v is not None and abs(float(v) - float(ps.get(ps_key, v))) >= 0.1:
                    ps_patch[ps_key] = float(v)

        if ps_patch:
            try:
                logger.info("Synced physical pump setting changes from HA: %s", ps_patch)
                return self.config_store.update({"pump_settings": ps_patch})
            except ValueError as exc:
                logger.warning("Skipping invalid physical pump readback in batch (%s); retrying valid keys individually", exc)
                cur_cfg = cfg
                for ps_key, ps_val in ps_patch.items():
                    try:
                        cur_cfg = self.config_store.update({"pump_settings": {ps_key: ps_val}})
                    except ValueError as item_exc:
                        logger.warning("Ignored out-of-range pump readback %s=%r: %s", ps_key, ps_val, item_exc)
                return cur_cfg
        return cfg

    def _safe_evaluate(
        self,
        cfg: Dict[str, Any],
        telemetry: Dict[str, Any],
        weather_fc: List[Dict[str, Any]],
        price_slots: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """P3-9 (v1.9.13): an exception in evaluate() used to abort the
        whole cycle with no safe answer (and no status-sensor publish).
        Fall back to base offsets with no modulation and keep the cycle
        running; the failure is logged visibly in the decision log.
        """
        try:
            return self.engine.evaluate(cfg, telemetry, weather_fc, price_slots)
        except Exception as exc:
            logger.exception("Control evaluation failed, falling back to safe base offsets: %s", exc)
            ps = cfg.get("pump_settings", {})
            base = {f"offset_s{i}": float(ps.get(f"base_offset_s{i}", 0.0)) for i in (1, 2, 3, 4)}
            self.history_store.log_decision(
                cfg.get("operation_mode", "simulation"),
                "safety",
                f"Utvärderingen kraschade ({exc}) — säker grundkurva används tills vidare.",
                f"Evaluation crashed ({exc}) — safe base curve used until further notice.",
            )
            return {
                "timestamp": time.time(),
                "mode": cfg.get("operation_mode", "simulation"),
                "away": {},
                "indoor": {"enabled": False, "offset_s1": 0.0},
                "weather": {"enabled": False, "offset": 0.0},
                "price": {"enabled": False, "offset": 0.0, "current_price": None, "cold_damp_factor": 1.0},
                "solar": {"enabled": False, "active": False},
                "combined": {
                    "auto_heating_enabled": False,
                    "alarm_paused": False,
                    "dm_override": None,
                    "curve_blocked_zones": [],
                    **base,
                },
                "hotwater": {"enabled": False},
                "vv_ai": {},
                "fan": {"enabled": False, "applicable": False},
                "diagnostics": {},
                "schedule": [],
                "evaluation_failed": True,
                "summary_sv": "Utvärderingen misslyckades — säker grundkurva används.",
                "summary_en": "Evaluation failed — safe base curve in use.",
            }

    def _get_eval_lock(self) -> asyncio.Lock:
        """Return the eval lock, creating it on first use inside the running loop."""
        if self._eval_lock is None:
            self._eval_lock = asyncio.Lock()
        return self._eval_lock

    def build_weekly_report(self, now_ts: Optional[float] = None, freq: Optional[str] = None) -> Dict[str, Any]:
        """Summary of the previous full week or month (see weekly_report.py).
        v1.9.22 weekly; v1.9.23 follows report_frequency (preview uses
        weekly when the report is off); v1.9.58 adds full-day thresholds,
        previous-period comparison, and decision-log coverage checks."""
        cfg = self.config_store.get()
        now = time.time() if now_ts is None else float(now_ts)
        tz = (cfg.get("location") or {}).get("time_zone")
        if freq is None:
            freq = weekly_report.report_frequency(cfg)
        period = "monthly" if freq == "monthly" else "weekly"
        _key, first, last, start_ts, end_ts = weekly_report.previous_period(now, tz, period)
        span = 31 if period == "monthly" else 7
        history_days = max(95, 2 * span + 33) if period == "monthly" else 2 * span + 15
        rows = self.history_store.get_daily_history(days=history_days, tz_name=tz).get("days", [])
        counts = self.history_store.count_decisions(start_ts, end_ts)
        earliest_ts = self.history_store.earliest_decision_ts()
        has_prior = self.history_store.has_any_daily_data_before(first)
        comp = None
        try:
            comp_days = self.history_store.compressor_days(2 * span + 10)
            this_p = [d for d in comp_days if first <= d["day"] <= last]
            prev_p = [d for d in comp_days if d["day"] < first][-len(this_p or [0] * span):]
            comp = {"this": compressor_health.week_summary(this_p), "prev": compressor_health.week_summary(prev_p)}
        except Exception:
            comp = None
        rep = weekly_report.build_report(
            rows,
            counts,
            cfg,
            now,
            compressor=comp,
            freq=period,
            decision_log_earliest_ts=earliest_ts,
            has_prior_data=has_prior,
        )
        rep["frequency"] = freq
        return rep

    async def send_weekly_report(self, now_ts: Optional[float] = None) -> Dict[str, Any]:
        rep = self.build_weekly_report(now_ts)
        if rep.get("insufficient_data"):
            return {**rep, "sent": False}
        sent = await self.ha.create_notification(rep["title"], rep["message"], weekly_report.NOTIFICATION_ID)
        rep["sent"] = bool(sent)
        if sent:
            self.config_store.update({"weekly_report_last_week": rep["week"]})
        return rep

    async def maybe_send_weekly_report(self, now_ts: Optional[float] = None) -> Optional[Dict[str, Any]]:
        cfg = self.config_store.get()
        freq = weekly_report.report_frequency(cfg)
        if freq == "off" or not self.ha.is_connected_to_ha:
            return None
        now = time.time() if now_ts is None else float(now_ts)
        tz = (cfg.get("location") or {}).get("time_zone")
        if weekly_report.is_due_period(now, tz, str(cfg.get("weekly_report_last_week") or ""), freq) is None:
            return None
        rep = self.build_weekly_report(now)
        if rep.get("insufficient_data"):
            # Mark period done so it is not retried every cycle (v1.9.58 L3).
            self.config_store.update({"weekly_report_last_week": rep["week"]})
            return {**rep, "sent": False, "skipped": True}
        return await self.send_weekly_report(now)

    async def _dispatch_write_notifications(self, cfg: Dict[str, Any], now_ts: Optional[float] = None) -> int:
        """v1.9.51 (#1) / v1.9.55: notify configured script.*/notify.* only after confirmed read-back."""
        confirmed = self.ha.pop_confirmed_writes() if hasattr(self.ha, "pop_confirmed_writes") else []
        if not confirmed:
            return 0
        # v1.9.55 (Del A): drop confirmed writes where from and to are equal
        # (numeric comparison when both parse as numbers, else string).
        real_changes: List[Dict[str, Any]] = []
        for entry in confirmed:
            from_v = entry.get("from")
            to_v = entry.get("to")
            if from_v is not None and to_v is not None and HomeAssistantClient._states_match(from_v, to_v):
                continue
            real_changes.append(entry)
        if not real_changes:
            return 0
        safety = cfg.get("safety") or {}
        if not safety.get("write_notify_enabled"):
            return 0
        target = str(safety.get("write_notify_target") or "").strip()
        if not re.fullmatch(r"(?:script|notify)\.[a-z0-9_]+", target):
            return 0
        now = float(now_ts if now_ts is not None else time.time())
        max_per_h = max(1, min(30, int(safety.get("write_notify_max_per_hour", 6) or 6)))
        self._write_notify_sent_ts = [ts for ts in self._write_notify_sent_ts if now - ts < 3600.0]
        if len(self._write_notify_sent_ts) >= max_per_h:
            return 0
        lang = str(cfg.get("language") or "sv").strip().lower()
        is_en = lang == "en"
        item = real_changes[-1]
        key = str(item.get("key") or item.get("entity_id") or "")
        from_v = item.get("from")
        to_v = str(item.get("to") or "")
        labels_sv = {
            "curve_offset_s1": "Kurvjustering S1",
            "curve_offset_s2": "Kurvjustering S2",
            "curve_offset_s3": "Kurvjustering S3",
            "curve_offset_s4": "Kurvjustering S4",
            "hotwater_demand_mode": "Varmvattenläge",
            "hotwater_temp_lux": "Tillfällig lyx",
            "hotwater_period": "VV-period",
            "fan_speed_mode": "Fläktsteg",
            "allow_heating_switch": "Tillåt värme",
        }
        labels_en = {
            "curve_offset_s1": "Curve offset S1",
            "curve_offset_s2": "Curve offset S2",
            "curve_offset_s3": "Curve offset S3",
            "curve_offset_s4": "Curve offset S4",
            "hotwater_demand_mode": "Hot water mode",
            "hotwater_temp_lux": "Temporary lux",
            "hotwater_period": "HW period",
            "fan_speed_mode": "Fan speed",
            "allow_heating_switch": "Allow heating",
        }
        label = (labels_en if is_en else labels_sv).get(key, key)
        if len(real_changes) > 1:
            title = "NibePilot: Pump updated" if is_en else "NibePilot: Pumpen uppdaterad"
            change_txt = f"{label}: {from_v} → {to_v}" if from_v is not None else f"{label}: {to_v}"
            msg = f"{len(real_changes)} confirmed changes (latest: {change_txt})" if is_en else f"{len(real_changes)} bekräftade ändringar (senaste: {change_txt})"
        else:
            title = "NibePilot: Pump updated" if is_en else "NibePilot: Pumpen uppdaterad"
            msg = f"{label}: {from_v} → {to_v}" if from_v is not None else f"{label}: {to_v}"
        # v1.9.51 (#1): count every attempt (including timeouts/errors) against the hourly
        # cap and dispatch outside the control cycle so slow scripts never stall control.
        self._write_notify_sent_ts.append(now)

        async def _send() -> None:
            try:
                await self.ha.call_notify_target(target, title, msg)
            except Exception as exc:
                logger.warning("Failed to send confirmed write notification to %s: %s", target, exc)

        task = asyncio.create_task(_send())
        self._pending_notify_tasks.add(task)
        task.add_done_callback(self._pending_notify_tasks.discard)
        return 1

    async def _update_heat_stop_watch(
        self,
        cfg: Dict[str, Any],
        telemetry: Dict[str, Any],
        evaluation: Dict[str, Any],
        now_ts: float,
    ) -> None:
        """v1.9.54: read-only alert when the pump stops heating for 2 hours.

        Runs in active, simulation, and paused modes. Never writes to the pump,
        never alters curve offsets, never counts against write_notify_max_per_hour,
        and never aborts the control cycle if any step raises.
        """
        try:
            safety = cfg.get("safety") or {}
            enabled = bool(safety.get("heat_stop_alert_enabled", True))
            res = self.heat_stop_watch.observe(telemetry, evaluation, now_ts=now_ts, enabled=enabled)
            op_mode = str(cfg.get("operation_mode") or "simulation")
            is_en = str(cfg.get("language") or "sv").strip().lower() == "en"

            if res.get("started"):
                self.history_store.log_decision(
                    op_mode,
                    "safety",
                    f"{res['title_sv']}. {res['msg_sv']}",
                    f"{res['title_en']}. {res['msg_en']}",
                )
                self._heat_stop_user_notified = False

            if res.get("should_notify"):
                title = str(res["title_en"] if is_en else res["title_sv"])
                msg = str(res["msg_en"] if is_en else res["msg_sv"])
                ok = False
                try:
                    ok = bool(await self.ha.create_notification(title, msg, HEAT_STOP_NOTIFICATION_ID))
                except Exception as exc:
                    logger.warning("Heat stop alert: failed to create HA notification: %s", exc)
                    ok = False
                self.heat_stop_watch.mark_notify_attempt(now_ts, ok)

                if not self._heat_stop_user_notified and safety.get("write_notify_enabled"):
                    target = str(safety.get("write_notify_target") or "").strip()
                    if re.fullmatch(r"(?:script|notify)\.[a-z0-9_]+", target):
                        self._heat_stop_user_notified = True

                        async def _send_heat_stop() -> None:
                            try:
                                await self.ha.call_notify_target(target, title, msg)
                            except Exception as exc:
                                logger.warning("Heat stop alert: failed to send notification to %s: %s", target, exc)

                        task = asyncio.create_task(_send_heat_stop())
                        self._pending_notify_tasks.add(task)
                        task.add_done_callback(self._pending_notify_tasks.discard)

            if res.get("recovered"):
                self.history_store.log_decision(
                    op_mode,
                    "safety",
                    str(res.get("log_sv") or ""),
                    str(res.get("log_en") or ""),
                )
                self._heat_stop_user_notified = False

            if res.get("dismiss"):
                try:
                    await self.ha.dismiss_notification(HEAT_STOP_NOTIFICATION_ID)
                except Exception as exc:
                    logger.warning("Heat stop alert: failed to dismiss HA notification: %s", exc)
        except Exception as exc:
            logger.warning("Heat stop watch error: %s", exc)

    ALARM_STARTUP_GRACE_SEC = 180.0
    FOREIGN_NOTIFY_RETRY_SEC = 600.0

    def _mark_alarm_startup_grace(self, telemetry: Dict[str, Any]) -> None:
        """v1.9.38: flag an unknown alarm status within ALARM_STARTUP_GRACE_SEC
        of the add-on start or of HA answering again after a connection loss."""
        now_m = time.monotonic()
        if getattr(self.ha, "_last_read_had_conn_errors", False):
            self._alarm_grace_from = now_m
        telemetry["alarm_startup_grace"] = bool(telemetry.get("alarm_unknown")) and (
            now_m - self._alarm_grace_from
        ) < self.ALARM_STARTUP_GRACE_SEC

    async def run_cycle(self, force_write: bool = False) -> Dict[str, Any]:
        async with self._get_eval_lock():
            cfg = self.config_store.get()
            set_default_timezone(cfg.get("location", {}).get("time_zone"))

            telemetry, extras = await self.ha.read_telemetry(cfg)
            extras = extras or {}
            self._mark_alarm_startup_grace(telemetry)
            cfg = self._handle_new_verify_failures(cfg)
            await self._process_foreign_change_notifications(cfg)
            await self._dispatch_write_notifications(cfg)
            if (
                cfg.get("safety", {}).get("acknowledged_alarm_codes")
                and not telemetry.get("alarm_active")
                and not telemetry.get("alarm_acknowledged")
                and not telemetry.get("alarm_unknown")
            ):
                cfg = self.config_store.update({"safety": {"acknowledged_alarm_codes": []}})
                self.history_store.log_decision(
                    cfg.get("operation_mode", "simulation"),
                    "safety",
                    "Larmgivaren återgick till OK — tidigare larmkvittering rensades automatiskt.",
                    "Alarm sensor returned to OK — previous alarm acknowledgement was cleared automatically.",
                )
            if self.config_store.load_warnings:
                cache = getattr(self.ha, "_last_states_cache", {}) or {}
                filtered_warnings: List[str] = []
                for warn_txt in self.config_store.load_warnings:
                    if warn_txt.startswith("Blockerad skrivmappning:"):
                        m_blk = re.search(r"'([a-z0-9_]+)'\s+pekar\s+p[åa]\s+([a-z0-9_]+\.[a-z0-9_]+)", warn_txt)
                        if m_blk:
                            w_key, w_eid = m_blk.group(1), m_blk.group(2)
                            live_obj = cache.get(w_eid)
                            if live_obj and SafetyValidator.entity_target_allowed(
                                w_key, w_eid, config=cfg, entity_obj=live_obj
                            ):
                                continue
                    filtered_warnings.append(warn_txt)
                if filtered_warnings:
                    telemetry["_config_warnings"] = filtered_warnings
            cfg = self._sync_pump_readbacks_into_config(cfg, telemetry)

            weather_fc = await self.weather_provider.get_forecast(
                cfg,
                ha_weather_state=extras.get("weather_state"),
                current_outdoor=telemetry.get("outdoor_temp"),
                ha_client=self.ha,
            )
            price_slots = await self.price_provider.get_prices(
                cfg,
                ha_price_state=extras.get("price_state"),
            )

            telemetry["_compressor_starts"] = self._compressor_starts_signal(cfg)
            telemetry["_outdoor_avg_24h"] = self._outdoor_avg_24h()
            evaluation = self._safe_evaluate(cfg, telemetry, weather_fc, price_slots)
            evaluation.setdefault("hotwater", {})["controllable"] = can_control_hotwater(cfg)
            # v1.9.64 (#112): log only a real away off (not pre-heat starting,
            # not the automatic end at return, which has its own line).
            away_ev = evaluation.get("away") or {}
            cur_away_active = bool(away_ev.get("active", False))
            if self._prev_away_active is True and not cur_away_active and not away_ev.get("auto_ended"):
                self.history_store.log_decision(
                    cfg.get("operation_mode", "simulation"),
                    "control",
                    "Bortaläget stängdes av: kurvjusteringen går tillbaka mot normalt mål utan hålltid.",
                    "Away mode was turned off: the curve offset returns toward the normal target without hold time.",
                    always_log=True,
                )
            if away_ev.get("preheat_started_now"):
                ret_txt = ""
                try:
                    ret_txt = local_dt(float(away_ev.get("return_ts")), (cfg.get("location") or {}).get("time_zone")).strftime("%H:%M")
                except (TypeError, ValueError):
                    ret_txt = ""
                req_h = float(away_ev.get("required_preheat_hours") or 0.0)
                learned = away_ev.get("preheat_estimate_source") == "learned"
                src_sv = f"lärt från {away_ev.get('preheat_learned_count')} förvärmningar" if learned else "tumregel"
                src_en = f"learned from {away_ev.get('preheat_learned_count')} pre-heats" if learned else "rule of thumb"
                self.history_store.log_decision(
                    cfg.get("operation_mode", "simulation"),
                    "control",
                    f"Förvärmning inför hemkomst kl {ret_txt} startade (beräknat behov {req_h:.1f} h, {src_sv}).",
                    f"Pre-heating for return at {ret_txt} started (estimated need {req_h:.1f} h, {src_en}).",
                    always_log=True,
                )
            self._prev_away_active = cur_away_active
            hw_ev_log = evaluation.get("hotwater") or {}
            minimise_active = bool(
                hw_ev_log.get("enabled")
                and hw_ev_log.get("controllable", True)
                and hw_ev_log.get("block_hw")
            )
            if minimise_active and _priority_kind(telemetry) == "hw":
                if not self._hw_charge_during_minimise:
                    bt6_val = telemetry.get("hotwater_charging")
                    bt6_txt = f" (BT6 {float(bt6_val):.1f} °C)" if bt6_val is not None else ""
                    self.history_store.log_decision(
                        cfg.get("operation_mode", "simulation"),
                        "hotwater",
                        f"Pumpen laddar varmvatten trots Minimera: tanken var under starttemperaturen{bt6_txt}.",
                        f"The pump is charging hot water despite Minimise: the tank dropped below its start temperature{bt6_txt}.",
                        always_log=True,
                    )
                    self._hw_charge_during_minimise = True
            else:
                self._hw_charge_during_minimise = False
            indoor_ev = evaluation.get("indoor") or {}
            if indoor_ev.get("target_s1_source") == "config_fallback":
                if not self._ext_target_fallback_logged:
                    ext_eid = str(indoor_ev.get("target_s1_entity") or "")
                    fb_t = float(indoor_ev.get("target_s1") or (cfg.get("indoor") or {}).get("target_s1", 21.0))
                    self.history_store.log_decision(
                        cfg.get("operation_mode", "simulation"),
                        "indoor",
                        f"Måltemperatur från HA ({ext_eid}) saknas eller är ogiltig (15–25 °C) — använder NibePilots värde {fb_t:.1f} °C.",
                        f"Target temperature from HA ({ext_eid}) is missing or invalid (15–25 °C) — using NibePilot value {fb_t:.1f} °C.",
                    )
                    self._ext_target_fallback_logged = True
            else:
                self._ext_target_fallback_logged = False
            await self._report_governor_trips(cfg, evaluation)
            # v1.9.15: always tell the UI and HA where the price came from.
            price_ev = evaluation.setdefault("price", {})
            if isinstance(price_ev, dict):
                price_ev["source"] = self.price_provider.last_source
                price_ev["source_note_sv"] = self.price_provider.last_note_sv
                price_ev["source_note_en"] = self.price_provider.last_note_en
            weather_ev = evaluation.setdefault("weather", {})
            if isinstance(weather_ev, dict):
                weather_ev["source"] = self.weather_provider.last_source
                weather_ev["source_detail"] = self.weather_provider.last_source_detail
            if evaluation.get("away", {}).get("auto_ended") and (
                bool(cfg.get("quick_modes", {}).get("away_mode_enabled", False))
                or bool(cfg.get("quick_modes", {}).get("away_return_at"))
                or bool(telemetry.get("away_mode"))
            ):
                cfg = self.config_store.update({"quick_modes": {"away_mode_enabled": False, "away_return_at": ""}})
                await self.ha.sync_quick_modes_to_ha(cfg, {"away_mode_enabled": False}, telemetry)
                self.history_store.log_decision(
                    cfg.get("operation_mode", "simulation"),
                    "control",
                    "Bortaläge avslutades automatiskt vid planerad hemkomsttid.",
                    "Away mode ended automatically at the scheduled return time.",
                )
            self.latest_telemetry = telemetry
            self.latest_evaluation = evaluation
            self._last_cycle_ts = time.time()

            op_mode = self.config_store.get().get("operation_mode", "simulation")

            now = time.time()
            comb = evaluation.get("combined", {})
            self._apply_house_watchdog(cfg, telemetry, evaluation)
            await self._update_heat_stop_watch(cfg, telemetry, evaluation, now_ts=now)

            approved, saf_sv, saf_en, overrides = SafetyValidator.validate_cycle_writes(
                cfg, telemetry, evaluation, now_ts=now, last_write_ts=self._last_write_ts, force_write=force_write
            )
            # v1.9.38: a retry after a failed or backoff-skipped write may go
            # past the write interval, but only for those entities. Before, it
            # forced the whole cycle, so the curve offset could change every
            # minute while e.g. a hot-water entity kept failing (PR 66 log).
            retry_only: Optional[set] = None
            if (
                not approved
                and self._write_retry_pending
                and self._retry_eids
                and (("skrivintervallskydd" in saf_sv.lower()) or ("write rate limit" in saf_en.lower()))
            ):
                r_ok, r_sv, r_en, r_over = SafetyValidator.validate_cycle_writes(
                    cfg, telemetry, evaluation, now_ts=now, last_write_ts=self._last_write_ts, force_write=True
                )
                if r_ok:
                    approved, saf_sv, saf_en, overrides = r_ok, r_sv, r_en, r_over
                    retry_only = set(self._retry_eids)
            if overrides:
                for ok_k, ok_v in overrides.items():
                    comb[ok_k] = ok_v

            is_rate_limit = ("skrivintervallskydd" in saf_sv.lower()) or ("write rate limit" in saf_en.lower())
            write_blocked_hard = (op_mode == "active" and not approved and not is_rate_limit)
            evaluation["write_blocked"] = write_blocked_hard
            evaluation["write_block_reason_sv"] = saf_sv if write_blocked_hard else ""
            evaluation["write_block_reason_en"] = saf_en if write_blocked_hard else ""
            evaluation["write_block"] = (
                classify_safety_block(cfg, telemetry, evaluation) if write_blocked_hard else None
            )

            wrote_physically = False
            if op_mode == "active" and not approved:
                self._note_write_gate(cfg, telemetry, evaluation, False, saf_sv, now)
            if op_mode == "active":
                if approved:
                    self._last_stale_block_sig = ""
                    # State-Diff Guard inside apply_controls ensures ONLY changed registers are written!
                    self.ha.retry_only_eids = retry_only
                    try:
                        cfg = await _ensure_hw_period_backup_before_stop(self, cfg, evaluation)
                        actions = await self.ha.apply_controls(cfg, evaluation)
                    finally:
                        self.ha.retry_only_eids = None
                    self._note_write_gate(cfg, telemetry, evaluation, True, saf_sv, now)
                    cap_fb = getattr(self.ha, "last_cap_fallback", None)
                    if cap_fb:
                        # v1.9.38: the daily cap was reached and the offset went back to base.
                        self.ha.last_cap_fallback = None
                        # v1.9.39: the governor follows the value the pump now has.
                        for zk, zeid in (cfg.get("entities") or {}).items():
                            if str(zk).startswith("curve_offset_s") and zeid == cap_fb.get("eid") and cap_fb.get("stands") is not None:
                                self.engine.governor.sync(int(str(zk)[-1]), float(cap_fb["stands"]), now)
                        self.history_store.log_decision(
                            "active", "safety", str(cap_fb["sv"]), str(cap_fb["en"]), always_log=True
                        )
                    curve_blk_sv = str(getattr(self.ha, "last_apply_curve_block_sv", "") or "")
                    curve_blk_en = str(getattr(self.ha, "last_apply_curve_block_en", "") or "")
                    blk_info = getattr(self.ha, "last_apply_curve_block_info", None)
                    if not write_blocked_hard and isinstance(blk_info, dict):
                        evaluation["write_block"] = blk_info
                    if curve_blk_sv:
                        if not write_blocked_hard:
                            evaluation["write_blocked"] = True
                            evaluation["write_block_reason_sv"] = curve_blk_sv
                            evaluation["write_block_reason_en"] = curve_blk_en or curve_blk_sv
                        if curve_blk_sv != self._last_curve_block_sig:
                            self._last_curve_block_sig = curve_blk_sv
                            self.history_store.log_decision(
                                "active",
                                "safety",
                                curve_blk_sv,
                                curve_blk_en or curve_blk_sv,
                            )
                    else:
                        self._last_curve_block_sig = ""
                    # P1-2 (v1.9.13): _last_write_ts is set ONLY on a
                    # fully successful write cycle. A partial cycle
                    # (any write failed or backoff-skipped) withholds it
                    # and retries next cycle despite the interval.
                    any_failed = bool(getattr(self.ha, "last_apply_any_failed", False))
                    if cfg.get("allow_heating_restore_pending") and getattr(self.ha, "allow_heating_restored", False):
                        self.config_store.update({"allow_heating_restore_pending": False})
                        self.history_store.log_decision(
                            "active", "control",
                            "Sommarläget är borttaget. Tillåt värme (47371) är På igen i pumpen.",
                            "Summer mode was removed. Allow heating (47371) is On again in the pump.",
                            always_log=True,
                        )
                    self._retry_eids = set(getattr(self.ha, "last_apply_retry_eids", set()) or set())
                    if retry_only is not None:
                        # Entities that were not retried this cycle keep waiting.
                        self._retry_eids |= {e for e in retry_only if e in getattr(self.ha, "_write_fail_backoff", {})}
                    # A failure without entity detail still marks the cycle as
                    # incomplete, but then nothing may pass the write interval.
                    self._write_retry_pending = bool(self._retry_eids) or any_failed
                    if actions and (not any_failed or getattr(self.ha, "last_apply_curve_written", False)):
                        # The interval runs from the last curve write even when
                        # another entity failed in the same cycle.
                        if retry_only is None or getattr(self.ha, "last_apply_curve_written", False):
                            self._last_write_ts = now
                    if actions:
                        wrote_physically = True
                        if not any_failed:
                            msg_sv, msg_en, det_sv, det_en = explain_cycle_split("active", telemetry, evaluation, actions)
                            self.history_store.log_decision(
                                "active",
                                "control",
                                msg_sv,
                                msg_en,
                                details_sv=det_sv,
                                details_en=det_en,
                                always_log=True,
                            )
                        else:
                            self.history_store.log_decision(
                                "active",
                                "safety",
                                "Delvis skrivning — en eller flera skrivningar misslyckades, försöker igen nästa cykel.",
                                "Partial write — one or more writes failed, retrying next cycle.",
                                always_log=True,
                            )
                    elif any_failed:
                        # P3-10 (review): when EVERY write fails, actions
                        # is empty and no decision-log row was written at
                        # all (only the HA warning log) — log the total
                        # failure too, so the cycle is visible in
                        # Diagnostik & Logg. (actions empty + no failure
                        # means nothing needed writing — no log then.)
                        self.history_store.log_decision(
                            "active",
                            "safety",
                            "Skrivning misslyckades helt — ingen skrivning nådde pumpen, försöker igen nästa cykel.",
                            "All writes failed — no write reached the pump, retrying next cycle.",
                        )
                elif comb.get("alarm_paused") or bool(cfg.get("safety", {}).get("external_controller_active", False)):
                    self._last_stale_block_sig = ""
                    self.history_store.log_decision(
                        "active",
                        "safety",
                        saf_sv,
                        saf_en,
                    )
                elif (
                    "föråldrad" in saf_sv.lower()
                    or "stale" in saf_en.lower()
                    or "otillgänglig" in saf_sv.lower()
                    or "unavailable" in saf_en.lower()
                ):
                    if saf_en != self._last_stale_block_sig:
                        self._last_stale_block_sig = saf_en
                        self.history_store.log_decision(
                            "active",
                            "safety",
                            saf_sv,
                            saf_en,
                        )
                else:
                    self._last_stale_block_sig = ""
            elif op_mode == "simulation":
                msg_sv, msg_en, det_sv, det_en = explain_cycle_split("simulation", telemetry, evaluation)
                self.history_store.log_decision(
                    "simulation",
                    "simulation",
                    msg_sv,
                    msg_en,
                    details_sv=det_sv,
                    details_en=det_en,
                )

            recorded_off = comb.get("offset_s1")
            if op_mode == "active" and not wrote_physically and telemetry.get("current_offset_s1") is not None:
                recorded_off = telemetry.get("current_offset_s1")
            self.history_store.record_sample(
                telemetry,
                evaluation,
                tz_name=cfg.get("location", {}).get("time_zone"),
                recorded_offset_s1=recorded_off,
            )

            # v1.9.56: structured plain-language status for overview, HA sensor, and diagnostics.
            mp_cur = resolve_mapping_profile(cfg)
            status_ctx = {
                "can_write": bool(mp_cur.get("auto_write_keys")),
                "control_beta": mp_cur.get("control_beta") or "",
                "wrote_physically": wrote_physically,
                "has_price": (evaluation.get("price") or {}).get("current_price") is not None,
                "heat_stop_active": bool(getattr(self.heat_stop_watch, "_active", False)),
                "block": evaluation.get("write_block"),
                "now_ts": now,
                "time_zone": (cfg.get("location") or {}).get("time_zone"),
            }
            status_obj = build_status(op_mode, telemetry, evaluation, status_ctx)
            evaluation["status"] = status_obj
            evaluation["explain_sv"] = " ".join(
                x for x in (
                    status_obj["sv"]["headline"],
                    status_obj["sv"]["mode_note"],
                    status_obj["sv"]["why"],
                    status_obj["sv"]["hotwater"],
                    status_obj["sv"]["details"],
                ) if x
            )
            evaluation["explain_en"] = " ".join(
                x for x in (
                    status_obj["en"]["headline"],
                    status_obj["en"]["mode_note"],
                    status_obj["en"]["why"],
                    status_obj["en"]["hotwater"],
                    status_obj["en"]["details"],
                ) if x
            )

            evaluation["simulation_comparison"] = SafetyValidator.build_simulation_comparison(
                cfg, telemetry, evaluation, approved, saf_sv, saf_en, wrote_physically
            )
            self.latest_evaluation = evaluation

            await self.ha.publish_status_sensors(cfg, evaluation)
            return evaluation

    def _stats_24h(self) -> Dict[str, Any]:
        """Enriched 24h stats (E3 + consumption overview, v1.9.13).

        Adds measured heater/house/pump energy windows and mapping
        flags to the raw history stats. Each window/source is
        independent: a missing source gives null windows for that source
        only, never for the others — and a missing external meter is
        never a warning, just null windows + a False flag (design
        principle: external meters are additive, never required). Only
        the pump's own measurement (heater_power, 43084) may warn when
        unmapped, via heater_power_mapped=False.
        """
        cfg = self.config_store.get()
        ent = cfg.get("entities") or {}
        stats = self.history_store.get_runtime_stats_24h()
        tz_name = cfg.get("location", {}).get("time_zone")
        heater_mapped = bool(str(ent.get("heater_power") or "").strip())
        house_mapped = bool(str(ent.get("house_power_sensor") or "").strip())
        pump_mapped = bool(
            str(ent.get("pump_power_sensor") or "").strip()
            or str(ent.get("pump_power_sensor_2") or "").strip()
        )

        # v1.9.16: house and pump are compared over the same days. When
        # both are mapped, both start at the later of their first
        # measured days, so a meter mapped later never makes the house
        # look cheaper (or the pump look bigger) than it is.
        compare_since: Optional[str] = None
        counter_since = str(cfg.get("energy_counter_since") or "").strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", counter_since):
            counter_since = ""
        if house_mapped and pump_mapped:
            firsts = [
                self.history_store.first_measured_day("house_kwh"),
                self.history_store.first_measured_day("pump_kwh"),
            ]
            if all(firsts):
                compare_since = max(firsts)  # type: ignore[type-var]
        if counter_since and (not compare_since or counter_since > compare_since):
            compare_since = counter_since

        def _windows(column: str, mapped: bool, since: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
            if not mapped:
                # Unmapped source: null windows, never stale history.
                # Shape matches get_kwh_windows exactly (kWh, cost and
                # previous-period comparison), so the frontend contract
                # holds even when a source is missing.
                return {
                    label: {
                        "kwh": None, "days_measured": 0, "days_total": total, "complete": False,
                        "cost_sek": None, "cost_complete": False,
                        "prev_kwh": None, "prev_cost_sek": None, "prev_days_measured": 0, "prev_complete": False,
                        "diff_kwh": None, "diff_cost_sek": None, "diff_pct": None,
                    }
                    for label, total in (("7d", 7), ("30d", 30), ("180d", 180), ("365d", 365))
                }
            return self.history_store.get_kwh_windows(column, tz_name, since_day=since)

        # aux_heater_kwh_24h is the MEASURED value only (integrated
        # heater_power; None when unmapped/too few samples). The
        # advisor's *3.0 kW fallback is NOT substituted here, so the
        # advisor can still tell measured from estimated — instead the
        # fallback number is exposed separately below, marked as an
        # estimate, so the frontend can show it labelled "(uppskattat)"
        # (P3-2, review). Daily heater_kwh values are measured only,
        # so they have no estimated counterpart.
        stats["aux_heater_kwh_estimated"] = stats.get("aux_heater_kwh_24h") is None
        heater_hours = float(stats.get("heater_hours_24h") or 0.0)
        stats["aux_heater_kwh_24h_estimated"] = (
            round(heater_hours * 3.0, 1)
            if stats.get("aux_heater_kwh_24h") is None and heater_hours > 0.0
            else None
        )
        stats["heater_power_mapped"] = heater_mapped
        stats["house_power_mapped"] = house_mapped
        stats["pump_power_mapped"] = pump_mapped
        # No pump-owned electrical-energy entity exists in NibePilot (E4):
        # pump windows always come from the mapped power sensor(s).
        stats["pump_energy_self_measured"] = False
        stats["pump_self_measures_consumption"] = pump_self_measures_consumption(cfg)
        # COP (v1.9.13): display only. No model has a VERIFIED produced-
        # heat entity yet (see pump_models.COP_HEAT_MODELS), so COP is
        # hidden silently everywhere — cop_windows is None, never
        # fabricated.
        #
        # Decided window shape (review P3-3, v1.9.13) for when a verified
        # heat entity lands — the frontend's copWindowCardHtml already
        # reads this shape: each cop_windows[label] carries the SAME
        # base keys as a kWh window (kwh, days_measured, days_total,
        # complete, cost_sek, cost_complete, prev_kwh, prev_cost_sek,
        # prev_days_measured, prev_complete, diff_kwh, diff_cost_sek,
        # diff_pct) PLUS cop, heat_kwh and elec_kwh. There, "kwh" is
        # the produced heat in kWh (== heat_kwh) so generic window
        # rendering/comparison keeps working, "elec_kwh" is the
        # electricity used in the window, and "cop" is
        # heat_kwh / elec_kwh (null when elec_kwh is 0/missing).
        # cost_sek/prev/diff fields follow the same partial-cost rules
        # as the kWh windows. Do NOT change this shape without updating
        # the frontend card and the contract test.
        stats["cop_available"] = cop_available(cfg)
        stats["cop_24h"] = None
        stats["cop_windows"] = None
        stats["heater_kwh_windows"] = _windows("heater_kwh", heater_mapped, counter_since or None)
        stats["house_kwh_windows"] = _windows("house_kwh", house_mapped, compare_since)
        stats["pump_kwh_windows"] = _windows("pump_kwh", pump_mapped, compare_since)
        stats["energy_compare_since"] = compare_since
        stats["energy_counter_since"] = counter_since or None
        return stats

    def _period_stats(self, hours: int = 24) -> Dict[str, Any]:
        """v1.9.57 (Del H): runtime stats for the selected chart period."""
        cfg = self.config_store.get()
        ents = cfg.get("entities") or {}
        heater_mapped = bool(str(ents.get("heater_power") or "").strip())
        raw = self.history_store.get_runtime_stats(hours)
        heater_h = float(raw.get("heater_hours_24h") or 0.0)
        aux_kwh = raw.get("aux_heater_kwh_24h")
        aux_est = round(heater_h * 3.0, 1) if aux_kwh is None and heater_h > 0.0 else None
        return {
            "hours": int(hours),
            "covered_hours": float(raw.get("covered_hours") or 0.0),
            "compressor_starts": int(raw.get("compressor_starts_24h") or 0),
            "heating_hours": float(raw.get("heating_hours_24h") or 0.0),
            "hotwater_hours": float(raw.get("hotwater_hours_24h") or 0.0),
            "heater_hours": heater_h,
            "aux_heater_kwh": aux_kwh,
            "aux_heater_kwh_estimated": aux_est,
            "aux_heater_kwh_is_estimated": aux_kwh is None and aux_est is not None,
            "heater_power_mapped": heater_mapped,
            "gaps": int(raw.get("gaps_24h") or 0),
        }

    def _compute_advisor(self) -> Dict[str, Any]:
        cfg = self.config_store.get()
        hist_7d = self.history_store.get_history(hours=168)
        stats_24 = self._stats_24h()
        try:
            tz = (cfg.get("location") or {}).get("time_zone")
            daily_rows = self.history_store.get_daily_history(days=400, tz_name=tz).get("days", [])
        except Exception:  # health check is advisory; never break the advisor
            daily_rows = []
        adv = evaluate_advisor(cfg, self.latest_telemetry, self.latest_evaluation, hist_7d, stats_24, daily_rows=daily_rows)
        # v1.9.22: compressor health from the pump's own log (read only).
        try:
            comp = self.compressor_health()
            adv["compressor"] = comp
            adv.setdefault("cards", []).extend(comp.get("cards") or [])
        except Exception as exc:  # advisory only
            logger.info("Compressor health skipped: %s", exc)
        return adv

    def _outdoor_avg_24h(self, now_ts: Optional[float] = None) -> Optional[float]:
        """v1.9.46 (#85): 24 h outdoor mean for checking pump additive stop temp."""
        try:
            return self.history_store.outdoor_avg_24h(now_ts=now_ts)
        except Exception as exc:  # optional safety refinement; never block a cycle
            logger.info("Outdoor 24h average skipped: %s", exc)
            return None

    def _compressor_starts_signal(self, cfg: Dict[str, Any], now_ts: Optional[float] = None) -> Dict[str, Any]:
        """v1.9.39: starts over the last 24 h against the pump's 7-14 day baseline."""
        try:
            tz = (cfg.get("location") or {}).get("time_zone")
            now = time.time() if now_ts is None else float(now_ts)
            dt_now = local_dt(now, tz)
            frac = (dt_now.hour * 3600 + dt_now.minute * 60 + dt_now.second) / 86400.0
            return compressor_starts_signal(self.history_store.compressor_days(15), dt_now.strftime("%Y-%m-%d"), frac)
        except Exception as exc:  # damping is optional; never block a cycle
            logger.info("Compressor start signal skipped: %s", exc)
            return {}

    GOVERNOR_NOTIFICATION_ID = "nibepilot_hunting_guard"

    def _note_write_gate(
        self, cfg: Dict[str, Any], telemetry: Dict[str, Any], evaluation: Dict[str, Any],
        approved: bool, saf_sv: str, now: float,
    ) -> None:
        """v1.9.39: count a planned S1 change that the physical gate held back.

        Keyed by reason (interval, alarm, stale_sensor, paused, cap, blocked)
        so the Diagnostics tile and /api/state show why the pump did not get
        the governor's target. Never affects what is written.
        """
        try:
            gov = self.engine.governor
            target = (evaluation.get("combined") or {}).get("offset_s1")
            cur = telemetry.get("current_offset_s1")
            tz = (cfg.get("location") or {}).get("time_zone")
            if target is None or cur is None or abs(float(target) - float(cur)) < 0.5:
                gov.clear_gate()
                return
            if approved:
                err = str(getattr(self.ha, "last_write_error", "") or "")
                blk = str(getattr(self.ha, "last_apply_curve_block_sv", "") or "")
                if err.startswith("Dygnstak") or blk.lower().startswith("dygnstak"):
                    reason = "cap"
                elif blk:
                    # Blocked inside apply_controls (step limit, beta rules, pause).
                    reason = "paused" if "paus" in blk.lower() else "blocked"
                else:
                    return
            else:
                low = (saf_sv or "").lower()
                if "skrivintervall" in low:
                    reason = "interval"
                elif "larm" in low:
                    reason = "alarm"
                elif "utegivare" in low or "föråldrad" in low or "givare" in low:
                    reason = "stale_sensor"
                elif "paus" in low or "utanför nibepilot" in low:
                    reason = "paused"
                else:
                    reason = "blocked"
            gov.note_gate(reason, float(target), now, tz)
        except Exception as exc:  # counters never break a cycle
            logger.debug("Skrivvakt: kunde inte räkna spärr: %s", exc)

    async def _report_governor_trips(self, cfg: Dict[str, Any], evaluation: Dict[str, Any]) -> None:
        """v1.9.39: the hunting guard froze an offset. Log it and, in active
        mode, raise an HA notice that says what happened and until when."""
        trips = ((evaluation.get("governor") or {}).get("trips")) or []
        if not trips:
            return
        tz = (cfg.get("location") or {}).get("time_zone")
        mode = cfg.get("operation_mode", "simulation")
        for trip in trips:
            until = local_dt(float(trip["until_ts"]), tz).strftime("%H:%M")
            sv = (
                f"Pendlingsvakt: kurvjusteringen S{trip['system']} vände {trip['reversals']} gånger på "
                f"{trip['window_h']:.0f} h utan att något planerat skäl ändrades. NibePilot fryser den på "
                f"{float(trip['value']):+g} K, din grundförskjutning, till kl. {until}. Säkerhetsvakter "
                "(elpatron, effektvakt, kallt hus) gäller fortfarande. Se beslutsloggen för vilka ändringar som pendlade."
            )
            en = (
                f"Hunting guard: curve offset S{trip['system']} reversed {trip['reversals']} times in "
                f"{trip['window_h']:.0f} h without a change in any planned reason. NibePilot holds it at "
                f"{float(trip['value']):+g} K, your base offset, until {until}. Safety guards "
                "(aux heater, peak power, cold house) still apply. See the decision log for the changes that hunted."
            )
            self.history_store.log_decision(mode, "safety", sv, en)
            if mode == "active":
                try:
                    await self.ha.create_notification(
                        "NibePilot: pendlingsvakt / hunting guard", f"{sv}\n\n{en}", self.GOVERNOR_NOTIFICATION_ID
                    )
                except Exception as exc:  # a failed notice never blocks control
                    logger.warning("Pendlingsvakt: kunde inte skapa HA-notis: %s", exc)

    def compressor_health(self, now_ts: Optional[float] = None) -> Dict[str, Any]:
        cfg = self.config_store.get()
        tz = (cfg.get("location") or {}).get("time_zone")
        now = time.time() if now_ts is None else float(now_ts)
        today = local_dt(now, tz).strftime("%Y-%m-%d")
        return compressor_health.evaluate(self.history_store.compressor_days(15), self.latest_telemetry or {}, today)

    async def get_bootstrap(self) -> Dict[str, Any]:
        if not self.latest_evaluation:
            try:
                await self.initialize()
            except Exception as exc:  # P2-1 (v1.9.13): a failing first cycle must not 500 the bootstrap
                logger.exception("Initial evaluation failed, continuing with empty state: %s", exc)
        cfg_now = self.config_store.get()
        mp = resolve_mapping_profile(cfg_now)
        return {
            "app_version": APP_VERSION,
            "config": _sanitize_config_for_client(cfg_now),
            "config_defaults": export_config_defaults_for_client(),
            "config_warnings": list(self.config_store.load_warnings),
            "pump_models": export_catalog_for_client(),
            "connection_profiles": export_connection_profiles_for_client(),
            "mapping_profile": {
                "id": mp["id"],
                "connection_type": mp["connection_type"],
                "effective_series": mp["effective_series"],
                "climate_systems": mp.get("climate_systems"),
                "verified": bool(mp["verified"]),
                "reason": mp["reason"],
                "hotwater_controllable": can_control_hotwater(cfg_now, mp),
            },
            "entity_specs": export_entity_specs_for_client(),
            "ha_info": self.ha_info,
            "telemetry": self.latest_telemetry,
            "evaluation": self.latest_evaluation,
            "advisor": self._compute_advisor(),
            "stats_24h": self._stats_24h(),
            "period_stats": self._period_stats(24),
            "logs": self.history_store.get_logs(limit=35),
            "write_safety": self._write_safety_state(),
        }

    def _apply_house_watchdog(self, cfg: Dict[str, Any], telemetry: Dict[str, Any], evaluation: Dict[str, Any]) -> None:
        """v1.9.17: never save money on a cold house.

        When the indoor temperature (S1) is more than watchdog_cold_margin_c
        below target, NibePilot does not lower the curve below the base
        offset, whatever price, weather or solar suggest. Away mode,
        summer mode and stopped heating are deliberate and not touched.
        Logged once per cold episode, and once when it is over.
        """
        safety = cfg.get("safety", {}) or {}
        if safety.get("watchdog_enabled", True) is False:
            return
        comb = evaluation.get("combined") or {}
        if comb.get("away_mode_active") or comb.get("heating_stopped"):
            return
        indoor = evaluation.get("indoor") or {}
        if not indoor.get("enabled"):
            # Without the indoor module the target is just a default, not
            # the user's real wish, so the watchdog stays out of it.
            return
        t_in = telemetry.get("indoor_temp_s1")
        target = indoor.get("target_s1")
        off = comb.get("offset_s1")
        base = comb.get("base_offset_s1") or 0.0
        if t_in is None or target is None or off is None:
            return
        margin = float(safety.get("watchdog_cold_margin_c") or 1.5)
        cold = float(t_in) < float(target) - margin
        was_cold = getattr(self, "_watchdog_cold", False)
        mode = cfg.get("operation_mode", "simulation")
        if cold and float(off) < float(base):
            comb["offset_s1"] = float(base)
            comb["watchdog_active"] = True
            note_sv = f"Vakthund: inne {float(t_in):.1f} °C är mer än {margin:.1f} °C under målet {float(target):.1f} °C, så kurvan sänks inte under grundläget."
            note_en = f"Watchdog: indoor {float(t_in):.1f} °C is more than {margin:.1f} °C below the {float(target):.1f} °C target, so the curve is not lowered below base."
            evaluation["summary_sv"] = f"{note_sv} {evaluation.get('summary_sv', '')}".strip()
            evaluation["summary_en"] = f"{note_en} {evaluation.get('summary_en', '')}".strip()
            if not was_cold:
                self.history_store.log_decision(mode, "safety", note_sv, note_en)
            self._watchdog_cold = True
        elif was_cold and not cold:
            self._watchdog_cold = False
            self.history_store.log_decision(
                mode,
                "safety",
                f"Vakthund: inne är tillbaka ({float(t_in):.1f} °C). Normal styrning igen.",
                f"Watchdog: indoor is back ({float(t_in):.1f} °C). Normal control again.",
            )

    @staticmethod
    def _format_foreign_change_notification(
        sys_idx: int,
        from_v: Any,
        to_v: Any,
        pause_h: float,
        is_en: bool,
        ours_v: Any = None,
    ) -> Tuple[str, str]:
        zone = f"S{sys_idx}"
        return_v = from_v if ours_v is None else ours_v
        if is_en:
            title = "NibePilot: Curve offset changed outside NibePilot"
            if pause_h > 0:
                pause_min = max(1, int(round(pause_h * 60.0)))
                msg = (
                    f"{zone} changed from {from_v} to {to_v}, e.g. on the pump display, in myUplink or by an automation. "
                    f"NibePilot will not control {zone} for the next {pause_min} minutes, or until the value is back at {return_v}. "
                    "Save settings to resume immediately."
                )
            else:
                msg = (
                    f"{zone} changed from {from_v} to {to_v}, e.g. on the pump display, in myUplink or by an automation. "
                    "NibePilot will resume control next cycle."
                )
            return title, msg
        title = "NibePilot: Kurvjusteringen ändrades utanför NibePilot"
        if pause_h > 0:
            pause_min = max(1, int(round(pause_h * 60.0)))
            msg = (
                f"{zone} ändrades från {from_v} till {to_v}, t.ex. på pumpens display, i myUplink eller av en automation. "
                f"NibePilot styr inte {zone} de närmaste {pause_min} minuterna, eller tills värdet är tillbaka på {return_v}. "
                "Spara inställningarna för att fortsätta direkt."
            )
        else:
            msg = (
                f"{zone} ändrades från {from_v} till {to_v}, t.ex. på pumpens display, i myUplink eller av en automation. "
                "NibePilot styr vidare vid nästa cykel."
            )
        return title, msg

    def _handle_new_foreign_changes(self, cfg: Dict[str, Any]) -> None:
        """v1.9.17 / v1.9.55: log changes made outside NibePilot, once each, and queue HA notification."""
        changes = list(getattr(self.ha, "foreign_changes", []) or [])
        seen_ts = getattr(self, "_foreign_seen_ts", 0)
        seen_seq = getattr(self, "_foreign_seen_seq", 0)
        new = [
            c for c in changes
            if (int(c["_seq"]) > seen_seq if "_seq" in c else int(c.get("ts", 0)) > seen_ts)
        ]
        if not new:
            return
        self._foreign_seen_ts = max([seen_ts] + [int(c.get("ts", 0)) for c in new])
        seq_vals = [int(c["_seq"]) for c in new if "_seq" in c]
        if seq_vals:
            self._foreign_seen_seq = max([seen_seq] + seq_vals)
        mode = cfg.get("operation_mode", "simulation")
        is_en = str(cfg.get("language") or "sv").strip().lower() == "en"
        for c in new:
            self.history_store.log_decision(mode, "safety", c.get("message_sv", ""), c.get("message_en", ""))
            # v1.9.39: the governor takes the pump's new value as its target.
            key = str(c.get("key") or "")
            if key.startswith("curve_offset_s") and key[-1:].isdigit():
                sys_idx = int(key[-1])
                try:
                    self.engine.governor.sync(sys_idx, float(c.get("to")), float(c.get("ts") or time.time()))
                except (TypeError, ValueError):
                    pass
                if mode == "active" and 1 <= sys_idx <= 4:
                    try:
                        pause_h = float(c.get("pause_h", 0.75))
                    except (TypeError, ValueError):
                        pause_h = 0.75
                    if pause_h > 0:
                        title, msg = self._format_foreign_change_notification(
                            sys_idx,
                            c.get("from"),
                            c.get("to"),
                            pause_h,
                            is_en,
                            ours_v=c.get("ours", c.get("from")),
                        )
                        self._foreign_notify_state[sys_idx] = {
                            "notification_id": f"nibepilot_foreign_change_s{sys_idx}",
                            "title": title,
                            "message": msg,
                            "sent": False,
                            "last_attempt_ts": None,
                            "user_notified": False,
                            "_seq": int(c.get("_seq", 0)),
                        }

    async def _process_foreign_change_notifications(
        self, cfg: Dict[str, Any], now_ts: Optional[float] = None
    ) -> None:
        """v1.9.55 (B2/B3): handle foreign-change release events and persistent HA notifications.

        Errors never disrupt the control cycle. Retries failed create_notification calls
        at most once every FOREIGN_NOTIFY_RETRY_SEC (10 min).
        """
        try:
            now = float(now_ts if now_ts is not None else time.time())
            mode = str(cfg.get("operation_mode") or "simulation")
            releases = (
                self.ha.pop_foreign_release_events()
                if hasattr(self.ha, "pop_foreign_release_events")
                else []
            )
            for ev in releases:
                key = str(ev.get("key") or "")
                sys_idx = int(key[-1]) if key.startswith("curve_offset_s") and key[-1:].isdigit() else 0
                if ev.get("reason") == "returned":
                    self.history_store.log_decision(
                        mode,
                        "safety",
                        "Kurvjusteringen är tillbaka på NibePilots värde, styrningen fortsätter",
                        "The curve offset is back at NibePilot's value, control resumes",
                    )
                    if 1 <= sys_idx <= 4 and ev.get("value") is not None:
                        try:
                            self.engine.governor.sync(sys_idx, float(ev["value"]), float(ev.get("ts") or now))
                        except (TypeError, ValueError):
                            pass
                if 1 <= sys_idx <= 4:
                    cur_st = self._foreign_notify_state.get(sys_idx)
                    if cur_st is not None:
                        ev_seq = ev.get("_seq")
                        if ev_seq is None or int(cur_st.get("_seq", 0)) <= int(ev_seq):
                            self._foreign_notify_state.pop(sys_idx, None)
                            if cur_st.get("sent"):
                                try:
                                    await self.ha.dismiss_notification(cur_st["notification_id"])
                                except Exception as exc:
                                    logger.warning("Foreign change alert: failed to dismiss HA notification: %s", exc)
                    elif ev.get("dismiss_always"):
                        try:
                            await self.ha.dismiss_notification(f"nibepilot_foreign_change_s{sys_idx}")
                        except Exception as exc:
                            logger.warning("Foreign change alert: failed to dismiss HA notification: %s", exc)

            if not self._foreign_notify_state:
                return
            safety = cfg.get("safety") or {}
            write_notify_on = bool(safety.get("write_notify_enabled"))
            target = str(safety.get("write_notify_target") or "").strip()
            valid_target = bool(write_notify_on and re.fullmatch(r"(?:script|notify)\.[a-z0-9_]+", target))
            max_per_h = max(1, min(30, int(safety.get("write_notify_max_per_hour", 6) or 6)))

            for sys_idx, st in list(self._foreign_notify_state.items()):
                if st.get("sent"):
                    continue
                last_try = st.get("last_attempt_ts")
                if last_try is not None and (now - float(last_try)) < self.FOREIGN_NOTIFY_RETRY_SEC:
                    continue
                st["last_attempt_ts"] = now
                ok = False
                try:
                    ok = bool(
                        await self.ha.create_notification(st["title"], st["message"], st["notification_id"])
                    )
                except Exception as exc:
                    logger.warning("Foreign change alert: failed to create HA notification: %s", exc)
                    ok = False
                if ok:
                    st["sent"] = True
                    if hasattr(self.ha, "mark_foreign_hold_notified"):
                        self.ha.mark_foreign_hold_notified(f"curve_offset_s{sys_idx}")

                if not st.get("user_notified") and valid_target:
                    self._write_notify_sent_ts = [ts for ts in self._write_notify_sent_ts if now - ts < 3600.0]
                    if len(self._write_notify_sent_ts) < max_per_h:
                        self._write_notify_sent_ts.append(now)
                        st["user_notified"] = True
                        n_title = st["title"]
                        n_msg = st["message"]

                        async def _send_foreign(t: str = target, ti: str = n_title, m: str = n_msg) -> None:
                            try:
                                await self.ha.call_notify_target(t, ti, m)
                            except Exception as exc:
                                logger.warning("Foreign change alert: failed to send notification to %s: %s", t, exc)

                        task = asyncio.create_task(_send_foreign())
                        self._pending_notify_tasks.add(task)
                        task.add_done_callback(self._pending_notify_tasks.discard)
        except Exception as exc:
            logger.warning("Foreign change notification error: %s", exc)

    async def _dismiss_foreign_change_notifications(self) -> None:
        """v1.9.55 (B3): dismiss all active foreign-change notifications (e.g. on Save)."""
        to_dismiss: List[str] = []
        if hasattr(self.ha, "pop_foreign_release_events"):
            for ev in self.ha.pop_foreign_release_events():
                if ev.get("dismiss_always"):
                    key = str(ev.get("key") or "")
                    if key.startswith("curve_offset_s") and key[-1:].isdigit():
                        nid = f"nibepilot_foreign_change_s{int(key[-1])}"
                        if nid not in to_dismiss:
                            to_dismiss.append(nid)
        for st in list(self._foreign_notify_state.values()):
            if st.get("sent"):
                nid = str(st["notification_id"])
                if nid not in to_dismiss:
                    to_dismiss.append(nid)
        for nid in to_dismiss:
            try:
                await self.ha.dismiss_notification(nid)
            except Exception as exc:
                logger.warning("Foreign change alert: failed to dismiss HA notification: %s", exc)
        self._foreign_notify_state.clear()

    def _handle_new_verify_failures(self, cfg: Dict[str, Any]) -> Dict[str, Any]:
        """v1.9.17: log new read-back failures; a failure on the S-series
        beta switches the beta off at once (fail-closed)."""
        self._handle_new_foreign_changes(cfg)
        fails = list(getattr(self.ha, "write_verify_failures", []) or [])
        seen_ts = getattr(self, "_verify_fail_seen_ts", 0)
        new = [f for f in fails if int(f.get("ts", 0)) > seen_ts]
        if not new:
            return cfg
        self._verify_fail_seen_ts = max(int(f.get("ts", 0)) for f in new)
        mode = cfg.get("operation_mode", "simulation")
        for f in new:
            self.history_store.log_decision(mode, "safety", f.get("message_sv", ""), f.get("message_en", ""))
        beta = resolve_mapping_profile(cfg).get("control_beta")
        if beta == "s_modbus":
            cfg = self.config_store.update({"pump_profile": {"s_control_beta": False}})
            self.history_store.log_decision(
                mode,
                "safety",
                "S-styrningen (beta) stängdes av automatiskt: pumpen tog inte värdet NibePilot skrev. "
                "Rapportera gärna på GitHub med formuläret för S-serien.",
                "S-series control (beta) was switched off automatically: the pump did not take the value NibePilot wrote. "
                "Please report it on GitHub with the S-series form.",
            )
        elif beta == "myuplink":
            cfg = self.config_store.update({"pump_profile": {"myuplink_control_beta": False}})
            self.history_store.log_decision(
                mode,
                "safety",
                "myUplink-styrningen (beta) stängdes av automatiskt: pumpen tog inte värdet inom 10 minuter. "
                "Din pump kanske kräver myUplink Premium för ändringar. Rapportera gärna på GitHub med en diagnostikfil.",
                "myUplink control (beta) was switched off automatically: the pump did not take the value within 10 minutes. "
                "Your pump may need myUplink Premium for changes. Please report it on GitHub with a diagnostics file.",
            )
        return cfg

    def build_diagnostics(self) -> Dict[str, Any]:
        """v1.9.17: everything a bug report needs, nothing private."""
        cfg = _sanitize_config_for_client(self.config_store.get())
        loc = cfg.get("location")
        if isinstance(loc, dict):
            for k in ("latitude", "longitude"):
                if isinstance(loc.get(k), (int, float)):
                    loc[k] = round(float(loc[k]), 0)
        mp = resolve_mapping_profile(self.config_store.get())
        ents = (self.config_store.get().get("entities") or {})
        states: Dict[str, Any] = {}
        cache = getattr(self.ha, "_last_states_cache", {}) or {}
        for key, eid in sorted(ents.items()):
            if not isinstance(eid, str) or not eid.strip():
                continue
            st = cache.get(eid) or {}
            attrs = st.get("attributes") or {}
            states[key] = {
                "entity_id": eid,
                "state": st.get("state"),
                "unit": attrs.get("unit_of_measurement"),
                "min": attrs.get("min"),
                "max": attrs.get("max"),
                "step": attrs.get("step"),
                "friendly_name": attrs.get("friendly_name"),
            }
        ev = self.latest_evaluation or {}
        return {
            "app_version": APP_VERSION,
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "mapping_profile": {k: mp.get(k) for k in ("id", "connection_type", "effective_series", "verified", "reason", "s_control_beta", "myuplink_control_beta")}
            | {
                "auto_write_keys": list(mp.get("auto_write_keys") or ()),
                "hotwater_controllable": can_control_hotwater(self.config_store.get(), mp),
            },
            "config": cfg,
            "config_warnings": list(self.config_store.load_warnings),
            "entities": states,
            "telemetry": self.latest_telemetry,
            "evaluation_summary": {
                "combined": ev.get("combined"),
                "explain_sv": ev.get("explain_sv"),
                "explain_en": ev.get("explain_en"),
                "price_source": (ev.get("price") or {}).get("source"),
            },
            "write_safety": self._write_safety_state(),
            "last_error": getattr(self.ha, "last_error", None),
            "last_write_error": getattr(self.ha, "last_write_error", None),
            "logs": self.history_store.get_logs(limit=100),
        }

    def _control_mode(self) -> Dict[str, Any]:
        """v1.9.17: who controls the pump, in one word for the header.

        controls  - NibePilot writes to the pump (active mode, a writing
                    connection: NibeGW, or Modbus TCP with the S beta on)
        simulation - NibePilot could write but is in simulation mode
        monitor   - this connection cannot write (myUplink, Modbus TCP
                    without beta): control stays in the pump/myUplink
        """
        cfg = self.config_store.get()
        mp = resolve_mapping_profile(cfg)
        can_write = bool(mp.get("auto_write_keys"))
        op = str(cfg.get("operation_mode", "simulation"))
        if op == "simulation":
            # v1.9.22: simulation works on every pump and connection, beta or not.
            mode = "simulation"
        elif not can_write:
            mode = "monitor"
        elif op == "active":
            mode = "controls"
        elif op == "paused":
            mode = "paused"
        else:
            mode = "simulation"
        return {
            "mode": mode,
            "s_beta": bool(mp.get("s_control_beta")),
            "beta": mp.get("control_beta") or "",
            "connection": mp.get("connection_type"),
        }

    def _write_safety_state(self) -> Dict[str, Any]:
        """v1.9.17: read-back verification and daily caps, for the UI."""
        ha = self.ha
        return {
            "verify_failures": list(getattr(ha, "write_verify_failures", []))[-5:],
            "verify_ok_count": int(getattr(ha, "write_verify_ok_count", 0)),
            "pending_verify": len(getattr(ha, "_pending_verify", {}) or {}),
            "daily_caps": ha.daily_caps_summary() if hasattr(ha, "daily_caps_summary") else None,
            "foreign_changes": list(getattr(ha, "foreign_changes", []))[-5:],
            "control_mode": self._control_mode(),
            "smart_price_adaption": ha.smart_price_adaption_status() if hasattr(ha, "smart_price_adaption_status") else None,
        }

    async def get_live_state_readonly(self, history_hours: int = 24) -> Dict[str, Any]:
        """Fast read-only snapshot for browser polling — never triggers extra HA control writes."""
        if not self.latest_evaluation:
            try:
                await self.initialize()
            except Exception as exc:  # P2-1 (v1.9.13): a failing first cycle must not 500 the state poll
                logger.exception("Initial evaluation failed, continuing with empty state: %s", exc)
        cfg_now = self.config_store.get()
        mp = resolve_mapping_profile(cfg_now)
        return {
            "app_version": APP_VERSION,
            "config": _sanitize_config_for_client(cfg_now),
            "config_warnings": list(self.config_store.load_warnings),
            "mapping_profile": {
                "id": mp["id"],
                "connection_type": mp["connection_type"],
                "effective_series": mp["effective_series"],
                "climate_systems": mp.get("climate_systems"),
                "verified": bool(mp["verified"]),
                "reason": mp["reason"],
                "hotwater_controllable": can_control_hotwater(cfg_now, mp),
            },
            "telemetry": self.latest_telemetry,
            "evaluation": self.latest_evaluation,
            "advisor": self._compute_advisor(),
            "stats_24h": self._stats_24h(),
            "period_stats": self._period_stats(history_hours),
            "logs": self.history_store.get_logs(limit=35),
            "history": self.history_store.get_history(hours=history_hours),
            "write_safety": self._write_safety_state(),
        }


TOKEN_MASK = "••••••••"


async def _capture_backup_if_needed(app: "NibePilotApp", cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Save original pump values before Active Control, and fill any keys a later read still missed."""
    snap = cfg.get("pump_backup_snapshot") or {}
    if not backup_snapshot_needs_fill(snap, cfg):
        return cfg
    fresh = await app.ha.capture_pump_backup_snapshot(cfg)
    merged = merge_backup_snapshot(snap, fresh)
    if merged == snap:
        return cfg
    updated = app.config_store.update({"pump_backup_snapshot": merged})
    first = not has_full_backup_snapshot(snap)
    app.history_store.log_decision(
        "active",
        "safety",
        "Sparade automatisk backup av pumpens ursprungsinställningar före Skarp drift."
        if first
        else "Kompletterade backupen med pumpvärden som saknades.",
        "Captured automatic backup snapshot of original pump settings before Active Control."
        if first
        else "Filled the pump backup snapshot with values that were missing.",
    )
    return updated


async def _capture_hw_period_backup_if_missing(app: "NibePilotApp", cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Fill pump_backup_snapshot.hotwater_period when mapped during Active Control (never save <= 0)."""
    if cfg.get("operation_mode") != "active" or not app.ha.is_connected_to_ha:
        return cfg
    hw_period_eid = str((cfg.get("entities") or {}).get("hotwater_period") or "").strip()
    if not hw_period_eid:
        return cfg
    snap = dict(cfg.get("pump_backup_snapshot") or {})
    if not has_full_backup_snapshot(snap):
        logger.warning(
            "Ingen full pumpbackup finns ännu vid sparning i Skarp drift — sparar ingen halv backup för VV Periodtid (47134) / "
            "No full pump backup snapshot exists yet while saving in Active Control — skipping partial hotwater_period (47134) backup"
        )
        return cfg
    if valid_backup_hw_period(snap) is not None:
        return cfg
    _, st_obj, _err = await app.ha._fetch_single_entity(hw_period_eid)
    if st_obj is None:
        return cfg
    val = _parse_float(st_obj.get("state"))
    if val is None or not math.isfinite(val) or val <= 0:
        return cfg
    snap["hotwater_period"] = round(val, 2)
    updated = app.config_store.update({"pump_backup_snapshot": snap})
    app.history_store.log_decision(
        "active",
        "safety",
        f"Kompletterade backupen med VV Periodtid (47134) = {snap['hotwater_period']:g}.",
        f"Filled the pump backup snapshot with hot water period (47134) = {snap['hotwater_period']:g}.",
    )
    return updated


async def _ensure_hw_period_backup_before_stop(
    app: "NibePilotApp", cfg: Dict[str, Any], evaluation: Dict[str, Any]
) -> Dict[str, Any]:
    """Before Stop may write 0 to 47134, ensure a valid (> 0) baseline is persisted on disk.

    If no full backup exists yet, mark the snapshot with partial_hw_period_only=True so
    restore_safe_defaults still restores every other pump setting to defaults while also
    restoring hotwater_period (47134) to the saved positive value.
    """
    hw = evaluation.get("hotwater") or {}
    if not hw.get("enabled") or not hw.get("block_hw"):
        return cfg
    if not app.ha.is_connected_to_ha:
        return cfg
    snap = dict(cfg.get("pump_backup_snapshot") or {})
    if valid_backup_hw_period(snap) is not None:
        return cfg
    hw_period_eid = str((cfg.get("entities") or {}).get("hotwater_period") or "").strip()
    if not hw_period_eid:
        return cfg
    if not SafetyValidator.entity_target_allowed(
        "hotwater_period",
        hw_period_eid,
        config=cfg,
        entity_obj=app.ha._last_states_cache.get(hw_period_eid),
    ):
        return cfg
    _, st_obj, _err = await app.ha._fetch_single_entity(hw_period_eid)
    if st_obj is None:
        return cfg
    val = _parse_float(st_obj.get("state"))
    if val is None or not math.isfinite(val) or val <= 0:
        return cfg
    if not has_full_backup_snapshot(snap):
        snap["partial_hw_period_only"] = True
    snap["hotwater_period"] = round(val, 2)
    updated = app.config_store.update({"pump_backup_snapshot": snap})
    app.history_store.log_decision(
        "active",
        "safety",
        f"Sparade ursprungligt värde för VV Periodtid (47134) = {snap['hotwater_period']:g} före Stopp.",
        f"Saved baseline Hot water period (47134) = {snap['hotwater_period']:g} before Stop.",
    )
    return updated


def _sanitize_config_for_client(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Never leak raw secret tokens (e.g. Tibber API token) in API responses."""
    out = json.loads(json.dumps(cfg))
    pr = out.get("price")
    if isinstance(pr, dict) and str(pr.get("tibber_api_token") or "").strip():
        pr["tibber_api_token"] = TOKEN_MASK
    return out


_INGRESS_ALLOWED_HOSTS = frozenset({"172.30.32.2", "127.0.0.1", "::1", "::ffff:127.0.0.1", "::ffff:172.30.32.2"})


def _ingress_peer_allowed(peer_ip: str) -> bool:
    """Supervisor mode only accepts the Home Assistant proxy, never a client-supplied header."""
    return bool(peer_ip) and peer_ip in _INGRESS_ALLOWED_HOSTS


def _listen_host(mode: str, requested_host: Optional[str]) -> str:
    """Bind the Supervisor add-on for Ingress; keep standalone modes on loopback by default."""
    chosen = (requested_host or "").strip()
    if mode == "supervisor":
        return chosen or "0.0.0.0"
    if mode == "demo_simulator":
        loopback_hosts = {"127.0.0.1", "localhost", "::1"}
        if chosen in loopback_hosts:
            return chosen
        if chosen:
            logger.warning("Ignoring NIBEPILOT_HOST=%s in unauthenticated demo mode; binding to localhost", chosen)
        return "127.0.0.1"
    return chosen or "127.0.0.1"


# ----------------------------------------------------------------------
# Minimal, hardened HTTP/1.1 Server with Home Assistant Ingress support
# ----------------------------------------------------------------------
STATUS_TEXT = {
    200: "OK",
    204: "No Content",
    400: "Bad Request",
    401: "Unauthorized",
    403: "Forbidden",
    404: "Not Found",
    405: "Method Not Allowed",
    408: "Request Timeout",
    413: "Payload Too Large",
    500: "Internal Server Error",
}


def _build_http_response(
    status: int,
    body: bytes,
    content_type: str = "application/json; charset=utf-8",
    extra_headers: Optional[List[str]] = None,
) -> bytes:
    reason = STATUS_TEXT.get(status, "OK")
    headers = [
        f"HTTP/1.1 {status} {reason}",
        f"Content-Type: {content_type}",
        f"Content-Length: {len(body)}",
        "Cache-Control: no-store",
        "X-Content-Type-Options: nosniff",
        "Connection: close",
    ]
    if extra_headers:
        headers.extend(extra_headers)
    headers.extend(["", ""])
    return "\r\n".join(headers).encode("utf-8") + body


def _json_response(data: Any, status: int = 200) -> bytes:
    payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
    return _build_http_response(status, payload, "application/json; charset=utf-8")


def _remaining_timeout(deadline: float) -> float:
    rem = deadline - time.monotonic()
    if rem <= 0:
        raise HttpRequestError(408, "Request timeout")
    return min(10.0, rem)


async def _read_http_headers(
    reader: asyncio.StreamReader,
    deadline: float,
) -> Optional[Tuple[str, str, Dict[str, str]]]:
    try:
        header_bytes = await asyncio.wait_for(
            reader.readuntil(b"\r\n\r\n"),
            timeout=_remaining_timeout(deadline),
        )
    except asyncio.LimitOverrunError:
        raise HttpRequestError(413, "Request headers too large")
    except (asyncio.IncompleteReadError, asyncio.TimeoutError):
        return None
    except Exception:
        return None

    if len(header_bytes) > MAX_HEADER_BYTES:
        raise HttpRequestError(413, "Request headers exceed limit")

    header_text = header_bytes.decode("utf-8", errors="replace")
    lines = header_text.split("\r\n")
    if not lines or not lines[0]:
        return None
    parts = lines[0].split(" ")
    if len(parts) < 2:
        raise HttpRequestError(400, "Malformed request line")
    method, raw_target = parts[0].upper(), parts[1]

    headers: Dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()

    return method, raw_target, headers


async def _read_http_body(
    reader: asyncio.StreamReader,
    headers: Dict[str, str],
    deadline: float,
) -> bytes:
    transfer_enc = headers.get("transfer-encoding", "").lower()
    if "chunked" in transfer_enc:
        chunks: List[bytes] = []
        total_len = 0
        try:
            while True:
                size_line = await asyncio.wait_for(
                    reader.readuntil(b"\r\n"),
                    timeout=_remaining_timeout(deadline),
                )
                size_str = size_line[:-2].decode("ascii", errors="strict").split(";", 1)[0].strip()
                chunk_size = int(size_str, 16)
                if chunk_size < 0:
                    raise HttpRequestError(400, "Negative chunk size")
                if chunk_size == 0:
                    trailer_count = 0
                    trailer_bytes = 0
                    while True:
                        trailer = await asyncio.wait_for(
                            reader.readuntil(b"\r\n"),
                            timeout=_remaining_timeout(deadline),
                        )
                        if trailer == b"\r\n":
                            break
                        trailer_count += 1
                        trailer_bytes += len(trailer)
                        if trailer_count > MAX_TRAILER_LINES or trailer_bytes > MAX_TRAILER_BYTES:
                            raise HttpRequestError(413, "Chunked trailers exceed limit")
                    break
                total_len += chunk_size
                if total_len > MAX_BODY_BYTES:
                    raise HttpRequestError(413, "Payload exceeds 1 MB limit")
                chunk_data = await asyncio.wait_for(
                    reader.readexactly(chunk_size),
                    timeout=_remaining_timeout(deadline),
                )
                crlf = await asyncio.wait_for(
                    reader.readexactly(2),
                    timeout=_remaining_timeout(deadline),
                )
                if crlf != b"\r\n":
                    raise HttpRequestError(400, "Malformed chunked framing")
                chunks.append(chunk_data)
        except HttpRequestError:
            raise
        except asyncio.TimeoutError:
            raise HttpRequestError(408, "Request timeout")
        except (ValueError, UnicodeDecodeError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            raise HttpRequestError(400, "Malformed chunked body")
        return b"".join(chunks)

    raw_cl = headers.get("content-length", "0") or "0"
    try:
        content_len = int(raw_cl)
    except ValueError:
        raise HttpRequestError(400, "Invalid Content-Length header")

    if content_len < 0:
        raise HttpRequestError(400, "Negative Content-Length")
    if content_len > MAX_BODY_BYTES:
        raise HttpRequestError(413, "Payload exceeds 1 MB limit")

    body = b""
    if content_len > 0:
        try:
            body = await asyncio.wait_for(
                reader.readexactly(content_len),
                timeout=_remaining_timeout(deadline),
            )
        except asyncio.TimeoutError:
            raise HttpRequestError(408, "Request timeout")
        except asyncio.IncompleteReadError:
            raise HttpRequestError(400, "Incomplete request body")
    return body


async def _read_http_request(
    reader: asyncio.StreamReader,
    *,
    total_timeout: float = REQUEST_TOTAL_TIMEOUT_S,
    pre_body_check: Optional[Any] = None,
) -> Optional[Tuple[str, str, Dict[str, str], bytes]]:
    deadline = time.monotonic() + max(0.001, float(total_timeout))
    head = await _read_http_headers(reader, deadline)
    if head is None:
        return None
    method, raw_target, headers = head
    if pre_body_check is not None:
        pre_body_check(method, raw_target, headers)
    body = await _read_http_body(reader, headers, deadline)
    return method, raw_target, headers, body


def _normalize_ingress_path(raw_path: str, headers: Dict[str, str]) -> str:
    ingress_prefix = headers.get("x-ingress-path", "").rstrip("/")
    if ingress_prefix and raw_path.startswith(ingress_prefix):
        raw_path = raw_path[len(ingress_prefix) :] or "/"
    return raw_path


def _authorize_http_request(
    app: NibePilotApp,
    method: str,
    path: str,
    headers: Dict[str, str],
    peer_ip: str,
) -> None:
    if method.upper() == "GET" and path == "/api/health":
        return
    if app.ha.mode == "supervisor":
        if not _ingress_peer_allowed(peer_ip):
            raise HttpRequestError(403, "Forbidden: Home Assistant Ingress required")
    elif app.ha.mode == "external":
        if not _ingress_peer_allowed(peer_ip):
            expected = f"Bearer {app.ha.token or ''}"
            provided = headers.get("authorization", "")
            if not app.ha.token or not hmac.compare_digest(provided, expected):
                raise HttpRequestError(401, "Unauthorized")
    elif app.ha.mode == "demo_simulator":
        # P2-3 (v1.9.13): demo mode used to be fully unauthenticated —
        # every POST endpoint (including /api/mode -> active control)
        # was open to any local process. Demo binds to loopback, but
        # defence in depth: state-changing requests are only accepted
        # from loopback peers, so a changed/non-loopback bind can never
        # silently open control to the LAN. GETs stay open (read-only),
        # and local loopback demo use is unaffected.
        if method.upper() != "GET" and peer_ip not in ("127.0.0.1", "::1", "::ffff:127.0.0.1", "localhost"):
            raise HttpRequestError(403, "Forbidden: demo mode accepts control requests from localhost only")


async def handle_http_client(
    app: NibePilotApp,
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
) -> None:
    try:
        peer = writer.get_extra_info("peername")
        peer_ip = str(peer[0]) if isinstance(peer, (tuple, list)) and peer else ""

        def _pre_body_auth(method_pre: str, raw_target: str, hdrs: Dict[str, str]) -> None:
            parsed_pre = urllib.parse.urlsplit(raw_target)
            path_pre = _normalize_ingress_path(parsed_pre.path, hdrs)
            _authorize_http_request(app, method_pre, path_pre, hdrs, peer_ip)

        req = await _read_http_request(reader, pre_body_check=_pre_body_auth)
        if req is None:
            return
        method, raw_target, headers, body = req
        parsed = urllib.parse.urlsplit(raw_target)
        ingress_prefix = headers.get("x-ingress-path", "").rstrip("/")
        path = _normalize_ingress_path(parsed.path, headers)
        query = urllib.parse.parse_qs(parsed.query)

        response_bytes = await route_request(app, method, path, query, body, ingress_prefix=ingress_prefix)
        writer.write(response_bytes)
        await writer.drain()
    except HttpRequestError as hre:
        err = _json_response({"error": hre.message}, status=hre.status)
        try:
            writer.write(err)
            await writer.drain()
        except Exception:
            pass
    except Exception as exc:
        logger.exception("Unhandled HTTP request error: %s", exc)
        err = _json_response({"error": "Internal server error"}, status=500)
        try:
            writer.write(err)
            await writer.drain()
        except Exception:
            pass
    finally:
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"Invalid non-finite JSON constant: {token}")


# v1.9.18: pump entity key -> mirrored pump_settings key in the config.
_MANUAL_PS_KEYS: Dict[str, str] = {
    "heat_curve_write_s1": "heat_curve_s1",
    "heat_curve_write_s2": "heat_curve_s2",
    "heat_curve_write_s3": "heat_curve_s3",
    "heat_curve_write_s4": "heat_curve_s4",
    "stop_heating_write": "stop_heating_outdoor_c",
    "stop_additive_write": "stop_additive_outdoor_c",
    "min_supply_s1_write": "min_supply_s1_c",
    "max_supply_s1_write": "max_supply_s1_c",
}


def _parse_json_object(body: bytes) -> Dict[str, Any]:
    if not body:
        return {}
    raw = json.loads(body.decode("utf-8"), parse_constant=_reject_json_constant)
    if not isinstance(raw, dict):
        raise ValueError("JSON body must be an object")
    return raw


def _parse_positive_int(raw_val: str, name: str, max_val: int = 100000) -> int:
    val = int(raw_val)
    if val <= 0 or val > max_val:
        raise ValueError(f"Invalid {name} parameter (expected 1..{max_val})")
    return val


def _parse_strict_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"Invalid {name}: expected boolean (true/false)")
    return value


def _with_cycle_error(resp: Dict[str, Any], cycle_error: Optional[str]) -> Dict[str, Any]:
    """Attach a failed-cycle error to a POST response (P2-1, v1.9.13)."""
    if cycle_error:
        resp["cycle_error"] = cycle_error
    return resp


async def _safe_run_cycle(app: "NibePilotApp", force_write: bool = False) -> Tuple[Dict[str, Any], Optional[str]]:
    """P2-1 (v1.9.13): run a cycle for a POST route without ever raising
    500 after the config was already saved. Returns (evaluation, error):
    on failure (or 90 s timeout — the total handler timeout the routes
    previously lacked) the last known evaluation is returned with the
    error, so the route answers 200 with cycle_error instead of 500.
    """
    try:
        result = await asyncio.wait_for(app.run_cycle(force_write=force_write), timeout=90.0)
        return result, None
    except asyncio.TimeoutError:
        logger.warning("Control cycle timed out (90 s) in POST route — config already saved, returning last evaluation")
        return dict(app.latest_evaluation or {}), "Styrcykeln tog för lång tid (timeout 90 s) — inställningarna är sparade."
    except Exception as exc:
        logger.exception("Control cycle failed in POST route: %s", exc)
        return dict(app.latest_evaluation or {}), f"Styrcykeln misslyckades ({exc}) — inställningarna är sparade."


def myuplink_control_status(cfg: Dict[str, Any], entries: Optional[list]) -> Dict[str, Any]:
    """v1.9.24: status for the myUplink control choice in the setup.

    writable: an enabled number entity exists; disabled: it exists but is
    switched off in HA; none: myUplink offers no writable offset S1 for
    this pump (monitoring only); unknown: demo or registry not readable.
    """
    prof = cfg.get("pump_profile") or {}
    mapped = str((cfg.get("entities") or {}).get("curve_offset_s1") or "").strip()
    out: Dict[str, Any] = {
        "status": "unknown",
        "entity_id": "",
        "point": "",
        "mapped": False,
        "beta_on": prof.get("myuplink_control_beta") is True,
        "connection_type": prof.get("connection_type") or "auto",
    }
    if entries is None:
        return out
    if not entries:
        out["status"] = "none"
        return out
    best = entries[0]
    out.update({
        "status": "disabled" if best["disabled"] else "writable",
        "entity_id": best["entity_id"],
        "point": best["point"],
        "mapped": mapped == best["entity_id"],
    })
    return out


async def route_request(
    app: NibePilotApp,
    method: str,
    path: str,
    query: Dict[str, List[str]],
    body: bytes,
    ingress_prefix: str = "",
) -> bytes:
    if path.startswith("/api/") and len(path) > 5:
        path = path.rstrip("/")

    if path == "/api/health" and method == "GET":
        return _json_response({"ok": True, "mode": app.ha.mode, "version": APP_VERSION, "app_version": APP_VERSION})

    if path == "/api/bootstrap" and method == "GET":
        return _json_response(await app.get_bootstrap())

    if path == "/api/state" and method == "GET":
        try:
            hours = _parse_positive_int((query.get("hours") or ["24"])[0], "hours", max_val=8760)
        except ValueError as exc:
            return _json_response({"error": str(exc)}, status=400)
        return _json_response(await app.get_live_state_readonly(history_hours=hours))

    if path == "/api/config" and method == "GET":
        return _json_response(_sanitize_config_for_client(app.config_store.get()))

    if path == "/api/config" and method in ("POST", "PUT", "PATCH"):
        try:
            patch = _parse_json_object(body)
            # Preserve stored Tibber API token when the client submits the masked placeholder
            if isinstance(patch.get("price"), dict) and patch["price"].get("tibber_api_token") == TOKEN_MASK:
                patch["price"].pop("tibber_api_token", None)
            async with app._get_eval_lock():
                prev_cfg = app.config_store.get()
                prev_mode = prev_cfg.get("operation_mode", "simulation")
                prev_ps = dict(prev_cfg.get("pump_settings") or {})
                updated = app.config_store.update(patch)
                updated_ps = dict(updated.get("pump_settings") or {})
                app.ha.clear_write_backoff()
                await app._dismiss_foreign_change_notifications()
                if prev_mode != "active" and updated.get("operation_mode") == "active":
                    updated = await _capture_backup_if_needed(app, updated)
                elif prev_mode == "active" and updated.get("operation_mode") == "active":
                    updated = await _capture_hw_period_backup_if_missing(app, updated)
                if prev_mode == "active" and updated.get("operation_mode") != "active":
                    restore_block = SafetyValidator.restore_write_block_reason(
                        updated, require_active=False, telemetry=app.latest_telemetry
                    )
                    if restore_block:
                        app.history_store.log_decision(
                            updated.get("operation_mode", "simulation"),
                            "safety",
                            f"Automatisk backupåterställning blockerad av säkerhetskontroll ({restore_block}).",
                            f"Automatic backup restore blocked by safety validator ({restore_block}).",
                        )
                    else:
                        via_snapshot = (
                            SafetyValidator.restore_snapshot_profile(updated) is not None
                            and not resolve_mapping_profile(updated).get("verified")
                        )
                        restored = await app.ha.restore_safe_defaults(updated, telemetry=app.latest_telemetry)
                        if restored:
                            detail = ", ".join(f"{a['target']}={a['value']}" for a in restored)
                            snap_note_sv = (
                                " (via senast verifierade snapshot-profilen, nuvarande profil overifierad)"
                                if via_snapshot
                                else ""
                            )
                            snap_note_en = (
                                " (via last verified snapshot profile, current profile unverified)"
                                if via_snapshot
                                else ""
                            )
                            app.history_store.log_decision(
                                updated.get("operation_mode", "simulation"),
                                "safety",
                                f"Failsafe: återställde pumpen vid lägesbyte ({detail}){snap_note_sv}.",
                                f"Failsafe: restored pump on mode change ({detail}){snap_note_en}.",
                                always_log=True,
                            )
                if isinstance(patch.get("pump_settings"), dict):
                    raw_ps = patch["pump_settings"]
                    if not app.ha.is_connected_to_ha:
                        for sys_idx in (1, 2, 3, 4):
                            bk = f"base_offset_s{sys_idx}"
                            if bk in raw_ps and updated_ps.get(bk) != prev_ps.get(bk):
                                setattr(app.ha, f"_sim_offset_s{sys_idx}", float(updated_ps.get(bk, 0.0)))
                    changed_direct_ps = {
                        k: raw_ps[k]
                        for k in raw_ps
                        if k not in ("base_offset_s1", "base_offset_s2", "base_offset_s3", "base_offset_s4")
                        and updated_ps.get(k) != prev_ps.get(k)
                    }
                    if changed_direct_ps:
                        await app.ha.apply_direct_pump_settings(updated, changed_direct_ps, app.latest_telemetry)
        except (ValueError, TypeError, AttributeError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            return _json_response({"error": str(exc)}, status=400)
        eval_res, cycle_error = await _safe_run_cycle(app, force_write=False)
        app.history_store.log_decision(
            updated.get("operation_mode", "simulation"),
            "config",
            "Inställningar sparade och styrningen uppdaterad.",
            "Settings saved and control evaluation updated.",
        )
        return _json_response(_with_cycle_error({
            "config": _sanitize_config_for_client(app.config_store.get()),
            "telemetry": app.latest_telemetry,
            "evaluation": eval_res,
            "advisor": app._compute_advisor(),
            "stats_24h": app._stats_24h(),
            "logs": app.history_store.get_logs(limit=35),
}, cycle_error))

    if path == "/api/boost_hotwater" and method == "POST":
        async with app._get_eval_lock():
            cfg_now = app.config_store.get()
            ok = await app.ha.trigger_manual_hotwater_boost(cfg_now, app.latest_telemetry)
            if ok:
                app.history_store.log_decision(
                    cfg_now.get("operation_mode", "simulation"),
                    "hotwater",
                    "Manuell Tillfällig Lyx (Extra varmvatten) aktiverad.",
                    "Manual Temporary Luxury (Extra hot water) triggered.",
                    always_log=True,
                )
            else:
                app.history_store.log_decision(
                    cfg_now.get("operation_mode", "simulation"),
                    "safety",
                    "Manuell varmvattenboost blockerades av skrivskyddet.",
                    "Manual hot water boost was blocked by the write guard.",
                )
        eval_res, cycle_error = await _safe_run_cycle(app, force_write=False)
        return _json_response(_with_cycle_error({
            "ok": ok,
            "telemetry": app.latest_telemetry,
            "evaluation": eval_res,
            "logs": app.history_store.get_logs(limit=35),
}, cycle_error))

    if path == "/api/mode" and method == "POST":
        try:
            payload = _parse_json_object(body)
            raw_mode = payload.get("operation_mode", "simulation")
            if not isinstance(raw_mode, str):
                raise ValueError("Invalid operation_mode")
            new_mode = raw_mode
            if new_mode not in ("simulation", "active", "paused"):
                raise ValueError("Invalid operation_mode")
            clear_log = (
                _parse_strict_bool(payload["clear_log"], "clear_log")
                if "clear_log" in payload
                else False
            )
        except (ValueError, TypeError, AttributeError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            return _json_response({"error": str(exc)}, status=400)
        async with app._get_eval_lock():
            prev_cfg = app.config_store.get()
            prev_mode = prev_cfg.get("operation_mode", "simulation")
            # Capture original pump values before the first Active Control write, and fill gaps on later starts.
            if prev_mode != "active" and new_mode == "active":
                prev_cfg = await _capture_backup_if_needed(app, prev_cfg)
                if clear_log:
                    app.history_store.clear_logs()
            updated = app.config_store.update({"operation_mode": new_mode})
            mode_names_sv = {"simulation": "Simuleringsläge", "active": "Skarp drift", "paused": "Pausad"}
            mode_names_en = {"simulation": "Simulation mode", "active": "Active control", "paused": "Paused"}
            app.history_store.log_decision(
                new_mode,
                "mode",
                f"Driftläge ändrat till: {mode_names_sv[new_mode]}",
                f"Operation mode changed to: {mode_names_en[new_mode]}",
            )
            # Failsafe: when leaving Active Control for Paused/Simulation, restore pump to safe base settings!
            if prev_mode == "active" and new_mode in ("paused", "simulation"):
                restore_block = SafetyValidator.restore_write_block_reason(
                    updated, require_active=False, telemetry=app.latest_telemetry
                )
                if restore_block:
                    app.history_store.log_decision(
                        new_mode,
                        "safety",
                        f"Failsafe: återställning blockerad av säkerhetskontroll ({restore_block}).",
                        f"Failsafe: restore blocked by safety validator ({restore_block}).",
                    )
                else:
                    via_snapshot = (
                        SafetyValidator.restore_snapshot_profile(updated) is not None
                        and not resolve_mapping_profile(updated).get("verified")
                    )
                    restored = await app.ha.restore_safe_defaults(updated, telemetry=app.latest_telemetry)
                    if restored:
                        used_backup = has_full_backup_snapshot(updated.get("pump_backup_snapshot"))
                        snapshot_note_sv = (
                            " (via senast verifierade snapshot-profilen, nuvarande profil overifierad)"
                            if via_snapshot
                            else ""
                        )
                        snapshot_note_en = (
                            " (via last verified snapshot profile, current profile unverified)"
                            if via_snapshot
                            else ""
                        )
                        msg_sv = (
                            "Failsafe: återställde pumpen till sparad backup."
                            if used_backup
                            else "Failsafe: återställde pannan till grundkurva, normalt varmvatten & värme PÅ."
                        ) + snapshot_note_sv
                        msg_en = (
                            "Failsafe: restored the pump to the saved backup snapshot."
                            if used_backup
                            else "Failsafe: restored pump to base curve, normal hot water & heating ON."
                        ) + snapshot_note_en
                        app.history_store.log_decision(new_mode, "safety", msg_sv, msg_en, always_log=True)
        eval_res, cycle_error = await _safe_run_cycle(app, force_write=(new_mode == "active"))
        return _json_response(_with_cycle_error({"config": _sanitize_config_for_client(updated), "evaluation": eval_res, "logs": app.history_store.get_logs(35)}, cycle_error))

    if path == "/api/quick_modes" and method == "POST":
        try:
            payload = _parse_json_object(body)
            async with app._get_eval_lock():
                cfg_cur = app.config_store.get()
                tz_name = cfg_cur.get("location", {}).get("time_zone")
                clean_patch: Dict[str, Any] = {}
                # v1.9.22: summer mode was removed; an old client sending it
                # is ignored rather than rejected.
                if "away_mode_enabled" in payload:
                    clean_patch["away_mode_enabled"] = _parse_strict_bool(
                        payload["away_mode_enabled"],
                        "away_mode_enabled",
                    )
                if "away_curve_drop_k" in payload:
                    raw_drop = payload["away_curve_drop_k"]
                    if isinstance(raw_drop, bool) or not isinstance(raw_drop, (int, float)):
                        raise ValueError("Invalid away_curve_drop_k: expected finite number")
                    drop_val = float(raw_drop)
                    if not math.isfinite(drop_val):
                        raise ValueError("Invalid away_curve_drop_k: expected finite number")
                    clean_patch["away_curve_drop_k"] = drop_val
                if "away_hw_mode" in payload:
                    raw_hw = payload["away_hw_mode"]
                    if not isinstance(raw_hw, str) or raw_hw not in ("economy", "blocked", "unchanged"):
                        raise ValueError("Invalid away_hw_mode")
                    clean_patch["away_hw_mode"] = raw_hw
                if "away_preheat_enabled" in payload:
                    clean_patch["away_preheat_enabled"] = _parse_strict_bool(
                        payload["away_preheat_enabled"],
                        "away_preheat_enabled",
                    )
                if "away_return_at" in payload:
                    raw_ret = payload["away_return_at"]
                    if raw_ret is not None and not isinstance(raw_ret, str):
                        raise ValueError("Invalid away_return_at: expected string")
                    ret_str = (raw_ret or "").strip()
                    if ret_str and parse_local_return_ts(ret_str, tz_name) is None:
                        return _json_response({"ok": False, "error": "Invalid away_return_at datetime format."}, status=400)
                    clean_patch["away_return_at"] = ret_str
                elif "away_mode_enabled" in clean_patch and not clean_patch["away_mode_enabled"]:
                    clean_patch["away_return_at"] = ""
                updated = app.config_store.update({"quick_modes": clean_patch}) if clean_patch else cfg_cur
                if clean_patch:
                    await app.ha.sync_quick_modes_to_ha(updated, clean_patch, app.latest_telemetry)
                    op_mode = updated.get("operation_mode", "simulation")
                    if "away_mode_enabled" in clean_patch:
                        ret_txt = str(updated.get("quick_modes", {}).get("away_return_at") or "").strip().replace("T", " ")
                        ret_sv = f" (hemkomst {ret_txt})" if (clean_patch["away_mode_enabled"] and ret_txt) else ""
                        ret_en = f" (return {ret_txt})" if (clean_patch["away_mode_enabled"] and ret_txt) else ""
                        on_off_sv = f"aktiverat{ret_sv}" if clean_patch["away_mode_enabled"] else "avaktiverat"
                        on_off_en = f"enabled{ret_en}" if clean_patch["away_mode_enabled"] else "disabled"
                        app.history_store.log_decision(op_mode, "control", f"Bortaläge {on_off_sv}.", f"Away mode {on_off_en}.")
        except (ValueError, TypeError, AttributeError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            return _json_response({"error": str(exc)}, status=400)
        eval_res, cycle_error = await _safe_run_cycle(app, force_write=(updated.get("operation_mode") == "active"))
        return _json_response(_with_cycle_error({
            "config": _sanitize_config_for_client(updated),
            "telemetry": app.latest_telemetry,
            "evaluation": eval_res,
            "stats_24h": app._stats_24h(),
            "logs": app.history_store.get_logs(limit=35),
}, cycle_error))

    if path == "/api/backup/capture" and method == "POST":
        cfg_now = app.config_store.get()
        old_hp = valid_backup_hw_period(cfg_now.get("pump_backup_snapshot"))
        snap = await app.ha.capture_pump_backup_snapshot(cfg_now)
        snap["partial_hw_period_only"] = False
        if valid_backup_hw_period(snap) is None and old_hp is not None:
            snap["hotwater_period"] = old_hp
        updated = app.config_store.update({"pump_backup_snapshot": snap})
        app.history_store.log_decision(
            updated.get("operation_mode", "simulation"),
            "safety",
            "Sparade ny backup av värmepumpens nuvarande grundinställningar.",
            "Saved new backup snapshot of current heat pump settings.",
        )
        return _json_response({
            "ok": True,
            "snapshot": snap,
            "config": _sanitize_config_for_client(updated),
            "logs": app.history_store.get_logs(limit=35),
        })

    if path == "/api/backup/restore" and method == "POST":
        async with app._get_eval_lock():
            cfg_now = app.config_store.get()
            if not has_full_backup_snapshot(cfg_now.get("pump_backup_snapshot")):
                return _json_response({"ok": False, "error": "No pump backup snapshot saved yet."}, status=400)
            block = SafetyValidator.restore_write_block_reason(
                cfg_now,
                require_active=True,
                telemetry=app.latest_telemetry,
            )
            if block:
                app.history_store.log_decision(
                    cfg_now.get("operation_mode", "simulation"),
                    "safety",
                    f"Återställning från backup blockerad av säkerhetskontroll ({block}).",
                    f"Backup restore blocked by safety validator ({block}).",
                )
                return _json_response(
                    {
                        "ok": False,
                        "blocked": True,
                        "reason": block,
                        "error": f"Backup restore blocked by safety validator ({block}).",
                        "config": _sanitize_config_for_client(cfg_now),
                        "logs": app.history_store.get_logs(limit=35),
                    },
                    status=409,
                )
            restored = await app.ha.restore_safe_defaults(
                cfg_now,
                require_active=True,
                telemetry=app.latest_telemetry,
            )
            failed = list(app.ha.restore_failures)
            updated = app.config_store.update({"operation_mode": "simulation"})
            if failed:
                missed = ", ".join(str(item.get("target")) for item in failed)
                app.history_store.log_decision(
                    "simulation",
                    "safety",
                    f"Återställningen blev ofullständig. Inte återställda: {missed}.",
                    f"Restore was incomplete. Not restored: {missed}.",
                    always_log=True,
                )
            else:
                app.history_store.log_decision(
                    "simulation",
                    "safety",
                    f"Återställde värmepumpen till sparad backup ({len(restored)} värden) och växlade till Simuleringsläge.",
                    f"Restored heat pump to saved backup snapshot ({len(restored)} values) and switched to Simulation Mode.",
                    always_log=True,
                )
        eval_res, cycle_error = await _safe_run_cycle(app, force_write=False)
        return _json_response(_with_cycle_error({
            "ok": not failed,
            "restored": restored,
            "failed": failed,
            "config": _sanitize_config_for_client(updated),
            "evaluation": eval_res,
            "logs": app.history_store.get_logs(limit=35),
}, cycle_error))

    if path == "/api/alarm/acknowledge" and method == "POST":
        try:
            payload = _parse_json_object(body)
        except (ValueError, TypeError, AttributeError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            return _json_response({"error": str(exc)}, status=400)
        cfg_now = app.config_store.get()
        tel_now = app.latest_telemetry or {}
        alarm_eid = str(cfg_now.get("entities", {}).get("alarm_number") or "").strip()
        if alarm_eid.startswith("binary_sensor."):
            return _json_response(
                {"ok": False, "error": "Binary alarm sensors have no distinct alarm code and cannot be acknowledged."},
                status=400,
            )
        if not tel_now.get("alarm_active") or not tel_now.get("alarm_can_acknowledge"):
            return _json_response(
                {"ok": False, "error": "No acknowledgeable active alarm."},
                status=400,
            )
        active_code = str(
            tel_now.get("alarm_code")
            if tel_now.get("alarm_code") not in (None, "", 0)
            else (tel_now.get("alarm_text") or "")
        ).strip()
        active_text = str(tel_now.get("alarm_text") or "").strip()
        if not active_code or active_code.lower() in NON_ACKABLE_ALARM_CODES:
            return _json_response({"ok": False, "error": "No distinct active alarm code."}, status=400)
        req_code = str(payload.get("code") or "").strip()
        if req_code and req_code.lower() not in {c for c in (active_code.lower(), active_text.lower()) if c}:
            return _json_response(
                {"ok": False, "error": "Provided code does not match the currently active alarm."},
                status=400,
            )
        updated = app.config_store.update({"safety": {"acknowledged_alarm_codes": [active_code]}})
        app.history_store.log_decision(
            updated.get("operation_mode", "simulation"),
            "safety",
            f"Larmkod '{active_code}' kvitterad av användaren — styrningen fortsätter (nya koder pausar fortfarande driften).",
            f"Alarm code '{active_code}' acknowledged by user — control resumes (any new code still pauses writes).",
        )
        eval_res, cycle_error = await _safe_run_cycle(app, force_write=False)
        return _json_response(_with_cycle_error({
            "ok": True,
            "acknowledged": active_code,
            "config": _sanitize_config_for_client(updated),
            "telemetry": app.latest_telemetry,
            "evaluation": eval_res,
            "logs": app.history_store.get_logs(limit=35),
}, cycle_error))

    if path == "/api/alarm/clear_ack" and method == "POST":
        try:
            payload = _parse_json_object(body)
        except (ValueError, TypeError, AttributeError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            return _json_response({"error": str(exc)}, status=400)
        cfg_now = app.config_store.get()
        code_filter = str(payload.get("code") or "").strip().lower()
        cur_codes = list(cfg_now.get("safety", {}).get("acknowledged_alarm_codes") or [])
        if code_filter:
            next_codes = [c for c in cur_codes if str(c).strip().lower() != code_filter]
        else:
            next_codes = []
        updated = app.config_store.update({"safety": {"acknowledged_alarm_codes": next_codes}})
        app.history_store.log_decision(
            updated.get("operation_mode", "simulation"),
            "safety",
            "Återställde kvitterade larmkoder — skyddsstopp gäller återigen för alla larm.",
            "Cleared acknowledged alarm codes — safety stop now applies to all alarms again.",
        )
        eval_res, cycle_error = await _safe_run_cycle(app, force_write=False)
        return _json_response(_with_cycle_error({
            "ok": True,
            "config": _sanitize_config_for_client(updated),
            "telemetry": app.latest_telemetry,
            "evaluation": eval_res,
            "logs": app.history_store.get_logs(limit=35),
}, cycle_error))

    if path == "/api/weekly_report" and method == "GET":
        return _json_response(app.build_weekly_report())

    if path == "/api/weekly_report/send" and method == "POST":
        if not app.ha.is_connected_to_ha:
            return _json_response({"error": "Not connected to Home Assistant (demo)."}, status=409)
        try:
            rep = await app.send_weekly_report()
            if rep.get("insufficient_data"):
                return _json_response(rep, status=409)
            return _json_response(rep)
        except Exception as exc:
            return _json_response({"error": str(exc)}, status=502)

    if path == "/api/disabled_pump_entities" and method == "GET":
        # v1.9.22: asked only after a discovery found no pump entities.
        # Read-only entity-registry count; null when unknown (demo, no WS).
        return _json_response({"counts": await app.ha.disabled_pump_entity_counts()})

    if path == "/api/myuplink_control_check" and method == "GET":
        # v1.9.24: can NibePilot control this pump through myUplink? Only
        # if HA has a myUplink number entity for offset S1 (the cloud
        # marks it writable). Read-only; never writes to HA or the pump.
        return _json_response(myuplink_control_status(app.config_store.get(), await app.ha.myuplink_offset_entries()))

    if path == "/api/entities" and method == "GET":
        return _json_response({"entities": await app.ha.list_entities()})

    if path == "/api/inactive-entities" and method == "GET":
        # v1.9.13: banner data for the config tab — entities the user
        # could enable. Informational only: a failing HA lookup must
        # never 500 the UI, so answer 200 with an empty list + error.
        try:
            return _json_response(await app.ha.find_inactive_entities(app.config_store.get()))
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("Failed to compute inactive entities: %s", exc)
            return _json_response({"items": [], "optional": [], "total_ha_entities": 0, "error": str(exc)})

    if path == "/api/discover" and method == "POST":
        try:
            payload = _parse_json_object(body)
            cfg_now = app.config_store.get()
            prof = cfg_now.get("pump_profile", {})
            raw_conn = payload["connection_type"] if "connection_type" in payload else prof.get("connection_type", "auto")
            raw_series = payload["pump_series"] if "pump_series" in payload else prof.get("pump_series", "auto")
            raw_model = payload["model_id"] if "model_id" in payload else prof.get("model_id", "")
            raw_cs = payload["climate_systems"] if "climate_systems" in payload else prof.get("climate_systems", 1)
            if not isinstance(raw_conn, str) or not isinstance(raw_series, str) or not isinstance(raw_model, str):
                raise ValueError("Discovery parameters must be strings")
            if isinstance(raw_cs, bool) or not isinstance(raw_cs, int) or not (1 <= raw_cs <= 4):
                raise ValueError("climate_systems must be integer 1..4")
            climate_systems = raw_cs
            conn_type = raw_conn.strip().lower() or "auto"
            pump_series = raw_series.strip().lower() or "auto"
            model_id = raw_model.strip()
            if conn_type not in ("nibegw", "modbus_tcp", "myuplink", "auto"):
                raise ValueError("Invalid connection_type")
            if pump_series not in ("f_series", "s_series", "auto"):
                raise ValueError("Invalid pump_series")
        except (ValueError, TypeError, AttributeError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            return _json_response({"error": str(exc)}, status=400)
        result = await app.ha.auto_discover(
            connection_type=conn_type,
            pump_series=pump_series,
            model_id=model_id,
            climate_systems=climate_systems,
            # v1.9.11: discovery only maps keys whose function is enabled
            # (same conditions as the UI field list). Install-specific
            # flags come from the stored config; the request's model and
            # climate systems override the stored ones.
            gate_ctx=gate_context_from_config(
                cfg_now,
                model_id=model_id,
                climate_systems=climate_systems,
            ),
        )
        # P1 (v1.9.7): a legacy "auto" config must not stay unverified after
        # discovery unambiguously found its profile — persist the detected
        # connection so writes are no longer blocked. Only when the stored
        # config itself is "auto" and exactly one profile was detected.
        # v1.9.9: also persist when the discovery request itself asked for
        # "auto": live HA evidence then wins over a stored value that may
        # itself be a wrong load-time migration guess (e.g. a myUplink user
        # whose "auto" was migrated to modbus_tcp by v1.9.8). Detection only
        # returns a single unambiguous candidate, so this cannot flip a
        # genuinely local setup to myUplink.
        detected = str(result.get("detected_connection") or "")
        stored_conn = str(prof.get("connection_type") or "").strip().lower()
        if (
            detected in ("nibegw", "modbus_tcp", "myuplink")
            and (stored_conn == "auto" or conn_type == "auto")
        ):
            try:
                # A local profile only verifies with a known pump series, so
                # persist the detected series too when the stored one is "auto"
                # (nibegw needs f_series, modbus_tcp needs s_series).
                patch_profile: Dict[str, str] = {"connection_type": detected}
                detected_series = str(result.get("detected_series") or "")
                if (
                    detected_series in ("f_series", "s_series")
                    and str(prof.get("pump_series") or "auto").strip().lower() == "auto"
                ):
                    patch_profile["pump_series"] = detected_series
                app.config_store.update({"pump_profile": patch_profile})
                result = {
                    **result,
                    "profile_id": detected,
                    "profile_verified": True,
                    "profile_reason": "",
                    "unverified_entities": [],
                    "connection_type_migrated_from_auto": detected,
                }
            except Exception as exc:  # pragma: no cover - defensive
                logger.warning("Failed to persist discovered connection_type %r: %s", detected, exc)
        return _json_response(result)

    if path == "/api/history" and method == "GET":
        try:
            hours = _parse_positive_int((query.get("hours") or ["24"])[0], "hours", max_val=8760)
        except ValueError as exc:
            return _json_response({"error": str(exc)}, status=400)
        return _json_response({
            "history": app.history_store.get_history(hours=hours),
            "stats_24h": app._stats_24h(),
            "period_stats": app._period_stats(hours),
        })

    if path == "/api/history/daily" and method == "GET":
        try:
            days = _parse_positive_int((query.get("days") or ["365"])[0], "days", max_val=36500)
        except ValueError as exc:
            return _json_response({"error": str(exc)}, status=400)
        tz_name = app.config_store.get().get("location", {}).get("time_zone")
        return _json_response(app.history_store.get_daily_history(days=days, tz_name=tz_name))

    if path == "/api/pump_setting" and method == "POST":
        # v1.9.18: one pump setting changed by the person. The UI shows a
        # confirmation first; the request must say confirm=true.
        try:
            req = _parse_json_object(body)
        except (ValueError, TypeError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            return _json_response({"error": str(exc)}, status=400)
        if req.get("confirm") is not True:
            return _json_response({"error": "confirm=true required"}, status=400)
        key = str(req.get("key") or "")
        async with app._get_eval_lock():
            cfg = app.config_store.get()
            res = await app.ha.apply_manual_pump_setting(cfg, key, req.get("value"), app.latest_telemetry)
            mode = cfg.get("operation_mode", "simulation")
            if res.get("ok") and res.get("changed"):
                app.history_store.log_decision(mode, "manual", res["message_sv"], res["message_en"], always_log=True)
                ps_key = _MANUAL_PS_KEYS.get(key)
                if ps_key and res.get("to") is not None:
                    cfg = app.config_store.update({"pump_settings": {ps_key: float(res["to"])}})
            elif not res.get("ok"):
                app.history_store.log_decision(mode, "manual", res.get("message_sv", ""), res.get("message_en", ""))
        return _json_response({
            "result": res,
            "config": _sanitize_config_for_client(cfg),
            "logs": app.history_store.get_logs(limit=100),
        })

    if path == "/api/diagnostics.json" and method == "GET":
        # v1.9.17: one-click diagnostics for GitHub issues. No secrets
        # (Tibber token masked) and no exact home position (rounded).
        body = json.dumps(app.build_diagnostics(), ensure_ascii=False, indent=2, default=str)
        return _build_http_response(
            200,
            body.encode("utf-8"),
            "application/json; charset=utf-8",
            extra_headers=['Content-Disposition: attachment; filename="nibepilot_diagnostics.json"'],
        )

    if path == "/api/export/daily.csv" and method == "GET":
        try:
            days = _parse_positive_int((query.get("days") or ["3650"])[0], "days", max_val=36500)
        except ValueError as exc:
            return _json_response({"error": str(exc)}, status=400)
        tz_name = app.config_store.get().get("location", {}).get("time_zone")
        csv_text = app.history_store.export_daily_csv(days=days, tz_name=tz_name)
        return _build_http_response(
            200,
            csv_text.encode("utf-8"),
            "text/csv; charset=utf-8",
            extra_headers=['Content-Disposition: attachment; filename="nibepilot_daily_history.csv"'],
        )

    if path == "/api/export/telemetry.csv" and method == "GET":
        try:
            hours = _parse_positive_int((query.get("hours") or ["168"])[0], "hours", max_val=8760)
        except ValueError as exc:
            return _json_response({"error": str(exc)}, status=400)
        tz_name = app.config_store.get().get("location", {}).get("time_zone")
        csv_text = app.history_store.export_telemetry_csv(hours=hours, tz_name=tz_name)
        return _build_http_response(
            200,
            csv_text.encode("utf-8"),
            "text/csv; charset=utf-8",
            extra_headers=['Content-Disposition: attachment; filename="nibepilot_telemetry_7d.csv"'],
        )

    if path == "/api/export/decisions.csv" and method == "GET":
        try:
            hours = _parse_positive_int((query.get("hours") or ["168"])[0], "hours", max_val=8760)
        except ValueError as exc:
            return _json_response({"error": str(exc)}, status=400)
        cfg = app.config_store.get()
        tz_name = cfg.get("location", {}).get("time_zone")
        secrets = [
            s for s in (
                (cfg.get("price") or {}).get("tibber_api_token"),
                getattr(app.ha, "token", None),
                os.environ.get("SUPERVISOR_TOKEN"),
                os.environ.get("HA_TOKEN"),
            )
            if isinstance(s, str) and len(s.strip()) >= 4
        ]
        csv_text = app.history_store.export_decisions_csv(hours=hours, tz_name=tz_name, redact_secrets=secrets)
        return _build_http_response(
            200,
            csv_text.encode("utf-8"),
            "text/csv; charset=utf-8",
            extra_headers=['Content-Disposition: attachment; filename="nibepilot_decisions_7d.csv"'],
        )

    if path == "/api/logs" and method == "GET":
        try:
            limit = _parse_positive_int((query.get("limit") or ["60"])[0], "limit", max_val=5000)
        except ValueError as exc:
            return _json_response({"error": str(exc)}, status=400)
        return _json_response({"logs": app.history_store.get_logs(limit=limit)})

    if path == "/api/evaluate" and method == "POST":
        eval_res, cycle_error = await _safe_run_cycle(app, force_write=False)
        return _json_response(_with_cycle_error({
            "config": _sanitize_config_for_client(app.config_store.get()),
            "telemetry": app.latest_telemetry,
            "evaluation": eval_res,
            "advisor": app._compute_advisor(),
            "stats_24h": app._stats_24h(),
            "logs": app.history_store.get_logs(limit=35),
}, cycle_error))

    if path == "/api/vv_ai/reset" and method == "POST":
        app.engine.vv_ai.reset_profile()
        eval_res, cycle_error = await _safe_run_cycle(app, force_write=False)
        app.history_store.log_decision(
            app.config_store.get().get("operation_mode", "simulation"),
            "hotwater",
            "VV-AI 168-timmars inlärningsprofil nollställd.",
            "VV-AI 168-hour learning profile reset.",
        )
        return _json_response(_with_cycle_error({"evaluation": eval_res, "logs": app.history_store.get_logs(limit=35)}, cycle_error))

    if path == "/api/config/reset" and method == "POST":
        async with app._get_eval_lock():
            prev_cfg = app.config_store.get()
            if prev_cfg.get("operation_mode") == "active":
                await app.ha.restore_safe_defaults(prev_cfg, telemetry=app.latest_telemetry)
            fresh = app.config_store.reset()
        eval_res, cycle_error = await _safe_run_cycle(app, force_write=False)
        app.history_store.log_decision(
            fresh.get("operation_mode", "simulation"),
            "config",
            "Alla inställningar återställda till grundläge (failsafe körd om aktiv).",
            "All settings reset to defaults (failsafe restored if active).",
        )
        return _json_response(_with_cycle_error({
            "config": _sanitize_config_for_client(fresh),
            "telemetry": app.latest_telemetry,
            "evaluation": eval_res,
            "advisor": app._compute_advisor(),
            "stats_24h": app._stats_24h(),
            "logs": app.history_store.get_logs(limit=35),
}, cycle_error))

    # Static frontend files (including /js/*.js modules)
    rel = "index.html" if path in ("", "/") else path.lstrip("/")
    frontend_root = FRONTEND_DIR.resolve()
    try:
        target = (frontend_root / rel).resolve()
        target.relative_to(frontend_root)
    except (ValueError, OSError):
        return _json_response({"error": "Not found"}, status=404)
    if not target.is_file():
        return _json_response({"error": "Not found"}, status=404)

    ctype, _ = mimetypes.guess_type(str(target))
    if target.suffix == ".js":
        ctype = "application/javascript; charset=utf-8"
    elif target.suffix == ".css":
        ctype = "text/css; charset=utf-8"
    elif target.suffix == ".html":
        ctype = "text/html; charset=utf-8"
    elif target.suffix == ".svg":
        ctype = "image/svg+xml"
    data = target.read_bytes()
    if target.name == "index.html" and ingress_prefix:
        if (
            ingress_prefix.startswith("/")
            and not any(ch in ingress_prefix for ch in ("<", ">", '"', "'", "\r", "\n"))
        ):
            base_tag = f'<base href="{ingress_prefix}/" />'.encode("utf-8")
            data = data.replace(b"<head>", b"<head>\n  " + base_tag, 1)
    return _build_http_response(200, data, ctype or "application/octet-stream")


async def _background_loop(app: NibePilotApp, stop_event: asyncio.Event) -> None:
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=60.0)
        except asyncio.TimeoutError:
            try:
                await app.run_cycle(force_write=False)
            except Exception as exc:
                logger.exception("Error during scheduled 60s control cycle: %s", exc)
            try:
                await app.maybe_send_weekly_report()
            except Exception as exc:
                logger.warning("Weekly report not sent: %s", exc)


async def serve(host: Optional[str] = None, port: int = 8099, data_dir: Optional[str] = None) -> None:
    app = NibePilotApp(data_dir=data_dir)
    await app.initialize()
    bind_host = _listen_host(app.ha.mode, host if host is not None else os.environ.get("NIBEPILOT_HOST"))

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    server = await asyncio.start_server(
        lambda r, w: handle_http_client(app, r, w),
        host=bind_host,
        port=port,
    )
    bg_task = asyncio.create_task(_background_loop(app, stop_event))
    logger.info("Listening on http://%s:%d (HA connection mode: %s)", bind_host, port, app.ha.mode)

    async with server:
        await stop_event.wait()

    bg_task.cancel()
    try:
        await bg_task
    except asyncio.CancelledError:
        pass
    # Failsafe on graceful shutdown (add-on stop / update / HA restart): restore pump to safe base defaults
    cfg_exit = app.config_store.get()
    if cfg_exit.get("operation_mode") == "active":
        logger.info("Graceful shutdown in Active mode — restoring safe pump defaults...")
        try:
            restored_exit = await asyncio.wait_for(
                app.ha.restore_safe_defaults(cfg_exit, telemetry=app.latest_telemetry, prefer_base_offset=True),
                timeout=12.0,
            )
            if restored_exit:
                detail = ", ".join(f"{a['target']}={a['value']}" for a in restored_exit)
                app.history_store.log_decision(
                    "active",
                    "safety",
                    f"Failsafe vid omstart/uppdatering: återställde pumpen ({detail}).",
                    f"Failsafe on restart/update: restored pump ({detail}).",
                    always_log=True,
                )
            for skipped in getattr(app.ha, "restore_skipped_foreign", None) or []:
                app.history_store.log_decision(
                    "active",
                    "safety",
                    skipped["msg_sv"],
                    skipped["msg_en"],
                )
            if app.ha.restore_failures:
                logger.warning("Shutdown restore incomplete: %s", app.ha.restore_failures)
        except Exception as exc:
            logger.warning("Shutdown failsafe restore skipped/timed out: %s", exc)


def main() -> None:
    port = int(os.environ.get("NIBEPILOT_PORT", "8099"))
    asyncio.run(serve(host=os.environ.get("NIBEPILOT_HOST"), port=port))


if __name__ == "__main__":
    main()
