"""v1.9.60 Del C (HW Minimera / period 0) and Del D (#98 myUplink rolling 6 h cap)."""

from __future__ import annotations

import asyncio
import copy
import json
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import DEFAULT_CONFIG  # noqa: E402
from backend.engine.controller import ControlEngine  # noqa: E402
from backend.engine.status_text import build_status  # noqa: E402
from backend.entity_specs import (  # noqa: E402
    MYUPLINK_BETA_MAX_KELVIN_PER_DAY,
    MYUPLINK_BETA_MAX_KELVIN_PER_WINDOW,
    MYUPLINK_BETA_MAX_WRITES_PER_DAY,
    MYUPLINK_BETA_MAX_WRITES_PER_WINDOW,
    MYUPLINK_BETA_WINDOW_SEC,
)
from backend.ha_client import HomeAssistantClient  # noqa: E402
from backend.main import NibePilotApp  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def _mu_cfg(max_w: int = 48, max_k: float = 40.0) -> dict:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["operation_mode"] = "active"
    cfg["location"]["time_zone"] = "Europe/Stockholm"
    cfg["pump_profile"] = {
        "model_id": "s735",
        "pump_series": "s_series",
        "connection_type": "myuplink",
        "climate_systems": 1,
        "myuplink_control_beta": True,
    }
    cfg["safety"]["max_writes_per_entity_per_day"] = max_w
    cfg["safety"]["max_offset_kelvin_per_day"] = max_k
    cfg["entities"]["curve_offset_s1"] = "number.heating_offset_climate_system_1"
    return cfg


def _f_cfg() -> dict:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["operation_mode"] = "active"
    cfg["location"]["time_zone"] = "Europe/Stockholm"
    cfg["pump_profile"] = {
        "model_id": "f1245",
        "pump_series": "f_series",
        "connection_type": "nibegw",
        "climate_systems": 1,
    }
    cfg["entities"]["curve_offset_s1"] = "number.heat_offset_s1_47011"
    cfg["entities"]["hotwater_period"] = "number.period_hw_47134"
    cfg["entities"]["hotwater_demand_mode"] = "select.hw_mode_47041"
    cfg["pump_backup_snapshot"] = {"hotwater_period": 20.0}
    return cfg


def _s_beta_cfg() -> dict:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["operation_mode"] = "active"
    cfg["location"]["time_zone"] = "Europe/Stockholm"
    cfg["pump_profile"] = {
        "model_id": "s735",
        "pump_series": "s_series",
        "connection_type": "modbus_tcp",
        "climate_systems": 1,
        "s_control_beta": True,
    }
    cfg["safety"]["max_writes_per_entity_per_day"] = 60
    cfg["safety"]["max_offset_kelvin_per_day"] = 60.0
    cfg["entities"]["curve_offset_s1"] = "number.s735_offset_40031"
    return cfg


