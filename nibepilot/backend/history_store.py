"""SQLite telemetry history, long-term daily summaries, runtime statistics, and bilingual decision log."""

from __future__ import annotations

import contextlib
import csv
import io
import math
import os
import re
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from backend.tz_util import local_dt


# Design principle (v1.9.13): function follows what the pump itself can
# do; external meters are purely additive and dynamic. A window/column
# below is only ever filled from values that actually exist — a day
# without data is excluded from sums, never counted as 0 — and a missing
# external meter is never a warning or a requirement. Only the pump's
# own measurements (e.g. heater_power, register 43084) may warn when
# unmapped, because the pump itself reports them.
_KWH_WINDOW_COLUMNS = frozenset({"heater_kwh", "house_kwh", "pump_kwh"})
# Cost column per kWh column (v1.9.13): each day's cost was integrated
# in the rollup as energy x that sample's current price (Tibber/spot).
# A window cost is the sum of its days' costs — never day-kWh x a
# fabricated mean price, and NULL when any measured day lacks a cost.
_KWH_WINDOW_COST_COLUMNS = {
    "heater_kwh": "heater_cost_sek",
    "house_kwh": "house_cost_sek",
    "pump_kwh": "pump_cost_sek",
}
_KWH_WINDOWS: Tuple[Tuple[str, int], ...] = (("7d", 7), ("30d", 30), ("180d", 180), ("365d", 365))
_DECISION_RETENTION_DAYS = 35
_DECISION_RETENTION_MAX_ROWS = 5000
_START_GAP_SEC = 1800.0


def _is_row_running(row: sqlite3.Row) -> Tuple[bool, bool]:
    """Return `(is_running, is_hotwater_prio)` consistently for 24h stats and daily rollups."""
    cpr = float(row["compressor_freq"] or 0.0)
    prio = str(row["priority_mode"] or "").strip().lower()
    is_hw_prio = "hot" in prio or "varm" in prio or prio == "20"
    is_active_prio = any(w in prio for w in ("heat", "värme", "varme", "hot", "varm")) or prio in ("20", "30")
    is_running = cpr > 5.0 or (row["compressor_freq"] is None and is_active_prio)
    return is_running, is_hw_prio


_URL_RE = re.compile(r"(?:https?|wss?)://[^\s\"'<>]+", re.IGNORECASE)
_BEARER_RE = re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]+", re.IGNORECASE)
_SECRET_KV_RE = re.compile(r"\b(token|api_key|apikey|password|secret)\s*([:=])\s*[^\s,;\"'`]+", re.IGNORECASE)


def _scrub_decision_text(val: Any, redact_secrets: Optional[List[str]] = None) -> str:
    """Strip URLs, bearer tokens, secret key/value pairs, and known credentials."""
    if val is None:
        return ""
    s = str(val)
    for sec in redact_secrets or ():
        tok = sec.strip() if isinstance(sec, str) else ""
        if len(tok) >= 4:
            s = s.replace(tok, "[redacted]")
    s = _URL_RE.sub("[url]", s)
    s = _BEARER_RE.sub("Bearer [redacted]", s)
    s = _SECRET_KV_RE.sub(r"\1\2[redacted]", s)
    return s


def _csv_safe_cell(text: str) -> str:
    """Neutralize Excel/spreadsheet formula injection on untrusted text cells."""
    if text and (
        text[0] in ("=", "+", "-", "@", "\t", "\r")
        or text.lstrip(" \t\r\n").startswith(("=", "+", "-", "@"))
    ):
        return "'" + text
    return text


def _safe_avg(vals: List[float], digits: int = 1) -> Optional[float]:
    return round(sum(vals) / len(vals), digits) if vals else None


def _safe_min(vals: List[float], digits: int = 1) -> Optional[float]:
    return round(min(vals), digits) if vals else None


def _safe_max(vals: List[float], digits: int = 1) -> Optional[float]:
    return round(max(vals), digits) if vals else None


