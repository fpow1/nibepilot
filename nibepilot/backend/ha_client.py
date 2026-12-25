"""Home Assistant Core / Supervisor REST client, State-Diff Guard, Nibe auto-discovery & simulator."""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.entity_specs import (
    MYUPLINK_BETA_MAX_KELVIN_PER_DAY,
    MYUPLINK_BETA_MAX_KELVIN_PER_WINDOW,
    MYUPLINK_BETA_MAX_WRITES_PER_DAY,
    MYUPLINK_BETA_MAX_WRITES_PER_WINDOW,
    MYUPLINK_BETA_WINDOW_SEC,
    resolve_mapping_profile,
)
from backend.tz_util import local_dt, set_default_timezone
from backend.ha_common import (  # noqa: F401
    DEFROST_LINKED_ALARM_CODES,
    DEFROST_LINKED_GRACE_SEC,
    DISCOVERY_RULES,
    INFO_ALARM_CODES,
    NON_ACKABLE_ALARM_CODES,
    _BACKUP_META_KEYS,
    _BACKUP_PROFILE_META_KEYS,
    _COMMON_HOUSE_DISCOVERY_RULES,
    _CONNECTION_WRITE_ERROR_HINTS,
    _CURVE_OFFSET_EXCLUDE_RE,
    _DISCOVERY_EXCLUDE,
    _DISCOVERY_RULES_BY_PROFILE,
    _MODBUS_TCP_DISCOVERY_RULES,
    _MYUPLINK_DISCOVERY_RULES,
    _NIBEGW_DISCOVERY_RULES,
    _SENSOR_ONLY_DISCOVERY_KEYS,
    _TEMPERATURE_TELEMETRY_KEYS,
    _WRITE_CTX,
    _is_connection_write_error,
    _parse_float,
    _record_snapshot_profile,
    _state_bool,
    backup_read_plan,
    backup_snapshot_needs_fill,
    backup_value_keys,
    logger,
    merge_backup_snapshot,
    nibe_write_context,
    validate_temperature,
)
from backend.ha_discovery import DiscoveryMixin
from backend.ha_telemetry import TelemetryMixin
from backend.ha_controls import ControlsMixin
from backend.ha_writes import WritePrimitivesMixin
from backend.ha_demo import DemoMixin