class TestHotwaterMinimise1960(unittest.TestCase):
    def test_1_labels_use_minimera_and_minimise(self) -> None:
        eng = ControlEngine()
        cfg = _f_cfg()
        cfg["hotwater"].update({"enabled": True, "strategy": "price_levels", "hw_mode_very_expensive": "blocked"})
        price_res = {"current_price": 3.0, "hw_level": "VERY_EXPENSIVE", "heat_level": "VERY_EXPENSIVE"}
        hw = eng._eval_hotwater(cfg, {"hotwater_top": 52.0}, price_res, {}, 1_797_900_000.0)
        self.assertEqual(hw["demand_mode"], "blocked")
        self.assertIn("Minimera", hw["reason_sv"])
        self.assertIn("Minimise", hw["reason_en"])
        self.assertNotIn("Stopp/Blockerad", hw["reason_sv"])

        # Away mode
        cfg["quick_modes"].update({"away_mode_enabled": True, "away_hw_mode": "blocked"})
        hw_away = eng._eval_hotwater(cfg, {"hotwater_top": 52.0}, price_res, {}, 1_797_900_000.0)
        self.assertIn("Minimera", hw_away["reason_sv"])
        self.assertIn("Minimise", hw_away["reason_en"])

        # Status text
        st = build_status(
            "active",
            {"hotwater_top": 52.0, "compressor_freq": 30.0, "priority_mode": "heating"},
            {"hotwater": {**hw, "controllable": True}, "combined": {}, "price": {}},
            {"can_write": True, "now_ts": 1_797_900_000.0},
        )
        self.assertIn("Minimera (period 0)", st["sv"]["hotwater"])
        self.assertIn("Minimise (period 0)", st["en"]["hotwater"])
        self.assertNotIn("pausad", st["sv"]["hotwater"].lower())
        self.assertNotIn("paused", st["en"]["hotwater"].lower())

        # i18n check
        i18n_js = (ROOT / "nibepilot" / "frontend" / "i18n.js").read_text(encoding="utf-8")
        self.assertIn('hw_mode_blocked: "Minimera (period 0)"', i18n_js)
        self.assertIn('hw_mode_blocked: "Minimise (period 0)"', i18n_js)
        self.assertNotIn("Stopp / Vila", i18n_js)
        self.assertNotIn("Stop / Rest", i18n_js)
        self.assertNotIn("Stopp/Blockerad", i18n_js)

        # HA sensor publishes "minimise" + labels
        async def _run() -> list:
            published = []
            ha = HomeAssistantClient()
            ha.base_url = "http://fake-ha/api"
            ha.token = "tok"
            ha.mode = "supervisor"

            async def fake_http(method, path, payload=None, timeout=8.0):
                published.append((method, path, payload))
                return {}

            ha._http = fake_http  # type: ignore[method-assign]
            await ha.publish_status_sensors(cfg, {"mode": "active", "hotwater": hw, "combined": {}, "price": {}})
            return published

        pub = asyncio.run(_run())
        hw_posts = [p for m, path, p in pub if path.endswith("_hotwater_mode")]
        self.assertEqual(len(hw_posts), 1)
        self.assertEqual(hw_posts[0]["state"], "minimise")
        self.assertEqual(hw_posts[0]["attributes"]["label_sv"], "Minimera (period 0)")
        self.assertEqual(hw_posts[0]["attributes"]["label_en"], "Minimise (period 0)")

    def test_2_charging_during_minimise_logged_once_per_episode(self) -> None:
        async def _run() -> None:
            now_iso = (datetime.now(timezone.utc) - timedelta(seconds=20)).isoformat()
            with tempfile.TemporaryDirectory() as d:
                cfg = _f_cfg()
                cfg["operation_mode"] = "simulation"
                cfg["hotwater"].update({"enabled": True, "strategy": "price_levels", "hw_mode_very_expensive": "blocked"})
                cfg["quick_modes"].update({"away_mode_enabled": True, "away_hw_mode": "blocked"})
                cfg["entities"].update({
                    "outdoor_temp": "sensor.bt1",
                    "hotwater_top": "sensor.bt7",
                    "hotwater_charging": "sensor.bt6",
                    "priority_mode": "sensor.prio",
                    "alarm_number": "sensor.alarm_45001",
                })
                Path(d, "config.json").write_text(json.dumps(cfg), encoding="utf-8")
                app = NibePilotApp(data_dir=d)

                def _tel(prio: str, bt6: float) -> dict:
                    return {
                        "outdoor_temp": 2.0,
                        "hotwater_top": 49.0,
                        "hotwater_charging": bt6,
                        "priority_mode": prio,
                        "alarm_active": False,
                        "last_updated": now_iso,
                    }

                tels = [
                    (_tel("hot_water", 43.2), {}),
                    (_tel("hot_water", 45.0), {}),
                    (_tel("heating", 50.0), {}),
                    (_tel("hot_water", 42.8), {}),
                ]
                with patch.object(app.ha, "read_telemetry", side_effect=tels):
                    for _ in range(4):
                        await app.run_cycle()
                logs = app.history_store.get_logs(limit=50)
                hits = [x for x in logs if "trots Minimera" in str(x.get("msg_sv") or "")]
                self.assertEqual(len(hits), 2)
                self.assertTrue(any("BT6 43.2 °C" in str(x.get("msg_sv")) for x in hits))
                self.assertTrue(any("BT6 42.8 °C" in str(x.get("msg_sv")) for x in hits))

        asyncio.run(_run())

    def test_3_no_new_pump_writes_under_minimise(self) -> None:
        async def _run() -> list:
            writes = []
            ha = HomeAssistantClient()
            ha.base_url = "http://fake-ha/api"
            ha.token = "tok"
            ha.mode = "supervisor"
            ha._last_states_cache["number.period_hw_47134"] = {
                "entity_id": "number.period_hw_47134",
                "state": "20",
                "attributes": {"min": 0, "max": 60, "step": 1},
            }

            async def fake_http(method, path, payload=None, timeout=8.0):
                if method == "POST":
                    writes.append((path, payload))
                return {}

            ha._http = fake_http  # type: ignore[method-assign]
            cfg = _f_cfg()
            ev = {
                "combined": {"auto_heating_enabled": False},
                "hotwater": {"enabled": True, "block_hw": True, "demand_mode": "blocked", "strategy": "price_levels"},
            }
            await ha.apply_controls(cfg, ev)
            return writes

        writes = asyncio.run(_run())
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0][1]["entity_id"], "number.period_hw_47134")
        self.assertEqual(writes[0][1]["value"], 0.0)


