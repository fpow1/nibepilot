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