class HomeAssistantClient(DiscoveryMixin, TelemetryMixin, ControlsMixin, WritePrimitivesMixin, DemoMixin):
    """Communicates with Home Assistant Core API (via Supervisor token or URL+Token).

    Includes:
    - Targeted per-entity fetching (`GET /states/<entity_id>`) instead of full `/states` dumps
    - State-Diff Guard so identical register values are NEVER re-written over RS485/Modbus
    - Physics-inspired Nibe simulator when running outside Home Assistant
    """

    @staticmethod
    def _read_supervisor_token() -> str:
        for env_key in ("SUPERVISOR_TOKEN", "HASSIO_TOKEN"):
            val = os.environ.get(env_key, "").strip()
            if val:
                return val
        for s6_path in (
            "/run/s6/container_environment/SUPERVISOR_TOKEN",
            "/var/run/s6/container_environment/SUPERVISOR_TOKEN",
            "/run/s6/container_environment/HASSIO_TOKEN",
            "/var/run/s6/container_environment/HASSIO_TOKEN",
        ):
            try:
                if os.path.isfile(s6_path):
                    with open(s6_path, "r", encoding="utf-8") as fh:
                        val = fh.read().strip()
                    if val:
                        return val
            except OSError:
                continue
        return ""

    def __init__(self) -> None:
        sup_token = self._read_supervisor_token()
        ha_token = os.environ.get("HA_TOKEN", "").strip()
        if sup_token:
            self.base_url = os.environ.get("HA_URL", "http://supervisor/core/api").rstrip("/")
            self.token = sup_token
            self.mode = "supervisor"
            logger.info("Home Assistant Supervisor API token loaded (base_url=%s)", self.base_url)
        elif ha_token:
            raw_url = os.environ.get("HA_URL", "http://homeassistant.local:8123").rstrip("/")
            self.base_url = raw_url if raw_url.endswith("/api") else f"{raw_url}/api"
            self.token = ha_token
            self.mode = "external"
            logger.info("Home Assistant External API token loaded (base_url=%s)", self.base_url)
        else:
            self.base_url = ""
            self.token = ""
            self.mode = "demo_simulator"
            logger.warning("No SUPERVISOR_TOKEN or HA_TOKEN found — running in built-in Demo Simulator mode")

        self._sim_offset_s1: float = 0.0
        self._sim_offset_s2: float = 0.0
        self._sim_offset_s3: float = 0.0
        self._sim_offset_s4: float = 0.0
        self._sim_dm: float = -145.0
        self._sim_hw_mode: str = "normal"
        self._sim_temp_lux: bool = False
        self._sim_hw_boost_until: float = 0.0
        self._sim_fan: str = "normal"
        self._last_states_cache: Dict[str, Dict[str, Any]] = {}
        self._cache_fetched_at: Dict[str, float] = {}
        self._hw_period_forced_off = False
        self.restore_failures: List[Dict[str, str]] = []
        self.restore_skipped_foreign: List[Dict[str, str]] = []
        self.last_error: Optional[str] = None
        self.last_write_error: Optional[str] = None
        # P1-2 (v1.9.13): True when the last apply_controls() cycle had a
        # failed or backoff-skipped write, so main.py can withhold
        # _last_write_ts and retry next cycle despite the interval.
        self.last_apply_any_failed: bool = False
        self._last_read_had_conn_errors: bool = False
        self._write_fail_backoff: Dict[str, Tuple[float, int, str]] = {}
        # P3-7 (review, v1.9.13): entity ids whose current backoff came
        # from a CONNECTION failure (see _is_connection_write_error).
        # Read-recovery clears only these; a backoff from an
        # entity-specific write failure survives a healthy read.
        self._write_backoff_conn_error: set = set()
        # v1.9.17: read-back verification. Every physical write is checked
        # against HA's live state on later reads; a pump that does not take
        # the value is reported and the entity is paused (never retried
        # blindly). Entries: eid -> {expected, key, at, checks}.
        self._pending_verify: Dict[str, Dict[str, Any]] = {}
        self.write_verify_failures: List[Dict[str, Any]] = []
        self.write_verify_ok_count: int = 0
        # v1.9.42 (#82): value NibePilot wrote whose read-back timed out.
        # NibeGW can report a written register 6-7 min late; when exactly
        # that value shows up later it is our own write, not someone else's.
        # eid -> (expected value, monotonic deadline)
        self._late_confirm: Dict[str, Tuple[str, float]] = {}
        # v1.9.51 (#1): confirmed writes waiting to be notified (read-back OK only).
        self._confirmed_writes_queue: List[Dict[str, Any]] = []
        self._late_confirm_meta: Dict[str, Tuple[str, Optional[str]]] = {}
        # v1.9.17: daily write caps (per local day, in memory).
        self._daily_caps: Dict[str, Any] = {
            "day": "",
            "writes": {},
            "kelvin": 0.0,
            "logged": set(),
            "window_logged": set(),
            "fallback": {},
            "window_writes": [],
        }
        self._daily_caps_path: Optional[Path] = None
        # v1.9.17: foreign-change detection. Last curve offset value that
        # NibePilot wrote or accepted, per entity id. A different value on
        # a later read, with no write of ours in flight, means something
        # else changed it (pump display, myUplink, an HA automation).
        self._known_values: Dict[str, str] = {}
        self._own_write_at: Dict[str, float] = {}
        self.foreign_changes: List[Dict[str, Any]] = []
        # v1.9.55: track active foreign-change holds so returning to our prior
        # value releases the pause at once, and notify/dismiss events stay synced.
        self._foreign_hold: Dict[str, Dict[str, Any]] = {}
        self._foreign_release_events: List[Dict[str, Any]] = []
        self._foreign_seq: int = 0
        # v1.9.38: set when the daily-cap fallback to base ran; main.py logs it once and clears it.
        self.last_cap_fallback: Optional[Dict[str, Any]] = None
        self._cap_fallback_attempts: Dict[str, int] = {}
        # v1.9.37: per-zone last physical curve offset write (ts, dir (+1/-1), new_val)
        # used by controller anti-reversal hold guard.
        self._last_curve_write: Dict[int, Tuple[float, int, float]] = {}

    # --- v1.9.17: daily caps -------------------------------------------
    def set_state_dir(self, data_dir: str) -> None:
        self._daily_caps_path = Path(data_dir) / "daily_caps.json"
        self._load_daily_caps()
        self._own_writes_path = Path(data_dir) / "own_writes.json"
        self._load_own_writes()
        self._foreign_holds_path = Path(data_dir) / "foreign_holds.json"
        self._load_foreign_holds()

    # --- v1.9.40: own writes survive a restart ---------------------------
    # The shutdown failsafe writes the base offset from the old process
    # just before an update or restart. NibeGW reports the old value for
    # another minute or so, and the new process would read that lag as a
    # change made outside NibePilot and pause for 6 h (#60). Recent own
    # writes are therefore saved with their wall-clock time, and the new
    # process gives them the same read-back grace as its own writes.
    _own_writes_path: Optional[Path] = None
    _foreign_holds_path: Optional[Path] = None

    def _load_foreign_holds(self) -> None:
        """v1.9.55: reload active foreign-change pauses after a restart without extending until_wall."""
        path = self._foreign_holds_path
        if not path or not path.is_file():
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return
        if not isinstance(raw, dict):
            return
        now_wall, now_mono = time.time(), time.monotonic()
        changed = False
        for eid, entry in raw.items():
            if not isinstance(entry, dict):
                changed = True
                continue
            key = str(entry.get("key") or "")
            raw_until = entry.get("until_wall")
            if isinstance(raw_until, bool):
                changed = True
                continue
            until_wall = _parse_float(raw_until)
            if (
                key not in self.FOREIGN_WATCH_KEYS
                or entry.get("ours") is None
                or entry.get("to") is None
                or until_wall is None
                or not math.isfinite(until_wall)
            ):
                changed = True
                continue
            remaining = until_wall - now_wall
            if remaining <= 0.0:
                changed = True
                self._foreign_release_events.append({
                    "entity_id": str(eid),
                    "key": key,
                    "reason": "expired",
                    "value": None,
                    "ours": str(entry["ours"]),
                    "ts": now_wall,
                    "_seq": self._foreign_seq,
                    "dismiss_always": True,
                })
                continue
            raw_pause_h = entry.get("pause_h")
            parsed_pause_h = None if isinstance(raw_pause_h, bool) else _parse_float(raw_pause_h)
            if parsed_pause_h is not None and math.isfinite(parsed_pause_h) and parsed_pause_h > 0.0:
                saved_pause_h = min(float(parsed_pause_h), 48.0)
            else:
                saved_pause_h = 0.75
            max_remaining = saved_pause_h * 3600.0
            if remaining > max_remaining:
                remaining = max_remaining
                until_wall = now_wall + remaining
                changed = True
            until_mono = now_mono + remaining
            self._foreign_hold[str(eid)] = {
                "ours": str(entry["ours"]),
                "key": key,
                "until": until_mono,
                "until_wall": until_wall,
                "to": str(entry["to"]),
                "pause_h": saved_pause_h,
                "notified": bool(entry.get("notified", True)),
            }
            self._write_fail_backoff[str(eid)] = (until_mono, 1, "foreign_change")
            self._known_values[str(eid)] = str(entry["to"])
        if changed:
            self._persist_foreign_holds()

    def _persist_foreign_holds(self) -> None:
        path = self._foreign_holds_path
        if not path:
            return
        if not self._foreign_hold:
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            except Exception as exc:
                logger.debug("Could not remove foreign_holds.json: %s", exc)
            return
        data: Dict[str, Any] = {}
        for eid, hold in self._foreign_hold.items():
            data[str(eid)] = {
                "key": hold["key"],
                "ours": hold["ours"],
                "to": hold["to"],
                "until_wall": hold["until_wall"],
                "pause_h": float(hold.get("pause_h", 0.75)),
                "notified": bool(hold.get("notified", False)),
            }
        try:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            os.replace(tmp, path)
        except Exception as exc:
            logger.debug("Could not save foreign_holds.json: %s", exc)

    def _load_own_writes(self) -> None:
        path = self._own_writes_path
        if not path or not path.is_file():
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return
        if not isinstance(raw, dict):
            return
        now_wall, now_mono = time.time(), time.monotonic()
        for eid, entry in raw.items():
            if not isinstance(entry, dict):
                continue
            ts = _parse_float(entry.get("ts"))
            if ts is None or not math.isfinite(ts):
                continue
            age = now_wall - ts
            if 0.0 <= age < self.FOREIGN_WRITE_GRACE_SEC:
                self._own_write_at[str(eid)] = now_mono - age

    def _persist_own_write(self, entity_id: str, value: Any) -> None:
        path = self._own_writes_path
        if not path:
            return
        now_wall = time.time()
        data: Dict[str, Any] = {}
        try:
            if path.is_file():
                old = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(old, dict):
                    for eid, entry in old.items():
                        ts = _parse_float(entry.get("ts")) if isinstance(entry, dict) else None
                        if ts is not None and 0.0 <= now_wall - ts < self.FOREIGN_WRITE_GRACE_SEC:
                            data[str(eid)] = entry
        except Exception:
            data = {}
        data[entity_id] = {"ts": now_wall, "value": str(value)}
        try:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            os.replace(tmp, path)
        except Exception as exc:  # never let bookkeeping break a write
            logger.debug("Could not save own write for %s: %s", entity_id, exc)

    @staticmethod
    def _clean_window_writes(raw_list: Any, now_ts: Optional[float] = None) -> List[Dict[str, Any]]:
        if not isinstance(raw_list, list):
            return []
        now = time.time() if now_ts is None else float(now_ts)
        cutoff = now - MYUPLINK_BETA_WINDOW_SEC
        cleaned: List[Dict[str, Any]] = []
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            ts = _parse_float(item.get("ts"))
            k = _parse_float(item.get("k"))
            eid = item.get("eid")
            if ts is None or not math.isfinite(ts) or ts <= cutoff:
                continue
            if k is None or not math.isfinite(k) or k < 0.0:
                k = 0.0
            if not isinstance(eid, str) or not eid:
                continue
            cleaned.append({"ts": float(ts), "k": round(float(k), 4), "eid": eid})
        cleaned.sort(key=lambda w: w["ts"])
        return cleaned

    def _load_daily_caps(self, tz_name: Optional[str] = None) -> None:
        if not self._daily_caps_path or not self._daily_caps_path.is_file():
            return
        try:
            raw = json.loads(self._daily_caps_path.read_text(encoding="utf-8"))
        except Exception:
            return
        if not isinstance(raw, dict):
            return
        now = time.time()
        window_writes = self._clean_window_writes(raw.get("window_writes"), now)
        today = local_dt(now, tz_name).strftime("%Y-%m-%d")
        if str(raw.get("day") or "") != today:
            # Midnight rollover still preserves recent rolling 6 h window writes.
            self._daily_caps = {
                "day": today,
                "writes": {},
                "kelvin": 0.0,
                "logged": set(),
                "window_logged": set(),
                "fallback": {},
                "window_writes": window_writes,
            }
            return
        writes_raw = raw.get("writes") if isinstance(raw.get("writes"), dict) else {}
        writes: Dict[str, int] = {}
        for k, v in writes_raw.items():
            try:
                writes[str(k)] = max(0, int(v))
            except (TypeError, ValueError):
                continue
        try:
            kelvin = max(0.0, float(raw.get("kelvin") or 0.0))
        except (TypeError, ValueError):
            kelvin = 0.0
        fallback_raw = raw.get("fallback") if isinstance(raw.get("fallback"), dict) else {}
        fallback: Dict[str, Optional[float]] = {}
        for k, v in fallback_raw.items():
            fallback[str(k)] = _parse_float(v)
        self._daily_caps = {
            "day": today,
            "writes": writes,
            "kelvin": kelvin,
            "logged": set(),
            "window_logged": set(),
            "fallback": fallback,
            "window_writes": window_writes,
        }

    def _save_daily_caps(self) -> None:
        if not self._daily_caps_path:
            return
        window_writes = self._clean_window_writes(self._daily_caps.get("window_writes"))
        self._daily_caps["window_writes"] = window_writes
        payload = {
            "day": str(self._daily_caps.get("day") or ""),
            "writes": dict(self._daily_caps.get("writes") or {}),
            "kelvin": round(float(self._daily_caps.get("kelvin") or 0.0), 3),
            "fallback": dict(self._daily_caps.get("fallback") or {}),
            "window_writes": window_writes,
        }
        try:
            self._daily_caps_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self._daily_caps_path.with_name(f"{self._daily_caps_path.name}.tmp.{os.getpid()}")
            tmp_path.write_text(json.dumps(payload), encoding="utf-8")
            os.replace(tmp_path, self._daily_caps_path)
        except OSError as exc:
            logger.debug("Could not persist daily caps: %s", exc)

    def _caps_today(self, tz_name: Optional[str] = None) -> Dict[str, Any]:
        now = time.time()
        day = local_dt(now, tz_name).strftime("%Y-%m-%d")
        old_day = self._daily_caps.get("day")
        if old_day != day:
            window_writes = self._clean_window_writes(self._daily_caps.get("window_writes"), now)
            self._daily_caps = {
                "day": day,
                "writes": {},
                "kelvin": 0.0,
                "logged": set(),
                "window_logged": set(),
                "fallback": {},
                "window_writes": window_writes,
            }
            self._cap_fallback_attempts = {}
            if old_day:
                self._save_daily_caps()
        else:
            self._daily_caps.setdefault("window_writes", [])
            self._daily_caps.setdefault("window_logged", set())
        return self._daily_caps

    def daily_cap_only_block_reason(self, eid: str, entity_key: Optional[str], new_value: Optional[float], config: Dict[str, Any]) -> Optional[str]:
        """Return why a write is over today's calendar-day cap, or None when it may go."""
        if not entity_key:
            return None
        safety = config.get("safety", {}) if isinstance(config, dict) else {}
        tz_name = (config.get("location") or {}).get("time_zone") if isinstance(config, dict) else None
        max_writes = int(safety.get("max_writes_per_entity_per_day") or 48)
        max_kelvin = float(safety.get("max_offset_kelvin_per_day") or 40.0)
        beta = resolve_mapping_profile(config).get("control_beta")
        if beta == "s_modbus":
            # v1.9.39: the S beta gets the same bug backstop as F (48 writes /
            # 40 K). Hold time and hunting guard protect it in normal use.
            max_writes = min(max_writes, 48)
            max_kelvin = min(max_kelvin, 40.0)
        elif beta == "myuplink":
            # v1.9.60 (#98): myUplink beta calendar-day cap raised to 24 / 20 K,
            # paired with a rolling 6 h window cap (8 writes / 8 K).
            max_writes = min(max_writes, MYUPLINK_BETA_MAX_WRITES_PER_DAY)
            max_kelvin = min(max_kelvin, MYUPLINK_BETA_MAX_KELVIN_PER_DAY)
        caps = self._caps_today(tz_name)
        # v1.9.38: keep one write of today's budget for the fallback to the
        # base offset, so that write also stays inside the cap.
        reserve = 1 if entity_key.startswith("curve_offset_s") and eid not in (caps.get("fallback") or {}) else 0
        if int(caps["writes"].get(eid, 0)) >= max_writes - reserve:
            return f"{eid}: dagens tak på {max_writes} skrivningar är nått"
        if entity_key.startswith("curve_offset_s") and new_value is not None:
            prev = self._cap_baseline(eid)
            delta = abs(float(new_value) - prev) if prev is not None else 0.0
            if caps["kelvin"] + delta > max_kelvin + 1e-9:
                return f"{eid}: dagens tak på {max_kelvin:g} K kurvändring är nått"
        return None

    def myuplink_window_block_info(
        self,
        eid: str,
        entity_key: Optional[str],
        new_value: Optional[float],
        config: Dict[str, Any],
        now_ts: Optional[float] = None,
    ) -> Optional[Dict[str, Any]]:
        """Return rolling 6 h block details for myUplink beta, or None when allowed."""
        if not entity_key or resolve_mapping_profile(config).get("control_beta") != "myuplink":
            return None
        safety = config.get("safety", {}) if isinstance(config, dict) else {}
        tz_name = (config.get("location") or {}).get("time_zone") if isinstance(config, dict) else None
        user_max_w = int(safety.get("max_writes_per_entity_per_day") or 48)
        user_max_k = float(safety.get("max_offset_kelvin_per_day") or 40.0)
        max_w = min(user_max_w, MYUPLINK_BETA_MAX_WRITES_PER_DAY, MYUPLINK_BETA_MAX_WRITES_PER_WINDOW)
        max_k = min(user_max_k, MYUPLINK_BETA_MAX_KELVIN_PER_DAY, MYUPLINK_BETA_MAX_KELVIN_PER_WINDOW)
        now = time.time() if now_ts is None else float(now_ts)
        caps = self._caps_today(tz_name)
        recent = self._clean_window_writes(caps.get("window_writes"), now)
        caps["window_writes"] = recent
        eid_recent = [w for w in recent if w.get("eid") == eid]
        win_k = sum(float(w.get("k", 0.0)) for w in recent)
        delta = 0.0
        if entity_key.startswith("curve_offset_s") and new_value is not None:
            prev = self._cap_baseline(eid)
            delta = abs(float(new_value) - prev) if prev is not None else 0.0
        writes_blocked = len(eid_recent) >= max_w
        kelvin_blocked = (
            entity_key.startswith("curve_offset_s")
            and new_value is not None
            and (win_k + delta > max_k + 1e-6)
        )
        if not writes_blocked and not kelvin_blocked:
            return None
        release_ts = now
        if writes_blocked:
            idx = max(0, len(eid_recent) - max_w)
            release_ts = max(release_ts, float(eid_recent[idx]["ts"]) + MYUPLINK_BETA_WINDOW_SEC)
        if kelvin_blocked:
            k_entries = [w for w in recent if float(w.get("k", 0.0)) > 0.0]
            freed = 0.0
            t_k: Optional[float] = None
            for w in k_entries:
                freed += float(w["k"])
                if win_k - freed + delta <= max_k + 1e-6:
                    t_k = float(w["ts"]) + MYUPLINK_BETA_WINDOW_SEC
                    break
            if t_k is None:
                t_k = (float(k_entries[-1]["ts"]) if k_entries else now) + MYUPLINK_BETA_WINDOW_SEC
            release_ts = max(release_ts, t_k)
        next_hm = local_dt(release_ts, tz_name).strftime("%H:%M")
        if writes_blocked and kelvin_blocked:
            cause_sv = f"{max_w} skrivningar och {max_k:g} K per 6 h"
            cause_en = f"{max_w} writes and {max_k:g} K per 6 h"
        elif writes_blocked:
            cause_sv = f"{max_w} skrivningar per 6 h"
            cause_en = f"{max_w} writes per 6 h"
        else:
            cause_sv = f"{max_k:g} K per 6 h"
            cause_en = f"{max_k:g} K per 6 h"
        return {
            "next_ts": release_ts,
            "next_hm": next_hm,
            "writes": len(eid_recent),
            "max_writes": max_w,
            "kelvin": round(win_k, 2),
            "max_kelvin": max_k,
            "reason_sv": (
                f"myUplink 6-timmarstak nått ({cause_sv}) för {eid}. "
                f"Kurvan står kvar. Nästa ändring tillåts kl {next_hm}."
            ),
            "reason_en": (
                f"myUplink 6-hour cap reached ({cause_en}) for {eid}. "
                f"The curve stays in place. Next change allowed at {next_hm}."
            ),
        }

    def daily_cap_block_reason(self, eid: str, entity_key: Optional[str], new_value: Optional[float], config: Dict[str, Any]) -> Optional[str]:
        """Return why a write is over today's cap or rolling 6 h window, or None when it may go."""
        daily = self.daily_cap_only_block_reason(eid, entity_key, new_value, config)
        if daily:
            return daily
        win = self.myuplink_window_block_info(eid, entity_key, new_value, config)
        if win:
            return str(win["reason_sv"])
        return None

    def _cap_baseline(self, eid: str) -> Optional[float]:
        """v1.9.38 (#60): the value the curve change is measured from.

        While one of our writes waits for read-back, HA can still show the
        old value (NibeGW lags 1-2 min). The baseline is then the value we
        already sent, so writing the same target again costs 0 K and a
        new target is counted from what the pump is about to hold."""
        pend = self._pending_verify.get(eid)
        if pend:
            expected = _parse_float(pend.get("expected"))
            if expected is not None:
                return expected
        return self._cached_float(eid)

    def final_curve_target(self, eid: str, target: float, config: Dict[str, Any]) -> Tuple[float, Optional[Tuple[str, str]]]:
        """v1.9.38: the curve offset value that will actually be written.

        The safety validator limits the step on the unrounded target, and
        the write layer then rounds half up to the entity's own step. That
        rounding could go past the per-write limit (limit 1.5 K on a 1 K
        entity: 0 -> 1.5 -> 2). Here the rounded value is pulled back
        toward the current value until it fits the limit. When the limit is
        smaller than one hardware step, no allowed write exists: the write
        is refused with a clear reason instead of silently doing more.
        The returned value is what the daily cap is checked against.
        """
        value = self._value_as_written(eid, target) if hasattr(self, "_value_as_written") else target
        cur = self._cap_baseline(eid)
        if cur is None:
            return value, None
        safety = (config or {}).get("safety", {}) or {}
        try:
            limit = float(safety.get("max_offset_change_per_write", 1.0) or 0.0)
        except (TypeError, ValueError):
            limit = 1.0
        if limit <= 0.0:
            limit = 1.0
        if resolve_mapping_profile(config).get("control_beta") in ("s_modbus", "myuplink"):
            limit = min(limit, 1.0)
        delta = value - cur
        if abs(delta) <= limit + 1e-6:
            return value, None
        attrs = (self._last_states_cache.get(eid) or {}).get("attributes") or {}
        step = _parse_float(attrs.get("step"))
        sign = 1.0 if delta > 0 else -1.0
        if step is not None and step > 0:
            n = math.floor(limit / step + 1e-9)
            if n < 1:
                return cur, (
                    f"Skrivning stoppad: {eid} kan bara ändras i steg om {step:g} K, men högsta ändring per skrivning är "
                    f"{limit:g} K. Höj ”Max kurvförändring per skrivning” till minst {step:g} K under Värmekurva & Läge.",
                    f"Write stopped: {eid} only changes in steps of {step:g} K, but the largest change per write is "
                    f"{limit:g} K. Raise \"Max curve change per write\" to at least {step:g} K under Heat Curve & Mode.",
                )
            value = round(cur + sign * n * step, 4)
        else:
            value = round(cur + sign * limit, 4)
        return value, None

    # v1.9.38 (#60): NibeGW can take 1-2 min to read a new value back.
    # A write of the same target to an entity whose last write is still
    # unconfirmed is held this long instead of being sent again.
    REWRITE_HOLD_SEC = 180.0

    def awaiting_readback(self, eid: str, value: Any) -> bool:
        """True when `value` is already on its way to `eid` (sent less than
        REWRITE_HOLD_SEC ago and not yet confirmed by read-back)."""
        pend = self._pending_verify.get(eid)
        if not pend:
            return False
        # Measured from the latest send, so a held-then-resent value is not
        # sent again every cycle while the first read-back is still due.
        if time.monotonic() - float(pend.get("sent_at", pend.get("at", 0.0))) >= self.REWRITE_HOLD_SEC:
            return False
        num = _parse_float(value)
        if num is not None and hasattr(self, "_value_as_written"):
            value = self._value_as_written(eid, num)
        return self._states_match(value, pend.get("expected"))

    def _record_daily_write(self, eid: str, entity_key: Optional[str], prev: Optional[float], new: Optional[float]) -> None:
        if not entity_key:
            return
        now = time.time()
        caps = self._caps_today()
        caps["writes"][eid] = int(caps["writes"].get(eid, 0)) + 1
        delta_k = 0.0
        if entity_key.startswith("curve_offset_s") and prev is not None and new is not None:
            delta_k = abs(float(new) - float(prev))
            caps["kelvin"] = float(caps["kelvin"]) + delta_k
            if delta_k >= 0.05 and entity_key[-1].isdigit():
                self._last_curve_write[int(entity_key[-1])] = (
                    now,
                    1 if float(new) > float(prev) else -1,
                    float(new),
                )
        win_writes = self._clean_window_writes(caps.get("window_writes"), now)
        win_writes.append({"ts": now, "k": round(delta_k, 4), "eid": eid})
        caps["window_writes"] = win_writes
        self._save_daily_caps()

    # v1.9.38: when the daily cap stops a curve offset, NibePilot makes ONE
    # last write back to the base offset (past the cap) and then holds
    # still until midnight, instead of freezing on whatever value happened
    # to apply. The cycle's safety checks (alarm, stale outdoor sensor,
    # foreign-change pause) have already passed when this runs; if they
    # block, nothing is written and the pump stays where it is.
    CAP_NOTIFICATION_ID = "nibepilot_write_guard"
    CAP_FALLBACK_MAX_ATTEMPTS = 3

    async def cap_fallback_to_base(self, eid: str, entity_key: str, config: Dict[str, Any], cap_reason: str) -> Optional[Dict[str, Any]]:
        """Run the one-per-day fallback for `eid`. Returns the physical write
        (for the action list) when one was made, else None."""
        caps = self._caps_today((config.get("location") or {}).get("time_zone"))
        fallback = caps.setdefault("fallback", {})
        if eid in fallback:
            return None
        ps = config.get("pump_settings", {}) or {}
        try:
            base = float(ps.get(f"base_offset_s{entity_key[-1]}", 0.0))
        except (TypeError, ValueError):
            base = 0.0
        before = self._cached_float(eid)
        written: Optional[Dict[str, Any]] = None
        error = ""
        token = _WRITE_CTX.set((entity_key, config))
        try:
            changed = bool(await self._set_number_if_changed(eid, base))
            now_val = self._cached_float(eid)
            if changed:
                self._record_daily_write(eid, entity_key, before, now_val)
                self._queue_verify(eid, entity_key)
                written = {"target": eid, "value": str(now_val), "key": entity_key}
            stands = now_val
        except Exception as exc:
            error = str(exc)
            stands = before
        finally:
            _WRITE_CTX.reset(token)
        at_base = stands is not None and abs(float(stands) - base) < 0.05
        if not at_base:
            # Retry a failed fallback (HA error, entity unavailable) later the
            # same day, spaced by the normal write backoff, before giving up.
            attempts = self._cap_fallback_attempts.get(eid, 0) + 1
            self._cap_fallback_attempts[eid] = attempts
            logger.error(
                "Dygnstak: kunde inte ställa tillbaka %s till grundförskjutning %s (försök %d av %d)%s",
                eid, base, attempts, self.CAP_FALLBACK_MAX_ATTEMPTS, f": {error}" if error else "",
            )
            if attempts < self.CAP_FALLBACK_MAX_ATTEMPTS:
                delay = min(900.0, 120.0 * (2 ** (attempts - 1)))
                self._write_fail_backoff[eid] = (time.monotonic() + delay, attempts, error or "cap fallback not applied")
                return None
        if self._cap_fallback_attempts.pop(eid, None) and at_base:
            self._write_fail_backoff.pop(eid, None)
        fallback[eid] = stands
        self._save_daily_caps()
        zone = f"S{entity_key[-1]}"
        stands_txt = f"{float(stands):+g} K" if stands is not None else "okänt värde"
        stands_txt_en = f"{float(stands):+g} K" if stands is not None else "an unknown value"
        sv = (
            f"Dagens tak för kurvändring nåddes ({cap_reason}). "
            + (
                f"NibePilot har ställt tillbaka kurvjusteringen {zone} till grundförskjutningen {base:+g} K"
                if at_base
                else f"NibePilot kunde inte ställa tillbaka kurvjusteringen {zone} till grundförskjutningen {base:+g} K; pumpen står kvar på {stands_txt}"
            )
            + " och ändrar den inte mer i dag. Styrningen återupptas kl. 00:00. "
            "Når taket ofta tyder det på att styrningen pendlar: se beslutsloggen i NibePilot."
        )
        en = (
            f"Today's curve change cap was reached ({eid}). "
            + (
                f"NibePilot has set curve offset {zone} back to the base offset {base:+g} K"
                if at_base
                else f"NibePilot could not set curve offset {zone} back to the base offset {base:+g} K; the pump stays at {stands_txt_en}"
            )
            + " and will not change it again today. Control resumes at 00:00. "
            "If the cap is reached often, the control is oscillating: see the decision log in NibePilot."
        )
        self.last_cap_fallback = {"eid": eid, "base": base, "stands": stands, "at_base": at_base, "sv": sv, "en": en}
        logger.warning(sv)
        try:
            await self.create_notification(
                "NibePilot: dygnstak nått / daily cap reached",
                f"{sv}\n\n{en}",
                self.CAP_NOTIFICATION_ID,
            )
        except Exception as exc:  # a failed notice never blocks control
            logger.warning("Dygnstak: kunde inte skapa HA-notis: %s", exc)
        return written

    def cap_fallback_text(self, eid: str, config: Dict[str, Any]) -> Optional[Tuple[str, str]]:
        """Short block line (sv, en) once today's fallback has run for `eid`."""
        fallback = self._caps_today().get("fallback") or {}
        if eid not in fallback:
            return None
        stands = fallback.get(eid)
        val = f"{float(stands):+g} K" if stands is not None else "?"
        return (
            f"Dygnstak nått: kurvjusteringen står på {val} till kl. 00:00.",
            f"Daily cap reached: curve offset stays at {val} until 00:00.",
        )

    def daily_caps_summary(self) -> Dict[str, Any]:
        caps = self._caps_today()
        recent = self._clean_window_writes(caps.get("window_writes"))
        win_writes: Dict[str, int] = {}
        win_kelvin = 0.0
        for w in recent:
            eid = str(w.get("eid") or "")
            win_writes[eid] = win_writes.get(eid, 0) + 1
            win_kelvin += float(w.get("k") or 0.0)
        return {
            "day": caps["day"],
            "writes": dict(caps["writes"]),
            "kelvin": round(float(caps["kelvin"]), 2),
            "window_writes_6h": win_writes,
            "window_kelvin_6h": round(win_kelvin, 2),
        }

    # --- v1.9.22: alarm model ---------------------------------------------
    def _optional_bool(self, key: str, ent_map: Dict[str, str], by_id: Dict[str, Dict[str, Any]], unverified: Any) -> Optional[bool]:
        eid = ent_map.get(key, "")
        if not eid or eid not in by_id or key in (unverified or ()):
            return None
        return _state_bool(by_id[eid].get("state"))

    def _pump_operating_mode(self, ent_map: Dict[str, str], by_id: Dict[str, Dict[str, Any]], unverified: Any) -> Optional[str]:
        """F-series 47137 as "auto" / "manual" / "add_heat_only" (None when
        unmapped or unknown). Read only; NibePilot never writes this."""
        eid = ent_map.get("pump_operating_mode", "")
        if not eid or eid not in by_id or "pump_operating_mode" in (unverified or ()):
            return None
        raw = str(by_id[eid].get("state") or "").strip().lower()
        if raw in ("0", "auto", "automatic", "automatisk"):
            return "auto"
        if raw in ("1", "manual", "manuell", "manuellt"):
            return "manual"
        if raw in ("2",) or "add" in raw or "tillsats" in raw:
            return "add_heat_only"
        return None

    def _classify_alarm(self, tel: Dict[str, Any], ent_map: Dict[str, str], by_id: Dict[str, Dict[str, Any]], unverified: Any) -> None:
        """Split what the alarm entity shows into a real alarm, a pump notice
        (information message) or normal operation such as defrost.

        Order: the pump's own Class 1 alarm flag wins when it is mapped.
        Then Nibe's information codes. Then 221 together with defrost.
        Everything else with a non-zero number stays a real alarm.
        """
        defrost = self._optional_bool("defrosting", ent_map, by_id, unverified)
        class1 = self._optional_bool("alarm_class1", ent_map, by_id, unverified)
        tel["defrosting"] = defrost
        tel["alarm_class1"] = class1
        tel["alarm_notice"] = False
        tel["pump_notice_sv"] = ""
        tel["pump_notice_en"] = ""
        code = tel.get("alarm_code")
        code_i = int(code) if isinstance(code, int) else None

        def notice(sv: str, en: str) -> None:
            tel["alarm_active"] = False
            tel["alarm_notice"] = True
            tel["pump_notice_sv"] = sv
            tel["pump_notice_en"] = en
            tel["alarm_text"] = sv

        if code_i not in DEFROST_LINKED_ALARM_CODES:
            self._defrost_code_seen_at = None

        if class1 is True:
            # The pump itself reports a real (class 1) alarm.
            tel["alarm_active"] = True
            if not tel.get("alarm_code"):
                tel["alarm_code"] = "class1"
                tel["alarm_text"] = "Aktivt larm (klass 1)"
            return
        if not tel.get("alarm_active"):
            if defrost:
                notice("Avfrostning pågår", "Defrosting in progress")
            return
        if class1 is False and code_i is not None:
            sv, en = INFO_ALARM_CODES.get(code_i, (f"Meddelande {code_i} från pumpen (inget larm)", f"Notice {code_i} from the pump (not an alarm)"))
            if code_i in DEFROST_LINKED_ALARM_CODES and defrost:
                sv, en = f"Avfrostning pågår (kod {code_i})", f"Defrosting (code {code_i})"
            notice(sv, en)
            return
        if code_i in INFO_ALARM_CODES:
            sv, en = INFO_ALARM_CODES[code_i]
            notice(f"{sv} (kod {code_i})", f"{en} (code {code_i})")
            return
        if code_i in DEFROST_LINKED_ALARM_CODES:
            if defrost:
                notice(f"Avfrostning pågår (kod {code_i})", f"Defrosting (code {code_i})")
                return
            if defrost is None:
                now = time.monotonic()
                first = getattr(self, "_defrost_code_seen_at", None)
                if first is None:
                    first = now
                    self._defrost_code_seen_at = now
                if now - first < DEFROST_LINKED_GRACE_SEC:
                    notice(
                        f"Kod {code_i}, troligen avfrostning. Blir larm om den ligger kvar i {int(DEFROST_LINKED_GRACE_SEC // 60)} min",
                        f"Code {code_i}, probably defrost. Becomes an alarm if it stays for {int(DEFROST_LINKED_GRACE_SEC // 60)} min",
                    )
                    return

            # defrost is False, or the code outlasted the grace: real alarm.

    # --- v1.9.17: read-back verification -----------------------------------
    VERIFY_MIN_AGE_SEC = 60.0

    # v1.9.42 (#82): NibeGW reports a written register up to 6-7 min late,
    # so a 5-min give-up flagged good writes as "not taken".
    VERIFY_GIVE_UP_SEC = 600.0

    VERIFY_PAUSE_SEC = 1800.0

    def _queue_verify(self, eid: str, entity_key: Optional[str], give_up_sec: Optional[float] = None) -> None:
        st = self._last_states_cache.get(eid) or {}
        expected = st.get("state")
        if expected is None:
            return
        self._own_write_at[eid] = time.monotonic()
        requested_give_up = float(give_up_sec or self.VERIFY_GIVE_UP_SEC)
        existing = self._pending_verify.get(eid)
        if existing:
            self._pending_verify[eid] = {
                "expected": str(expected),
                "key": entity_key or existing.get("key") or "",
                "from": existing.get("from"),
                "at": float(existing.get("at", time.monotonic())),
                "checks": int(existing.get("checks", 0)),
                "give_up": min(float(existing.get("give_up", self.VERIFY_GIVE_UP_SEC)), requested_give_up),
                "sent_at": time.monotonic(),
            }
            return
        self._pending_verify[eid] = {
            "expected": str(expected),
            "key": entity_key or "",
            "from": self._known_values.get(eid),
            "at": time.monotonic(),
            "checks": 0,
            "give_up": requested_give_up,
            "sent_at": time.monotonic(),
        }

    @staticmethod
    def _is_intentional_write_pause(backoff_entry: Any) -> bool:
        """True for deliberate pauses (foreign-change or verify failure), not transient HA errors."""
        if not isinstance(backoff_entry, tuple) or len(backoff_entry) < 3:
            return False
        reason = str(backoff_entry[2] or "")
        return reason == "foreign_change" or reason.startswith("Pumpen tog inte värdet:")

    # --- v1.9.21: Smart price adaption guard for the myUplink beta ---------
    SMART_PRICE_RE = re.compile(r"smart.?price|smart.?pris|prisanpass", re.IGNORECASE)

    SMART_PRICE_REFRESH_SEC = 600.0

    def smart_price_adaption_on(self) -> Optional[str]:
        """Return the entity that shows Smart price adaption switched on,
        from the last full state list, or None. Only on/true/1/active
        counts as on; a price sensor (a number) never does."""
        for eid, st in (self._last_states_cache or {}).items():
            if not eid.split(".", 1)[0] in ("switch", "binary_sensor", "select", "sensor"):
                continue
            name = f"{eid} {(st.get('attributes') or {}).get('friendly_name', '')}"
            if not self.SMART_PRICE_RE.search(name):
                continue
            state = str(st.get("state", "")).strip().lower()
            if state in ("on", "true", "1", "active", "aktiv", "på"):
                return eid
        return None

    def smart_price_adaption_status(self) -> Optional[bool]:
        """Read-only smart price adaption state: True (on), False (off), or None (unknown/unreadable)."""
        if not self.is_connected_to_ha or not self._last_states_cache:
            return None
        found_off = False
        for eid, st in (self._last_states_cache or {}).items():
            if eid.split(".", 1)[0] not in ("switch", "binary_sensor", "select", "sensor"):
                continue
            name = f"{eid} {(st.get('attributes') or {}).get('friendly_name', '')}"
            if not self.SMART_PRICE_RE.search(name):
                continue
            state = str(st.get("state", "")).strip().lower()
            if state in ("on", "true", "1", "active", "aktiv", "på"):
                return True
            if state in ("off", "false", "0", "inactive", "inaktiv", "av"):
                found_off = True
        return False if found_off else None

    async def refresh_smart_price_state(self, config: Dict[str, Any]) -> None:
        """Re-read all HA states now and then while the myUplink beta is on,
        so the Smart price adaption guard sees entities NibePilot does not map."""
        if resolve_mapping_profile(config).get("control_beta") != "myuplink" or not self.is_connected_to_ha:
            return
        now = time.monotonic()
        if now - float(getattr(self, "_smart_price_checked_at", 0.0)) < self.SMART_PRICE_REFRESH_SEC:
            return
        self._smart_price_checked_at = now
        try:
            await self.list_entities()
        except Exception as exc:  # a failed refresh keeps the last known state
            logger.warning("Smart prisanpassning: kunde inte läsa HA-tillstånd: %s", exc)

    @staticmethod
    def _states_match(actual: Any, expected: Any) -> bool:
        a, e = _parse_float(actual), _parse_float(expected)
        if a is not None and e is not None:
            return abs(a - e) < 0.05
        return str(actual).strip().casefold() == str(expected).strip().casefold()

    def verify_pending_writes(self, fresh: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Compare pending writes with freshly read HA states.

        Returns the verification failures found in this pass. A failure
        pauses that entity for VERIFY_PAUSE_SEC and is kept in
        write_verify_failures for the UI/log.
        """
        now = time.monotonic()
        failed: List[Dict[str, Any]] = []
        for eid, pend in list(self._pending_verify.items()):
            age = now - float(pend["at"])
            if age < self.VERIFY_MIN_AGE_SEC:
                continue
            st = fresh.get(eid)
            if st is None:
                continue
            actual = st.get("state")
            if self._states_match(actual, pend["expected"]):
                self.write_verify_ok_count += 1
                self._known_values[eid] = str(pend["expected"])
                self._confirmed_writes_queue.append({
                    "entity_id": eid,
                    "key": pend.get("key") or "",
                    "from": pend.get("from"),
                    "to": str(pend["expected"]),
                    "late": False,
                    "ts": time.time(),
                })
                logger.info("Skrivning bekräftad: %s = %s", eid, pend["expected"])
                self._pending_verify.pop(eid, None)
                continue
            pend["checks"] = int(pend["checks"]) + 1
            if age >= float(pend.get("give_up", self.VERIFY_GIVE_UP_SEC)) and pend["checks"] >= 2:
                self._pending_verify.pop(eid, None)
                self._known_values[eid] = str(actual)
                msg = (
                    f"Pumpen tog inte värdet: {eid} skulle bli {pend['expected']} men är {actual}. "
                    f"Skrivningar dit pausas i {int(self.VERIFY_PAUSE_SEC // 60)} min."
                )
                logger.warning(msg)
                entry = {
                    "entity_id": eid,
                    "key": pend["key"],
                    "expected": pend["expected"],
                    "actual": str(actual),
                    "ts": int(time.time()),
                    "message_sv": msg,
                    "message_en": (
                        f"The pump did not take the value: {eid} should be {pend['expected']} but is {actual}. "
                        f"Writes there are paused for {int(self.VERIFY_PAUSE_SEC // 60)} min."
                    ),
                }
                self.write_verify_failures = (self.write_verify_failures + [entry])[-20:]
                self._write_fail_backoff[eid] = (now + self.VERIFY_PAUSE_SEC, 1, msg)
                self._late_confirm[eid] = (str(pend["expected"]), now + self.VERIFY_PAUSE_SEC)
                self._late_confirm_meta[eid] = (str(pend.get("key") or ""), pend.get("from"))
                self.last_write_error = msg
                failed.append(entry)
        return failed

    FOREIGN_WATCH_KEYS = ("curve_offset_s1", "curve_offset_s2", "curve_offset_s3", "curve_offset_s4")
    FOREIGN_WRITE_GRACE_SEC = 600.0

    def mark_foreign_hold_notified(self, key: str) -> None:
        """Persist that the HA notification for an active foreign-change hold was sent."""
        changed = False
        for hold in self._foreign_hold.values():
            if hold.get("key") == key and not hold.get("notified"):
                hold["notified"] = True
                changed = True
        if changed:
            self._persist_foreign_holds()

    def has_active_foreign_hold(self, entity_id: str) -> bool:
        """True while ``entity_id`` has an active foreign-change pause."""
        if not entity_id:
            return False
        hold = self._foreign_hold.get(entity_id)
        if not hold:
            return False
        return time.monotonic() < float(hold.get("until", 0.0))

    def pop_foreign_release_events(self) -> List[Dict[str, Any]]:
        """Return and clear pending foreign-change release/expiry events."""
        events = self._foreign_release_events
        self._foreign_release_events = []
        return events

    def detect_foreign_changes(self, config: Dict[str, Any], fresh: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
        """v1.9.17 / v1.9.55: notice when the curve offset changed without NibePilot.

        Two controllers on one pump fight each other. When the offset is
        changed by something else while NibePilot is in active mode, its
        own writes there pause for safety.foreign_change_pause_hours (default
        0.75 h / 45 min) or until the value returns to NibePilot's prior value.
        Only in active mode: in simulation every change is someone else's by design.
        """
        if str(config.get("operation_mode", "simulation")) != "active":
            self._known_values.clear()
            if self._foreign_hold:
                now_wall = time.time()
                for eid_h, hold in list(self._foreign_hold.items()):
                    self._foreign_release_events.append({
                        "entity_id": eid_h,
                        "key": hold["key"],
                        "reason": "cleared",
                        "value": None,
                        "ours": hold["ours"],
                        "ts": now_wall,
                        "_seq": self._foreign_seq,
                    })
                self._foreign_hold.clear()
                self._persist_foreign_holds()
            return []
        safety = config.get("safety", {}) or {}
        try:
            pause_h = float(safety.get("foreign_change_pause_hours", 0.75))
        except (TypeError, ValueError):
            pause_h = 0.75
        ent_map = config.get("entities", {}) or {}
        found: List[Dict[str, Any]] = []
        now_mono = time.monotonic()
        # v1.9.55 (B3): expire holds whose timer has elapsed even if the entity
        # is absent from this cycle's fresh snapshot.
        expired_any = False
        for eid_h, hold in list(self._foreign_hold.items()):
            if now_mono >= float(hold["until"]):
                self._foreign_hold.pop(eid_h, None)
                expired_any = True
                backoff = self._write_fail_backoff.get(eid_h)
                if backoff and backoff[2] == "foreign_change" and now_mono >= float(backoff[0]):
                    self._write_fail_backoff.pop(eid_h, None)
                self._foreign_release_events.append({
                    "entity_id": eid_h,
                    "key": hold["key"],
                    "reason": "expired",
                    "value": None,
                    "ours": hold["ours"],
                    "ts": time.time(),
                    "_seq": self._foreign_seq,
                })
        if expired_any:
            self._persist_foreign_holds()
        for key in self.FOREIGN_WATCH_KEYS:
            eid = str(ent_map.get(key) or "").strip()
            st = fresh.get(eid) if eid else None
            if not st:
                continue
            val = st.get("state")
            if _parse_float(val) is None:
                continue
            if eid in self._pending_verify:
                continue  # our own write is still on its way
            own_at = self._own_write_at.get(eid)
            if own_at is not None and (now_mono - own_at) < self.FOREIGN_WRITE_GRACE_SEC:
                continue  # wait ~10 min for pump/NibeGW read-back after our own write
            # v1.9.55 (B2): if the pump returned to NibePilot's value during an
            # active foreign_change pause, release immediately without flagging
            # the return as a new foreign change. Never touch verify failures.
            hold = self._foreign_hold.get(eid)
            if hold is not None:
                backoff = self._write_fail_backoff.get(eid)
                if backoff and backoff[2] == "foreign_change" and now_mono < float(backoff[0]):
                    if self._states_match(val, hold["ours"]):
                        self._write_fail_backoff.pop(eid, None)
                        self._foreign_hold.pop(eid, None)
                        self._persist_foreign_holds()
                        self._known_values[eid] = str(val)
                        self._foreign_release_events.append({
                            "entity_id": eid,
                            "key": hold["key"],
                            "reason": "returned",
                            "value": str(val),
                            "ours": hold["ours"],
                            "ts": time.time(),
                            "_seq": self._foreign_seq,
                        })
                        logger.info(
                            "Kurvjusteringen är tillbaka på NibePilots värde (%s = %s), styrningen fortsätter",
                            eid,
                            val,
                        )
                        continue
                else:
                    self._foreign_hold.pop(eid, None)
                    self._persist_foreign_holds()
            known = self._known_values.get(eid)
            self._known_values[eid] = str(val)
            if known is None or self._states_match(val, known):
                continue
            if self._confirm_late_write(eid, val):
                continue
            ours_val = known
            if pause_h > 0:
                pause_min = max(1, int(round(pause_h * 60.0)))
                until_mono = now_mono + pause_h * 3600.0
                until_wall = time.time() + pause_h * 3600.0
                self._write_fail_backoff[eid] = (until_mono, 1, "foreign_change")
                ours_val = self._foreign_hold[eid]["ours"] if eid in self._foreign_hold else known
                self._foreign_hold[eid] = {
                    "ours": ours_val,
                    "key": key,
                    "until": until_mono,
                    "until_wall": until_wall,
                    "to": str(val),
                    "pause_h": pause_h,
                    "notified": False,
                }
                self._persist_foreign_holds()
                tail_sv = f" NibePilot pausar sin styrning där i {pause_min} minuter. Spara inställningarna för att återuppta direkt."
                tail_en = f" NibePilot pauses its control there for {pause_min} minutes. Save the settings to resume at once."
            else:
                tail_sv = " Pausen är avstängd, så NibePilot styr vidare vid nästa cykel."
                tail_en = " The pause is switched off, so NibePilot resumes control next cycle."
            self._foreign_seq += 1
            entry = {
                "entity_id": eid,
                "key": key,
                "from": known,
                "ours": ours_val,
                "to": str(val),
                "ts": int(time.time()),
                "_seq": self._foreign_seq,
                "pause_h": pause_h,
                "message_sv": f"Kurvjusteringen ändrades utanför NibePilot ({eid}: {known} → {val}), "
                f"t.ex. på pumpens display, i myUplink eller av en automation i HA." + tail_sv,
                "message_en": f"The curve offset was changed outside NibePilot ({eid}: {known} → {val}), "
                f"e.g. on the pump display, in myUplink or by an HA automation." + tail_en,
            }
            logger.warning(entry["message_sv"])
            self.foreign_changes = (self.foreign_changes + [entry])[-20:]
            found.append(entry)
        return found

    def _confirm_late_write(self, eid: str, val: Any) -> bool:
        """v1.9.42 (#82): a timed-out write of ours that arrives late.

        True when ``val`` is exactly the value whose read-back timed out
        within the last VERIFY_PAUSE_SEC: the pump took it, NibeGW was just
        slow. The verify pause and its warning are withdrawn and the change
        is not reported as foreign.
        """
        late = self._late_confirm.get(eid)
        if not late:
            return False
        expected, deadline = late
        if time.monotonic() > deadline:
            self._late_confirm.pop(eid, None)
            return False
        if not self._states_match(val, expected):
            return False
        self._late_confirm.pop(eid, None)
        late_key, late_from = self._late_confirm_meta.pop(eid, ("", None))
        self.write_verify_ok_count += 1
        self._confirmed_writes_queue.append({
            "entity_id": eid,
            "key": late_key,
            "from": late_from,
            "to": str(expected),
            "late": True,
            "ts": time.time(),
        })
        backoff = self._write_fail_backoff.get(eid)
        if backoff and str(backoff[2]).startswith("Pumpen tog inte värdet"):
            self._write_fail_backoff.pop(eid, None)
            if self.last_write_error == backoff[2]:
                self.last_write_error = None
        self.write_verify_failures = [
            f for f in self.write_verify_failures
            if not (f.get("entity_id") == eid and self._states_match(f.get("expected"), expected))
        ]
        logger.info("Skrivning bekräftad sent: %s = %s (NibeGW rapporterade värdet med fördröjning)", eid, expected)
        return True

    def clear_write_backoff(self) -> None:
        if self._foreign_hold:
            now_wall = time.time()
            for eid_h, hold in list(self._foreign_hold.items()):
                self._foreign_release_events.append({
                    "entity_id": eid_h,
                    "key": hold["key"],
                    "reason": "cleared",
                    "value": None,
                    "ours": hold["ours"],
                    "ts": now_wall,
                })
            self._foreign_hold.clear()
        self._persist_foreign_holds()
        self._write_fail_backoff.clear()
        self._write_backoff_conn_error.clear()
        self._late_confirm.clear()
        self._late_confirm_meta.clear()
        self.foreign_changes.clear()
        self._last_curve_write.clear()
        self.last_write_error = None

    @property
    def is_connected_to_ha(self) -> bool:
        return bool(self.token and self.base_url)

    def _http_sync(self, method: str, path: str, payload: Optional[Dict[str, Any]] = None, timeout: float = 8.0) -> Any:
        url = f"{self.base_url}/{path.lstrip('/')}"
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as hexc:
            detail = ""
            try:
                detail = hexc.read().decode("utf-8", errors="replace").strip()[:300]
            except Exception:
                pass
            if detail:
                base_reason = getattr(hexc, "reason", "") or getattr(hexc, "msg", "") or f"HTTP {hexc.code}"
                enriched = f"{base_reason} ({detail})"
                hexc.msg = enriched
                try:
                    hexc.reason = enriched
                except AttributeError:
                    pass
            raise

    async def _http(self, method: str, path: str, payload: Optional[Dict[str, Any]] = None, timeout: float = 8.0) -> Any:
        return await asyncio.to_thread(self._http_sync, method, path, payload, timeout)

    async def disabled_pump_entity_counts(self) -> Optional[Dict[str, int]]:
        """v1.9.22: Nibe/myUplink entities disabled in HA's entity registry.

        Read-only WebSocket call (config/entity_registry/list). Returns None
        in demo mode or on any failure, so callers fall back to generic text.
        """
        if not self.is_connected_to_ha:
            return None
        try:
            from backend import ha_ws
            return await asyncio.to_thread(ha_ws.disabled_pump_entity_counts, self.base_url, self.token, 6.0)
        except Exception as exc:
            logger.info("Could not count disabled Nibe entities via WebSocket: %s", exc)
            return None

    async def myuplink_offset_entries(self) -> Optional[list]:
        """v1.9.24: writable myUplink offset S1 entities (read-only lookup).

        None in demo mode or when the registry cannot be read.
        """
        if not self.is_connected_to_ha:
            return None
        try:
            from backend import ha_ws
            return await asyncio.to_thread(ha_ws.myuplink_offset_entries, self.base_url, self.token, 6.0)
        except Exception as exc:
            logger.info("Could not look up myUplink offset entities via WebSocket: %s", exc)
            return None

    def pop_confirmed_writes(self) -> List[Dict[str, Any]]:
        """Return and clear writes confirmed by read-back since last call."""
        items = self._confirmed_writes_queue
        self._confirmed_writes_queue = []
        return items

    async def call_notify_target(self, target: str, title: str, message: str) -> bool:
        """v1.9.51 (#1): call a user-configured notify.* or script.* service."""
        m = re.fullmatch(r"(script|notify)\.([a-z0-9_]+)", str(target or "").strip())
        if not m or not self.is_connected_to_ha:
            return False
        domain, service = m.group(1), m.group(2)
        await self._http(
            "POST",
            f"/services/{domain}/{service}",
            {"title": title, "message": message},
        )
        return True

    async def create_notification(self, title: str, message: str, notification_id: str) -> bool:
        """v1.9.22: HA persistent notification (weekly report). Not a pump write."""
        if not self.is_connected_to_ha:
            return False
        await self._http(
            "POST",
            "/services/persistent_notification/create",
            {"title": title, "message": message, "notification_id": notification_id},
        )
        return True

    async def dismiss_notification(self, notification_id: str) -> bool:
        """v1.9.54: dismiss an HA persistent notification. Not a pump write."""
        if not self.is_connected_to_ha:
            return False
        await self._http(
            "POST",
            "/services/persistent_notification/dismiss",
            {"notification_id": notification_id},
        )
        return True

    async def fetch_ha_config(self) -> Dict[str, Any]:
        if not self.is_connected_to_ha:
            return {
                "language": "sv",
                "latitude": 59.3293,
                "longitude": 18.0686,
                "time_zone": "Europe/Stockholm",
                "location_name": "Demo Villa (F1245)",
                "connected": False,
                "connection_mode": self.mode,
            }
        try:
            cfg = await self._http("GET", "/config")
            tz_name = str(cfg.get("time_zone") or "Europe/Stockholm")
            set_default_timezone(tz_name)
            self.last_error = None
            return {
                "language": str(cfg.get("language", "sv"))[:2].lower(),
                "latitude": cfg.get("latitude", 59.3293),
                "longitude": cfg.get("longitude", 18.0686),
                "time_zone": tz_name,
                "location_name": cfg.get("location_name", "Home Assistant"),
                "connected": True,
                "connection_mode": self.mode,
            }
        except Exception as exc:
            logger.warning("Failed to fetch Home Assistant /config: %s", exc)
            self.last_error = str(exc)
            return {
                "language": "sv",
                "latitude": 59.3293,
                "longitude": 18.0686,
                "time_zone": "Europe/Stockholm",
                "location_name": "Home Assistant (Offline)",
                "connected": False,
                "connection_mode": self.mode,
                "error": str(exc),
            }

    MANUAL_LABELS = {
        "heat_curve_write_s1": ("Värmekurva S1", "Heating curve S1", ""),
        "heat_curve_write_s2": ("Värmekurva S2", "Heating curve S2", ""),
        "heat_curve_write_s3": ("Värmekurva S3", "Heating curve S3", ""),
        "heat_curve_write_s4": ("Värmekurva S4", "Heating curve S4", ""),
        "stop_heating_write": ("Stopp värme", "Stop heating", " °C"),
        "stop_additive_write": ("Stopp tillsats", "Stop additional heat", " °C"),
        "min_supply_s1_write": ("Min framledning S1", "Min supply S1", " °C"),
        "max_supply_s1_write": ("Max framledning S1", "Max supply S1", " °C"),
    }
