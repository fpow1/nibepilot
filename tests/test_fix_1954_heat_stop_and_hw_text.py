"""Tests for v1.9.54: heat-stop watchdog (Del A) and honest read-only HW text (Del B).

NOTE ON SYNTHETIC TEST VALUES:
The real S1256 diagnostics file (21-22 Dec) did NOT record compressor frequency
or priority mode during the heat stop, nor calculated supply temperature during
the stalled night. Tests based on that table use synthetic values
(compressor_freq=0.0 Hz, calc_supply_s1=30.0 C, priority_mode="HEAT") and mark
them explicitly.
"""

from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "nibepilot"))

from backend.engine.explain import explain_cycle  # noqa: E402
from backend.engine.heat_stop_watch import (  # noqa: E402
    NOTIFICATION_ID,
    WINDOW_SEC,
    HeatStopWatch,
)
from backend.entity_specs import can_control_hotwater  # noqa: E402
from backend.ha_client import HomeAssistantClient  # noqa: E402
from backend.main import NibePilotApp  # noqa: E402


def _tel(
    dm: Optional[float] = -459.0,
    supply: Optional[float] = 20.9,
    calc: Optional[float] = 30.0,
    bt7: Optional[float] = 18.0,
    cpr_hz: Optional[float] = 0.0,
    cpr_state_run: Optional[bool] = None,
    cpr_running_fallback: bool = True,  # Trap 1: ha_telemetry sets True when prio="HEAT" & 0 Hz!
    prio: str = "HEAT",
    heater_kw: Optional[float] = 0.0,
    defrosting: Optional[bool] = False,
    dm_measured: bool = True,
    alarm_active: bool = False,
    alarm_code: Any = 0,
) -> Dict[str, Any]:
    return {
        "degree_minutes": dm,
        "degree_minutes_is_measured": dm_measured,
        "supply_temp_s1": supply,
        "calc_supply_s1": calc,
        "hotwater_top": bt7,
        "compressor_freq": cpr_hz,
        "compressor_state_running": cpr_state_run,
        "compressor_running": cpr_running_fallback,
        "priority_mode": prio,
        "heater_power": heater_kw,
        "defrosting": defrosting,
        "alarm_active": alarm_active,
        "alarm_code": alarm_code,
    }


def _ev(heating_stopped: bool = False) -> Dict[str, Any]:
    return {"combined": {"heating_stopped": heating_stopped, "offset_s1": 1.0}}


def _feed(
    watch: HeatStopWatch,
    start_ts: float,
    minutes: int,
    step_sec: int = 60,
    tel_fn=None,
    ev_fn=None,
    enabled: bool = True,
) -> List[Dict[str, Any]]:
    results = []
    t = start_ts
    end_ts = start_ts + minutes * 60
    i = 0
    while t <= end_ts:
        tel = tel_fn(i, t) if tel_fn else _tel()
        ev = ev_fn(i, t) if ev_fn else _ev()
        results.append(watch.observe(tel, ev, now_ts=t, enabled=enabled))
        t += step_sec
        i += 1
    return results


