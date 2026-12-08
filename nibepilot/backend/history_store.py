"""SQLite telemetry history, long-term daily summaries, runtime statistics, and bilingual decision log."""

from __future__ import annotations

import contextlib
import csv
import io
import math
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from backend.tz_util import local_dt


def _is_row_running(row: sqlite3.Row) -> Tuple[bool, bool]:
    """Return `(is_running, is_hotwater_prio)` consistently for 24h stats and daily rollups."""
    cpr = float(row["compressor_freq"] or 0.0)
    prio = str(row["priority_mode"] or "").strip().lower()
    is_hw_prio = "hot" in prio or "varm" in prio or prio == "20"
    is_active_prio = any(w in prio for w in ("heat", "värme", "varme", "hot", "varm")) or prio in ("20", "30")
    is_running = cpr > 5.0 or (row["compressor_freq"] is None and is_active_prio)
    return is_running, is_hw_prio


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
                    updated_ts REAL
                );

                CREATE TABLE IF NOT EXISTS decision_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    mode TEXT NOT NULL,
                    category TEXT NOT NULL,
                    msg_sv TEXT NOT NULL,
                    msg_en TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_decision_ts ON decision_log(ts DESC);
                """
            )
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(telemetry)").fetchall()}
            for col_name in ("calc_supply_s1", "brine_in_2", "brine_out_2", "pump_power_kw"):
                if col_name not in cols:
                    conn.execute(f"ALTER TABLE telemetry ADD COLUMN {col_name} REAL")
            d_cols = {r["name"] for r in conn.execute("PRAGMA table_info(daily_summary)").fetchall()}
            for col_name in ("pump_kwh", "pump_cost_sek"):
                if col_name not in d_cols:
                    conn.execute(f"ALTER TABLE daily_summary ADD COLUMN {col_name} REAL")
            has_telemetry = conn.execute("SELECT COUNT(*) AS c FROM telemetry").fetchone()["c"] > 0

        if has_telemetry:
            self.rollup_daily_summaries(days_back=0)

    def seed_demo_if_empty(self) -> None:
        """Seed 72h telemetry + 30d daily borehole/runtime history when running demo simulator on a fresh DB."""
        now = time.time()
        with self._conn_ctx() as conn:
            cnt = conn.execute("SELECT COUNT(*) AS c FROM telemetry").fetchone()["c"]
            if cnt == 0:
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
                        (ts, out_t, in_t, sup, calc_sup, ret, br_in, br_out, None, None, hw, dm, cpr_hz, 0.0, prio, off, price, cpr_start)
                    )
                conn.executemany(
                    """
                    INSERT OR IGNORE INTO telemetry (
                        ts, outdoor_temp, indoor_temp_s1, supply_temp_s1, calc_supply_s1, return_temp,
                        brine_in, brine_out, brine_in_2, brine_out_2, hotwater_top, degree_minutes, compressor_freq,
                        heater_power, priority_mode, offset_s1, price, cpr_start
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    rows,
                )
                demo_logs = [
                    (
                        now - 7200,
                        "simulation",
                        "price",
                        "Pristopp 1.62 kr/kWh – beräknad kurvjustering S1: -2.0 (Simuleringsläge)",
                        "Price peak 1.62 SEK/kWh – calculated S1 offset: -2.0 (Simulation mode)",
                    ),
                    (
                        now - 3600,
                        "simulation",
                        "weather",
                        "Kallfront i prognos (-5.1°C om 6h) – förvärmning +1.0",
                        "Cold front in forecast (-5.1°C in 6h) – pre-heating +1.0",
                    ),
                    (
                        now - 900,
                        "simulation",
                        "hotwater",
                        "Varmvatten i komfortzon (51.2°C), väntar på lägsta nattpris för boost",
                        "Hot water in comfort range (51.2°C), awaiting cheapest night slot for boost",
                    ),
                ]
                conn.executemany(
                    "INSERT INTO decision_log (ts, mode, category, msg_sv, msg_en) VALUES (?, ?, ?, ?, ?)",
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
                        p_avg, p_run, now,
                    ))
                conn.executemany(
                    """
                    INSERT OR IGNORE INTO daily_summary (
                        day, samples, outdoor_avg, outdoor_min, outdoor_max, indoor_avg,
                        brine_in_avg, brine_in_min, brine_out_avg, brine_out_min,
                        brine_in_2_avg, brine_in_2_min, brine_out_2_avg, brine_out_2_min,
                        kb_dt_avg, vb_dt_avg, supply_avg,
                        heating_hours, hotwater_hours, heater_hours, compressor_starts,
                        price_avg, price_run_avg, updated_ts
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    daily_rows,
                )

        self.rollup_daily_summaries(days_back=4)

    def rollup_daily_summaries(self, tz_name: Optional[str] = None, days_back: int = 10) -> int:
        """Aggregate 1-minute telemetry rows into persistent multi-year `daily_summary` rows."""
        now = time.time()
        with self._conn_ctx() as conn:
            if days_back > 0:
                cutoff = now - days_back * 86400.0
                rows = conn.execute(
                    "SELECT * FROM telemetry WHERE ts >= ? ORDER BY ts ASC", (cutoff,)
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM telemetry ORDER BY ts ASC").fetchall()

            if not rows:
                self._last_rollup_ts = now
                return 0

            by_day: Dict[str, List[sqlite3.Row]] = {}
            for r in rows:
                day_key = local_dt(float(r["ts"]), tz_name).strftime("%Y-%m-%d")
                by_day.setdefault(day_key, []).append(r)

            upserts: List[Tuple[Any, ...]] = []
            for day_key, day_rows in sorted(by_day.items()):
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
                flag_starts = 0
                trans_starts = 0
                prev_running = False
                has_pump_pwr = False
                pump_kwh = 0.0
                pump_cost_sek = 0.0
                kwh_price_num = 0.0
                kwh_price_den = 0.0

                for idx, r in enumerate(day_rows):
                    dt_sec = (float(day_rows[idx + 1]["ts"]) - float(r["ts"])) if idx + 1 < len(day_rows) else 60.0
                    dt_sec = min(max(dt_sec, 0.0), 1800.0)
                    is_running, is_hw_prio = _is_row_running(r)
                    flag_starts += int(r["cpr_start"] or 0)
                    if is_running and not prev_running:
                        trans_starts += 1
                    prev_running = is_running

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

                    if r["pump_power_kw"] is not None:
                        has_pump_pwr = True
                        step_kwh = max(0.0, float(r["pump_power_kw"])) * (dt_sec / 3600.0)
                        pump_kwh += step_kwh
                        if r["price"] is not None:
                            p_row = float(r["price"])
                            pump_cost_sek += step_kwh * p_row
                            kwh_price_num += step_kwh * p_row
                            kwh_price_den += step_kwh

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
                    max(flag_starts, trans_starts),
                    _safe_avg(price_all, 3),
                    run_price_final,
                    round(pump_kwh, 2) if has_pump_pwr else None,
                    round(pump_cost_sek, 1) if (has_pump_pwr and kwh_price_den > 0.0) else None,
                    now,
                ))

            conn.executemany(
                """
                INSERT INTO daily_summary (
                    day, samples, outdoor_avg, outdoor_min, outdoor_max, indoor_avg,
                    brine_in_avg, brine_in_min, brine_out_avg, brine_out_min,
                    brine_in_2_avg, brine_in_2_min, brine_out_2_avg, brine_out_2_min,
                    kb_dt_avg, vb_dt_avg, supply_avg,
                    heating_hours, hotwater_hours, heater_hours, compressor_starts,
                    price_avg, price_run_avg, pump_kwh, pump_cost_sek, updated_ts
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
    ) -> None:
        now = time.time()
        if now - self._last_sample_ts < min_interval_sec:
            return
        self._last_sample_ts = now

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
                    heater_power, pump_power_kw, priority_mode, offset_s1, price, cpr_start
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    str(telemetry.get("priority_mode", "heating")),
                    evaluation.get("combined", {}).get("offset_s1"),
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

    def log_decision(self, mode: str, category: str, msg_sv: str, msg_en: str) -> None:
        now = time.time()
        with self._conn_ctx() as conn:
            last = conn.execute(
                "SELECT msg_sv, mode FROM decision_log ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if last and last["msg_sv"] == msg_sv and last["mode"] == mode:
                return
            conn.execute(
                "INSERT INTO decision_log (ts, mode, category, msg_sv, msg_en) VALUES (?, ?, ?, ?, ?)",
                (now, mode, category, msg_sv, msg_en),
            )
            conn.execute(
                "DELETE FROM decision_log WHERE id NOT IN (SELECT id FROM decision_log ORDER BY id DESC LIMIT 300)"
            )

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

    def clear_logs(self) -> None:
        with self._conn_ctx() as conn:
            conn.execute("DELETE FROM decision_log")

    def get_logs(self, limit: int = 60) -> List[Dict[str, Any]]:
        with self._conn_ctx() as conn:
            rows = conn.execute(
                "SELECT * FROM decision_log ORDER BY id DESC LIMIT ?", (max(1, min(limit, 200)),)
            ).fetchall()
            return [dict(r) for r in rows]

    def get_runtime_stats_24h(self) -> Dict[str, Any]:
        cutoff = time.time() - 86400
        with self._conn_ctx() as conn:
            rows = conn.execute(
                "SELECT ts, supply_temp_s1, return_temp, brine_in, brine_out, compressor_freq, heater_power, pump_power_kw, priority_mode, cpr_start FROM telemetry WHERE ts >= ? ORDER BY ts ASC",
                (cutoff,),
            ).fetchall()

        if not rows:
            return {
                "total_hours_24h": 0.0,
                "compressor_starts_24h": 0,
                "heating_starts_24h": 0,
                "hotwater_starts_24h": 0,
                "heating_hours_24h": 0.0,
                "hotwater_hours_24h": 0.0,
                "heater_hours_24h": 0.0,
                "measured_pump_kwh_24h": None,
                "pump_power_hours_24h": 0.0,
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

        # Reconstruct individual compressor ON->OFF cycles and separate heating vs hot water
        heat_cycle_mins: List[float] = []
        hw_starts = 0
        heat_starts = 0
        in_cycle = False
        cycle_is_hw = False
        cycle_dur_sec = 0.0

        for idx, r in enumerate(rows):
            dt_sec = (float(rows[idx + 1]["ts"]) - float(r["ts"])) if idx + 1 < len(rows) else 60.0
            dt_sec = min(max(dt_sec, 0.0), 1800.0)
            is_running, is_hw_prio = _is_row_running(r)
            p_kw_raw = r["pump_power_kw"]
            if p_kw_raw is not None:
                pump_pwr_samples += 1
                pump_pwr_sec += dt_sec
                p_kw_f = max(0.0, float(p_kw_raw))
                measured_kwh += p_kw_f * (dt_sec / 3600.0)
                if is_running:
                    run_p_vals.append(p_kw_f)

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

        span_hours = round(max(0.0, (float(rows[-1]["ts"]) - float(rows[0]["ts"])) / 3600.0), 2) if len(rows) >= 2 else 0.0
        total_starts = max(starts, heat_starts + hw_starts)
        return {
            "total_hours_24h": span_hours,
            "compressor_starts_24h": total_starts,
            "heating_starts_24h": heat_starts,
            "hotwater_starts_24h": hw_starts,
            "heating_hours_24h": round(heat_sec / 3600.0, 1),
            "hotwater_hours_24h": round(hw_sec / 3600.0, 1),
            "heater_hours_24h": round(add_sec / 3600.0, 1),
            "measured_pump_kwh_24h": round(measured_kwh, 2) if pump_pwr_samples >= 2 else None,
            "pump_power_hours_24h": round(pump_pwr_sec / 3600.0, 2),
            "avg_pump_kw_running": round(sum(run_p_vals) / len(run_p_vals), 2) if run_p_vals else None,
            "avg_heating_cycle_min": avg_cycle,
            "median_heating_cycle_min": med_cycle,
            "short_cycles_24h": short_cycles,
            "avg_vb_dt": round(sum(vb_dts) / len(vb_dts), 1) if vb_dts else None,
            "median_vb_dt": med_vb,
            "avg_kb_dt": round(sum(kb_dts) / len(kb_dts), 1) if kb_dts else None,
        }
