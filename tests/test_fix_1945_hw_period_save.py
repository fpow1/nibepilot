"""v1.9.45 (#69): keep hotwater_period (47134) mapped on NibeGW for all HW strategies.

In 1.9.43 the UI field became visible on NibeGW for every hot water strategy,
but entity_specs.py still gated hotwater_period behind hw_vv_ai and cleared it
on every save under price_levels (droidgren's F750, 22 Dec 2026).
"""

from __future__ import annotations

import asyncio
import copy
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import ConfigStore, DEFAULT_CONFIG  # noqa: E402
from backend.engine.controller import ControlEngine  # noqa: E402
from backend.entity_specs import (  # noqa: E402
    ENTITY_GATE_REQUIREMENTS,
    entity_key_active,
    gate_context_from_config,
)
from backend.ha_client import HomeAssistantClient  # noqa: E402
from backend.main import NibePilotApp, route_request  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
NOW = 1_797_930_000.0
BASE_HR = (int(NOW) // 3600) * 3600


def _base_cfg(connection: str = "nibegw", strategy: str = "price_levels") -> dict:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["location"]["time_zone"] = "Europe/Stockholm"
    if connection == "nibegw":
        cfg["pump_profile"].update({
            "model_id": "f750",
            "model_name": "Nibe F750",
            "pump_series": "f_series",
            "pump_type": "exhaust",
            "compressor_type": "inverter",
            "connection_type": "nibegw",
        })
    elif connection == "modbus_tcp":
        cfg["pump_profile"].update({
            "model_id": "s1255",
            "model_name": "Nibe S1255",
            "pump_series": "s_series",
            "pump_type": "ground",
            "compressor_type": "inverter",
            "connection_type": "modbus_tcp",
        })
    else:
        cfg["pump_profile"].update({
            "model_id": "f750",
            "model_name": "Nibe F750",
            "pump_series": "f_series",
            "pump_type": "exhaust",
            "compressor_type": "inverter",
            "connection_type": "myuplink",
        })
    cfg["hotwater"]["strategy"] = strategy
    return cfg


def _stub_live_providers(app: NibePilotApp) -> None:
    async def _empty(*args, **kwargs):
        return []

    app.price_provider.get_prices = _empty  # type: ignore[method-assign]
    app.weather_provider.get_forecast = _empty  # type: ignore[method-assign]


def _price_slots(current_expensive: bool) -> list:
    # 24h window with a clear peak when current_expensive is True, else normal.
    if current_expensive:
        prices = [3.5] * 4 + [1.2] * 12 + [1.5] * 8
    else:
        prices = [1.8] * 24
    return [
        {
            "start_ts": float(BASE_HR + h * 3600),
            "end_ts": float(BASE_HR + (h + 1) * 3600),
            "price": p,
        }
        for h, p in enumerate(prices)
    ]


class TestHwPeriodSave1945(unittest.TestCase):
    def test_price_levels_nibegw_survives_config_store_update_and_reload(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cs = ConfigStore(data_dir=tmpdir)
            patch = _base_cfg("nibegw", "price_levels")
            patch["entities"]["hotwater_period"] = "number.period_hw_47134"
            patch["entities"]["hw_stop_eco"] = "number.hw_stop_eco_47049"
            saved = cs.update(patch)
            self.assertEqual(saved["entities"]["hotwater_period"], "number.period_hw_47134")
            # hw_stop_* must stay VV-AI only
            self.assertEqual(saved["entities"]["hw_stop_eco"], "")

            reloaded = ConfigStore(data_dir=tmpdir)
            self.assertEqual(reloaded.get()["entities"]["hotwater_period"], "number.period_hw_47134")
            self.assertFalse(
                any("hotwater_period" in w for w in reloaded.load_warnings),
                f"Unexpected load warnings: {reloaded.load_warnings}",
            )

    def test_price_levels_nibegw_survives_post_api_config_and_reload(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                _stub_live_providers(app)
                patch = _base_cfg("nibegw", "price_levels")
                patch["entities"]["hotwater_period"] = "number.period_hw_47134"
                raw = await route_request(
                    app,
                    "POST",
                    "/api/config",
                    {},
                    json.dumps(patch).encode("utf-8"),
                )
                self.assertTrue(raw.startswith(b"HTTP/1.1 200"), raw[:200])
                body = json.loads(raw.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                self.assertEqual(body["config"]["entities"]["hotwater_period"], "number.period_hw_47134")

                reloaded = ConfigStore(data_dir=tmpdir)
                self.assertEqual(reloaded.get()["entities"]["hotwater_period"], "number.period_hw_47134")
                self.assertFalse(
                    any("hotwater_period" in w for w in reloaded.load_warnings),
                    f"Unexpected load warnings: {reloaded.load_warnings}",
                )

        asyncio.run(_run())

    def test_vv_ai_nibegw_keeps_hotwater_period_and_hw_stop_eco(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cs = ConfigStore(data_dir=tmpdir)
            patch = _base_cfg("nibegw", "vv_ai")
            patch["entities"]["hotwater_period"] = "number.period_hw_47134"
            patch["entities"]["hw_stop_eco"] = "number.hw_stop_eco_47049"
            saved = cs.update(patch)
            self.assertEqual(saved["entities"]["hotwater_period"], "number.period_hw_47134")
            self.assertEqual(saved["entities"]["hw_stop_eco"], "number.hw_stop_eco_47049")

            reloaded = ConfigStore(data_dir=tmpdir)
            self.assertEqual(reloaded.get()["entities"]["hotwater_period"], "number.period_hw_47134")
            self.assertEqual(reloaded.get()["entities"]["hw_stop_eco"], "number.hw_stop_eco_47049")
            self.assertFalse(any("hotwater_period" in w for w in reloaded.load_warnings))

    def test_myuplink_and_modbus_tcp_stay_gated_off(self) -> None:
        for conn in ("myuplink", "modbus_tcp"):
            for strategy in ("vv_ai", "price_levels"):
                cfg = _base_cfg(conn, strategy)
                ctx = gate_context_from_config(cfg)
                self.assertFalse(
                    entity_key_active("hotwater_period", ctx),
                    f"hotwater_period must stay off for {conn} + {strategy}",
                )
                with tempfile.TemporaryDirectory() as tmpdir:
                    cfg["entities"]["hotwater_period"] = "number.period_hw_47134"
                    Path(tmpdir, "config.json").write_text(json.dumps(cfg), encoding="utf-8")
                    reloaded = ConfigStore(data_dir=tmpdir)
                    self.assertEqual(reloaded.get()["entities"]["hotwater_period"], "")
                    self.assertTrue(
                        any("hotwater_period" in w and "kräver NibeGW" in w for w in reloaded.load_warnings),
                        f"Expected 'kräver NibeGW' warning for {conn}/{strategy}, got {reloaded.load_warnings}",
                    )

    def test_price_levels_stop_writes_zero_then_restores_period(self) -> None:
        async def _run() -> None:
            cfg = _base_cfg("nibegw", "price_levels")
            cfg["operation_mode"] = "active"
            cfg["price"]["enabled"] = True
            cfg["hotwater"].update({
                "enabled": True,
                "strategy": "price_levels",
                "hw_mode_very_expensive": "blocked",
                "hw_mode_expensive": "blocked",
                "hw_mode_normal": "normal",
                "min_comfort_temp_c": 42.0,
            })
            cfg["entities"].update({
                "hotwater_period": "number.period_hw_47134",
                "hotwater_demand_mode": "select.hw_mode_47041",
            })
            cfg["pump_backup_snapshot"] = {"hotwater_period": 30.0}

            engine = ControlEngine(seed_demo=False)
            ha = HomeAssistantClient()
            ha.base_url = "http://fake-ha/api"
            ha.token = "tok"
            ha.mode = "supervisor"
            calls = []

            async def fake_http(method, path, payload=None, timeout=8.0):
                calls.append(payload or {})
                return {}

            ha._http = fake_http  # type: ignore[method-assign]
            ha._last_states_cache["number.period_hw_47134"] = {
                "entity_id": "number.period_hw_47134",
                "state": "30",
                "attributes": {"min": 0, "max": 60, "step": 1},
            }
            ha._last_states_cache["select.hw_mode_47041"] = {
                "entity_id": "select.hw_mode_47041",
                "state": "NORMAL",
                "attributes": {"options": ["ECONOMY", "NORMAL", "LUXURY"]},
            }

            tel = {
                "hotwater_top": 52.0,
                "outdoor_temp": 4.0,
                "degree_minutes": -50.0,
                "alarm_active": False,
                "alarm_unknown": False,
            }
            # 1) Expensive slot -> Stop -> writes 47134 to 0.0
            ev_stop = engine.evaluate(cfg, tel, [], _price_slots(current_expensive=True), now_ts=float(BASE_HR + 600))
            self.assertTrue(ev_stop["hotwater"]["block_hw"], ev_stop["hotwater"])
            await ha.apply_controls(cfg, ev_stop)
            self.assertTrue(
                any(c.get("entity_id") == "number.period_hw_47134" and c.get("value") == 0.0 for c in calls),
                f"Expected write 47134=0.0, got {calls}",
            )

            # 2) Normal slot -> restores 47134 from snapshot (30.0)
            calls.clear()
            ha._last_states_cache["number.period_hw_47134"]["state"] = "0"
            ev_norm = engine.evaluate(cfg, tel, [], _price_slots(current_expensive=False), now_ts=float(BASE_HR + 4200))
            self.assertFalse(ev_norm["hotwater"]["block_hw"], ev_norm["hotwater"])
            await ha.apply_controls(cfg, ev_norm)
            self.assertTrue(
                any(c.get("entity_id") == "number.period_hw_47134" and c.get("value") == 30.0 for c in calls),
                f"Expected restore 47134=30.0, got {calls}",
            )

        asyncio.run(_run())

    def test_restart_with_period_zero_and_normal_price_restores_backup(self) -> None:
        async def _run() -> None:
            cfg = _base_cfg("nibegw", "price_levels")
            cfg["operation_mode"] = "active"
            cfg["price"]["enabled"] = True
            cfg["hotwater"].update({
                "enabled": True,
                "strategy": "price_levels",
                "hw_mode_very_expensive": "blocked",
                "hw_mode_expensive": "blocked",
                "hw_mode_normal": "normal",
                "min_comfort_temp_c": 42.0,
            })
            cfg["entities"].update({
                "hotwater_period": "number.period_hw_47134",
                "hotwater_demand_mode": "select.hw_mode_47041",
            })
            cfg["pump_backup_snapshot"] = {"hotwater_period": 30.0}

            engine = ControlEngine(seed_demo=False)
            ha = HomeAssistantClient()
            ha.base_url = "http://fake-ha/api"
            ha.token = "tok"
            ha.mode = "supervisor"
            calls = []

            async def fake_http(method, path, payload=None, timeout=8.0):
                calls.append(payload or {})
                return {}

            ha._http = fake_http  # type: ignore[method-assign]
            ha._last_states_cache["number.period_hw_47134"] = {
                "entity_id": "number.period_hw_47134",
                "state": "0",
                "attributes": {"min": 0, "max": 60, "step": 1},
            }
            ha._last_states_cache["select.hw_mode_47041"] = {
                "entity_id": "select.hw_mode_47041",
                "state": "ECONOMY",
                "attributes": {"options": ["ECONOMY", "NORMAL", "LUXURY"]},
            }

            tel = {
                "hotwater_top": 52.0,
                "outdoor_temp": 4.0,
                "degree_minutes": -50.0,
                "alarm_active": False,
                "alarm_unknown": False,
            }
            self.assertFalse(ha._hw_period_forced_off)
            ev_norm = engine.evaluate(cfg, tel, [], _price_slots(current_expensive=False), now_ts=float(BASE_HR + 4200))
            self.assertFalse(ev_norm["hotwater"]["block_hw"], ev_norm["hotwater"])
            await ha.apply_controls(cfg, ev_norm)
            self.assertTrue(
                any(c.get("entity_id") == "number.period_hw_47134" and c.get("value") == 30.0 for c in calls),
                f"Expected restore 47134=30.0 after restart, got {calls}",
            )

        asyncio.run(_run())

    def test_hw_disabled_during_stop_restores_period_only(self) -> None:
        async def _run() -> None:
            for forced_off in (False, True):
                cfg = _base_cfg("nibegw", "price_levels")
                cfg["operation_mode"] = "active"
                cfg["hotwater"]["enabled"] = False
                cfg["entities"].update({
                    "hotwater_period": "number.period_hw_47134",
                    "hotwater_demand_mode": "select.hw_mode_47041",
                    "hotwater_temp_lux": "select.hw_lux_48132",
                })
                cfg["pump_backup_snapshot"] = {"hotwater_period": 30.0}

                ha = HomeAssistantClient()
                ha.base_url = "http://fake-ha/api"
                ha.token = "tok"
                ha.mode = "supervisor"
                ha._hw_period_forced_off = forced_off
                calls = []

                async def fake_http(method, path, payload=None, timeout=8.0):
                    calls.append(payload or {})
                    return {}

                ha._http = fake_http  # type: ignore[method-assign]
                ha._last_states_cache["number.period_hw_47134"] = {
                    "entity_id": "number.period_hw_47134",
                    "state": "0",
                    "attributes": {"min": 0, "max": 60, "step": 1},
                }
                ha._last_states_cache["select.hw_mode_47041"] = {
                    "entity_id": "select.hw_mode_47041",
                    "state": "ECONOMY",
                    "attributes": {"options": ["ECONOMY", "NORMAL", "LUXURY"]},
                }
                ha._last_states_cache["select.hw_lux_48132"] = {
                    "entity_id": "select.hw_lux_48132",
                    "state": "ONE TIME INCREASE",
                    "attributes": {"options": ["OFF", "ONE TIME INCREASE"]},
                }

                ev = {"combined": {"auto_heating_enabled": False}, "hotwater": {"enabled": False, "demand_mode": "normal", "trigger_temp_lux": False}, "fan": {"enabled": False}}
                await ha.apply_controls(cfg, ev)
                self.assertEqual(
                    [(c.get("entity_id"), c.get("value")) for c in calls],
                    [("number.period_hw_47134", 30.0)],
                    f"Expected ONLY 47134=30.0 when HW disabled (forced_off={forced_off}), got {calls}",
                )
                self.assertFalse(ha._hw_period_forced_off)

        asyncio.run(_run())

    def test_restart_with_zero_or_missing_backup_does_not_write(self) -> None:
        async def _run() -> None:
            for snap in ({"hotwater_period": 0.0}, {}):
                cfg = _base_cfg("nibegw", "price_levels")
                cfg["operation_mode"] = "active"
                cfg["price"]["enabled"] = True
                cfg["hotwater"].update({
                    "enabled": True,
                    "strategy": "price_levels",
                    "hw_mode_very_expensive": "blocked",
                    "hw_mode_expensive": "blocked",
                    "hw_mode_normal": "normal",
                    "min_comfort_temp_c": 42.0,
                })
                cfg["entities"].update({
                    "hotwater_period": "number.period_hw_47134",
                    "hotwater_demand_mode": "select.hw_mode_47041",
                })
                cfg["pump_backup_snapshot"] = snap

                engine = ControlEngine(seed_demo=False)
                ha = HomeAssistantClient()
                ha.base_url = "http://fake-ha/api"
                ha.token = "tok"
                ha.mode = "supervisor"
                calls = []

                async def fake_http(method, path, payload=None, timeout=8.0):
                    calls.append(payload or {})
                    return {}

                ha._http = fake_http  # type: ignore[method-assign]
                ha._last_states_cache["number.period_hw_47134"] = {
                    "entity_id": "number.period_hw_47134",
                    "state": "0",
                    "attributes": {"min": 0, "max": 60, "step": 1},
                }
                ha._last_states_cache["select.hw_mode_47041"] = {
                    "entity_id": "select.hw_mode_47041",
                    "state": "NORMAL",
                    "attributes": {"options": ["ECONOMY", "NORMAL", "LUXURY"]},
                }

                tel = {
                    "hotwater_top": 52.0,
                    "outdoor_temp": 4.0,
                    "degree_minutes": -50.0,
                    "alarm_active": False,
                    "alarm_unknown": False,
                }
                self.assertFalse(ha._hw_period_forced_off)
                ev_norm = engine.evaluate(cfg, tel, [], _price_slots(current_expensive=False), now_ts=float(BASE_HR + 4200))
                self.assertFalse(ev_norm["hotwater"]["block_hw"], ev_norm["hotwater"])
                await ha.apply_controls(cfg, ev_norm)
                self.assertFalse(
                    any(c.get("entity_id") == "number.period_hw_47134" for c in calls),
                    f"Expected no write to 47134 for backup={snap}, got {calls}",
                )

        asyncio.run(_run())

    def test_ongoing_stop_stays_at_zero_after_restart(self) -> None:
        async def _run() -> None:
            cfg = _base_cfg("nibegw", "price_levels")
            cfg["operation_mode"] = "active"
            cfg["price"]["enabled"] = True
            cfg["hotwater"].update({
                "enabled": True,
                "strategy": "price_levels",
                "hw_mode_very_expensive": "blocked",
                "hw_mode_expensive": "blocked",
                "hw_mode_normal": "normal",
                "min_comfort_temp_c": 42.0,
            })
            cfg["entities"].update({
                "hotwater_period": "number.period_hw_47134",
                "hotwater_demand_mode": "select.hw_mode_47041",
            })
            cfg["pump_backup_snapshot"] = {"hotwater_period": 30.0}

            engine = ControlEngine(seed_demo=False)
            ha = HomeAssistantClient()
            ha.base_url = "http://fake-ha/api"
            ha.token = "tok"
            ha.mode = "supervisor"
            calls = []

            async def fake_http(method, path, payload=None, timeout=8.0):
                calls.append(payload or {})
                return {}

            ha._http = fake_http  # type: ignore[method-assign]
            ha._last_states_cache["number.period_hw_47134"] = {
                "entity_id": "number.period_hw_47134",
                "state": "0",
                "attributes": {"min": 0, "max": 60, "step": 1},
            }
            ha._last_states_cache["select.hw_mode_47041"] = {
                "entity_id": "select.hw_mode_47041",
                "state": "ECONOMY",
                "attributes": {"options": ["ECONOMY", "NORMAL", "LUXURY"]},
            }

            tel = {
                "hotwater_top": 52.0,
                "outdoor_temp": 4.0,
                "degree_minutes": -50.0,
                "alarm_active": False,
                "alarm_unknown": False,
            }
            self.assertFalse(ha._hw_period_forced_off)
            ev_stop = engine.evaluate(cfg, tel, [], _price_slots(current_expensive=True), now_ts=float(BASE_HR + 600))
            self.assertTrue(ev_stop["hotwater"]["block_hw"], ev_stop["hotwater"])
            await ha.apply_controls(cfg, ev_stop)
            self.assertFalse(
                any(c.get("entity_id") == "number.period_hw_47134" for c in calls),
                f"Expected ongoing Stop to stay at 0 without writes, got {calls}",
            )
            self.assertTrue(ha._hw_period_forced_off)

        asyncio.run(_run())

    def test_active_save_fills_missing_hw_period_backup_only_when_positive(self) -> None:
        async def _run() -> None:
            for state_val, expect_saved in (("30", True), ("0", False)):
                with tempfile.TemporaryDirectory() as tmpdir:
                    app = NibePilotApp(data_dir=tmpdir)
                    _stub_live_providers(app)
                    app.ha.base_url = "http://fake-ha/api"
                    app.ha.token = "tok"
                    app.ha.mode = "supervisor"

                    async def fake_fetch(eid: str, val: str = state_val):
                        if eid == "number.period_hw_47134":
                            return eid, {"entity_id": eid, "state": val, "attributes": {"min": 0, "max": 60}}, ""
                        return eid, None, "not found"

                    app.ha._fetch_single_entity = fake_fetch  # type: ignore[method-assign]
                    # Already in Active Control with a backup snapshot missing hotwater_period
                    init_cfg = _base_cfg("nibegw", "price_levels")
                    init_cfg["operation_mode"] = "active"
                    init_cfg["pump_backup_snapshot"] = {
                        "captured_at": "2026-12-20T00:00:00+00:00",
                        "source": "home_assistant",
                        "base_offset_s1": 1.0,
                    }
                    app.config_store.update(init_cfg)

                    patch = {
                        "entities": {
                            "hotwater_period": "number.period_hw_47134",
                        }
                    }
                    raw = await route_request(
                        app,
                        "POST",
                        "/api/config",
                        {},
                        json.dumps(patch).encode("utf-8"),
                    )
                    self.assertTrue(raw.startswith(b"HTTP/1.1 200"), raw[:200])
                    snap = app.config_store.get()["pump_backup_snapshot"]
                    self.assertEqual(snap.get("base_offset_s1"), 1.0)
                    if expect_saved:
                        self.assertEqual(snap.get("hotwater_period"), 30.0)
                    else:
                        self.assertNotIn("hotwater_period", snap)

        asyncio.run(_run())

    def test_backup_capture_and_merge_never_store_zero_hw_period(self) -> None:
        from backend.ha_common import merge_backup_snapshot

        async def _run() -> None:
            for state_val, expect_val in (("0", None), ("-5", None), ("30", 30.0)):
                cfg = _base_cfg("nibegw", "price_levels")
                cfg["entities"]["hotwater_period"] = "number.period_hw_47134"
                ha = HomeAssistantClient()
                ha.base_url = "http://fake-ha/api"
                ha.token = "tok"
                ha.mode = "supervisor"

                async def fake_fetch(eid: str, val: str = state_val):
                    if eid == "number.period_hw_47134":
                        return eid, {"entity_id": eid, "state": val}, ""
                    return eid, None, "missing"

                ha._fetch_single_entity = fake_fetch  # type: ignore[method-assign]
                snap = await ha.capture_pump_backup_snapshot(cfg)
                if expect_val is None:
                    self.assertNotIn("hotwater_period", snap, f"Should not store {state_val!r}: {snap}")
                else:
                    self.assertEqual(snap.get("hotwater_period"), expect_val)

            merged = merge_backup_snapshot(
                {"captured_at": "2026-12-20T00:00:00+00:00", "base_offset_s1": 1.0},
                {"hotwater_period": 0.0, "base_offset_s2": 2.0},
            )
            self.assertNotIn("hotwater_period", merged)
            self.assertEqual(merged.get("base_offset_s2"), 2.0)
            merged_ok = merge_backup_snapshot(merged, {"hotwater_period": 30.0})
            self.assertEqual(merged_ok.get("hotwater_period"), 30.0)

        asyncio.run(_run())

    def test_zero_period_outside_stop_without_backup_logs_warning_once(self) -> None:
        async def _run() -> None:
            cfg = _base_cfg("nibegw", "price_levels")
            cfg["operation_mode"] = "active"
            cfg["price"]["enabled"] = True
            cfg["hotwater"].update({
                "enabled": True,
                "strategy": "price_levels",
                "hw_mode_very_expensive": "blocked",
                "hw_mode_expensive": "blocked",
                "hw_mode_normal": "normal",
                "min_comfort_temp_c": 42.0,
            })
            cfg["entities"].update({
                "hotwater_period": "number.period_hw_47134",
                "hotwater_demand_mode": "select.hw_mode_47041",
            })
            cfg["pump_backup_snapshot"] = {"hotwater_period": 0.0}

            engine = ControlEngine(seed_demo=False)
            ha = HomeAssistantClient()
            ha.base_url = "http://fake-ha/api"
            ha.token = "tok"
            ha.mode = "supervisor"
            calls = []

            async def fake_http(method, path, payload=None, timeout=8.0):
                calls.append(payload or {})
                return {}

            ha._http = fake_http  # type: ignore[method-assign]
            ha._last_states_cache["number.period_hw_47134"] = {
                "entity_id": "number.period_hw_47134",
                "state": "0",
                "attributes": {"min": 0, "max": 60, "step": 1},
            }
            ha._last_states_cache["select.hw_mode_47041"] = {
                "entity_id": "select.hw_mode_47041",
                "state": "NORMAL",
                "attributes": {"options": ["ECONOMY", "NORMAL", "LUXURY"]},
            }
            tel = {
                "hotwater_top": 52.0,
                "outdoor_temp": 4.0,
                "degree_minutes": -50.0,
                "alarm_active": False,
                "alarm_unknown": False,
            }
            ev_norm = engine.evaluate(cfg, tel, [], _price_slots(current_expensive=False), now_ts=float(BASE_HR + 4200))
            self.assertFalse(ev_norm["hotwater"]["block_hw"])
            with self.assertLogs("nibepilot.ha", level="WARNING") as cm:
                await ha.apply_controls(cfg, ev_norm)
                await ha.apply_controls(cfg, ev_norm)
            hits = [m for m in cm.output if "47134" in m and "backup" in m]
            self.assertEqual(len(hits), 1, f"Expected exactly 1 warning, got {cm.output}")
            self.assertIn("minimerat", hits[0])
            self.assertIn("Period varmvatten", hits[0])
            self.assertIn("minimised", hits[0])
            self.assertIn("Hot water period", hits[0])
            self.assertFalse(
                any(c.get("entity_id") == "number.period_hw_47134" for c in calls),
                f"Expected no write to 47134, got {calls}",
            )

        asyncio.run(_run())

    def test_active_save_full_chain_same_restart_and_shutdown_restore(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                _stub_live_providers(app)
                app.ha.base_url = "http://fake-ha/api"
                app.ha.token = "tok"
                app.ha.mode = "supervisor"
                state_map = {"number.period_hw_47134": "30"}
                calls = []

                async def fake_fetch(eid: str):
                    if eid in state_map:
                        return eid, {"entity_id": eid, "state": state_map[eid], "attributes": {"min": 0, "max": 60, "step": 1}}, ""
                    return eid, None, "not found"

                async def fake_http(method, path, payload=None, timeout=8.0):
                    calls.append(payload or {})
                    return {}

                app.ha._fetch_single_entity = fake_fetch  # type: ignore[method-assign]
                app.ha._http = fake_http  # type: ignore[method-assign]
                app.ha._last_states_cache["number.period_hw_47134"] = {
                    "entity_id": "number.period_hw_47134",
                    "state": "30",
                    "attributes": {"min": 0, "max": 60, "step": 1},
                }
                app.ha._last_states_cache["select.hw_mode_47041"] = {
                    "entity_id": "select.hw_mode_47041",
                    "state": "NORMAL",
                    "attributes": {"options": ["ECONOMY", "NORMAL", "LUXURY"]},
                }

                init_cfg = _base_cfg("nibegw", "price_levels")
                init_cfg["operation_mode"] = "active"
                init_cfg["price"]["enabled"] = True
                init_cfg["hotwater"].update({
                    "enabled": True,
                    "strategy": "price_levels",
                    "hw_mode_very_expensive": "blocked",
                    "hw_mode_expensive": "blocked",
                    "hw_mode_normal": "normal",
                    "min_comfort_temp_c": 42.0,
                })
                init_cfg["entities"]["hotwater_demand_mode"] = "select.hw_mode_47041"
                init_cfg["pump_backup_snapshot"] = {
                    "captured_at": "2026-12-20T00:00:00+00:00",
                    "source": "home_assistant",
                    "base_offset_s1": 1.0,
                    "hotwater_demand_mode": "NORMAL",
                }
                app.config_store.update(init_cfg)

                # Save mapping while pump is at 0 -> must NOT save 0; then save at 30 -> fills 30.0
                state_map["number.period_hw_47134"] = "0"
                raw0 = await route_request(app, "POST", "/api/config", {}, json.dumps({"entities": {"hotwater_period": "number.period_hw_47134"}}).encode("utf-8"))
                self.assertTrue(raw0.startswith(b"HTTP/1.1 200"), raw0[:200])
                snap0 = app.config_store.get()["pump_backup_snapshot"]
                self.assertNotIn("hotwater_period", snap0)
                self.assertEqual(snap0.get("base_offset_s1"), 1.0)

                state_map["number.period_hw_47134"] = "30"
                raw30 = await route_request(app, "POST", "/api/config", {}, json.dumps({"entities": {"hotwater_period": "number.period_hw_47134"}}).encode("utf-8"))
                self.assertTrue(raw30.startswith(b"HTTP/1.1 200"), raw30[:200])
                cfg = app.config_store.get()
                self.assertEqual(cfg["pump_backup_snapshot"].get("hotwater_period"), 30.0)
                self.assertEqual(cfg["pump_backup_snapshot"].get("base_offset_s1"), 1.0)
                self.assertEqual(cfg["pump_backup_snapshot"].get("hotwater_demand_mode"), "NORMAL")

                # Stop writes 0.0, then normal price restores 30.0 in the SAME process.
                # Reset cache/pending_verify/backoff so POST /api/config's own cycle
                # cannot suppress or replay the Stop write step.
                app.ha.clear_write_backoff()
                app.ha._pending_verify.clear()
                app.ha.retry_only_eids = None
                app.ha._last_states_cache["number.period_hw_47134"] = {
                    "entity_id": "number.period_hw_47134",
                    "state": "30",
                    "attributes": {"min": 0, "max": 60, "step": 1},
                }
                tel = {"hotwater_top": 52.0, "outdoor_temp": 4.0, "degree_minutes": -50.0, "alarm_active": False, "alarm_unknown": False}
                engine = ControlEngine(seed_demo=False)
                ev_stop = engine.evaluate(cfg, tel, [], _price_slots(current_expensive=True), now_ts=float(BASE_HR + 600))
                self.assertTrue(ev_stop["hotwater"]["block_hw"])
                calls.clear()
                await app.ha.apply_controls(cfg, ev_stop)
                self.assertTrue(
                    any(c.get("entity_id") == "number.period_hw_47134" and c.get("value") == 0.0 for c in calls),
                    f"Expected Stop write 47134=0.0, got {calls} (last_cache={app.ha._last_states_cache.get('number.period_hw_47134')})",
                )

                calls.clear()
                app.ha._last_states_cache["number.period_hw_47134"]["state"] = "0"
                ev_norm = engine.evaluate(cfg, tel, [], _price_slots(current_expensive=False), now_ts=float(BASE_HR + 4200))
                await app.ha.apply_controls(cfg, ev_norm)
                self.assertTrue(any(c.get("entity_id") == "number.period_hw_47134" and c.get("value") == 30.0 for c in calls))

                # NEW process (flag lost) with pump still at 0 -> restores 30.0
                ha2 = HomeAssistantClient()
                ha2.base_url = "http://fake-ha/api"
                ha2.token = "tok"
                ha2.mode = "supervisor"
                calls2 = []

                async def fake_http2(method, path, payload=None, timeout=8.0):
                    calls2.append(payload or {})
                    return {}

                ha2._http = fake_http2  # type: ignore[method-assign]
                ha2._last_states_cache["number.period_hw_47134"] = {"entity_id": "number.period_hw_47134", "state": "0", "attributes": {"min": 0, "max": 60, "step": 1}}
                ha2._last_states_cache["select.hw_mode_47041"] = {"entity_id": "select.hw_mode_47041", "state": "ECONOMY", "attributes": {"options": ["ECONOMY", "NORMAL", "LUXURY"]}}
                self.assertFalse(ha2._hw_period_forced_off)
                await ha2.apply_controls(cfg, ev_norm)
                self.assertTrue(any(c.get("entity_id") == "number.period_hw_47134" and c.get("value") == 30.0 for c in calls2))

                # Shutdown restore (restore_safe_defaults) -> restores 30.0
                calls3 = []

                async def fake_http3(method, path, payload=None, timeout=8.0):
                    calls3.append(payload or {})
                    return {}

                ha3 = HomeAssistantClient()
                ha3.base_url = "http://fake-ha/api"
                ha3.token = "tok"
                ha3.mode = "supervisor"
                ha3._http = fake_http3  # type: ignore[method-assign]
                ha3._last_states_cache["number.period_hw_47134"] = {"entity_id": "number.period_hw_47134", "state": "0", "attributes": {"min": 0, "max": 60, "step": 1}}
                ha3._last_states_cache["select.hw_mode_47041"] = {"entity_id": "select.hw_mode_47041", "state": "ECONOMY", "attributes": {"options": ["ECONOMY", "NORMAL", "LUXURY"]}}
                await ha3.restore_safe_defaults(cfg, telemetry=tel)
                self.assertTrue(any(c.get("entity_id") == "number.period_hw_47134" and c.get("value") == 30.0 for c in calls3))

        asyncio.run(_run())

    def test_active_save_without_any_backup_skips_partial_and_logs(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                _stub_live_providers(app)
                app.ha.base_url = "http://fake-ha/api"
                app.ha.token = "tok"
                app.ha.mode = "supervisor"

                async def fake_fetch(eid: str):
                    return eid, {"entity_id": eid, "state": "30"}, ""

                app.ha._fetch_single_entity = fake_fetch  # type: ignore[method-assign]
                init_cfg = _base_cfg("nibegw", "price_levels")
                init_cfg["operation_mode"] = "active"
                init_cfg["pump_backup_snapshot"] = {}
                app.config_store.update(init_cfg)

                with self.assertLogs("nibepilot", level="WARNING") as cm:
                    raw = await route_request(app, "POST", "/api/config", {}, json.dumps({"entities": {"hotwater_period": "number.period_hw_47134"}}).encode("utf-8"))
                self.assertTrue(raw.startswith(b"HTTP/1.1 200"), raw[:200])
                self.assertEqual(app.config_store.get()["pump_backup_snapshot"], {})
                self.assertTrue(any("47134" in m and "backup" in m.lower() for m in cm.output), cm.output)

        asyncio.run(_run())

    def test_old_zero_in_backup_is_replaced_and_manual_capture_keeps_valid(self) -> None:
        from backend.ha_common import backup_snapshot_needs_fill, merge_backup_snapshot
        from backend.main import _capture_backup_if_needed

        async def _run() -> None:
            # 1) Old 0 counts as missing and is replaced by 30.0 in merge & _capture_backup_if_needed
            cfg = _base_cfg("nibegw", "price_levels")
            cfg["entities"]["hotwater_period"] = "number.period_hw_47134"
            old_snap = {"captured_at": "2026-12-20T00:00:00+00:00", "base_offset_s1": 1.0, "hotwater_period": 0.0}
            self.assertTrue(backup_snapshot_needs_fill(old_snap, cfg))
            replaced = merge_backup_snapshot(old_snap, {"hotwater_period": 30.0})
            self.assertEqual(replaced["hotwater_period"], 30.0)
            self.assertEqual(replaced["base_offset_s1"], 1.0)

            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                _stub_live_providers(app)
                app.ha.base_url = "http://fake-ha/api"
                app.ha.token = "tok"
                app.ha.mode = "supervisor"
                state_map = {"number.period_hw_47134": "30"}

                async def fake_fetch(eid: str):
                    if eid in state_map:
                        return eid, {"entity_id": eid, "state": state_map[eid]}, ""
                    return eid, None, "not found"

                app.ha._fetch_single_entity = fake_fetch  # type: ignore[method-assign]
                cfg["operation_mode"] = "active"
                cfg["pump_backup_snapshot"] = dict(old_snap)
                app.config_store.update(cfg)
                updated = await _capture_backup_if_needed(app, app.config_store.get())
                self.assertEqual(updated["pump_backup_snapshot"]["hotwater_period"], 30.0)

                # 2) Manual /api/backup/capture during Stop (pump at 0) keeps previous valid 30.0
                state_map["number.period_hw_47134"] = "0"
                raw = await route_request(app, "POST", "/api/backup/capture", {}, b"{}")
                self.assertTrue(raw.startswith(b"HTTP/1.1 200"), raw[:200])
                self.assertEqual(app.config_store.get()["pump_backup_snapshot"]["hotwater_period"], 30.0)

                # 3) POST /api/config under Active Control also replaces old 0 with 30.0
                cfg_zero = app.config_store.get()
                cfg_zero["pump_backup_snapshot"]["hotwater_period"] = 0.0
                app.config_store.update({"pump_backup_snapshot": cfg_zero["pump_backup_snapshot"]})
                state_map["number.period_hw_47134"] = "30"
                raw2 = await route_request(app, "POST", "/api/config", {}, json.dumps({"entities": {"hotwater_period": "number.period_hw_47134"}}).encode("utf-8"))
                self.assertTrue(raw2.startswith(b"HTTP/1.1 200"), raw2[:200])
                self.assertEqual(app.config_store.get()["pump_backup_snapshot"]["hotwater_period"], 30.0)

        asyncio.run(_run())

    def test_restore_safe_defaults_never_writes_zero_from_backup(self) -> None:
        async def _run() -> None:
            cfg = _base_cfg("nibegw", "price_levels")
            cfg["operation_mode"] = "active"
            cfg["entities"]["hotwater_period"] = "number.period_hw_47134"
            cfg["pump_backup_snapshot"] = {
                "captured_at": "2026-12-20T00:00:00+00:00",
                "base_offset_s1": 1.0,
                "hotwater_period": 0.0,
            }
            ha = HomeAssistantClient()
            ha.base_url = "http://fake-ha/api"
            ha.token = "tok"
            ha.mode = "supervisor"
            calls = []

            async def fake_http(method, path, payload=None, timeout=8.0):
                calls.append(payload or {})
                return {}

            ha._http = fake_http  # type: ignore[method-assign]
            ha._last_states_cache["number.period_hw_47134"] = {
                "entity_id": "number.period_hw_47134",
                "state": "30",
                "attributes": {"min": 0, "max": 60, "step": 1},
            }
            await ha.restore_safe_defaults(cfg, telemetry={"alarm_active": False, "alarm_unknown": False})
            self.assertFalse(
                any(c.get("entity_id") == "number.period_hw_47134" for c in calls),
                f"restore_safe_defaults must never write 0 from backup, got {calls}",
            )

        asyncio.run(_run())

    def test_restore_safe_defaults_restores_20_when_forced_off_and_backup_lacks_period(self) -> None:
        async def _run() -> None:
            for snap in (
                {"captured_at": "2026-12-20T00:00:00+00:00", "base_offset_s1": 1.0},
                {"captured_at": "2026-12-20T00:00:00+00:00", "base_offset_s1": 1.0, "hotwater_period": 0.0},
            ):
                cfg = _base_cfg("nibegw", "price_levels")
                cfg["operation_mode"] = "active"
                cfg["entities"]["hotwater_period"] = "number.period_hw_47134"
                cfg["pump_backup_snapshot"] = snap
                ha = HomeAssistantClient()
                ha.base_url = "http://fake-ha/api"
                ha.token = "tok"
                ha.mode = "supervisor"
                ha._hw_period_forced_off = True
                calls = []

                async def fake_http(method, path, payload=None, timeout=8.0):
                    calls.append(payload or {})
                    return {}

                ha._http = fake_http  # type: ignore[method-assign]
                ha._last_states_cache["number.period_hw_47134"] = {
                    "entity_id": "number.period_hw_47134",
                    "state": "0",
                    "attributes": {"min": 0, "max": 60, "step": 1},
                }
                await ha.restore_safe_defaults(cfg, telemetry={"alarm_active": False, "alarm_unknown": False})
                self.assertEqual(
                    [(c.get("entity_id"), c.get("value")) for c in calls],
                    [("number.period_hw_47134", 20.0)],
                    f"Expected restore_safe_defaults to restore 20.0 when forced_off=True and snap={snap}, got {calls}",
                )
                self.assertFalse(ha._hw_period_forced_off)

        asyncio.run(_run())

    def test_stop_without_saved_period_saves_30_before_zero_for_both_strategies(self) -> None:
        from backend.main import _ensure_hw_period_backup_before_stop

        async def _run() -> None:
            for strategy in ("price_levels", "vv_ai"):
                with tempfile.TemporaryDirectory() as tmpdir:
                    app = NibePilotApp(data_dir=tmpdir)
                    _stub_live_providers(app)
                    app.ha.base_url = "http://fake-ha/api"
                    app.ha.token = "tok"
                    app.ha.mode = "supervisor"
                    order = []

                    async def fake_fetch(eid: str):
                        if eid == "number.period_hw_47134":
                            return eid, {"entity_id": eid, "state": "30", "attributes": {"min": 0, "max": 60, "step": 1}}, ""
                        return eid, None, "missing"

                    async def fake_http(method, path, payload=None, timeout=8.0):
                        on_disk = json.loads(Path(tmpdir, "config.json").read_text(encoding="utf-8"))
                        order.append((payload.get("entity_id"), payload.get("value"), (on_disk.get("pump_backup_snapshot") or {}).get("hotwater_period")))
                        return {}

                    app.ha._fetch_single_entity = fake_fetch  # type: ignore[method-assign]
                    app.ha._http = fake_http  # type: ignore[method-assign]
                    app.ha._last_states_cache["number.period_hw_47134"] = {
                        "entity_id": "number.period_hw_47134",
                        "state": "30",
                        "attributes": {"min": 0, "max": 60, "step": 1},
                    }
                    app.ha._last_states_cache["select.hw_mode_47041"] = {
                        "entity_id": "select.hw_mode_47041",
                        "state": "NORMAL",
                        "attributes": {"options": ["ECONOMY", "NORMAL", "LUXURY"]},
                    }

                    cfg = _base_cfg("nibegw", strategy)
                    cfg["operation_mode"] = "active"
                    cfg["entities"].update({
                        "hotwater_period": "number.period_hw_47134",
                        "hotwater_demand_mode": "select.hw_mode_47041",
                    })
                    cfg["pump_backup_snapshot"] = {
                        "captured_at": "2026-12-20T00:00:00+00:00",
                        "base_offset_s1": 1.0,
                        "hotwater_demand_mode": "NORMAL",
                    }
                    app.config_store.update(cfg)
                    ev_stop = {"combined": {}, "hotwater": {"enabled": True, "strategy": strategy, "block_hw": True, "demand_mode": "blocked", "trigger_temp_lux": False}, "fan": {}}

                    # No save after upgrade: Stop reads 30, saves 30 to disk FIRST, THEN writes 0
                    updated_cfg = await _ensure_hw_period_backup_before_stop(app, app.config_store.get(), ev_stop)
                    self.assertEqual(updated_cfg["pump_backup_snapshot"]["hotwater_period"], 30.0)
                    await app.ha.apply_controls(updated_cfg, ev_stop)
                    self.assertIn(("number.period_hw_47134", 0.0, 30.0), order, f"{strategy}: {order}")

                    # Same process restore -> 30.0
                    app.ha._last_states_cache["number.period_hw_47134"]["state"] = "0"
                    app.ha._pending_verify.clear()
                    app.ha.clear_write_backoff()
                    ev_norm = {"combined": {}, "hotwater": {"enabled": True, "strategy": strategy, "block_hw": False, "demand_mode": "normal", "trigger_temp_lux": False}, "fan": {}}
                    order.clear()
                    await app.ha.apply_controls(updated_cfg, ev_norm)
                    if strategy == "price_levels":
                        self.assertTrue(any(e == "number.period_hw_47134" and v == 30.0 for e, v, _ in order), f"{strategy}: {order}")

                    # restore_safe_defaults -> 30.0
                    ha_rst = HomeAssistantClient()
                    ha_rst.base_url = "http://fake-ha/api"
                    ha_rst.token = "tok"
                    ha_rst.mode = "supervisor"
                    rst_calls = []

                    async def fake_rst_http(method, path, payload=None, timeout=8.0):
                        rst_calls.append((payload.get("entity_id"), payload.get("value")))
                        return {}

                    ha_rst._http = fake_rst_http  # type: ignore[method-assign]
                    ha_rst._last_states_cache["number.period_hw_47134"] = {"entity_id": "number.period_hw_47134", "state": "0", "attributes": {"min": 0, "max": 60, "step": 1}}
                    ha_rst._last_states_cache["select.hw_mode_47041"] = {"entity_id": "select.hw_mode_47041", "state": "ECONOMY", "attributes": {"options": ["ECONOMY", "NORMAL", "LUXURY"]}}
                    await ha_rst.restore_safe_defaults(updated_cfg, telemetry={"alarm_active": False, "alarm_unknown": False})
                    self.assertIn(("number.period_hw_47134", 30.0), rst_calls, f"{strategy}: {rst_calls}")

                    # New process (price_levels) with 47134=0 -> 30.0
                    if strategy == "price_levels":
                        ha_new = HomeAssistantClient()
                        ha_new.base_url = "http://fake-ha/api"
                        ha_new.token = "tok"
                        ha_new.mode = "supervisor"
                        new_calls = []

                        async def fake_new_http(method, path, payload=None, timeout=8.0):
                            new_calls.append((payload.get("entity_id"), payload.get("value")))
                            return {}

                        ha_new._http = fake_new_http  # type: ignore[method-assign]
                        ha_new._last_states_cache["number.period_hw_47134"] = {"entity_id": "number.period_hw_47134", "state": "0", "attributes": {"min": 0, "max": 60, "step": 1}}
                        ha_new._last_states_cache["select.hw_mode_47041"] = {"entity_id": "select.hw_mode_47041", "state": "ECONOMY", "attributes": {"options": ["ECONOMY", "NORMAL", "LUXURY"]}}
                        await ha_new.apply_controls(updated_cfg, ev_norm)
                        self.assertIn(("number.period_hw_47134", 30.0), new_calls)

        asyncio.run(_run())

    def test_stop_never_writes_zero_when_unreadable_or_zero_and_falls_back_to_economy(self) -> None:
        from backend.main import _ensure_hw_period_backup_before_stop

        async def _run() -> None:
            for strategy in ("price_levels", "vv_ai"):
                for pump_state in ("unavailable", "0"):
                    with tempfile.TemporaryDirectory() as tmpdir:
                        app = NibePilotApp(data_dir=tmpdir)
                        _stub_live_providers(app)
                        app.ha.base_url = "http://fake-ha/api"
                        app.ha.token = "tok"
                        app.ha.mode = "supervisor"
                        calls = []

                        async def fake_fetch(eid: str, st: str = pump_state):
                            if st == "unavailable":
                                return eid, None, "timeout"
                            return eid, {"entity_id": eid, "state": st}, ""

                        async def fake_http(method, path, payload=None, timeout=8.0):
                            calls.append(payload or {})
                            return {}

                        app.ha._fetch_single_entity = fake_fetch  # type: ignore[method-assign]
                        app.ha._http = fake_http  # type: ignore[method-assign]
                        app.ha._last_states_cache["number.period_hw_47134"] = {"entity_id": "number.period_hw_47134", "state": "30", "attributes": {"min": 0, "max": 60, "step": 1}}
                        app.ha._last_states_cache["select.hw_mode_47041"] = {"entity_id": "select.hw_mode_47041", "state": "NORMAL", "attributes": {"options": ["ECONOMY", "NORMAL", "LUXURY"]}}

                        cfg = _base_cfg("nibegw", strategy)
                        cfg["operation_mode"] = "active"
                        cfg["entities"].update({"hotwater_period": "number.period_hw_47134", "hotwater_demand_mode": "select.hw_mode_47041"})
                        cfg["pump_backup_snapshot"] = {}
                        app.config_store.update(cfg)
                        ev_stop = {"combined": {}, "hotwater": {"enabled": True, "strategy": strategy, "block_hw": True, "demand_mode": "blocked", "trigger_temp_lux": False}, "fan": {}}

                        with self.assertLogs("nibepilot.ha", level="WARNING") as cm:
                            updated_cfg = await _ensure_hw_period_backup_before_stop(app, app.config_store.get(), ev_stop)
                            await app.ha.apply_controls(updated_cfg, ev_stop)
                            # Second call in same stop episode must not re-log
                            await app.ha.apply_controls(updated_cfg, ev_stop)

                        self.assertFalse(any(c.get("entity_id") == "number.period_hw_47134" for c in calls), f"{strategy}/{pump_state}: {calls}")
                        self.assertTrue(any(c.get("entity_id") == "select.hw_mode_47041" and c.get("option") == "ECONOMY" for c in calls), f"{strategy}/{pump_state}: {calls}")
                        hits = [m for m in cm.output if "ursprungsvärde" in m and "47134" in m]
                        self.assertEqual(len(hits), 1, f"{strategy}/{pump_state}: {cm.output}")

        asyncio.run(_run())

    def test_partial_hw_period_backup_still_restores_all_other_pump_settings(self) -> None:
        from backend.ha_common import has_full_backup_snapshot
        from backend.main import _ensure_hw_period_backup_before_stop

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                _stub_live_providers(app)
                app.ha.base_url = "http://fake-ha/api"
                app.ha.token = "tok"
                app.ha.mode = "supervisor"

                async def fake_fetch(eid: str):
                    return eid, {"entity_id": eid, "state": "30"}, ""

                app.ha._fetch_single_entity = fake_fetch  # type: ignore[method-assign]
                cfg = _base_cfg("nibegw", "price_levels")
                cfg["operation_mode"] = "active"
                cfg["pump_settings"]["base_offset_s1"] = 2.0
                cfg["entities"].update({
                    "curve_offset_s1": "number.offset_s1_47011",
                    "hotwater_period": "number.period_hw_47134",
                    "hotwater_demand_mode": "select.hw_mode_47041",
                    "allow_heating_switch": "switch.allow_heating_47371",
                })
                cfg["pump_backup_snapshot"] = {}
                app.config_store.update(cfg)

                ev_stop = {"combined": {}, "hotwater": {"enabled": True, "strategy": "price_levels", "block_hw": True, "demand_mode": "blocked"}, "fan": {}}
                updated_cfg = await _ensure_hw_period_backup_before_stop(app, app.config_store.get(), ev_stop)
                snap = updated_cfg["pump_backup_snapshot"]
                self.assertEqual(snap.get("hotwater_period"), 30.0)
                self.assertTrue(snap.get("partial_hw_period_only"))
                self.assertFalse(has_full_backup_snapshot(snap))

                ha_rst = HomeAssistantClient()
                ha_rst.base_url = "http://fake-ha/api"
                ha_rst.token = "tok"
                ha_rst.mode = "supervisor"
                rst_calls = []

                async def fake_rst_http(method, path, payload=None, timeout=8.0):
                    rst_calls.append((payload.get("entity_id"), payload.get("value") if "value" in (payload or {}) else payload.get("option")))
                    return {}

                ha_rst._http = fake_rst_http  # type: ignore[method-assign]
                ha_rst._last_states_cache["number.offset_s1_47011"] = {"entity_id": "number.offset_s1_47011", "state": "0", "attributes": {"min": -10, "max": 10, "step": 1}}
                ha_rst._last_states_cache["number.period_hw_47134"] = {"entity_id": "number.period_hw_47134", "state": "0", "attributes": {"min": 0, "max": 60, "step": 1}}
                ha_rst._last_states_cache["select.hw_mode_47041"] = {"entity_id": "select.hw_mode_47041", "state": "ECONOMY", "attributes": {"options": ["ECONOMY", "NORMAL", "LUXURY"]}}
                ha_rst._last_states_cache["switch.allow_heating_47371"] = {"entity_id": "switch.allow_heating_47371", "state": "off"}

                await ha_rst.restore_safe_defaults(updated_cfg, telemetry={"alarm_active": False, "alarm_unknown": False})
                self.assertIn(("number.period_hw_47134", 30.0), rst_calls)
                self.assertIn(("number.offset_s1_47011", 2.0), rst_calls)
                self.assertIn(("select.hw_mode_47041", "NORMAL"), rst_calls)
                self.assertIn(("switch.allow_heating_47371", None), rst_calls)

        asyncio.run(_run())

    def test_partial_backup_upgraded_to_full_persists_across_disk_reload(self) -> None:
        from backend.ha_common import has_full_backup_snapshot
        from backend.main import _capture_backup_if_needed

        async def _run() -> None:
            for mode in ("auto", "manual"):
                with tempfile.TemporaryDirectory() as tmpdir:
                    app = NibePilotApp(data_dir=tmpdir)
                    _stub_live_providers(app)
                    app.ha.base_url = "http://fake-ha/api"
                    app.ha.token = "tok"
                    app.ha.mode = "supervisor"

                    async def fake_fetch(eid: str):
                        if eid == "number.offset_s1_47011":
                            return eid, {"entity_id": eid, "state": "1.0"}, ""
                        if eid == "number.period_hw_47134":
                            return eid, {"entity_id": eid, "state": "0"}, ""
                        return eid, None, "missing"

                    app.ha._fetch_single_entity = fake_fetch  # type: ignore[method-assign]
                    cfg = _base_cfg("nibegw", "price_levels")
                    cfg["operation_mode"] = "active"
                    cfg["entities"].update({
                        "curve_offset_s1": "number.offset_s1_47011",
                        "hotwater_period": "number.period_hw_47134",
                    })
                    cfg["pump_backup_snapshot"] = {
                        "hotwater_period": 30.0,
                        "partial_hw_period_only": True,
                    }
                    app.config_store.update(cfg)

                    if mode == "auto":
                        await _capture_backup_if_needed(app, app.config_store.get())
                    else:
                        raw = await route_request(app, "POST", "/api/backup/capture", {}, b"{}")
                        self.assertTrue(raw.startswith(b"HTTP/1.1 200"), raw[:200])

                    reloaded = ConfigStore(data_dir=tmpdir).get()["pump_backup_snapshot"]
                    self.assertTrue(has_full_backup_snapshot(reloaded), f"{mode}: {reloaded}")
                    self.assertIs(reloaded.get("partial_hw_period_only"), False, f"{mode}: {reloaded}")
                    self.assertEqual(reloaded.get("hotwater_period"), 30.0, f"{mode}: {reloaded}")
                    self.assertEqual(reloaded.get("base_offset_s1"), 1.0, f"{mode}: {reloaded}")

        asyncio.run(_run())

    def test_forms_js_visibility_matches_backend_gate(self) -> None:
        js = (ROOT / "nibepilot" / "frontend" / "js" / "forms.js").read_text(encoding="utf-8")
        line = next(x for x in js.splitlines() if '["hw", "hotwater_period"' in x)
        m = re.search(r",\s*([^,\]]+)\]\s*,?\s*$", line)
        self.assertIsNotNone(m, f"Could not parse visibility expression from: {line}")
        vis_expr = m.group(1).strip()

        def js_visible_unmapped(conn: str, strategy: str) -> bool:
            # Evaluate the unmapped condition strictly matching forms.js line
            if vis_expr == 'connType === "nibegw" || Boolean((c.entities && c.entities.hotwater_period || "").trim())':
                return conn == "nibegw"
            if 'hwStrategy === "vv_ai"' in vis_expr:
                return conn == "nibegw" and strategy == "vv_ai"
            raise AssertionError(f"Unexpected forms.js visibility expression: {vis_expr}")

        for conn in ("nibegw", "modbus_tcp", "myuplink"):
            for strategy in ("vv_ai", "price_levels"):
                ctx = gate_context_from_config(_base_cfg(conn, strategy))
                self.assertEqual(
                    js_visible_unmapped(conn, strategy),
                    entity_key_active("hotwater_period", ctx),
                    f"Mismatch between forms.js and entity_specs.py for {conn}/{strategy}",
                )

        self.assertEqual(ENTITY_GATE_REQUIREMENTS["hotwater_period"], "kräver NibeGW")
        self.assertIn('"kräver NibeGW": "requires NibeGW"', js)


if __name__ == "__main__":
    unittest.main()