class TestHeatStopWatch(unittest.TestCase):
    def test_dec_21_22_table_replay_single_alert_no_repeat_over_24h(self) -> None:
        """Replay the S1256 21-22 Dec table with SYNTHETIC compressor_freq=0.0 Hz
        and calc_supply_s1=30.0 C (neither value existed in the diagnostics file)."""
        watch = HeatStopWatch()
        t0 = 1_797_847_200.0  # arbitrary epoch anchor
        # Interpolated from real log rows (GM -459, supply 23.0 -> 19.9, BT7 42.5 -> 14.7)
        # with synthetic compressor_freq=0.0 and synthetic calc_supply_s1=30.0.
        notifications = 0
        started_rows = 0
        first_res: Optional[Dict[str, Any]] = None

        for minute in range(0, 24 * 60 + 1, 1):
            frac = minute / (24 * 60)
            sup = round(23.0 - 3.1 * frac, 2)
            bt7 = round(42.5 - 27.8 * frac, 2)
            # Include alarm 294 at trigger time to confirm no explanation/reboot advice.
            tel = _tel(
                dm=-459.0,
                supply=sup,
                calc=30.0,  # synthetic
                bt7=bt7,
                cpr_hz=0.0,  # synthetic
                cpr_running_fallback=True,  # Trap 1: priority="HEAT"
                prio="HEAT",
                alarm_active=(minute == 120),
                alarm_code=(294 if minute == 120 else 0),
            )
            res = watch.observe(tel, _ev(), now_ts=t0 + minute * 60.0)
            if res["started"]:
                started_rows += 1
                first_res = res
            if res["should_notify"]:
                notifications += 1
                watch.mark_notify_attempt(t0 + minute * 60.0, ok=True)

        self.assertEqual(started_rows, 1)
        self.assertEqual(notifications, 1)
        assert first_res is not None
        self.assertEqual(first_res["title_sv"], "NibePilot: pumpen verkar inte v\u00e4rma")
        self.assertEqual(first_res["title_en"], "NibePilot: the pump does not seem to be heating")
        self.assertIn("\u2212459", first_res["msg_sv"])
        self.assertIn("Pumpen visar larm 294.", first_res["msg_sv"])
        self.assertIn("The pump shows alarm 294.", first_res["msg_en"])
        self.assertIn("NibePilot har inte \u00e4ndrat n\u00e5got p\u00e5 grund av detta.", first_res["msg_sv"])
        self.assertIn("NibePilot has not changed anything because of this.", first_res["msg_en"])
        # Must NOT explain alarm 294 or suggest rebooting.
        self.assertNotIn("omstart", first_res["msg_sv"].lower())
        self.assertNotIn("starta om", first_res["msg_sv"].lower())
        self.assertNotIn("restart", first_res["msg_en"].lower())
        self.assertNotIn("reboot", first_res["msg_en"].lower())
        self.assertNotIn("kompatib", first_res["msg_sv"].lower())

    def test_falling_dm_message_with_known_stopped_compressor(self) -> None:
        watch = HeatStopWatch()
        t0 = 1000.0
        res = _feed(
            watch,
            t0,
            120,
            tel_fn=lambda i, t: _tel(
                dm=-210.0 - i,  # steadily falling
                supply=22.0 - i * 0.01,
                calc=30.0,
                bt7=40.0 - i * 0.05,
                cpr_hz=0.0,
            ),
        )
        self.assertTrue(res[-1]["started"])
        self.assertIn("har legat under \u2212200 i 2 timmar utan att stiga", res[-1]["msg_sv"])
        self.assertIn("have stayed below \u2212200 for 2 hours without rising", res[-1]["msg_en"])

    def test_unknown_freq_triggers_only_when_dm_flat(self) -> None:
        # Flat DM (within +-1) with unknown freq -> triggers
        w_flat = HeatStopWatch()
        res_flat = _feed(
            w_flat,
            0.0,
            120,
            tel_fn=lambda i, t: _tel(
                dm=-459.0 + (0.5 if i % 2 else 0.0),
                supply=20.9 - i * 0.005,
                calc=30.0,
                bt7=30.0 - i * 0.02,
                cpr_hz=None,
                cpr_state_run=None,
            ),
        )
        self.assertTrue(res_flat[-1]["started"])

        # Falling DM with unknown freq -> must NOT trigger
        w_fall = HeatStopWatch()
        res_fall = _feed(
            w_fall,
            0.0,
            120,
            tel_fn=lambda i, t: _tel(
                dm=-300.0 - i,
                supply=20.9 - i * 0.005,
                calc=30.0,
                bt7=30.0 - i * 0.02,
                cpr_hz=None,
                cpr_state_run=None,
            ),
        )
        self.assertFalse(any(r["started"] for r in res_fall))

    def test_trap1_priority_heat_with_0hz_triggers_alert(self) -> None:
        watch = HeatStopWatch()
        res = _feed(
            watch,
            0.0,
            120,
            tel_fn=lambda i, t: _tel(
                dm=-459.0,
                supply=21.0 - i * 0.01,
                calc=30.0,
                bt7=25.0 - i * 0.02,
                cpr_hz=0.0,
                cpr_running_fallback=True,
                prio="HEAT",
            ),
        )
        self.assertTrue(res[-1]["started"])

    def test_on_off_verified_compressor_state_running_false_allows_falling_dm(self) -> None:
        watch = HeatStopWatch()
        res = _feed(
            watch,
            0.0,
            120,
            tel_fn=lambda i, t: _tel(
                dm=-250.0 - i,
                supply=21.0 - i * 0.01,
                calc=30.0,
                bt7=40.0 - i * 0.02,
                cpr_hz=None,
                cpr_state_run=False,
            ),
        )
        self.assertTrue(res[-1]["started"])

    def test_negative_cases_no_alert(self) -> None:
        cases = {
            "compressor_running_gm_minus_500": lambda i, t: (
                _tel(dm=-500.0, supply=20.0 - i * 0.01, calc=30.0, bt7=40.0 - i * 0.02, cpr_hz=45.0),
                _ev(),
            ),
            "long_hw_charge_compressor_running": lambda i, t: (
                _tel(dm=-300.0, supply=22.0 - i * 0.01, calc=30.0, bt7=42.0 + i * 0.05, cpr_hz=72.0, prio="HW"),
                _ev(),
            ),
            "gm_minus_150": lambda i, t: (
                _tel(dm=-150.0, supply=20.0 - i * 0.01, calc=30.0, bt7=40.0 - i * 0.02, cpr_hz=0.0),
                _ev(),
            ),
            "heater_running": lambda i, t: (
                _tel(dm=-400.0, supply=20.0 - i * 0.01, calc=30.0, bt7=40.0 - i * 0.02, cpr_hz=0.0, heater_kw=3.0),
                _ev(),
            ),
            "heating_stopped": lambda i, t: (
                _tel(dm=-400.0, supply=20.0 - i * 0.01, calc=30.0, bt7=40.0 - i * 0.02, cpr_hz=0.0),
                _ev(heating_stopped=True),
            ),
            "frozen_sensors_same_supply_and_bt7": lambda i, t: (
                _tel(dm=-459.0, supply=20.9, calc=30.0, bt7=18.0, cpr_hz=0.0),
                _ev(),
            ),
            "missing_calc_supply": lambda i, t: (
                _tel(dm=-459.0, supply=20.9, calc=None, bt7=30.0 - i * 0.02, cpr_hz=0.0),
                _ev(),
            ),
            "unmeasured_dm": lambda i, t: (
                _tel(dm=-459.0, supply=20.9 - i * 0.01, calc=30.0, bt7=30.0 - i * 0.02, cpr_hz=0.0, dm_measured=False),
                _ev(),
            ),
            "defrosting": lambda i, t: (
                _tel(dm=-459.0, supply=20.9 - i * 0.01, calc=30.0, bt7=30.0 - i * 0.02, cpr_hz=0.0, defrosting=(i == 60)),
                _ev(),
            ),
            "supply_rising": lambda i, t: (
                _tel(dm=-459.0, supply=20.9 + (1.5 if i == 90 else 0.0), calc=30.0, bt7=30.0 - i * 0.02, cpr_hz=0.0),
                _ev(),
            ),
            "dm_rising_more_than_5": lambda i, t: (
                _tel(dm=-459.0 + (6.0 if i == 90 else 0.0), supply=20.9 - i * 0.01, calc=30.0, bt7=30.0 - i * 0.02, cpr_hz=0.0),
                _ev(),
            ),
        }
        for name, fn in cases.items():
            with self.subTest(case=name):
                w = HeatStopWatch()
                res = _feed(w, 0.0, 120, tel_fn=lambda i, t, f=fn: f(i, t)[0], ev_fn=lambda i, t, f=fn: f(i, t)[1])
                self.assertFalse(any(r["started"] for r in res), f"Unexpected alert for {name}")

    def test_119_min_and_gap_and_low_coverage_no_alert(self) -> None:
        # 119 minutes (7140 s < 7200 s)
        w119 = HeatStopWatch()
        res119 = _feed(w119, 0.0, 119, tel_fn=lambda i, t: _tel(supply=20.9 - i * 0.01, bt7=30.0 - i * 0.02))
        self.assertFalse(any(r["started"] for r in res119))

        # 12-minute gap (> 10 min) inside window
        wgap = HeatStopWatch()
        for m in range(0, 121):
            if 50 < m < 62:
                continue
            r = wgap.observe(_tel(supply=20.9 - m * 0.01, bt7=30.0 - m * 0.02), _ev(), now_ts=m * 60.0)
            self.assertFalse(r["started"])

        # <90% valid coverage (15% missing calc_supply)
        wcov = HeatStopWatch()
        for m in range(0, 121):
            calc = None if (m % 7 == 0 and m != 0 and m != 120) else 30.0
            r = wcov.observe(_tel(supply=20.9 - m * 0.01, calc=calc, bt7=30.0 - m * 0.02), _ev(), now_ts=m * 60.0)
            self.assertFalse(r["started"])

    def test_recovery_by_dm_rise_and_new_stop_alerts_again(self) -> None:
        watch = HeatStopWatch()
        res = _feed(watch, 0.0, 120, tel_fn=lambda i, t: _tel(dm=-459.0, supply=20.9 - i * 0.01, bt7=30.0 - i * 0.02))
        self.assertTrue(res[-1]["started"])
        watch.mark_notify_attempt(WINDOW_SEC, ok=True)

        # +19 GM is not enough
        r_still = watch.observe(_tel(dm=-440.0, supply=22.0, bt7=25.0), _ev(), now_ts=WINDOW_SEC + 60)
        self.assertTrue(r_still["active"])
        self.assertFalse(r_still["recovered"])
        self.assertFalse(r_still["should_notify"])

        # +20 GM recovers & dismisses
        r_rec = watch.observe(_tel(dm=-439.0, supply=26.0, bt7=25.0), _ev(), now_ts=WINDOW_SEC + 120)
        self.assertFalse(r_rec["active"])
        self.assertTrue(r_rec["recovered"])
        self.assertTrue(r_rec["dismiss"])

        # New 120-min stop fires a fresh notification
        res2 = _feed(watch, WINDOW_SEC + 180, 120, tel_fn=lambda i, t: _tel(dm=-300.0, supply=20.0 - i * 0.01, bt7=25.0 - i * 0.02))
        self.assertTrue(res2[-1]["started"])
        self.assertTrue(res2[-1]["should_notify"])

    def test_recovery_by_compressor_running_10_min(self) -> None:
        watch = HeatStopWatch()
        _feed(watch, 0.0, 120, tel_fn=lambda i, t: _tel(dm=-459.0, supply=20.9 - i * 0.01, bt7=30.0 - i * 0.02))
        watch.mark_notify_attempt(WINDOW_SEC, ok=True)

        # Running starts at m=1 (t = WINDOW_SEC + 60).
        # At m=10 elapsed running time is 9 min -> still active.
        for m in range(1, 11):
            r = watch.observe(_tel(dm=-459.0, cpr_hz=40.0), _ev(), now_ts=WINDOW_SEC + m * 60)
            self.assertFalse(r["recovered"])

        # At m=11 elapsed running time is 10 min (600 s) -> recovered.
        r11 = watch.observe(_tel(dm=-459.0, cpr_hz=40.0), _ev(), now_ts=WINDOW_SEC + 660)
        self.assertTrue(r11["recovered"])
        self.assertTrue(r11["dismiss"])

    def test_disabled_flag_resets_and_dismisses(self) -> None:
        watch = HeatStopWatch()
        _feed(watch, 0.0, 120, tel_fn=lambda i, t: _tel(dm=-459.0, supply=20.9 - i * 0.01, bt7=30.0 - i * 0.02))
        watch.mark_notify_attempt(WINDOW_SEC, ok=True)
        r = watch.observe(_tel(), _ev(), now_ts=WINDOW_SEC + 60, enabled=False)
        self.assertFalse(r["active"])
        self.assertTrue(r["dismiss"])

    def test_notify_retry_at_most_every_10_min_after_failure(self) -> None:
        watch = HeatStopWatch()
        _feed(watch, 0.0, 120, tel_fn=lambda i, t: _tel(dm=-459.0, supply=20.9 - i * 0.01, bt7=30.0 - i * 0.02))
        watch.mark_notify_attempt(WINDOW_SEC, ok=False)
        r_early = watch.observe(_tel(dm=-459.0), _ev(), now_ts=WINDOW_SEC + 540)
        self.assertFalse(r_early["should_notify"])
        r_retry = watch.observe(_tel(dm=-459.0), _ev(), now_ts=WINDOW_SEC + 600)
        self.assertTrue(r_retry["should_notify"])


