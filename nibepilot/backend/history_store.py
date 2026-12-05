"""SQLite telemetry history, runtime statistics, and bilingual decision log."""

from __future__ import annotations

import math
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List


class HistoryStore:
    """Lightweight SQLite store for 7-day charts, compressor stats, and audit logs."""

    def __init__(self, data_dir: str | None = None) -> None:
        default_dir = "/data" if os.path.isdir("/data") and os.access("/data", os.W_OK) else "/tmp/nibepilot_demo"
        base_dir = Path(data_dir or os.environ.get("NIBEPILOT_DATA_DIR", default_dir))
        base_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = base_dir / "nibepilot.db"
        self._lock = threading.RLock()
        self._last_cpr_running: bool | None = None
        self._last_sample_ts: float = 0.0
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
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
                    hotwater_top REAL,
                    degree_minutes REAL,
                    compressor_freq REAL,
                    heater_power REAL,
                    priority_mode TEXT,
                    offset_s1 REAL,
                    price REAL,
                    cpr_start INTEGER DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_telemetry_ts ON telemetry(ts);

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
            if "calc_supply_s1" not in cols:
                conn.execute("ALTER TABLE telemetry ADD COLUMN calc_supply_s1 REAL")

    def seed_demo_if_empty(self) -> None:
        """Seed 72h of realistic history when running demo simulator on a fresh DB."""
        with self._lock, self._connect() as conn:
            cnt = conn.execute("SELECT COUNT(*) AS c FROM telemetry").fetchone()["c"]
            if cnt > 0:
                return
            now = time.time()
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
                    (ts, out_t, in_t, sup, calc_sup, ret, br_in, br_out, hw, dm, cpr_hz, 0.0, prio, off, price, cpr_start)
                )
            conn.executemany(
                """
                INSERT OR IGNORE INTO telemetry (
                    ts, outdoor_temp, indoor_temp_s1, supply_temp_s1, calc_supply_s1, return_temp,
                    brine_in, brine_out, hotwater_top, degree_minutes, compressor_freq,
                    heater_power, priority_mode, offset_s1, price, cpr_start
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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

    def record_sample(
        self,
        telemetry: Dict[str, Any],
        evaluation: Dict[str, Any],
        min_interval_sec: float = 55.0,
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

        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO telemetry (
                    ts, outdoor_temp, indoor_temp_s1, supply_temp_s1, calc_supply_s1, return_temp,
                    brine_in, brine_out, hotwater_top, degree_minutes, compressor_freq,
                    heater_power, priority_mode, offset_s1, price, cpr_start
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    telemetry.get("hotwater_top"),
                    telemetry.get("degree_minutes"),
                    effective_cpr_val,
                    telemetry.get("heater_power"),
                    str(telemetry.get("priority_mode", "heating")),
                    evaluation.get("combined", {}).get("offset_s1"),
                    evaluation.get("price", {}).get("current_price"),
                    cpr_start,
                ),
            )
            # Prune older than 7 days
            conn.execute("DELETE FROM telemetry WHERE ts < ?", (now - 7 * 86400,))

    def log_decision(self, mode: str, category: str, msg_sv: str, msg_en: str) -> None:
        now = time.time()
        with self._lock, self._connect() as conn:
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
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM telemetry WHERE ts >= ? ORDER BY ts ASC", (cutoff,)
            ).fetchall()
            return [dict(r) for r in rows]

    def clear_logs(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM decision_log")

    def get_logs(self, limit: int = 60) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM decision_log ORDER BY id DESC LIMIT ?", (max(1, min(limit, 200)),)
            ).fetchall()
            return [dict(r) for r in rows]

    def get_runtime_stats_24h(self) -> Dict[str, Any]:
        cutoff = time.time() - 86400
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT ts, supply_temp_s1, return_temp, brine_in, brine_out, compressor_freq, heater_power, priority_mode, cpr_start FROM telemetry WHERE ts >= ? ORDER BY ts ASC",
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
            cpr = float(r["compressor_freq"] or 0.0)
            prio = str(r["priority_mode"] or "").strip().lower()
            is_hw_prio = "hot" in prio or "varm" in prio or prio == "20"
            is_active_prio = any(w in prio for w in ("heat", "värme", "varme", "hot", "varm")) or prio in ("20", "30")
            is_running = cpr > 5.0 or (r["compressor_freq"] is None and is_active_prio)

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
            "avg_heating_cycle_min": avg_cycle,
            "median_heating_cycle_min": med_cycle,
            "short_cycles_24h": short_cycles,
            "avg_vb_dt": round(sum(vb_dts) / len(vb_dts), 1) if vb_dts else None,
            "median_vb_dt": med_vb,
            "avg_kb_dt": round(sum(kb_dts) / len(kb_dts), 1) if kb_dts else None,
        }