class HistoryStore:
    """Lightweight SQLite store for 7-day telemetry, multi-year daily summaries, and audit logs."""

    def __init__(self, data_dir: str | None = None) -> None:
        default_dir = "/data" if os.path.isdir("/data") and os.access("/data", os.W_OK) else "/tmp/nibepilot_demo"
        base_dir = Path(data_dir or os.environ.get("NIBEPILOT_DATA_DIR", default_dir))
        base_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = base_dir / "nibepilot.db"
        self._lock = threading.RLock()
        self._last_cpr_running: bool | None = None
        self._last_sample_ts: float = 0.0
        self._last_rollup_ts: float = 0.0
        # E2 (v1.9.13): previous heater state for start/stop event detection.
        self._last_heater_on: bool | None = None
        # P3-5 (v1.9.13): True when this process seeded demo data into an
        # empty DB, so demo history can be marked as demo (not real data).
        self.demo_seeded: bool = False
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    @contextlib.contextmanager
    def _conn_ctx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    yield conn
            finally:
                conn.close()

    def _init_db(self) -> None:
        has_telemetry = False
        with self._conn_ctx() as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS telemetry (
                    ts REAL PRIMARY KEY,
                    outdoor_temp REAL,
                    indoor_temp_s1 REAL,
                    supply_temp_s1 REAL,
                    calc_supply_s1 REAL,
                    return_temp REAL,
                    brine_in REAL,
                    brine_out REAL,
                    brine_in_2 REAL,
                    brine_out_2 REAL,
                    hotwater_top REAL,
                    degree_minutes REAL,
                    compressor_freq REAL,
                    heater_power REAL,
                    pump_power_kw REAL,
                    other_heat_power_kw REAL,
                    house_power_kw REAL,
                    priority_mode TEXT,
                    offset_s1 REAL,
                    price REAL,
                    cpr_start INTEGER DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_telemetry_ts ON telemetry(ts);

                CREATE TABLE IF NOT EXISTS daily_summary (
                    day TEXT PRIMARY KEY,
                    samples INTEGER DEFAULT 0,
                    outdoor_avg REAL,
                    outdoor_min REAL,
                    outdoor_max REAL,
                    indoor_avg REAL,
                    brine_in_avg REAL,
                    brine_in_min REAL,
                    brine_out_avg REAL,
                    brine_out_min REAL,
                    brine_in_2_avg REAL,
                    brine_in_2_min REAL,
                    brine_out_2_avg REAL,
                    brine_out_2_min REAL,
                    kb_dt_avg REAL,
                    vb_dt_avg REAL,
                    supply_avg REAL,
                    heating_hours REAL DEFAULT 0.0,
                    hotwater_hours REAL DEFAULT 0.0,
                    heater_hours REAL DEFAULT 0.0,
                    compressor_starts INTEGER DEFAULT 0,
                    price_avg REAL,
                    price_run_avg REAL,
                    pump_kwh REAL,
                    pump_cost_sek REAL,
                    other_heat_kwh REAL,
                    other_heat_cost_sek REAL,
                    heater_kwh REAL,
                    heater_cost_sek REAL,
                    house_kwh REAL,
                    house_cost_sek REAL,
                    covered_hours REAL,
                    has_gaps INTEGER DEFAULT 0,
                    updated_ts REAL
                );

                CREATE TABLE IF NOT EXISTS decision_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    mode TEXT NOT NULL,
                    category TEXT NOT NULL,
                    msg_sv TEXT NOT NULL,
                    msg_en TEXT NOT NULL,
                    details_sv TEXT DEFAULT '',
                    details_en TEXT DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_decision_ts ON decision_log(ts DESC);
                CREATE TABLE IF NOT EXISTS compressor_daily (
                    day TEXT PRIMARY KEY,
                    starts_min REAL, starts_max REAL,
                    hours_min REAL, hours_max REAL,
                    hw_hours_min REAL, hw_hours_max REAL,
                    hot_gas_max REAL
                );
                """
            )
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(telemetry)").fetchall()}
            for col_name in ("calc_supply_s1", "brine_in_2", "brine_out_2", "pump_power_kw", "other_heat_power_kw", "house_power_kw"):
                if col_name not in cols:
                    conn.execute(f"ALTER TABLE telemetry ADD COLUMN {col_name} REAL")
            d_cols = {r["name"] for r in conn.execute("PRAGMA table_info(daily_summary)").fetchall()}
            for col_name in ("pump_kwh", "pump_cost_sek", "other_heat_kwh", "other_heat_cost_sek", "heater_kwh", "heater_cost_sek", "house_kwh", "house_cost_sek", "covered_hours"):
                if col_name not in d_cols:
                    conn.execute(f"ALTER TABLE daily_summary ADD COLUMN {col_name} REAL")
            if "has_gaps" not in d_cols:
                conn.execute("ALTER TABLE daily_summary ADD COLUMN has_gaps INTEGER DEFAULT 0")
            l_cols = {r["name"] for r in conn.execute("PRAGMA table_info(decision_log)").fetchall()}
            for col_name in ("details_sv", "details_en"):
                if col_name not in l_cols:
                    conn.execute(f"ALTER TABLE decision_log ADD COLUMN {col_name} TEXT DEFAULT ''")
            has_telemetry = conn.execute("SELECT COUNT(*) AS c FROM telemetry").fetchone()["c"] > 0

        if has_telemetry:
            self.rollup_daily_summaries(days_back=0)

    def seed_demo_if_empty(self) -> None:
        """Seed 72h telemetry + 30d daily borehole/runtime history when running demo simulator on a fresh DB.

        P3-5 (v1.9.13): seeded data is DEMO data, not real measurements.
        It is marked via ``demo_seeded`` (exposed as ``is_demo`` /
        ``demo_data`` in stats and daily history) so a misconfigured
        installation cannot mistake it for real history. Seeded daily
        rows carry no heater/house kWh (NULL, not 0).
        """
        now = time.time()
        with self._conn_ctx() as conn:
            cnt = conn.execute("SELECT COUNT(*) AS c FROM telemetry").fetchone()["c"]
            if cnt == 0:
                self.demo_seeded = True
                rows = []
                prev_running = False
                for i in range(144, 0, -1):
                    ts = now - i * 1800.0  # Every 30 minutes over past 72h
                    phase = i / 8.0
                    out_t = round(-3.0 + 2.5 * math.cos(phase * 0.5), 1)
                    in_t = round(21.0 + 0.3 * math.sin(phase * 0.4), 1)
                    off = float(round(1.5 * math.sin(phase * 0.6)))
                    running = (i % 7) != 0
                    cpr_start = 1 if (running and not prev_running) else 0
                    prev_running = running
                    cpr_hz = round(52.0 + 14.0 * math.sin(phase), 0) if running else 0.0
                    calc_sup = round(35.8 - out_t * 0.5 + off * 1.1, 1)
                    sup = round(calc_sup + (1.8 if running else -5.2), 1)
                    ret = round(sup - (5.6 if running else 1.2), 1)
                    br_in = round(4.3 + 0.3 * math.cos(phase), 1)
                    br_out = round(br_in - (3.3 if running else 0.3), 1)
                    hw = round(49.5 + 3.5 * math.sin(phase * 0.7), 1)
                    dm = round(-165 + 95 * math.sin(phase * 0.8), 0)
                    prio = "hotwater" if (i % 11 == 0 and running) else ("heating" if running else "standby")
                    price = round(0.75 + 0.55 * math.sin(phase * 0.65), 3)
                    rows.append(
                        (ts, out_t, in_t, sup, calc_sup, ret, br_in, br_out, None, None, hw, dm, cpr_hz, 0.0, None, prio, off, price, cpr_start)
                    )
                conn.executemany(
                    """
                    INSERT OR IGNORE INTO telemetry (
                        ts, outdoor_temp, indoor_temp_s1, supply_temp_s1, calc_supply_s1, return_temp,
                        brine_in, brine_out, brine_in_2, brine_out_2, hotwater_top, degree_minutes, compressor_freq,
                        heater_power, house_power_kw, priority_mode, offset_s1, price, cpr_start
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    rows,
                )
                demo_logs = [
                    (
                        now - 7200,
                        "simulation",
                        "price",
                        "Skulle ändra kurvan från 0 till −2. Elen är dyr just nu, så priset drar ner kurvan.",
                        "Would change the curve from 0 to −2. Electricity is expensive right now, so the price pulls the curve down.",
                        "Ute −2,4 °C · framledning 35,2 °C · gradminuter −140 · varmvatten 50,1 °C · elpris 1,62 kr/kWh",
                        "Outdoor −2.4 °C · supply 35.2 °C · degree minutes −140 · hot water 50.1 °C · price 1.62 SEK/kWh",
                    ),
                    (
                        now - 3600,
                        "simulation",
                        "weather",
                        "Skulle ändra kurvan från 0 till +1. Det blir kallare i prognosen, så kurvan höjs i förväg.",
                        "Would change the curve from 0 to +1. Colder weather is in the forecast, so the curve is raised in advance.",
                        "Ute −1,8 °C · prognos −5,1 °C om 6 h · gradminuter −120",
                        "Outdoor −1.8 °C · forecast −5.1 °C in 6 h · degree minutes −120",
                    ),
                    (
                        now - 900,
                        "simulation",
                        "hotwater",
                        "Ingen ändring behövs. Varmvattnet väntar på lägre elpris före nästa laddning.",
                        "No change needed. Hot water is waiting for a lower electricity price before the next charge.",
                        "Varmvatten 51,2 °C · elpris 0,94 kr/kWh",
                        "Hot water 51.2 °C · price 0.94 SEK/kWh",
                    ),
                ]
                conn.executemany(
                    "INSERT INTO decision_log (ts, mode, category, msg_sv, msg_en, details_sv, details_en) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    demo_logs,
                )

            daily_cnt = conn.execute("SELECT COUNT(*) AS c FROM daily_summary").fetchone()["c"]
            if daily_cnt == 0:
                daily_rows = []
                for days_ago in range(30, 0, -1):
                    ts_d = now - days_ago * 86400.0
                    day_str = local_dt(ts_d).strftime("%Y-%m-%d")
                    wave = math.cos(days_ago * 0.35)
                    out_avg = round(-2.5 + 4.8 * wave, 1)
                    if days_ago == 12:
                        out_avg = -7.8
                    out_min = round(out_avg - 2.6, 1)
                    out_max = round(out_avg + 2.3, 1)
                    br_in_avg = round(4.3 - (30 - days_ago) * 0.035 + 0.15 * wave, 1)
                    br_in_min = round(br_in_avg - 0.5, 1)
                    br_out_avg = round(br_in_avg - 3.3, 1)
                    br_out_min = round(br_out_avg - 0.6, 1)
                    sup_avg = round(34.0 + max(0.0, 2.0 - out_avg) * 0.75, 1)
                    heat_h = round(max(5.5, min(16.0, 9.5 - out_avg * 0.55)), 1)
                    hw_h = round(1.5 + 0.4 * abs(math.sin(days_ago * 0.9)), 1)
                    aux_h = 0.4 if out_avg <= -7.0 else 0.0
                    starts = int(round(16 + 4 * abs(math.sin(days_ago * 0.6))))
                    p_avg = round(0.92 + 0.32 * math.sin(days_ago * 0.45), 3)
                    p_run = round(max(0.20, p_avg - 0.16), 3)
                    daily_rows.append((
                        day_str, 1440, out_avg, out_min, out_max, 21.1,
                        br_in_avg, br_in_min, br_out_avg, br_out_min,
                        None, None, None, None,
                        3.3, 5.8, sup_avg,
                        heat_h, hw_h, aux_h, starts,
                        p_avg, p_run, None, None, None, None, None, None, None, None, 24.0, now,
                    ))
                conn.executemany(
                    """
                    INSERT OR IGNORE INTO daily_summary (
                        day, samples, outdoor_avg, outdoor_min, outdoor_max, indoor_avg,
                        brine_in_avg, brine_in_min, brine_out_avg, brine_out_min,
                        brine_in_2_avg, brine_in_2_min, brine_out_2_avg, brine_out_2_min,
                        kb_dt_avg, vb_dt_avg, supply_avg,
                        heating_hours, hotwater_hours, heater_hours, compressor_starts,
                        price_avg, price_run_avg, pump_kwh, pump_cost_sek,
                        other_heat_kwh, other_heat_cost_sek,
                        heater_kwh, heater_cost_sek, house_kwh, house_cost_sek, covered_hours, updated_ts
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    daily_rows,
                )

        self.rollup_daily_summaries(days_back=4)

    def rollup_daily_summaries(self, tz_name: Optional[str] = None, days_back: int = 10) -> int:
        """Aggregate 1-minute telemetry rows into persistent multi-year `daily_summary` rows."""
        now = time.time()
        with self._conn_ctx() as conn:
            prev_row = None
            if days_back > 0:
                cutoff = now - days_back * 86400.0
                rows = conn.execute(
                    "SELECT * FROM telemetry WHERE ts >= ? ORDER BY ts ASC", (cutoff,)
                ).fetchall()
                prev_row = conn.execute(
                    "SELECT * FROM telemetry WHERE ts < ? ORDER BY ts DESC LIMIT 1", (cutoff,)
                ).fetchone()
            else:
                rows = conn.execute("SELECT * FROM telemetry ORDER BY ts ASC").fetchall()

            if not rows:
                self._last_rollup_ts = now
                return 0

            by_day: Dict[str, List[sqlite3.Row]] = {}
            for r in rows:
                day_key = local_dt(float(r["ts"]), tz_name).strftime("%Y-%m-%d")
                by_day.setdefault(day_key, []).append(r)

            today_key = local_dt(now, tz_name).strftime("%Y-%m-%d")
            existing_samples: Dict[str, int] = {}
            if by_day:
                placeholders = ",".join("?" for _ in by_day)
                for er in conn.execute(
                    f"SELECT day, samples FROM daily_summary WHERE day IN ({placeholders})",
                    tuple(by_day.keys()),
                ).fetchall():
                    existing_samples[str(er["day"])] = int(er["samples"] or 0)

            # Carry compressor running state and timestamp across day boundaries
            # (v1.9.58 L2) so a run from 23:00-01:00 counts as exactly 1 start
            # on the first day, and neither first-of-day nor post-gap samples
            # invent fake starts.
            if prev_row is not None:
                prev_running: Optional[bool] = _is_row_running(prev_row)[0]
                prev_ts: Optional[float] = float(prev_row["ts"])
            else:
                prev_running = None
                prev_ts = None

            upserts: List[Tuple[Any, ...]] = []
            for day_key, day_rows in sorted(by_day.items()):
                if day_key < today_key and existing_samples.get(day_key, 0) > len(day_rows):
                    last_r = day_rows[-1]
                    prev_running = _is_row_running(last_r)[0]
                    prev_ts = float(last_r["ts"])
                    continue
                out_vals: List[float] = []
                in_vals: List[float] = []
                sup_vals: List[float] = []
                br_in_run: List[float] = []
                br_in_all: List[float] = []
                br_out_run: List[float] = []
                br_out_all: List[float] = []
                br_in2_run: List[float] = []
                br_in2_all: List[float] = []
                br_out2_run: List[float] = []
                br_out2_all: List[float] = []
                kb_dts: List[float] = []
                vb_dts: List[float] = []
                price_all: List[float] = []
                price_run: List[float] = []

                heat_sec = 0.0
                hw_sec = 0.0
                add_sec = 0.0
                trans_starts = 0
                has_pump_pwr = False
                has_pump_price = False
                pump_kwh = 0.0
                pump_cost_sek = 0.0
                has_other_pwr = False
                has_other_price = False
                other_heat_kwh = 0.0
                other_heat_cost_sek = 0.0
                kwh_price_num = 0.0
                kwh_price_den = 0.0
                # E3 (v1.9.13): measured aux-heater energy — integrate
                # heater_power over time, same pattern as pump_kwh.
                has_heater_pwr = False
                has_heater_price = False
                heater_kwh = 0.0
                # Cost (v1.9.13): each sample's energy x that sample's
                # current price (Tibber/spot, the telemetry `price`
                # column, kr/kWh) — same time-integration pattern as
                # pump_cost_sek. A day's cost is NULL when no priced
                # energy exists that day, so a missing price is never
                # silently replaced by a fabricated price.
                heater_cost_sek = 0.0
                # Consumption overview (v1.9.13): measured house energy
                # from the mapped house power sensor. Signed integration:
                # the house sensor is net power (import positive, export
                # negative), so the day total is net consumption.
                has_house_pwr = False
                has_house_price = False
                house_kwh = 0.0
                house_cost_sek = 0.0
                # P3-7 (v1.9.13): count inter-sample gaps that hit the
                # 1800 s dt cap, so the day can be marked as gappy
                # instead of silently under-counting hours/energy.
                gap_count = 0

                for idx, r in enumerate(day_rows):
                    r_ts = float(r["ts"])
                    raw_dt = (float(day_rows[idx + 1]["ts"]) - r_ts) if idx + 1 < len(day_rows) else 60.0
                    if raw_dt > _START_GAP_SEC:
                        gap_count += 1
                    dt_sec = min(max(raw_dt, 0.0), _START_GAP_SEC)
                    is_running, is_hw_prio = _is_row_running(r)
                    gap_from_prev = (r_ts - prev_ts) if prev_ts is not None else None
                    if (
                        is_running
                        and prev_running is False
                        and gap_from_prev is not None
                        and 0.0 <= gap_from_prev <= _START_GAP_SEC
                    ):
                        trans_starts += 1
                    prev_running = is_running
                    prev_ts = r_ts

                    if r["outdoor_temp"] is not None:
                        out_vals.append(float(r["outdoor_temp"]))
                    if r["indoor_temp_s1"] is not None:
                        in_vals.append(float(r["indoor_temp_s1"]))
                    if r["supply_temp_s1"] is not None:
                        sup_vals.append(float(r["supply_temp_s1"]))

                    if r["brine_in"] is not None:
                        v = float(r["brine_in"])
                        br_in_all.append(v)
                        if is_running:
                            br_in_run.append(v)
                    if r["brine_out"] is not None:
                        v = float(r["brine_out"])
                        br_out_all.append(v)
                        if is_running:
                            br_out_run.append(v)
                    if r["brine_in_2"] is not None:
                        v = float(r["brine_in_2"])
                        br_in2_all.append(v)
                        if is_running:
                            br_in2_run.append(v)
                    if r["brine_out_2"] is not None:
                        v = float(r["brine_out_2"])
                        br_out2_all.append(v)
                        if is_running:
                            br_out2_run.append(v)

                    if is_running:
                        if is_hw_prio:
                            hw_sec += dt_sec
                        else:
                            heat_sec += dt_sec
                            if r["supply_temp_s1"] is not None and r["return_temp"] is not None:
                                dt_vb = float(r["supply_temp_s1"]) - float(r["return_temp"])
                                if -5.0 < dt_vb < 30.0:
                                    vb_dts.append(dt_vb)
                        if r["brine_in"] is not None and r["brine_out"] is not None:
                            dt_kb = float(r["brine_in"]) - float(r["brine_out"])
                            if -5.0 < dt_kb < 20.0:
                                kb_dts.append(dt_kb)

                    if float(r["heater_power"] or 0.0) > 0.1:
                        add_sec += dt_sec

                    if r["heater_power"] is not None:
                        has_heater_pwr = True
                        step_kwh_h = max(0.0, float(r["heater_power"])) * (dt_sec / 3600.0)
                        heater_kwh += step_kwh_h
                        if r["price"] is not None:
                            has_heater_price = True
                            heater_cost_sek += step_kwh_h * float(r["price"])

                    if r["house_power_kw"] is not None:
                        has_house_pwr = True
                        step_kwh_house = float(r["house_power_kw"]) * (dt_sec / 3600.0)
                        house_kwh += step_kwh_house
                        if r["price"] is not None:
                            has_house_price = True
                            house_cost_sek += step_kwh_house * float(r["price"])

                    if r["pump_power_kw"] is not None:
                        has_pump_pwr = True
                        step_kwh = max(0.0, float(r["pump_power_kw"])) * (dt_sec / 3600.0)
                        pump_kwh += step_kwh
                        if r["price"] is not None:
                            has_pump_price = True
                            p_row = float(r["price"])
                            pump_cost_sek += step_kwh * p_row
                            kwh_price_num += step_kwh * p_row
                            kwh_price_den += step_kwh

                    if "other_heat_power_kw" in r.keys() and r["other_heat_power_kw"] is not None:
                        has_other_pwr = True
                        step_other = max(0.0, float(r["other_heat_power_kw"])) * (dt_sec / 3600.0)
                        other_heat_kwh += step_other
                        if r["price"] is not None:
                            has_other_price = True
                            other_heat_cost_sek += step_other * float(r["price"])

                    if r["price"] is not None:
                        pf = float(r["price"])
                        price_all.append(pf)
                        if is_running:
                            price_run.append(pf)

                bi = br_in_run or br_in_all
                bo = br_out_run or br_out_all
                bi2 = br_in2_run or br_in2_all
                bo2 = br_out2_run or br_out2_all
                run_price_final = round(kwh_price_num / kwh_price_den, 3) if kwh_price_den > 0.05 else _safe_avg(price_run, 3)
                covered_h = self._compute_covered_hours([float(r["ts"]) for r in day_rows], gap_sec=_START_GAP_SEC)

                upserts.append((
                    day_key,
                    len(day_rows),
                    _safe_avg(out_vals, 1),
                    _safe_min(out_vals, 1),
                    _safe_max(out_vals, 1),
                    _safe_avg(in_vals, 1),
                    _safe_avg(bi, 1),
                    _safe_min(bi, 1),
                    _safe_avg(bo, 1),
                    _safe_min(bo, 1),
                    _safe_avg(bi2, 1),
                    _safe_min(bi2, 1),
                    _safe_avg(bo2, 1),
                    _safe_min(bo2, 1),
                    _safe_avg(kb_dts, 1),
                    _safe_avg(vb_dts, 1),
                    _safe_avg(sup_vals, 1),
                    round(heat_sec / 3600.0, 2),
                    round(hw_sec / 3600.0, 2),
                    round(add_sec / 3600.0, 2),
                    trans_starts,
                    _safe_avg(price_all, 3),
                    run_price_final,
                    round(pump_kwh, 2) if has_pump_pwr else None,
                    round(pump_cost_sek, 1) if (has_pump_pwr and has_pump_price) else None,
                    round(other_heat_kwh, 2) if has_other_pwr else None,
                    round(other_heat_cost_sek, 1) if (has_other_pwr and has_other_price) else None,
                    round(heater_kwh, 2) if has_heater_pwr else None,
                    round(heater_cost_sek, 1) if (has_heater_pwr and has_heater_price) else None,
                    round(house_kwh, 2) if has_house_pwr else None,
                    round(house_cost_sek, 1) if (has_house_pwr and has_house_price) else None,
                    covered_h,
                    1 if gap_count > 0 else 0,
                    now,
                ))

            if upserts:
                conn.executemany(
                """
                INSERT INTO daily_summary (
                    day, samples, outdoor_avg, outdoor_min, outdoor_max, indoor_avg,
                    brine_in_avg, brine_in_min, brine_out_avg, brine_out_min,
                    brine_in_2_avg, brine_in_2_min, brine_out_2_avg, brine_out_2_min,
                    kb_dt_avg, vb_dt_avg, supply_avg,
                    heating_hours, hotwater_hours, heater_hours, compressor_starts,
                    price_avg, price_run_avg, pump_kwh, pump_cost_sek,
                    other_heat_kwh, other_heat_cost_sek,
                    heater_kwh, heater_cost_sek, house_kwh, house_cost_sek, covered_hours, has_gaps, updated_ts
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(day) DO UPDATE SET
                    samples=excluded.samples,
                    outdoor_avg=excluded.outdoor_avg,
                    outdoor_min=excluded.outdoor_min,
                    outdoor_max=excluded.outdoor_max,
                    indoor_avg=excluded.indoor_avg,
                    brine_in_avg=excluded.brine_in_avg,
                    brine_in_min=excluded.brine_in_min,
                    brine_out_avg=excluded.brine_out_avg,
                    brine_out_min=excluded.brine_out_min,
                    brine_in_2_avg=excluded.brine_in_2_avg,
                    brine_in_2_min=excluded.brine_in_2_min,
                    brine_out_2_avg=excluded.brine_out_2_avg,
                    brine_out_2_min=excluded.brine_out_2_min,
                    kb_dt_avg=excluded.kb_dt_avg,
                    vb_dt_avg=excluded.vb_dt_avg,
                    supply_avg=excluded.supply_avg,
                    heating_hours=excluded.heating_hours,
                    hotwater_hours=excluded.hotwater_hours,
                    heater_hours=excluded.heater_hours,
                    compressor_starts=excluded.compressor_starts,
                    price_avg=excluded.price_avg,
                    price_run_avg=excluded.price_run_avg,
                    pump_kwh=excluded.pump_kwh,
                    pump_cost_sek=excluded.pump_cost_sek,
                    other_heat_kwh=excluded.other_heat_kwh,
                    other_heat_cost_sek=excluded.other_heat_cost_sek,
                    heater_kwh=excluded.heater_kwh,
                    heater_cost_sek=excluded.heater_cost_sek,
                    house_kwh=excluded.house_kwh,
                    house_cost_sek=excluded.house_cost_sek,
                    covered_hours=excluded.covered_hours,
                    has_gaps=excluded.has_gaps,
                    updated_ts=excluded.updated_ts
                """,
                    upserts,
                )
            self._last_rollup_ts = now
            return len(upserts)

    def record_sample(
        self,
        telemetry: Dict[str, Any],
        evaluation: Dict[str, Any],
        min_interval_sec: float = 55.0,
        tz_name: Optional[str] = None,
        recorded_offset_s1: Optional[float] = None,
    ) -> None:
        now = time.time()
        if now - self._last_sample_ts < min_interval_sec:
            return
        self._last_sample_ts = now
        try:
            self._record_compressor(telemetry, now, tz_name)
        except Exception:  # pragma: no cover - health data must never break sampling
            pass

        # E2 (v1.9.13): detect aux-heater start/stop transitions
        # (heater_power 0 -> >0.1 kW and back) and log them to the decision
        # log, so "elpatronen startade 02:14, 6 kW" becomes visible in
        # Diagnostik & Logg. Only transitions are logged, never every
        # sample. A missing heater_power (unmapped) logs nothing — the
        # unmapped state itself is flagged via heater_power_mapped in the
        # stats response, not spammed here.
        heater_now = telemetry.get("heater_power")
        if heater_now is not None:
            try:
                heater_on = float(heater_now) > 0.1
            except (TypeError, ValueError):
                heater_on = False
            if self._last_heater_on is False and heater_on:
                mode_now = str((evaluation or {}).get("mode") or "simulation")
                self.log_decision(
                    mode_now,
                    "heater",
                    f"Elpatronen startade ({float(heater_now):.1f} kW).",
                    f"Auxiliary heater started ({float(heater_now):.1f} kW).",
                    always_log=True,
                )
            elif self._last_heater_on is True and not heater_on:
                mode_now = str((evaluation or {}).get("mode") or "simulation")
                self.log_decision(
                    mode_now,
                    "heater",
                    "Elpatronen stannade.",
                    "Auxiliary heater stopped.",
                    always_log=True,
                )
            self._last_heater_on = heater_on

        cpr_hz = float(telemetry.get("compressor_freq") or 0.0)
        running = bool(telemetry.get("compressor_running")) or cpr_hz > 5.0
        cpr_start = 1 if (self._last_cpr_running is False and running) else 0
        self._last_cpr_running = running
        effective_cpr_val = cpr_hz if cpr_hz > 0 else (50.0 if running else 0.0)

        prune_cutoff = now - 7 * 86400
        need_rollup = (now - self._last_rollup_ts >= 600.0)

        with self._conn_ctx() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO telemetry (
                    ts, outdoor_temp, indoor_temp_s1, supply_temp_s1, calc_supply_s1, return_temp,
                    brine_in, brine_out, brine_in_2, brine_out_2, hotwater_top, degree_minutes, compressor_freq,
                    heater_power, pump_power_kw, other_heat_power_kw, house_power_kw, priority_mode, offset_s1, price, cpr_start
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now,
                    telemetry.get("outdoor_temp"),
                    telemetry.get("indoor_temp_s1"),
                    telemetry.get("supply_temp_s1"),
                    telemetry.get("calc_supply_s1"),
                    telemetry.get("return_temp"),
                    telemetry.get("brine_in"),
                    telemetry.get("brine_out"),
                    telemetry.get("brine_in_2"),
                    telemetry.get("brine_out_2"),
                    telemetry.get("hotwater_top"),
                    telemetry.get("degree_minutes") if telemetry.get("degree_minutes_is_measured", True) else None,
                    effective_cpr_val,
                    telemetry.get("heater_power"),
                    telemetry.get("pump_power_kw"),
                    telemetry.get("other_heat_power_kw"),
                    telemetry.get("house_power_kw"),
                    str(telemetry.get("priority_mode", "heating")),
                    recorded_offset_s1 if recorded_offset_s1 is not None else evaluation.get("combined", {}).get("offset_s1"),
                    evaluation.get("price", {}).get("current_price"),
                    cpr_start,
                ),
            )
            if not need_rollup:
                old_row = conn.execute("SELECT 1 FROM telemetry WHERE ts < ? LIMIT 1", (prune_cutoff,)).fetchone()
                if old_row is not None:
                    need_rollup = True

        # Preserve daily metrics BEFORE pruning 7-day-old 1-minute samples
        if need_rollup:
            self.rollup_daily_summaries(tz_name=tz_name, days_back=10)

        with self._conn_ctx() as conn:
            conn.execute("DELETE FROM telemetry WHERE ts < ?", (prune_cutoff,))

    def log_decision(
        self,
        mode: str,
        category: str,
        msg_sv: str,
        msg_en: str,
        details_sv: str = "",
        details_en: str = "",
        always_log: bool = False,
    ) -> None:
        now = time.time()
        age_cutoff = now - _DECISION_RETENTION_DAYS * 86400.0
        with self._conn_ctx() as conn:
            if not always_log:
                last = conn.execute(
                    "SELECT msg_sv, mode FROM decision_log ORDER BY id DESC LIMIT 1"
                ).fetchone()
                if last and last["msg_sv"] == msg_sv and last["mode"] == mode:
                    return
            conn.execute(
                "INSERT INTO decision_log (ts, mode, category, msg_sv, msg_en, details_sv, details_en) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (now, mode, category, msg_sv, msg_en, details_sv or "", details_en or ""),
            )
            conn.execute("DELETE FROM decision_log WHERE ts < ?", (age_cutoff,))
            conn.execute(
                "DELETE FROM decision_log WHERE id NOT IN (SELECT id FROM decision_log ORDER BY id DESC LIMIT ?)",
                (_DECISION_RETENTION_MAX_ROWS,),
            )

    def earliest_decision_ts(self) -> Optional[float]:
        """Oldest timestamp currently stored in decision_log, or None if empty."""
        with self._conn_ctx() as conn:
            row = conn.execute("SELECT MIN(ts) AS m FROM decision_log").fetchone()
        return float(row["m"]) if row and row["m"] is not None else None

    def has_any_daily_data_before(self, day_str: str) -> bool:
        """True if daily_summary holds at least one day strictly before day_str."""
        with self._conn_ctx() as conn:
            row = conn.execute("SELECT 1 FROM daily_summary WHERE day < ? LIMIT 1", (day_str,)).fetchone()
        return row is not None

    def _record_compressor(self, tel: Dict[str, Any], now: float, tz_name: Optional[str]) -> None:
        """v1.9.22: per-day min/max of the pump's own compressor counters
        (starts, run hours, hot-water hours) and the day's highest hot gas."""
        def num(key: str) -> Optional[float]:
            try:
                v = float(tel.get(key))
            except (TypeError, ValueError):
                return None
            return v if v == v else None

        starts, hours, hw, hot = num("compressor_starts_total"), num("compressor_hours_total"), num("compressor_hours_hw"), num("hot_gas_temp")
        if starts is None and hours is None and hw is None and hot is None:
            return
        day = local_dt(now, tz_name).strftime("%Y-%m-%d")
        with self._conn_ctx() as conn:
            conn.execute("INSERT OR IGNORE INTO compressor_daily (day) VALUES (?)", (day,))
            for col, val in (("starts", starts), ("hours", hours), ("hw_hours", hw)):
                if val is not None:
                    conn.execute(
                        f"UPDATE compressor_daily SET {col}_min = MIN(COALESCE({col}_min, ?), ?), "
                        f"{col}_max = MAX(COALESCE({col}_max, ?), ?) WHERE day = ?",
                        (val, val, val, val, day),
                    )
            if hot is not None:
                conn.execute(
                    "UPDATE compressor_daily SET hot_gas_max = MAX(COALESCE(hot_gas_max, ?), ?) WHERE day = ?",
                    (hot, hot, day),
                )

    def outdoor_avg_24h(self, now_ts: Optional[float] = None) -> Optional[float]:
        """v1.9.46 (#85): mean outdoor temperature over the last 24 h from telemetry.

        Requires readings in at least 20 of the 24 one-hour buckets so a single
        sample or a long outage can never let the heater guard rest on a stale mean.
        """
        end = time.time() if now_ts is None else float(now_ts)
        start = end - 86400.0
        with self._conn_ctx() as conn:
            rows = conn.execute(
                "SELECT ts, outdoor_temp FROM telemetry "
                "WHERE ts >= ? AND ts <= ? AND outdoor_temp IS NOT NULL",
                (start, end),
            ).fetchall()
        buckets: Dict[int, List[float]] = {}
        for r in rows:
            try:
                ts = float(r["ts"])
                temp = float(r["outdoor_temp"])
            except (TypeError, ValueError):
                continue
            if not (math.isfinite(ts) and math.isfinite(temp)):
                continue
            b = min(23, max(0, int((ts - start) // 3600.0)))
            buckets.setdefault(b, []).append(temp)
        if len(buckets) < 20:
            return None
        hour_means = [sum(vals) / len(vals) for vals in buckets.values()]
        return round(sum(hour_means) / len(hour_means), 2)

    def compressor_days(self, days: int = 15) -> List[Dict[str, Any]]:
        """Per-day deltas of the compressor counters, oldest first. A day's
        delta is its max minus the previous day's max (or its own min)."""
        with self._conn_ctx() as conn:
            rows = [dict(r) for r in conn.execute(
                "SELECT * FROM compressor_daily ORDER BY day DESC LIMIT ?", (int(days) + 1,)
            ).fetchall()][::-1]
        out: List[Dict[str, Any]] = []
        prev: Optional[Dict[str, Any]] = None
        for r in rows:
            item: Dict[str, Any] = {"day": r["day"], "hot_gas_max": r.get("hot_gas_max")}
            for col in ("starts", "hours", "hw_hours"):
                hi, lo = r.get(f"{col}_max"), r.get(f"{col}_min")
                base = prev.get(f"{col}_max") if prev and prev.get(f"{col}_max") is not None else lo
                item[col] = round(hi - base, 2) if hi is not None and base is not None and hi >= base else None
            out.append(item)
            prev = r
        return out[-int(days):]

    def count_decisions(self, since_ts: float, until_ts: float) -> Dict[str, int]:
        """v1.9.22: decision-log entries per category in [since, until)."""
        with self._conn_ctx() as conn:
            rows = conn.execute(
                "SELECT category, COUNT(*) AS n FROM decision_log WHERE ts >= ? AND ts < ? GROUP BY category",
                (float(since_ts), float(until_ts)),
            ).fetchall()
        return {str(r["category"]): int(r["n"]) for r in rows}

    def get_history(self, hours: int = 24) -> List[Dict[str, Any]]:
        cutoff = time.time() - max(1, min(hours, 168)) * 3600
        with self._conn_ctx() as conn:
            rows = conn.execute(
                "SELECT * FROM telemetry WHERE ts >= ? ORDER BY ts ASC", (cutoff,)
            ).fetchall()
            return [dict(r) for r in rows]

    def get_daily_history(self, days: int = 365, tz_name: Optional[str] = None) -> Dict[str, Any]:
        days_clamped = max(1, min(int(days), 3650))
        if time.time() - self._last_rollup_ts > 300.0:
            self.rollup_daily_summaries(tz_name=tz_name, days_back=8)
        cutoff_day = local_dt(time.time() - (days_clamped - 1) * 86400.0, tz_name).strftime("%Y-%m-%d")
        with self._conn_ctx() as conn:
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM daily_summary WHERE day >= ? ORDER BY day ASC", (cutoff_day,)
                ).fetchall()
            ]

        bi_mins = [float(r["brine_in_min"]) for r in rows if r.get("brine_in_min") is not None]
        bo_mins = [float(r["brine_out_min"]) for r in rows if r.get("brine_out_min") is not None]
        bi2_mins = [float(r["brine_in_2_min"]) for r in rows if r.get("brine_in_2_min") is not None]
        out_mins = [float(r["outdoor_min"]) for r in rows if r.get("outdoor_min") is not None]
        out_avgs = [float(r["outdoor_avg"]) for r in rows if r.get("outdoor_avg") is not None]
        kb_dts = [float(r["kb_dt_avg"]) for r in rows if r.get("kb_dt_avg") is not None]
        vb_dts = [float(r["vb_dt_avg"]) for r in rows if r.get("vb_dt_avg") is not None]
        p_avgs = [float(r["price_avg"]) for r in rows if r.get("price_avg") is not None]
        p_runs = [float(r["price_run_avg"]) for r in rows if r.get("price_run_avg") is not None]

        avg_p = _safe_avg(p_avgs, 3)
        avg_p_run = _safe_avg(p_runs, 3)
        saving_pct: Optional[float] = None
        if avg_p is not None and avg_p_run is not None and avg_p > 0.05:
            saving_pct = round(((avg_p - avg_p_run) / avg_p) * 100.0, 1)

        db_size_kb = round(self.db_path.stat().st_size / 1024.0, 1) if self.db_path.exists() else 0.0

        pump_kwh_vals = [float(r["pump_kwh"]) for r in rows if r.get("pump_kwh") is not None]
        pump_cost_vals = [float(r["pump_cost_sek"]) for r in rows if r.get("pump_cost_sek") is not None]
        heater_kwh_vals = [float(r["heater_kwh"]) for r in rows if r.get("heater_kwh") is not None]
        heater_cost_vals = [float(r["heater_cost_sek"]) for r in rows if r.get("heater_cost_sek") is not None]
        house_kwh_vals = [float(r["house_kwh"]) for r in rows if r.get("house_kwh") is not None]
        house_cost_vals = [float(r["house_cost_sek"]) for r in rows if r.get("house_cost_sek") is not None]
        # E3 contract (v1.9.13): every daily row carries heater_kwh
        # (measured kWh, or None when data is missing) and
        # heater_kwh_estimated. Daily values are only ever measured —
        # never estimated — so the flag is False; it exists so the
        # frontend can tell measured from estimated once estimation is
        # added, and so a missing day is never silently read as 0.
        for r in rows:
            r["heater_kwh_estimated"] = False
        summary = {
            "total_days": len(rows),
            "first_day": rows[0]["day"] if rows else None,
            "last_day": rows[-1]["day"] if rows else None,
            "total_heating_hours": round(sum(float(r.get("heating_hours") or 0.0) for r in rows), 1),
            "total_hotwater_hours": round(sum(float(r.get("hotwater_hours") or 0.0) for r in rows), 1),
            "total_heater_hours": round(sum(float(r.get("heater_hours") or 0.0) for r in rows), 1),
            "total_starts": sum(int(r.get("compressor_starts") or 0) for r in rows),
            "total_pump_kwh": round(sum(pump_kwh_vals), 1) if pump_kwh_vals else None,
            "total_pump_cost_sek": round(sum(pump_cost_vals), 0) if pump_cost_vals else None,
            "total_heater_kwh": round(sum(heater_kwh_vals), 1) if heater_kwh_vals else None,
            "total_heater_cost_sek": round(sum(heater_cost_vals), 0) if heater_cost_vals else None,
            "total_house_kwh": round(sum(house_kwh_vals), 1) if house_kwh_vals else None,
            "total_house_cost_sek": round(sum(house_cost_vals), 0) if house_cost_vals else None,
            # P3-5 (v1.9.13): seeded demo history is marked as demo.
            "demo_data": bool(self.demo_seeded),
            "min_brine_in": _safe_min(bi_mins, 1),
            "min_brine_out": _safe_min(bo_mins, 1),
            "min_brine_in_2": _safe_min(bi2_mins, 1),
            "min_outdoor": _safe_min(out_mins, 1),
            "avg_outdoor": _safe_avg(out_avgs, 1),
            "avg_kb_dt": _safe_avg(kb_dts, 1),
            "avg_vb_dt": _safe_avg(vb_dts, 1),
            "avg_price": avg_p,
            "avg_price_run": avg_p_run,
            "price_saving_pct": saving_pct,
            "db_size_kb": db_size_kb,
        }
        return {"days": rows, "summary": summary}

    def export_daily_csv(self, days: int = 3650, tz_name: Optional[str] = None) -> str:
        data = self.get_daily_history(days=days, tz_name=tz_name)
        cols = [
            "day", "samples", "outdoor_avg", "outdoor_min", "outdoor_max",
            "indoor_avg", "supply_avg",
            "brine_in_avg", "brine_in_min", "brine_out_avg", "brine_out_min",
            "brine_in_2_avg", "brine_in_2_min", "brine_out_2_avg", "brine_out_2_min",
            "kb_dt_avg", "vb_dt_avg",
            "heating_hours", "hotwater_hours", "heater_hours", "compressor_starts",
            "price_avg", "price_run_avg", "pump_kwh", "pump_cost_sek",
            "other_heat_kwh", "other_heat_cost_sek",
            "heater_kwh", "heater_cost_sek", "house_kwh", "house_cost_sek", "covered_hours", "has_gaps",
        ]
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(cols)
        for r in data["days"]:
            writer.writerow(["" if r.get(c) is None else r.get(c) for c in cols])
        return "\ufeff" + buf.getvalue()

    def export_telemetry_csv(self, hours: int = 168, tz_name: Optional[str] = None) -> str:
        rows = self.get_history(hours=hours)
        cols = [
            "time_iso", "outdoor_temp", "indoor_temp_s1", "supply_temp_s1", "calc_supply_s1",
            "return_temp", "brine_in", "brine_out", "brine_in_2", "brine_out_2",
            "hotwater_top", "degree_minutes", "compressor_freq", "heater_power", "pump_power_kw",
            "priority_mode", "offset_s1", "price", "cpr_start",
        ]
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(cols)
        for r in rows:
            iso = local_dt(float(r["ts"]), tz_name).isoformat(timespec="seconds")
            row_vals = [iso] + ["" if r.get(c) is None else r.get(c) for c in cols[1:]]
            writer.writerow(row_vals)
        return "\ufeff" + buf.getvalue()

    def export_decisions_csv(
        self,
        hours: int = 168,
        tz_name: Optional[str] = None,
        redact_secrets: Optional[List[str]] = None,
    ) -> str:
        """Export decision_log entries within the last `hours` as Excel-safe CSV."""
        hours_clamped = max(1, min(int(hours), 8760))
        cutoff = time.time() - hours_clamped * 3600.0
        with self._conn_ctx() as conn:
            rows = conn.execute(
                "SELECT ts, mode, category, msg_sv, msg_en, details_sv, details_en FROM decision_log WHERE ts >= ? ORDER BY ts ASC, id ASC",
                (cutoff,),
            ).fetchall()
        cols = ["time_local", "time_utc", "mode", "category", "msg_sv", "msg_en", "details_sv", "details_en"]
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(cols)
        for r in rows:
            ts = float(r["ts"])
            iso_local = local_dt(ts, tz_name).isoformat(timespec="seconds")
            iso_utc = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds")
            writer.writerow([
                iso_local,
                iso_utc,
                _csv_safe_cell(_scrub_decision_text(r["mode"], redact_secrets)),
                _csv_safe_cell(_scrub_decision_text(r["category"], redact_secrets)),
                _csv_safe_cell(_scrub_decision_text(r["msg_sv"], redact_secrets)),
                _csv_safe_cell(_scrub_decision_text(r["msg_en"], redact_secrets)),
                _csv_safe_cell(_scrub_decision_text(r["details_sv"], redact_secrets)),
                _csv_safe_cell(_scrub_decision_text(r["details_en"], redact_secrets)),
            ])
        return "\ufeff" + buf.getvalue()

    def clear_logs(self) -> None:
        with self._conn_ctx() as conn:
            conn.execute("DELETE FROM decision_log")

    def get_logs(self, limit: int = 60) -> List[Dict[str, Any]]:
        with self._conn_ctx() as conn:
            rows = conn.execute(
                "SELECT * FROM decision_log ORDER BY id DESC LIMIT ?", (max(1, min(limit, 200)),)
            ).fetchall()
            return [dict(r) for r in rows]

    def first_measured_day(self, column: str) -> Optional[str]:
        """First day (YYYY-MM-DD) with a non-NULL value in ``column``."""
        if column not in _KWH_WINDOW_COLUMNS:
            raise ValueError(f"Unknown kWh window column: {column!r}")
        with self._conn_ctx() as conn:
            row = conn.execute(
                f"SELECT MIN(day) AS d FROM daily_summary WHERE {column} IS NOT NULL"
            ).fetchone()
        return str(row["d"]) if row and row["d"] else None

    def get_kwh_windows(
        self, column: str, tz_name: Optional[str] = None, since_day: Optional[str] = None
    ) -> Dict[str, Dict[str, Any]]:
        """Aggregate measured kWh per window from daily_summary (E3, v1.9.13).

        Rules (same for heater/house/pump): a day without data (NULL) is
        excluded from the sum and NOT counted in days_measured — never
        counted as 0. ``kwh`` is None (not 0) when days_measured == 0;
        ``complete`` is True only when every day in the window has data.

        Cost (v1.9.13, partial since review): ``cost_sek`` is the sum of
        the measured days that HAVE a cost — each day's cost was
        integrated in the rollup as energy x that sample's current price
        (Tibber/spot, kr/kWh), so a window cost is a time integration,
        not day-kWh x a fabricated mean price. ``cost_sek`` is None only
        when NO measured day in the window has a cost (never a made-up
        price); ``cost_complete`` is True only when every measured day
        has a cost, and the frontend marks a present-but-partial cost
        ("kostnad delvis beräknad"). A day's cost is NULL in
        daily_summary when no priced energy existed that day.

        Previous period (v1.9.13): the window directly before the
        current one, same length (7d window vs the 7 days before it,
        etc.). ``prev_kwh``/``prev_cost_sek`` are None when the previous
        period has no measured days; ``diff_kwh``/``diff_cost_sek`` are
        None when either side is missing; ``diff_pct`` is None when the
        previous period is missing or its kWh is 0. ``prev_complete``
        is True only when every day of the previous period is measured;
        ``prev_days_measured`` counts the measured days there, so the
        frontend can show the previous period's coverage when it is
        incomplete (P3-4, review).

        ``since_day`` (v1.9.16): days before it are ignored, so two
        sources (house and pump) can be compared over the same days.
        """
        if column not in _KWH_WINDOW_COLUMNS:
            raise ValueError(f"Unknown kWh window column: {column!r}")
        cost_column = _KWH_WINDOW_COST_COLUMNS[column]
        if time.time() - self._last_rollup_ts > 300.0:
            self.rollup_daily_summaries(tz_name=tz_name, days_back=8)
        today = local_dt(time.time(), tz_name).date()
        with self._conn_ctx() as conn:
            rows = conn.execute(
                f"SELECT day, {column}, {cost_column} FROM daily_summary ORDER BY day ASC"
            ).fetchall()
        by_day = {str(r["day"]): (r[column], r[cost_column]) for r in rows}

        def _aggregate(back_from: int, total: int) -> Dict[str, Any]:
            measured = 0
            total_kwh = 0.0
            total_cost = 0.0
            cost_days = 0
            cost_ok = True
            for back in range(back_from, back_from + total):
                day_str = (today - timedelta(days=back)).strftime("%Y-%m-%d")
                val, cost = by_day.get(day_str, (None, None))
                if since_day and day_str < since_day:
                    val, cost = None, None
                if val is not None:
                    measured += 1
                    total_kwh += float(val)
                    if cost is None:
                        cost_ok = False
                    else:
                        cost_days += 1
                        total_cost += float(cost)
            return {
                "kwh": round(total_kwh, 2) if measured else None,
                # P3-1 (review): partial cost — sum the priced days
                # instead of nulling the whole window when one day
                # lacks price data. None only when no measured day
                # has a cost at all; cost_complete marks partialness.
                "cost_sek": round(total_cost, 1) if (measured and cost_days) else None,
                "cost_complete": bool(measured) and cost_ok,
                "days_measured": measured,
                "complete": measured == total,
            }

        out: Dict[str, Dict[str, Any]] = {}
        for label, total in _KWH_WINDOWS:
            cur = _aggregate(0, total)
            prev = _aggregate(total, total)
            cur_kwh = cur["kwh"]
            prev_kwh = prev["kwh"]
            cur_cost = cur["cost_sek"]
            prev_cost = prev["cost_sek"]
            out[label] = {
                "kwh": cur_kwh,
                "days_measured": cur["days_measured"],
                "days_total": total,
                "complete": cur["complete"],
                "cost_sek": cur_cost,
                "cost_complete": cur["cost_complete"],
                "prev_kwh": prev_kwh,
                "prev_cost_sek": prev_cost,
                # P3-4 (review): measured-day count for the previous
                # period, so the frontend can show its coverage
                # ("X av Y dygn mätta") when prev_complete is False.
                "prev_days_measured": prev["days_measured"],
                "prev_complete": prev["complete"],
                "diff_kwh": round(cur_kwh - prev_kwh, 2) if (cur_kwh is not None and prev_kwh is not None) else None,
                "diff_cost_sek": round(cur_cost - prev_cost, 1) if (cur_cost is not None and prev_cost is not None) else None,
                "diff_pct": round((cur_kwh - prev_kwh) / prev_kwh * 100.0, 1)
                if (cur_kwh is not None and prev_kwh is not None and prev_kwh != 0) else None,
            }
        return out

    @staticmethod
    def _compute_covered_hours(timestamps: List[float], gap_sec: float = 1800.0) -> float:
        """Sum covered time in hours, excluding gaps longer than ``gap_sec``."""
        if not timestamps:
            return 0.0
        total_sec = 0.0
        n = len(timestamps)
        for idx, ts in enumerate(timestamps):
            if idx + 1 < n:
                dt_sec = float(timestamps[idx + 1]) - float(ts)
                if 0.0 <= dt_sec <= gap_sec:
                    total_sec += dt_sec
            else:
                total_sec += 60.0
        return round(total_sec / 3600.0, 2)

    def get_runtime_stats(self, hours: float = 24.0, now_ts: Optional[float] = None) -> Dict[str, Any]:
        """Compute runtime, start count, coverage and energy metrics for the last ``hours``."""
        hours_f = max(1.0, min(float(hours), 8760.0))
        ref_now = float(now_ts) if now_ts is not None else time.time()
        cutoff = ref_now - hours_f * 3600.0
        with self._conn_ctx() as conn:
            rows = conn.execute(
                "SELECT ts, supply_temp_s1, return_temp, brine_in, brine_out, compressor_freq, heater_power, pump_power_kw, house_power_kw, priority_mode, cpr_start FROM telemetry WHERE ts >= ? AND ts <= ? ORDER BY ts ASC",
                (cutoff, ref_now),
            ).fetchall()

        if not rows:
            return {
                "hours": hours_f,
                "covered_hours": 0.0,
                "total_hours_24h": 0.0,
                "compressor_starts_24h": 0,
                "heating_starts_24h": 0,
                "hotwater_starts_24h": 0,
                "heating_hours_24h": 0.0,
                "hotwater_hours_24h": 0.0,
                "heater_hours_24h": 0.0,
                "measured_pump_kwh_24h": None,
                "pump_power_hours_24h": 0.0,
                "aux_heater_kwh_24h": None,
                "measured_house_kwh_24h": None,
                "house_power_hours_24h": 0.0,
                "gaps_24h": 0,
                "is_demo": bool(self.demo_seeded),
                "avg_pump_kw_running": None,
                "avg_heating_cycle_min": None,
                "median_heating_cycle_min": None,
                "short_cycles_24h": 0,
                "avg_vb_dt": None,
                "median_vb_dt": None,
                "avg_kb_dt": None,
            }

        starts = sum(int(r["cpr_start"] or 0) for r in rows)
        heat_sec = 0.0
        hw_sec = 0.0
        add_sec = 0.0
        vb_dts: List[float] = []
        kb_dts: List[float] = []
        pump_pwr_samples = 0
        pump_pwr_sec = 0.0
        measured_kwh = 0.0
        run_p_vals: List[float] = []
        # E3 (v1.9.13): measured aux-heater energy + house energy, same
        # integration pattern as measured_kwh_24h.
        heater_pwr_samples = 0
        heater_kwh = 0.0
        house_pwr_samples = 0
        house_pwr_sec = 0.0
        house_kwh = 0.0
        gaps_24h = 0

        # Reconstruct individual compressor ON->OFF cycles and separate heating vs hot water
        heat_cycle_mins: List[float] = []
        hw_starts = 0
        heat_starts = 0
        in_cycle = False
        cycle_is_hw = False
        cycle_dur_sec = 0.0

        for idx, r in enumerate(rows):
            raw_dt = (float(rows[idx + 1]["ts"]) - float(r["ts"])) if idx + 1 < len(rows) else 60.0
            if raw_dt > 1800.0:
                gaps_24h += 1
            dt_sec = min(max(raw_dt, 0.0), 1800.0)
            is_running, is_hw_prio = _is_row_running(r)
            p_kw_raw = r["pump_power_kw"]
            if p_kw_raw is not None:
                pump_pwr_samples += 1
                pump_pwr_sec += dt_sec
                p_kw_f = max(0.0, float(p_kw_raw))
                measured_kwh += p_kw_f * (dt_sec / 3600.0)
                if is_running:
                    run_p_vals.append(p_kw_f)
            h_kw_raw = r["heater_power"]
            if h_kw_raw is not None:
                heater_pwr_samples += 1
                heater_kwh += max(0.0, float(h_kw_raw)) * (dt_sec / 3600.0)
            house_kw_raw = r["house_power_kw"]
            if house_kw_raw is not None:
                house_pwr_samples += 1
                house_pwr_sec += dt_sec
                # Signed: house sensor is net power (export negative).
                house_kwh += float(house_kw_raw) * (dt_sec / 3600.0)

            if is_running:
                if not in_cycle:
                    in_cycle = True
                    cycle_is_hw = is_hw_prio
                    cycle_dur_sec = dt_sec
                    if is_hw_prio:
                        hw_starts += 1
                    else:
                        heat_starts += 1
                else:
                    cycle_dur_sec += dt_sec
                    if is_hw_prio:
                        cycle_is_hw = True

                if is_hw_prio:
                    hw_sec += dt_sec
                else:
                    heat_sec += dt_sec
                    # Heating-only ΔT (exclude hot water production!)
                    if r["supply_temp_s1"] is not None and r["return_temp"] is not None:
                        dt_vb = float(r["supply_temp_s1"]) - float(r["return_temp"])
                        if -5.0 < dt_vb < 30.0:
                            vb_dts.append(dt_vb)
                if r["brine_in"] is not None and r["brine_out"] is not None:
                    dt_kb = float(r["brine_in"]) - float(r["brine_out"])
                    if -5.0 < dt_kb < 20.0:
                        kb_dts.append(dt_kb)
            else:
                if in_cycle:
                    if not cycle_is_hw and cycle_dur_sec >= 60.0:
                        heat_cycle_mins.append(cycle_dur_sec / 60.0)
                    in_cycle = False
                    cycle_dur_sec = 0.0

            if float(r["heater_power"] or 0.0) > 0.1:
                add_sec += dt_sec

        if in_cycle and not cycle_is_hw and cycle_dur_sec >= 60.0:
            heat_cycle_mins.append(cycle_dur_sec / 60.0)

        short_cycles = sum(1 for m in heat_cycle_mins if m < 10.0)
        sorted_c = sorted(heat_cycle_mins)
        med_cycle = (
            round(sorted_c[len(sorted_c) // 2], 1)
            if sorted_c
            else None
        )
        avg_cycle = round(sum(heat_cycle_mins) / len(heat_cycle_mins), 1) if heat_cycle_mins else None

        sorted_vb = sorted(vb_dts)
        med_vb = round(sorted_vb[len(sorted_vb) // 2], 1) if sorted_vb else None

        covered_hours = self._compute_covered_hours([float(r["ts"]) for r in rows])
        span_hours = round(max(0.0, (float(rows[-1]["ts"]) - float(rows[0]["ts"])) / 3600.0), 2) if len(rows) >= 2 else 0.0
        total_starts = max(starts, heat_starts + hw_starts)
        return {
            "hours": hours_f,
            "covered_hours": covered_hours,
            "total_hours_24h": span_hours,
            "compressor_starts_24h": total_starts,
            "heating_starts_24h": heat_starts,
            "hotwater_starts_24h": hw_starts,
            "heating_hours_24h": round(heat_sec / 3600.0, 1),
            "hotwater_hours_24h": round(hw_sec / 3600.0, 1),
            "heater_hours_24h": round(add_sec / 3600.0, 1),
            "measured_pump_kwh_24h": round(measured_kwh, 2) if pump_pwr_samples >= 2 else None,
            "pump_power_hours_24h": round(pump_pwr_sec / 3600.0, 2),
            "aux_heater_kwh_24h": round(heater_kwh, 2) if heater_pwr_samples >= 2 else None,
            "measured_house_kwh_24h": round(house_kwh, 2) if house_pwr_samples >= 2 else None,
            "house_power_hours_24h": round(house_pwr_sec / 3600.0, 2),
            "gaps_24h": gaps_24h,
            "is_demo": bool(self.demo_seeded),
            "avg_pump_kw_running": round(sum(run_p_vals) / len(run_p_vals), 2) if run_p_vals else None,
            "avg_heating_cycle_min": avg_cycle,
            "median_heating_cycle_min": med_cycle,
            "short_cycles_24h": short_cycles,
            "avg_vb_dt": round(sum(vb_dts) / len(vb_dts), 1) if vb_dts else None,
            "median_vb_dt": med_vb,
            "avg_kb_dt": round(sum(kb_dts) / len(kb_dts), 1) if kb_dts else None,
        }

    def get_runtime_stats_24h(self) -> Dict[str, Any]:
        st = self.get_runtime_stats(24.0)
        # Preserve exact legacy 24h key set (advisor & hotwater depend on it).
        st.pop("hours", None)
        st.pop("covered_hours", None)
        return st