class TestHeatStopAppIntegration(unittest.TestCase):
    def _make_app(self, tmpdir: str, op_mode: str = "active") -> NibePilotApp:
        app = NibePilotApp(data_dir=tmpdir)
        app.config_store.update(
            {
                "operation_mode": op_mode,
                "pump_profile": {
                    "model_id": "s1256",
                    "pump_series": "s_series",
                    "connection_type": "modbus_tcp",
                    "compressor_type": "inverter",
                    "s_control_beta": True,
                },
                "safety": {
                    "heat_stop_alert_enabled": True,
                    "write_notify_enabled": True,
                    "write_notify_target": "notify.mobile_app_test",
                    "write_notify_max_per_hour": 1,
                },
                "entities": {
                    "curve_offset_s1": "number.heating_offset_climate_system_1_40031",
                    "degree_minutes": "sensor.degree_minutes_40012",
                    "supply_temp_s1": "sensor.supply_line_bt2_30006",
                    "calc_supply_s1": "sensor.calculated_supply_climate_system_1_31018",
                    "hotwater_top": "sensor.hot_water_top_bt7_30009",
                    "compressor_freq": "sensor.compressor_frequency_current_31047",
                },
            }
        )
        return app

    def test_app_retry_on_ha_failure_modes_and_no_pump_write(self) -> None:
        async def _run() -> None:
            for op_mode in ("active", "simulation", "paused"):
                with self.subTest(mode=op_mode), tempfile.TemporaryDirectory() as tmp:
                    app = self._make_app(tmp, op_mode=op_mode)
                    created: List[Tuple[str, str, str]] = []
                    dismissed: List[str] = []
                    target_calls: List[Tuple[str, str, str]] = []
                    pump_writes: List[Any] = []
                    fail_once = {"flag": True}

                    async def fake_create(title: str, msg: str, nid: str) -> bool:
                        if fail_once["flag"]:
                            fail_once["flag"] = False
                            raise RuntimeError("HA transient outage")
                        created.append((title, msg, nid))
                        return True

                    async def fake_dismiss(nid: str) -> bool:
                        dismissed.append(nid)
                        return True

                    async def fake_target(target: str, title: str, msg: str) -> bool:
                        target_calls.append((target, title, msg))
                        return True

                    async def fake_apply(cfg: Dict[str, Any], ev: Dict[str, Any]) -> List[Dict[str, Any]]:
                        pump_writes.append(ev.get("combined", {}).get("offset_s1"))
                        return []

                    app.ha.create_notification = fake_create  # type: ignore[method-assign]
                    app.ha.dismiss_notification = fake_dismiss  # type: ignore[method-assign]
                    app.ha.call_notify_target = fake_target  # type: ignore[method-assign]
                    app.ha.apply_controls = fake_apply  # type: ignore[method-assign]

                    # Feed 120 min + trigger (HA create fails first time).
                    t0 = 10_000.0
                    for m in range(0, 121):
                        tel = _tel(dm=-459.0, supply=20.9 - m * 0.01, calc=30.0, bt7=30.0 - m * 0.02, cpr_hz=0.0)
                        await app._update_heat_stop_watch(app.config_store.get(), tel, _ev(), now_ts=t0 + m * 60.0)
                    await asyncio.sleep(0)

                    # First HA persistent_notification failed, mirrored target still sent,
                    # and write_notify_sent_ts was NOT consumed!
                    self.assertEqual(len(created), 0)
                    self.assertEqual(len(target_calls), 1)
                    self.assertEqual(len(app._write_notify_sent_ts), 0)
                    self.assertEqual(len(pump_writes), 0)

                    # 5 min later: still inside retry backoff -> no retry yet.
                    await app._update_heat_stop_watch(app.config_store.get(), _tel(dm=-459.0), _ev(), now_ts=t0 + 125 * 60.0)
                    self.assertEqual(len(created), 0)

                    # 10 min later: retries and succeeds once.
                    await app._update_heat_stop_watch(app.config_store.get(), _tel(dm=-459.0), _ev(), now_ts=t0 + 130 * 60.0)
                    self.assertEqual(len(created), 1)
                    self.assertEqual(created[0][2], NOTIFICATION_ID)
                    self.assertEqual(len(target_calls), 1)  # not duplicated

                    # Recovery dismisses notification and logs once.
                    await app._update_heat_stop_watch(app.config_store.get(), _tel(dm=-430.0, supply=27.0), _ev(), now_ts=t0 + 135 * 60.0)
                    self.assertEqual(dismissed, [NOTIFICATION_ID])

                    safety_logs = [
                        r for r in app.history_store.get_logs(limit=50)
                        if r["category"] == "safety" and ("inte v\u00e4rma" in r["msg_sv"] or "V\u00e4rmestopp \u00f6ver" in r["msg_sv"])
                    ]
                    self.assertEqual(len(safety_logs), 2)

        asyncio.run(_run())

    def test_offset_s1_unchanged_and_zero_writes_with_active_alert(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                app = self._make_app(tmp, op_mode="active")
                ev_before = {"combined": {"offset_s1": 1.5, "heating_stopped": False}}
                await app._update_heat_stop_watch(app.config_store.get(), _tel(), ev_before, now_ts=100.0)
                self.assertEqual(ev_before["combined"]["offset_s1"], 1.5)
                for m in range(1, 121):
                    await app._update_heat_stop_watch(
                        app.config_store.get(),
                        _tel(dm=-459.0, supply=20.9 - m * 0.01, bt7=30.0 - m * 0.02),
                        ev_before,
                        now_ts=100.0 + m * 60.0,
                    )
                self.assertTrue(app.heat_stop_watch.active)
                self.assertEqual(ev_before["combined"]["offset_s1"], 1.5)

        asyncio.run(_run())

    def test_ha_telemetry_raw_compressor_state_running(self) -> None:
        async def _run() -> None:
            ha = HomeAssistantClient()
            ha.token = "dummy-token"
            ha.base_url = "http://127.0.0.1:8123/api"
            ha.mode = "ha_token"
            cfg = {
                "pump_profile": {"model_id": "f1245", "pump_series": "f_series", "connection_type": "nibegw"},
                "entities": {"compressor_state": "sensor.compressor_state_ep14_43427"},
                "safety": {},
            }
            fake_obj = {
                "entity_id": "sensor.compressor_state_ep14_43427",
                "state": "20",
                "attributes": {"friendly_name": "Compressor state EP14"},
            }

            async def fake_fetch(eid: str):
                return (eid, fake_obj if eid == fake_obj["entity_id"] else None, None)

            with patch.object(ha, "_fetch_single_entity", side_effect=fake_fetch):
                tel, _ = await ha.read_telemetry(cfg)
            self.assertIs(tel["compressor_state_running"], False)

            cfg_unmapped = {
                "pump_profile": {"model_id": "s1256", "pump_series": "s_series", "connection_type": "modbus_tcp"},
                "entities": {},
                "safety": {},
            }
            with patch.object(ha, "_fetch_single_entity", side_effect=fake_fetch):
                tel_u, _ = await ha.read_telemetry(cfg_unmapped)
            self.assertIsNone(tel_u["compressor_state_running"])

        asyncio.run(_run())


class TestHonestReadOnlyHotWaterText(unittest.TestCase):
    def test_can_control_hotwater_matrix(self) -> None:
        # S1256 Modbus TCP (beta off & on) -> False even when HW entity is mapped
        for beta in (False, True):
            cfg_s = {
                "pump_profile": {
                    "model_id": "s1256",
                    "pump_series": "s_series",
                    "connection_type": "modbus_tcp",
                    "s_control_beta": beta,
                },
                "entities": {
                    "hotwater_demand_mode": "select.hot_water_mode_40057",
                    "hotwater_temp_lux": "number.more_hot_water_40698",
                },
            }
            self.assertFalse(can_control_hotwater(cfg_s))

        # myUplink (beta off & on) -> False
        for beta in (False, True):
            cfg_m = {
                "pump_profile": {
                    "model_id": "s735",
                    "pump_series": "s_series",
                    "connection_type": "myuplink",
                    "myuplink_control_beta": beta,
                },
                "entities": {"hotwater_demand_mode": "select.comfort_mode"},
            }
            self.assertFalse(can_control_hotwater(cfg_m))

        # F1245 / F750 NibeGW with mapped HW -> True
        for mid in ("f1245", "f750"):
            cfg_f = {
                "pump_profile": {"model_id": mid, "pump_series": "f_series", "connection_type": "nibegw"},
                "entities": {"hotwater_demand_mode": "select.hot_water_comfort_mode_47041"},
            }
            self.assertTrue(can_control_hotwater(cfg_f))

        # F1245 NibeGW with NO HW entities mapped -> False
        cfg_f_empty = {
            "pump_profile": {"model_id": "f1245", "pump_series": "f_series", "connection_type": "nibegw"},
            "entities": {},
        }
        self.assertFalse(can_control_hotwater(cfg_f_empty))

    def test_explain_cycle_s_and_myuplink_vs_f_series(self) -> None:
        base_ev = {
            "combined": {"offset_s1": 1.0, "base_offset_s1": 0.0},
            "hotwater": {
                "enabled": True,
                "demand_mode": "normal",
                "reason_sv": "VV-AI Komfortgolv aktivt (BT7 14.7\u00b0C \u2192 v\u00e4rmer till 46\u00b0C)",
                "reason_en": "VV-AI Comfort floor active (BT7 14.7\u00b0C \u2192 heating to 46\u00b0C)",
            },
        }
        tel = {"current_offset_s1": 0.0, "outdoor_temp": 4.6, "supply_temp_s1": 19.9, "degree_minutes": -459, "hotwater_top": 14.7}

        # S1256 / myUplink: controllable=False
        ev_s = {**base_ev, "hotwater": {**base_ev["hotwater"], "controllable": False}}
        sv_s, en_s = explain_cycle("active", tel, ev_s, [{"target": "number.40031"}])
        self.assertIn("Pumpen sköter varmvattnet själv. NibePilot kan inte styra det på den här anslutningen.", sv_s)
        self.assertIn("The pump handles hot water itself. NibePilot cannot control it on this connection.", en_s)
        self.assertNotIn("v\u00e4rmer till", sv_s)
        self.assertNotIn("heating to", en_s)
        self.assertNotIn("VV-AI", sv_s)
        self.assertIn("Varmvatten 14,7 \u00b0C.", sv_s)

        # F1245 / F750 NibeGW: controllable=True -> B4 plain-language text for ai_floor
        ev_f = {
            **base_ev,
            "hotwater": {
                **base_ev["hotwater"],
                "controllable": True,
                "reason_key": "ai_floor",
                "reason_args": {"min_temp_c": 42, "target_temp_c": 46},
            },
        }
        sv_f, en_f = explain_cycle("active", tel, ev_f, [{"target": "number.47011"}])
        self.assertIn("Varmvatten 14,7 \u00b0C. Det var under 42 \u00b0C, s\u00e5 det ska laddas till 46 \u00b0C oavsett plan.", sv_f)
        self.assertIn("Hot water 14.7 \u00b0C. It was below 42 \u00b0C, so it will be charged to 46 \u00b0C regardless of plan.", en_f)

    def test_frontend_hw_readonly_and_i18n_keys(self) -> None:
        i18n = (ROOT / "nibepilot/frontend/i18n.js").read_text(encoding="utf-8")
        app_js = (ROOT / "nibepilot/frontend/app.js").read_text(encoding="utf-8")
        utils_js = (ROOT / "nibepilot/frontend/js/utils.js").read_text(encoding="utf-8")
        forms_js = (ROOT / "nibepilot/frontend/js/forms.js").read_text(encoding="utf-8")
        sch_js = (ROOT / "nibepilot/frontend/js/schematic.js").read_text(encoding="utf-8")

        for key in ("lbl_heat_stop_alert_en", "desc_heat_stop_alert", "hw_controlled_by_pump", "hw_readonly_sub", "hw_readonly_notice"):
            self.assertEqual(i18n.count(f"{key}:"), 2, f"{key} must exist in both SV and EN")
        self.assertIn("NP.isHwControllable", utils_js)
        self.assertIn("NP.isHwControllable", app_js)
        self.assertIn("NP.isHwControllable", sch_js)
        self.assertIn("safety.heat_stop_alert_enabled", forms_js)

    def test_window_anchor_with_jitter_and_30s_cadence(self) -> None:
        import random

        # 60s cadence with deterministic drift of 0.01, 0.3 and 2.0 s.
        for drift in (0.01, 0.3, 2.0):
            with self.subTest(drift=drift):
                rng = random.Random(42)
                w = HeatStopWatch()
                t = 10_000.0
                start_t = t
                triggered_at: Optional[float] = None
                for i in range(0, 125):
                    tel = _tel(dm=-459.0, supply=20.9 - i * 0.005, calc=30.0, bt7=30.0 - i * 0.02, cpr_hz=0.0)
                    r = w.observe(tel, _ev(), now_ts=t)
                    if t - start_t < WINDOW_SEC:
                        self.assertFalse(r["started"], f"Should not trigger before 120 min (elapsed={t - start_t:.2f}s)")
                    if r["started"] and triggered_at is None:
                        triggered_at = t - start_t
                        break
                    t += 60.0 + rng.uniform(-drift, drift)
                self.assertIsNotNone(triggered_at, f"Expected trigger with drift={drift}s")
                assert triggered_at is not None
                self.assertGreaterEqual(triggered_at, WINDOW_SEC)

        # 30s cadence: must NOT trigger at 119 min, MUST trigger at 120 min.
        w30 = HeatStopWatch()
        triggered_30: Optional[float] = None
        for step in range(0, 245):
            ts = 5000.0 + step * 30.0
            tel = _tel(dm=-459.0, supply=20.9 - step * 0.002, calc=30.0, bt7=30.0 - step * 0.01, cpr_hz=0.0)
            r = w30.observe(tel, _ev(), now_ts=ts)
            if step * 30.0 <= 119 * 60.0:
                self.assertFalse(r["started"])
            if r["started"] and triggered_30 is None:
                triggered_30 = step * 30.0
                break
        self.assertEqual(triggered_30, WINDOW_SEC)

    def test_unknown_compressor_3h_hw_charge_rising_bt7_no_alert(self) -> None:
        watch = HeatStopWatch()
        for m in range(0, 181):
            tel = _tel(
                dm=-300.0,  # flat GM
                supply=21.0 - m * 0.002,  # low heating supply
                calc=30.0,
                bt7=40.0 + (12.0 * m / 180.0),  # BT7 rises 40 -> 52 C (> 1 C)
                cpr_hz=None,
                cpr_state_run=None,
            )
            r = watch.observe(tel, _ev(), now_ts=m * 60.0)
            self.assertFalse(r["started"], f"Unexpected heat-stop alert during HW charge at min {m}")

    def test_update_heat_stop_watch_exception_never_blocks_control_cycle(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                app = NibePilotApp(data_dir=tmp)
                app.config_store.update(
                    {
                        "operation_mode": "active",
                        "pump_profile": {"model_id": "f1245", "pump_series": "f_series", "connection_type": "nibegw"},
                        "entities": {"curve_offset_s1": "number.offset_s1_47011"},
                        "safety": {"heat_stop_alert_enabled": True},
                    }
                )
                apply_called = {"count": 0}

                async def fake_apply(cfg: Dict[str, Any], ev: Dict[str, Any]) -> List[Dict[str, Any]]:
                    apply_called["count"] += 1
                    return []

                app.ha.apply_controls = fake_apply  # type: ignore[method-assign]
                with (
                    patch.object(app.heat_stop_watch, "observe", side_effect=RuntimeError("observe boom")),
                    patch("backend.main.SafetyValidator.validate_cycle_writes", return_value=(True, "", "", {})),
                ):
                    res = await app.run_cycle()
                self.assertIsInstance(res, dict)
                self.assertEqual(apply_called["count"], 1)

                # Also verify a log_decision error inside _update_heat_stop_watch is swallowed cleanly.
                with (
                    patch.object(
                        app.heat_stop_watch,
                        "observe",
                        return_value={
                            "active": True,
                            "started": True,
                            "recovered": False,
                            "dismiss": False,
                            "should_notify": False,
                            "title_sv": "t",
                            "title_en": "t",
                            "msg_sv": "m",
                            "msg_en": "m",
                        },
                    ),
                    patch.object(app.history_store, "log_decision", side_effect=RuntimeError("log boom")),
                ):
                    await app._update_heat_stop_watch(app.config_store.get(), _tel(), _ev(), now_ts=123.0)

        asyncio.run(_run())

    def test_startup_dismiss_once_after_restart(self) -> None:
        async def _run() -> None:
            # Path 1: measured GM > -200 right after startup -> dismiss ONCE, no recovery log row.
            with tempfile.TemporaryDirectory() as tmp:
                app = NibePilotApp(data_dir=tmp)
                dismissed: List[str] = []

                async def fake_dismiss(nid: str) -> bool:
                    dismissed.append(nid)
                    return True

                app.ha.dismiss_notification = fake_dismiss  # type: ignore[method-assign]
                await app._update_heat_stop_watch(app.config_store.get(), _tel(dm=-150.0, cpr_hz=0.0), _ev(), now_ts=100.0)
                await app._update_heat_stop_watch(app.config_store.get(), _tel(dm=-140.0, cpr_hz=0.0), _ev(), now_ts=160.0)
                self.assertEqual(dismissed, [NOTIFICATION_ID])
                rec_logs = [r for r in app.history_store.get_logs(limit=20) if "V\u00e4rmestopp \u00f6ver" in r["msg_sv"]]
                self.assertEqual(rec_logs, [])

            # Path 2: GM <= -200, compressor running continuously for 10 min -> dismiss ONCE at 10 min.
            with tempfile.TemporaryDirectory() as tmp:
                app = NibePilotApp(data_dir=tmp)
                dismissed = []

                async def fake_dismiss(nid: str) -> bool:
                    dismissed.append(nid)
                    return True

                app.ha.dismiss_notification = fake_dismiss  # type: ignore[method-assign]
                for m in range(0, 10):
                    await app._update_heat_stop_watch(app.config_store.get(), _tel(dm=-350.0, cpr_hz=45.0), _ev(), now_ts=1000.0 + m * 60.0)
                self.assertEqual(dismissed, [])
                await app._update_heat_stop_watch(app.config_store.get(), _tel(dm=-350.0, cpr_hz=45.0), _ev(), now_ts=1000.0 + 600.0)
                await app._update_heat_stop_watch(app.config_store.get(), _tel(dm=-350.0, cpr_hz=45.0), _ev(), now_ts=1000.0 + 660.0)
                self.assertEqual(dismissed, [NOTIFICATION_ID])

        asyncio.run(_run())

    def test_publish_status_sensors_and_controller_summary_s_myuplink_vs_f(self) -> None:
        from backend.engine.controller import ControlEngine

        async def _run() -> None:
            hw_reason_sv = "VV-AI Komfortgolv aktivt (BT7 14.7\u00b0C \u2192 v\u00e4rmer till 46\u00b0C)"
            hw_reason_en = "VV-AI Comfort floor active (BT7 14.7\u00b0C \u2192 heating to 46\u00b0C)"
            raw_ev = {
                "mode": "active",
                "combined": {"offset_s1": 1.0},
                "price": {},
                "indoor": {},
                "weather": {},
                "hotwater": {
                    "enabled": True,
                    "demand_mode": "normal",
                    "trigger_temp_lux": True,
                    "reason_sv": hw_reason_sv,
                    "reason_en": hw_reason_en,
                },
                "summary_sv": f"Elpris billigt \u2022 {hw_reason_sv}",
                "summary_en": f"Price cheap \u2022 {hw_reason_en}",
            }

            async def _capture(cfg: Dict[str, Any], ev: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
                ha = HomeAssistantClient()
                ha.token = "dummy"
                ha.base_url = "http://127.0.0.1:8123/api"
                posted: Dict[str, Dict[str, Any]] = {}

                async def fake_http(method: str, path: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
                    posted[path] = dict(payload or {})
                    return {}

                ha._http = fake_http  # type: ignore[method-assign]
                await ha.publish_status_sensors(cfg, ev)
                return posted

            # S1256 Modbus TCP beta & myUplink beta: pump_controlled + honest summary
            for prof in (
                {"model_id": "s1256", "pump_series": "s_series", "connection_type": "modbus_tcp", "s_control_beta": True},
                {"model_id": "s735", "pump_series": "s_series", "connection_type": "myuplink", "myuplink_control_beta": True},
            ):
                cfg = {
                    "pump_profile": prof,
                    "entities": {"hotwater_demand_mode": "select.hw_mode"},
                    "hotwater": {"enabled": True, "strategy": "vv_ai", "min_comfort_temp_c": 42.0},
                    "ha_publish": {"enabled": True, "entity_prefix": "nibepilot"},
                }
                posted = await _capture(cfg, raw_ev)
                hw_s = posted["/states/sensor.nibepilot_hotwater_mode"]
                st_s = posted["/states/sensor.nibepilot_status"]["attributes"]
                self.assertEqual(hw_s["state"], "pump_controlled")
                self.assertIs(hw_s["attributes"]["temp_lux"], False)
                self.assertIn("Varmvatten: styrs av pumpen", st_s["summary_sv"])
                self.assertIn("Hot water: controlled by the pump", st_s["summary_en"])
                self.assertNotIn("v\u00e4rmer till", st_s["summary_sv"])
                self.assertNotIn("heating to", st_s["summary_en"])
                self.assertNotIn("VV-AI", st_s["summary_sv"])

                # Also verify ControlEngine.evaluate directly
                with tempfile.TemporaryDirectory() as tmp:
                    eng = ControlEngine(data_dir=tmp, seed_demo=False)
                    ev_real = eng.evaluate(cfg, {"hotwater_top": 14.7, "outdoor_temp": 4.0, "degree_minutes": -100.0}, [], [])
                self.assertIs(ev_real["hotwater"]["controllable"], False)
                self.assertIn("Varmvatten: styrs av pumpen", ev_real["summary_sv"])
                self.assertIn("Hot water: controlled by the pump", ev_real["summary_en"])
                self.assertNotIn("v\u00e4rmer till", ev_real["summary_sv"])
                self.assertNotIn("heating to", ev_real["summary_en"])

            # F1245 & F750 NibeGW with mapped HW: unchanged!
            for mid in ("f1245", "f750"):
                cfg_f = {
                    "pump_profile": {"model_id": mid, "pump_series": "f_series", "connection_type": "nibegw"},
                    "entities": {"hotwater_demand_mode": "select.hot_water_comfort_mode_47041"},
                    "hotwater": {"enabled": True, "strategy": "vv_ai"},
                    "ha_publish": {"enabled": True, "entity_prefix": "nibepilot"},
                }
                posted_f = await _capture(cfg_f, raw_ev)
                hw_f = posted_f["/states/sensor.nibepilot_hotwater_mode"]
                st_f = posted_f["/states/sensor.nibepilot_status"]["attributes"]
                self.assertEqual(hw_f["state"], "normal")
                self.assertIs(hw_f["attributes"]["temp_lux"], True)
                self.assertEqual(st_f["summary_sv"], raw_ev["summary_sv"])
                self.assertEqual(st_f["summary_en"], raw_ev["summary_en"])

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