class TestMyUplinkRollingCap1960(unittest.TestCase):
    def test_constants(self) -> None:
        self.assertEqual(MYUPLINK_BETA_MAX_WRITES_PER_DAY, 24)
        self.assertEqual(MYUPLINK_BETA_MAX_KELVIN_PER_DAY, 20.0)
        self.assertEqual(MYUPLINK_BETA_WINDOW_SEC, 6 * 3600)
        self.assertEqual(MYUPLINK_BETA_MAX_WRITES_PER_WINDOW, 8)
        self.assertEqual(MYUPLINK_BETA_MAX_KELVIN_PER_WINDOW, 8.0)

    def test_1_eight_writes_in_6h_holds_curve_then_releases(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as d:
                ha = HomeAssistantClient()
                ha.set_state_dir(d)
                ha.base_url = "http://fake-ha/api"
                ha.token = "tok"
                ha.mode = "supervisor"
                cfg = _mu_cfg()
                eid = cfg["entities"]["curve_offset_s1"]
                ha._last_states_cache[eid] = {"entity_id": eid, "state": "2", "attributes": {"min": -10, "max": 10, "step": 1}}

                t0 = time.time() - 3600.0
                for i in range(8):
                    with patch("backend.ha_client.time.time", return_value=t0 + i * 60.0):
                        ha._record_daily_write(eid, "curve_offset_s1", 1.0, 2.0)

                writes = []

                async def fake_http(method, path, payload=None, timeout=8.0):
                    if method == "POST" and "/services/" in path:
                        writes.append((path, payload))
                    return {}

                ha._http = fake_http  # type: ignore[method-assign]
                ev = {"combined": {"auto_heating_enabled": True, "offset_s1": 3.0}, "hotwater": {"enabled": False}}
                with patch("backend.ha_client.time.time", return_value=t0 + 1800.0):
                    await ha.apply_controls(cfg, ev)

                # Must NOT fall back to base or write anything!
                self.assertEqual(writes, [])
                self.assertIsNone(ha.last_cap_fallback)
                self.assertEqual(ha.last_apply_curve_block_info["code"], "myuplink_window")
                self.assertIn("Nästa ändring tillåts kl", ha.last_apply_curve_block_sv)
                self.assertIn("Next change allowed at", ha.last_apply_curve_block_en)

                st = build_status(
                    "active",
                    {"current_offset_s1": 2.0, "compressor_freq": 30.0, "priority_mode": "heating"},
                    {"combined": {"auto_heating_enabled": True, "offset_s1": 3.0}, "hotwater": {"enabled": False}, "price": {}},
                    {"can_write": True, "block": ha.last_apply_curve_block_info},
                )
                self.assertIn("Nästa ändring tillåts kl", st["sv"]["why"])
                self.assertIn("Next change allowed at", st["en"]["why"])

                # After the first write is older than 6 h, the 9th write is allowed.
                with patch("backend.ha_client.time.time", return_value=t0 + MYUPLINK_BETA_WINDOW_SEC + 10.0):
                    self.assertIsNone(ha.myuplink_window_block_info(eid, "curve_offset_s1", 3.0, cfg))
                    self.assertIsNone(ha.daily_cap_block_reason(eid, "curve_offset_s1", 3.0, cfg))

        asyncio.run(_run())

    def test_2_daily_24_writes_triggers_fallback_with_reserve(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as d:
                ha = HomeAssistantClient()
                ha.set_state_dir(d)
                ha.base_url = "http://fake-ha/api"
                ha.token = "tok"
                ha.mode = "supervisor"
                cfg = _mu_cfg()
                eid = cfg["entities"]["curve_offset_s1"]
                ha._last_states_cache[eid] = {"entity_id": eid, "state": "2", "attributes": {"min": -10, "max": 10, "step": 1}}

                # 23 older writes (> 6 h ago) -> rolling 6 h window empty, daily reserve hit (24 - 1 = 23).
                now = time.time()
                ha._caps_today("Europe/Stockholm")["writes"][eid] = 23
                ha._caps_today("Europe/Stockholm")["window_writes"] = []
                self.assertIsNotNone(ha.daily_cap_only_block_reason(eid, "curve_offset_s1", 3.0, cfg))
                self.assertIsNone(ha.myuplink_window_block_info(eid, "curve_offset_s1", 3.0, cfg, now_ts=now))

                writes = []

                async def fake_http(method, path, payload=None, timeout=8.0):
                    if method == "POST" and "/services/number/" in path:
                        writes.append(payload)
                        ha._last_states_cache[eid]["state"] = str(payload["value"])
                    return {}

                ha._http = fake_http  # type: ignore[method-assign]
                ev = {"combined": {"auto_heating_enabled": True, "offset_s1": 3.0}, "hotwater": {"enabled": False}}
                await ha.apply_controls(cfg, ev)
                self.assertEqual(len(writes), 1)
                self.assertEqual(writes[0]["value"], 0.0)
                self.assertIsNotNone(ha.last_cap_fallback)
                self.assertEqual(ha.last_apply_curve_block_info["code"], "cap_base")

        asyncio.run(_run())

    def test_3_daily_20k_triggers_daily_cap(self) -> None:
        ha = HomeAssistantClient()
        cfg = _mu_cfg()
        eid = cfg["entities"]["curve_offset_s1"]
        ha._last_states_cache[eid] = {"entity_id": eid, "state": "1", "attributes": {"min": -10, "max": 10, "step": 1}}
        caps = ha._caps_today("Europe/Stockholm")
        caps["kelvin"] = 20.0
        self.assertIsNotNone(ha.daily_cap_only_block_reason(eid, "curve_offset_s1", 2.0, cfg))

    def test_4_restart_and_midnight_preserve_6h_window(self) -> None:
        from backend.tz_util import set_default_timezone
        set_default_timezone("Europe/Stockholm")
        with tempfile.TemporaryDirectory() as d:
            cfg = _mu_cfg()
            eid = cfg["entities"]["curve_offset_s1"]
            # 22:30 UTC = 23:30 CET (Dec 24), 23:30 UTC = 00:30 CET (Dec 25)
            day1 = datetime(2026, 12, 24, 22, 30, tzinfo=timezone.utc)
            day2 = datetime(2026, 12, 24, 23, 30, tzinfo=timezone.utc)
            ts1 = day1.timestamp()
            ts2 = day2.timestamp()

            with patch("backend.ha_client.time.time", return_value=ts1):
                ha1 = HomeAssistantClient()
                ha1.set_state_dir(d)
                ha1._last_states_cache[eid] = {"entity_id": eid, "state": "1", "attributes": {"min": -10, "max": 10, "step": 1}}
                for i in range(8):
                    with patch("backend.ha_client.time.time", return_value=ts1 - 600 + i * 30):
                        ha1._record_daily_write(eid, "curve_offset_s1", 0.0, 1.0)

            # New client after restart AND past midnight -> day resets, 6 h window stays!
            with patch("backend.ha_client.time.time", return_value=ts2):
                ha2 = HomeAssistantClient()
                ha2.set_state_dir(d)
                ha2._last_states_cache[eid] = {"entity_id": eid, "state": "1", "attributes": {"min": -10, "max": 10, "step": 1}}
                summary = ha2.daily_caps_summary()
                self.assertEqual(summary["writes"], {})
                self.assertEqual(summary["window_writes_6h"].get(eid), 8)
                self.assertEqual(summary["window_kelvin_6h"], 8.0)
                blk = ha2.myuplink_window_block_info(eid, "curve_offset_s1", 2.0, cfg, now_ts=ts2)
                self.assertIsNotNone(blk)
                self.assertIn("Nästa ändring tillåts kl", blk["reason_sv"])

    def test_5_user_lower_safety_cap_still_wins(self) -> None:
        ha = HomeAssistantClient()
        cfg = _mu_cfg(max_w=5, max_k=4.0)
        eid = cfg["entities"]["curve_offset_s1"]
        ha._last_states_cache[eid] = {"entity_id": eid, "state": "1", "attributes": {"min": -10, "max": 10, "step": 1}}
        for _ in range(5):
            ha._record_daily_write(eid, "curve_offset_s1", 0.0, 1.0)
        self.assertIsNotNone(ha.myuplink_window_block_info(eid, "curve_offset_s1", 2.0, cfg))

    def test_6_nibegw_and_s_beta_unaffected(self) -> None:
        ha = HomeAssistantClient()
        f_cfg = _f_cfg()
        f_eid = f_cfg["entities"]["curve_offset_s1"]
        ha._last_states_cache[f_eid] = {"entity_id": f_eid, "state": "0", "attributes": {"min": -10, "max": 10, "step": 1}}
        for _ in range(12):
            ha._record_daily_write(f_eid, "curve_offset_s1", 0.0, 1.0)
        self.assertIsNone(ha.myuplink_window_block_info(f_eid, "curve_offset_s1", 1.0, f_cfg))
        self.assertIsNone(ha.daily_cap_block_reason(f_eid, "curve_offset_s1", 1.0, f_cfg))

        ha_s = HomeAssistantClient()
        s_cfg = _s_beta_cfg()
        s_eid = s_cfg["entities"]["curve_offset_s1"]
        ha_s._last_states_cache[s_eid] = {"entity_id": s_eid, "state": "0", "attributes": {"min": -10, "max": 10, "step": 1}}
        for _ in range(12):
            ha_s._record_daily_write(s_eid, "curve_offset_s1", 0.0, 1.0)
        self.assertIsNone(ha_s.myuplink_window_block_info(s_eid, "curve_offset_s1", 1.0, s_cfg))
        self.assertIsNone(ha_s.daily_cap_block_reason(s_eid, "curve_offset_s1", 1.0, s_cfg))


if __name__ == "__main__":
    unittest.main()
