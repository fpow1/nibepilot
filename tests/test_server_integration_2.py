"""NibePilot server integration tests, part 2 of 4 (split from test_nibepilot.py in v1.9.22)."""

from __future__ import annotations

import asyncio
import copy
import json
import sys
import tempfile
import unittest
from typing import Any
from pathlib import Path

PROJECT_APP_DIR = Path(__file__).resolve().parent.parent / "nibepilot"
sys.path.insert(0, str(PROJECT_APP_DIR))

from backend.config_store import DEFAULT_CONFIG, ConfigStore  # noqa: E402
from backend.engine.controller import ControlEngine  # noqa: E402
from backend.engine.vv_ai import VvAiEngine, week_hour_index  # noqa: E402
from backend.ha_client import HomeAssistantClient, nibe_write_context  # noqa: E402
from backend.history_store import HistoryStore  # noqa: E402
from backend.engine.safety_validator import SafetyValidator  # noqa: E402
from backend.main import (  # noqa: E402
    NibePilotApp,
    _read_http_request,
    route_request,
)
from backend.providers.price_provider import PriceProvider  # noqa: E402



class NibePilotServerIntegrationTests2(unittest.TestCase):
    def test_room_sensor_guard_ignores_temperature_sensors(self) -> None:
        from backend.ha_client import HomeAssistantClient

        async def _run() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://mock-ha"
            ha.token = "mock-token"

            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["entities"]["room_sensor_use_s1"] = "sensor.vardagsrum_temp"
            cfg["entities"]["room_sensor_factor_s1"] = "sensor.vardagsrum_temp"

            async def _fake_fetch(eid: str):
                if eid == "sensor.vardagsrum_temp":
                    return eid, {
                        "entity_id": eid,
                        "state": "21.09",
                        "attributes": {"device_class": "temperature", "unit_of_measurement": "°C"},
                    }, None
                return eid, None, "not_found"

            ha._fetch_single_entity = _fake_fetch  # type: ignore[method-assign]
            tel, _ = await ha.read_telemetry(cfg)
            self.assertIsNone(tel["room_sensor_use_s1"])
            self.assertIsNone(tel["room_sensor_factor_s1"])
            self.assertEqual(tel.get("_misconfigured_room_guard_entities"), ["sensor.vardagsrum_temp"])

            ev = ControlEngine(seed_demo=False).evaluate(cfg, tel, [], [], now_ts=1_768_400_000.0)
            self.assertEqual(ev["combined"]["curve_blocked_zones"], [])
            self.assertTrue(
                any(
                    a.get("level") == "warning" and "sensor.vardagsrum_temp" in a.get("sv", "")
                    for a in ev["diagnostics"]["alerts"]
                )
            )

        asyncio.run(_run())

    def test_timed_away_mode_smart_preheat_and_auto_end(self) -> None:
        import time
        from datetime import datetime
        from backend.main import NibePilotApp, route_request
        from backend.tz_util import get_tzinfo

        tz = get_tzinfo("Europe/Stockholm")
        t_base = 1_768_400_000.0  # 2026-01-14 ~12:33 UTC

        def _fmt_offset(hours_ahead: float) -> str:
            return datetime.fromtimestamp(t_base + hours_ahead * 3600.0, tz=tz).strftime("%Y-%m-%dT%H:%M")

        eng = ControlEngine(seed_demo=False)

        # 1. Indefinite away mode behaves exactly like before
        cfg_indef = copy.deepcopy(DEFAULT_CONFIG)
        cfg_indef["location"]["time_zone"] = "Europe/Stockholm"
        cfg_indef["indoor"]["enabled"] = True
        cfg_indef["indoor"]["target_s1"] = 21.0
        cfg_indef["indoor"]["away_drop_c"] = 2.5
        cfg_indef["quick_modes"]["away_mode_enabled"] = True
        cfg_indef["quick_modes"]["away_return_at"] = ""
        ev_indef = eng.evaluate(cfg_indef, {"outdoor_temp": 2.0, "indoor_temp_s1": 18.5}, [], [], now_ts=t_base)
        self.assertEqual(ev_indef["away"]["phase"], "away")
        self.assertTrue(ev_indef["away"]["effective_away_heating"])
        self.assertEqual(ev_indef["indoor"]["target_s1"], 18.5)

        # 2. Floor > combo > radiators preheat lead time, and cold weather increases lead time
        cfg_floor = copy.deepcopy(cfg_indef)
        cfg_floor["pump_profile"]["emitter_type"] = "floor"
        cfg_floor["quick_modes"]["away_return_at"] = _fmt_offset(48.0)
        cfg_combo = copy.deepcopy(cfg_floor)
        cfg_combo["pump_profile"]["emitter_type"] = "combo"
        cfg_rad = copy.deepcopy(cfg_floor)
        cfg_rad["pump_profile"]["emitter_type"] = "radiators"

        ev_floor_warm = eng.evaluate(cfg_floor, {"outdoor_temp": 8.0, "indoor_temp_s1": 19.0}, [], [], now_ts=t_base)
        ev_combo_warm = eng.evaluate(cfg_combo, {"outdoor_temp": 8.0, "indoor_temp_s1": 19.0}, [], [], now_ts=t_base)
        ev_rad_warm = eng.evaluate(cfg_rad, {"outdoor_temp": 8.0, "indoor_temp_s1": 19.0}, [], [], now_ts=t_base)
        ev_floor_cold = eng.evaluate(cfg_floor, {"outdoor_temp": -12.0, "indoor_temp_s1": 19.0}, [], [], now_ts=t_base)
        self.assertEqual(ev_floor_warm["away"]["phase"], "away")
        self.assertTrue(ev_floor_warm["away"]["effective_away_heating"])
        self.assertTrue(ev_floor_warm["away"]["effective_away_hw"])
        self.assertGreater(ev_floor_warm["away"]["required_preheat_hours"], ev_combo_warm["away"]["required_preheat_hours"])
        self.assertGreater(ev_combo_warm["away"]["required_preheat_hours"], ev_rad_warm["away"]["required_preheat_hours"])
        self.assertGreater(ev_floor_cold["away"]["required_preheat_hours"], ev_floor_warm["away"]["required_preheat_hours"])

        # 3. Inside heating preheat window (5h left for floor heating) -> heating target restored to 21.0, HW still away-capped
        cfg_floor["quick_modes"]["away_return_at"] = _fmt_offset(5.0)
        cfg_floor["hotwater"]["enabled"] = True
        cfg_floor["hotwater"]["strategy"] = "price_levels"
        cfg_floor["hotwater"]["hw_mode_normal"] = "normal"
        cfg_floor["quick_modes"]["away_hw_mode"] = "blocked"
        ev_pre_heat = eng.evaluate(
            cfg_floor,
            {"outdoor_temp": 0.0, "indoor_temp_s1": 19.0, "hotwater_top": 46.0},
            [],
            [],
            now_ts=t_base,
        )
        self.assertEqual(ev_pre_heat["away"]["phase"], "preheat")
        self.assertTrue(ev_pre_heat["away"]["preheat_heating"])
        self.assertFalse(ev_pre_heat["away"]["preheat_hw"])
        self.assertEqual(ev_pre_heat["indoor"]["target_s1"], 21.0)
        self.assertEqual(ev_pre_heat["hotwater"]["demand_mode"], "blocked")

        # 4. At 2h before return -> BOTH heating and hot water release away setback
        cfg_floor["quick_modes"]["away_return_at"] = _fmt_offset(2.0)
        ev_pre_both = eng.evaluate(
            cfg_floor,
            {"outdoor_temp": 0.0, "indoor_temp_s1": 20.0, "hotwater_top": 46.0},
            [],
            [],
            now_ts=t_base,
        )
        self.assertEqual(ev_pre_both["away"]["phase"], "preheat")
        self.assertTrue(ev_pre_both["away"]["preheat_heating"])
        self.assertTrue(ev_pre_both["away"]["preheat_hw"])
        self.assertFalse(ev_pre_both["away"]["effective_away_hw"])
        self.assertEqual(ev_pre_both["hotwater"]["demand_mode"], "normal")

        # 5. API validation + auto-end in run_cycle when return time has passed
        async def _run_api() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                raw_bad = await route_request(
                    app,
                    "POST",
                    "/api/quick_modes",
                    {},
                    json.dumps({"away_mode_enabled": True, "away_return_at": "not-a-date"}).encode("utf-8"),
                )
                self.assertIn(b"400 Bad Request", raw_bad.split(b"\r\n\r\n", 1)[0])

                future_str = datetime.fromtimestamp(time.time() + 72000.0, tz=tz).strftime("%Y-%m-%dT%H:%M")
                raw_ok = await route_request(
                    app,
                    "POST",
                    "/api/quick_modes",
                    {},
                    json.dumps({
                        "away_mode_enabled": True,
                        "away_return_at": future_str,
                        "away_preheat_enabled": True,
                    }).encode("utf-8"),
                )
                _, body_ok = raw_ok.split(b"\r\n\r\n", 1)
                ok_json = json.loads(body_ok.decode("utf-8"))
                self.assertTrue(ok_json["config"]["quick_modes"]["away_mode_enabled"])
                self.assertEqual(ok_json["config"]["quick_modes"]["away_return_at"], future_str)

                # Set return time in the past and run cycle -> automatically turns off away_mode_enabled and clears away_return_at
                past_str = datetime.fromtimestamp(time.time() - 3600.0, tz=tz).strftime("%Y-%m-%dT%H:%M")
                app.config_store.update({"quick_modes": {"away_mode_enabled": True, "away_return_at": past_str}})
                await app.run_cycle(force_write=False)
                after_qm = app.config_store.get()["quick_modes"]
                self.assertFalse(after_qm["away_mode_enabled"])
                self.assertEqual(after_qm["away_return_at"], "")

                # HA-driven away_mode_entity also auto-ends cleanly when scheduled return time passes
                sync_calls = []

                async def _fake_read_tel(_cfg):
                    return {"outdoor_temp": 2.0, "away_mode": True}, {}

                async def _spy_sync(_cfg, changed_qm, _tel=None):
                    sync_calls.append(dict(changed_qm))

                app.ha.read_telemetry = _fake_read_tel  # type: ignore[method-assign]
                app.ha.sync_quick_modes_to_ha = _spy_sync  # type: ignore[method-assign]
                app.config_store.update({
                    "entities": {"away_mode_entity": "input_boolean.bortalage"},
                    "quick_modes": {"away_mode_enabled": False, "away_return_at": past_str},
                })
                await app.run_cycle(force_write=False)
                after_ha_qm = app.config_store.get()["quick_modes"]
                self.assertEqual(after_ha_qm["away_return_at"], "")
                self.assertEqual(sync_calls, [{"away_mode_enabled": False}])

        asyncio.run(_run_api())

    def test_schedule_preserves_full_36h_with_15min_slots_and_1h_lookback(self) -> None:
        now_ts = 1_768_400_000.0
        # 40 hours of 15-min slots starting 2 hours before now_ts (160 slots total)
        slots_15m = [
            {
                "start_ts": (now_ts - 7200.0) + i * 900.0,
                "end_ts": (now_ts - 7200.0) + (i + 1) * 900.0,
                "price": 0.80 + 0.01 * (i % 8),
            }
            for i in range(160)
        ]
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["price"]["enabled"] = True
        ev = ControlEngine(seed_demo=False).evaluate(cfg, {"outdoor_temp": 1.0}, [], slots_15m, now_ts=now_ts)
        sched = ev["schedule"]
        self.assertGreaterEqual(len(sched), 146)
        self.assertLessEqual(float(sched[0]["ts"]), now_ts - 2700.0)
        self.assertGreaterEqual(float(sched[-1]["end_ts"]), now_ts + 35.5 * 3600.0)

    def test_advisor_meter_coverage_ignores_unmeasured_telemetry_span(self) -> None:
        import time
        from backend.engine.advisor import evaluate_advisor

        with tempfile.TemporaryDirectory() as tmpdir:
            hs = HistoryStore(data_dir=tmpdir)
            now = time.time()

            def _insert_rows(total_slots_30m: int, meter_slots_30m: int) -> None:
                with hs._conn_ctx() as conn:
                    conn.execute("DELETE FROM telemetry")
                    conn.execute("DELETE FROM daily_summary")
                    rows = []
                    for i in range(total_slots_30m):
                        has_meter = i >= (total_slots_30m - meter_slots_30m)
                        rows.append((
                            now - (total_slots_30m - 1 - i) * 1800.0,
                            2.0, 21.0, 35.0, 35.0, 29.0, 4.0, 1.0, None, None, 50.0, -100.0,
                            50.0, 0.0, 2.0 if has_meter else None, "heating", 0.0, 1.20, 0,
                        ))
                    conn.executemany(
                        """
                        INSERT INTO telemetry (
                            ts, outdoor_temp, indoor_temp_s1, supply_temp_s1, calc_supply_s1, return_temp,
                            brine_in, brine_out, brine_in_2, brine_out_2, hotwater_top, degree_minutes,
                            compressor_freq, heater_power, pump_power_kw, priority_mode, offset_s1, price, cpr_start
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        rows,
                    )

            # 1. 24h telemetry span with only ~2.5h (< 6h) of pump meter data -> falls back to "estimated", NOT "extrapolated" or "measured"
            _insert_rows(49, 6)  # 5*1800s + 60s ≈ 2.52h
            stats_sparse = hs.get_runtime_stats_24h()
            self.assertGreater(stats_sparse["total_hours_24h"], 23.0)
            self.assertLess(stats_sparse["pump_power_hours_24h"], 6.0)
            adv_sparse = evaluate_advisor(
                copy.deepcopy(DEFAULT_CONFIG),
                {"outdoor_temp": 2.0, "pump_power_kw": 2.0},
                {"price": {"current_price": 1.2, "avg_price": 1.2}},
                hs.get_history(hours=24),
                stats_sparse,
            )
            self.assertEqual(adv_sparse["energy"]["energy_source"], "estimated")

            # 2. 24h telemetry span with ~7.5h (6-18h) of pump meter at 2.0 kW -> "extrapolated" AND scales by 24/meter_h (~48 kWh)
            _insert_rows(49, 16)  # 15*1800 + 60 = 7.52h
            stats_partial = hs.get_runtime_stats_24h()
            self.assertGreaterEqual(stats_partial["pump_power_hours_24h"], 6.0)
            self.assertLess(stats_partial["pump_power_hours_24h"], 18.0)
            adv_partial = evaluate_advisor(
                copy.deepcopy(DEFAULT_CONFIG),
                {"outdoor_temp": 2.0, "pump_power_kw": 2.0},
                {"price": {"current_price": 1.2, "avg_price": 1.2}},
                hs.get_history(hours=24),
                stats_partial,
            )
            self.assertEqual(adv_partial["energy"]["energy_source"], "extrapolated")
            self.assertGreater(adv_partial["energy"]["kwh_24h"], 40.0)

    def test_set_number_clamps_range_snaps_step_and_skips_unavailable(self) -> None:
        async def _run() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://supervisor/core/api"
            ha.token = "fake_token"
            ha.mode = "supervisor"
            calls = []

            async def fake_http(method: str, path: str, payload=None):
                calls.append((method, path, payload))
                return {}

            ha._http = fake_http  # type: ignore[method-assign]
            ha._last_states_cache = {
                "number.offset_s1": {
                    "entity_id": "number.offset_s1",
                    "state": "0",
                    "attributes": {"min": -5, "max": 5, "step": 1},
                },
                "number.dead_ent": {
                    "entity_id": "number.dead_ent",
                    "state": "unavailable",
                    "attributes": {"min": -10, "max": 10, "step": 1},
                },
            }

            cfg_clamp = copy.deepcopy(DEFAULT_CONFIG)
            with nibe_write_context("curve_offset_s1", cfg_clamp):
                # v1.9.15: out of range is refused, never clamped to max=5
                pre_refuse = len(calls)
                changed = await ha._set_number_if_changed("number.offset_s1", 12.0)
                self.assertFalse(changed)
                self.assertEqual(len(calls), pre_refuse)

                # Snapped to step=1 (1.6 -> 2.0)
                changed = await ha._set_number_if_changed("number.offset_s1", 1.6)
                self.assertTrue(changed)
                self.assertEqual(calls[-1][2]["value"], 2.0)

                # Out-of-bounds value is refused without any HA call
                ha._last_states_cache["number.offset_s1"]["state"] = "5"
                pre_len = len(calls)
                changed = await ha._set_number_if_changed("number.offset_s1", 9.0)
                self.assertFalse(changed)
                self.assertEqual(len(calls), pre_len)

                # Unavailable entity skips without calling _http
                changed = await ha._set_number_if_changed("number.dead_ent", 3.0)
                self.assertFalse(changed)
                self.assertEqual(len(calls), pre_len)

        asyncio.run(_run())

    def test_apply_controls_isolates_http_500_with_backoff_and_recovery(self) -> None:
        import io
        import urllib.error
        from unittest import mock

        async def _run() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://supervisor/core/api"
            ha.token = "fake_token"
            ha.mode = "supervisor"

            # Verify _http_sync enriches HTTPError reason/msg with body detail
            raw_err = urllib.error.HTTPError(
                "http://supervisor/core/api/services/number/set_value",
                500,
                "Internal Server Error",
                {},
                io.BytesIO(b'{"message":"out of range"}'),
            )
            with mock.patch("urllib.request.urlopen", side_effect=raw_err):
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    ha._http_sync("POST", "/services/number/set_value", {"entity_id": "number.bad", "value": 9})
            self.assertEqual(ctx.exception.code, 500)
            self.assertIn("out of range", str(ctx.exception))

            calls = []

            async def fake_http(method: str, path: str, payload=None):
                calls.append((method, path, payload))
                eid = (payload or {}).get("entity_id", "")
                if eid == "number.offset_s1":
                    err = urllib.error.HTTPError(
                        path, 500, "Internal Server Error", {}, io.BytesIO(b"bad register write")
                    )
                    err.msg = "Internal Server Error (bad register write)"
                    raise err
                return {}

            ha._http = fake_http  # type: ignore[method-assign]
            ha._last_states_cache = {
                "number.offset_s1": {"entity_id": "number.offset_s1", "state": "0", "attributes": {}},
                "number.offset_s2": {"entity_id": "number.offset_s2", "state": "0", "attributes": {}},
            }

            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["operation_mode"] = "active"
            cfg["pump_profile"]["climate_systems"] = 2
            cfg["entities"]["curve_offset_s1"] = "number.offset_s1"
            cfg["entities"]["curve_offset_s2"] = "number.offset_s2"
            # v1.9.38: the write layer also enforces the per-write limit; this
            # test is about error isolation, so allow the 3 K jump.
            cfg["safety"]["max_offset_change_per_write"] = 4.0
            ev = {
                "combined": {
                    "auto_heating_enabled": True,
                    "offset_s1": 2.0,
                    "offset_s2": 3.0,
                    "allow_heating": True,
                },
                "hotwater": {"enabled": False},
                "fan": {"enabled": False},
                "rmu40": {"enabled": False},
            }

            # 1) First entity fails with HTTP 500 -> second entity STILL writes, and last_write_error captures entity + body
            actions = await ha.apply_controls(cfg, ev)
            self.assertEqual(actions, [{"target": "number.offset_s2", "value": "3.0"}])
            self.assertIsNotNone(ha.last_write_error)
            self.assertIn("number.offset_s1", ha.last_write_error or "")
            self.assertIn("bad register write", ha.last_write_error or "")

            # 2) Second call immediately skips failing entity due to backoff
            calls.clear()
            ha._last_states_cache["number.offset_s2"]["state"] = "1.0"
            # v1.9.38 (#60): a same-value rewrite is held while read-back is
            # pending; age that hold out so this step tests the backoff only.
            ha._pending_verify["number.offset_s2"]["sent_at"] -= ha.REWRITE_HOLD_SEC + 1
            actions2 = await ha.apply_controls(cfg, ev)
            self.assertEqual(actions2, [{"target": "number.offset_s2", "value": "3.0"}])
            self.assertFalse(any((c[2] or {}).get("entity_id") == "number.offset_s1" for c in calls))

            # 3) clear_write_backoff() allows retrying number.offset_s1 on next call
            ha.clear_write_backoff()
            self.assertIsNone(ha.last_write_error)
            calls.clear()
            await ha.apply_controls(cfg, ev)
            self.assertTrue(any((c[2] or {}).get("entity_id") == "number.offset_s1" for c in calls))

        asyncio.run(_run())

    def test_config_accepts_put_trailing_slash_chunked_and_ingress_base_href(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                await app.initialize()

                # 1. PUT /api/config and POST /api/config/ both update config (no 405!)
                res_put = await route_request(
                    app,
                    "PUT",
                    "/api/config",
                    {},
                    json.dumps({"location": {"price_area": "SE4"}}).encode("utf-8"),
                )
                self.assertTrue(res_put.startswith(b"HTTP/1.1 200 OK"))
                body_put = json.loads(res_put.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                self.assertEqual(body_put["config"]["location"]["price_area"], "SE4")

                res_post_slash = await route_request(
                    app,
                    "POST",
                    "/api/config/",
                    {},
                    json.dumps({"location": {"price_area": "SE2"}}).encode("utf-8"),
                )
                self.assertTrue(res_post_slash.startswith(b"HTTP/1.1 200 OK"))
                body_slash = json.loads(res_post_slash.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                self.assertEqual(body_slash["config"]["location"]["price_area"], "SE2")

                # 2. _read_http_request decodes Transfer-Encoding: chunked JSON body
                part1 = b'{"location":'
                part2 = b'{"price_area":"SE1"}}'
                chunked_raw = (
                    b"POST /api/config HTTP/1.1\r\n"
                    b"Host: localhost\r\n"
                    b"Transfer-Encoding: chunked\r\n\r\n"
                    + f"{len(part1):x}\r\n".encode("ascii")
                    + part1
                    + b"\r\n"
                    + f"{len(part2):x}\r\n".encode("ascii")
                    + part2
                    + b"\r\n0\r\n\r\n"
                )
                reader = asyncio.StreamReader()
                reader.feed_data(chunked_raw)
                reader.feed_eof()
                method, target, _, req_body = await _read_http_request(reader)  # type: ignore[misc]
                self.assertEqual(method, "POST")
                self.assertEqual(target, "/api/config")
                self.assertEqual(json.loads(req_body.decode("utf-8")), {"location": {"price_area": "SE1"}})

                # 3. route_request injects <base href="/api/hassio_ingress/abc123/" /> into index.html
                raw_html = await route_request(
                    app, "GET", "/index.html", {}, b"", ingress_prefix="/api/hassio_ingress/abc123"
                )
                self.assertIn(b'<base href="/api/hassio_ingress/abc123/" />', raw_html)

        asyncio.run(_run())

    def test_dual_pump_power_meters_sum_dedup_discovery_and_bt28_guard(self) -> None:
        from backend.ha_client import HomeAssistantClient

        async def _run() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://mock-ha"
            ha.token = "mock-token"

            entities = [
                {
                    "entity_id": "sensor.tibber_pulse_power",
                    "domain": "sensor",
                    "friendly_name": "Tibber Pulse Power",
                    "state": "3200",
                    "unit": "W",
                    "device_class": "power",
                    "attributes": {"friendly_name": "Tibber Pulse Power", "unit_of_measurement": "W", "device_class": "power"},
                },
                {
                    "entity_id": "sensor.shelly_3em_innedel_total_active_power",
                    "domain": "sensor",
                    "friendly_name": "Shelly 3EM Innedel Total Active Power",
                    "state": "1240",
                    "unit": "W",
                    "device_class": "power",
                    "attributes": {"friendly_name": "Shelly 3EM Innedel Total Active Power", "unit_of_measurement": "W", "device_class": "power"},
                },
                {
                    "entity_id": "sensor.shelly_3em_utedel_total_active_power",
                    "domain": "sensor",
                    "friendly_name": "Shelly 3EM Utedel Total Active Power",
                    "state": "0.86",
                    "unit": "kW",
                    "device_class": "power",
                    "attributes": {"friendly_name": "Shelly 3EM Utedel Total Active Power", "unit_of_measurement": "kW", "device_class": "power"},
                },
                {
                    "entity_id": "sensor.nibe_vvm_s325_outdoor_temperature_eb101_bt28",
                    "domain": "sensor",
                    "friendly_name": "Outdoor temperature (EB101-BT28)",
                    "state": "-3.5",
                    "unit": "°C",
                    "device_class": "temperature",
                    "attributes": {"friendly_name": "Outdoor temperature (EB101-BT28)", "unit_of_measurement": "°C", "device_class": "temperature"},
                },
                {
                    "entity_id": "sensor.nibe_vvm_s325_current_outdoor_temperature_bt1",
                    "domain": "sensor",
                    "friendly_name": "Current outdoor temperature (BT1)",
                    "state": "-4.1",
                    "unit": "°C",
                    "device_class": "temperature",
                    "attributes": {"friendly_name": "Current outdoor temperature (BT1)", "unit_of_measurement": "°C", "device_class": "temperature"},
                },
                {
                    "entity_id": "sensor.nibe_vvm_s325_all_sub_units_operating_prio",
                    "domain": "sensor",
                    "friendly_name": "All sub units operating prio",
                    "state": "heating",
                    "unit": "",
                    "device_class": "",
                    "attributes": {"friendly_name": "All sub units operating prio"},
                },
                {
                    "entity_id": "sensor.nibe_vvm_s325_operating_prio",
                    "domain": "sensor",
                    "friendly_name": "Operating prio",
                    "state": "heating",
                    "unit": "",
                    "device_class": "",
                    "attributes": {"friendly_name": "Operating prio"},
                },
                {
                    "entity_id": "sensor.nibe_vvm_s325_additional_heat_bt63",
                    "domain": "sensor",
                    "friendly_name": "Additional heat (BT63)",
                    "state": "32.5",
                    "unit": "",
                    "device_class": "",
                    "attributes": {"friendly_name": "Additional heat (BT63)"},
                },
            ]

            state_by_id = {e["entity_id"]: e for e in entities}

            async def _fake_list():
                return entities

            async def _fake_http(method: str, path: str, payload=None, timeout: float = 8.0):
                if path == "/states":
                    return [
                        {
                            "entity_id": e["entity_id"],
                            "state": e["state"],
                            "attributes": e["attributes"],
                        }
                        for e in entities
                    ]
                if path.startswith("/states/"):
                    eid = path.split("/states/", 1)[1]
                    st = state_by_id[eid]
                    return {
                        "entity_id": st["entity_id"],
                        "state": st["state"],
                        "attributes": st["attributes"],
                    }
                return {}

            ha._http = _fake_http  # type: ignore[method-assign]

            # 1. list_entities includes device_class
            listed = await ha.list_entities()
            by_eid = {item["entity_id"]: item for item in listed}
            self.assertEqual(by_eid["sensor.shelly_3em_innedel_total_active_power"].get("device_class"), "power")
            self.assertEqual(by_eid["sensor.nibe_vvm_s325_current_outdoor_temperature_bt1"].get("device_class"), "temperature")

            # 2. auto_discover finds both Shelly 3EM meters without colliding with house_power_sensor or each other,
            #    and picks BT1 over EB101-BT28
            disc = await ha.auto_discover(connection_type="myuplink", pump_series="s_series", model_id="s2125_vvm_s")
            matched = disc["matched_entities"]
            self.assertEqual(matched.get("house_power_sensor"), "sensor.tibber_pulse_power")
            self.assertEqual(matched.get("pump_power_sensor"), "sensor.shelly_3em_innedel_total_active_power")
            self.assertEqual(matched.get("pump_power_sensor_2"), "sensor.shelly_3em_utedel_total_active_power")
            self.assertNotEqual(matched.get("pump_power_sensor"), matched.get("pump_power_sensor_2"))
            self.assertEqual(matched.get("outdoor_temp"), "sensor.nibe_vvm_s325_current_outdoor_temperature_bt1")
            self.assertEqual(matched.get("priority_mode"), "sensor.nibe_vvm_s325_operating_prio")
            self.assertNotIn("heater_power", matched)

            # 3. Even if BT1 is missing, EB101-BT28 is excluded from outdoor_temp
            ha.list_entities = lambda: asyncio.sleep(  # type: ignore[method-assign,assignment]
                0, result=[e for e in entities if "bt1" not in e["entity_id"]]
            )
            disc_no_bt1 = await ha.auto_discover(connection_type="myuplink", pump_series="s_series", model_id="s2125_vvm_s")
            self.assertNotIn("outdoor_temp", disc_no_bt1["matched_entities"])

            # 4. read_telemetry sums pump_power_sensor (1240 W -> 1.24 kW) + pump_power_sensor_2 (0.86 kW) = 2.10 kW
            cfg_dual = {
                "entities": {
                    "house_power_sensor": "sensor.tibber_pulse_power",
                    "pump_power_sensor": "sensor.shelly_3em_innedel_total_active_power",
                    "pump_power_sensor_2": "sensor.shelly_3em_utedel_total_active_power",
                },
                "safety": {},
            }
            tel_dual, _ = await ha.read_telemetry(cfg_dual)
            self.assertEqual(tel_dual["pump_power_1_kw"], 1.24)
            self.assertEqual(tel_dual["pump_power_2_kw"], 0.86)
            self.assertEqual(tel_dual["pump_power_kw"], 2.1)

            # 5. Same entity mapped in both slots does NOT double-count
            cfg_dup = {
                "entities": {
                    "pump_power_sensor": "sensor.shelly_3em_innedel_total_active_power",
                    "pump_power_sensor_2": "sensor.shelly_3em_innedel_total_active_power",
                },
                "safety": {},
            }
            tel_dup, _ = await ha.read_telemetry(cfg_dup)
            self.assertEqual(tel_dup["pump_power_1_kw"], 1.24)
            self.assertIsNone(tel_dup["pump_power_2_kw"])
            self.assertEqual(tel_dup["pump_power_kw"], 1.24)

            # 6. Only pump_power_sensor_2 mapped still populates pump_power_kw
            cfg_only2 = {
                "entities": {
                    "pump_power_sensor": "",
                    "pump_power_sensor_2": "sensor.shelly_3em_utedel_total_active_power",
                },
                "safety": {},
            }
            tel_only2, _ = await ha.read_telemetry(cfg_only2)
            self.assertIsNone(tel_only2["pump_power_1_kw"])
            self.assertEqual(tel_only2["pump_power_2_kw"], 0.86)
            self.assertEqual(tel_only2["pump_power_kw"], 0.86)

            # 6b. Partial outage when two pump meters are configured fails closed (pump_power_kw = None)
            state_by_id["sensor.shelly_3em_utedel_total_active_power"]["state"] = "unavailable"
            tel_partial, _ = await ha.read_telemetry(cfg_dual)
            self.assertEqual(tel_partial["pump_power_1_kw"], 1.24)
            self.assertIsNone(tel_partial["pump_power_2_kw"])
            self.assertIsNone(tel_partial["pump_power_kw"])
            state_by_id["sensor.shelly_3em_utedel_total_active_power"]["state"] = "0.86"

            # 7. Single Shelly Pro 3EM with per-phase/apparent/reactive entities + unrelated garage meter
            #    must ONLY match total_active_power for pump_power_sensor and leave pump_power_sensor_2 empty
            single_shelly_entities = [
                {"entity_id": "sensor.shelly_3em_nibe_a_active_power", "domain": "sensor", "friendly_name": "Shelly Nibe Phase A Active Power", "state": "610", "unit": "W", "device_class": "power", "attributes": {}},
                {"entity_id": "sensor.shelly_3em_nibe_b_active_power", "domain": "sensor", "friendly_name": "Shelly Nibe Phase B Active Power", "state": "620", "unit": "W", "device_class": "power", "attributes": {}},
                {"entity_id": "sensor.shelly_3em_nibe_channel_a_power", "domain": "sensor", "friendly_name": "Shelly Nibe Channel A Power", "state": "610", "unit": "W", "device_class": "power", "attributes": {}},
                {"entity_id": "sensor.shelly_3em_nibe_total_apparent_power", "domain": "sensor", "friendly_name": "Shelly Nibe Total Apparent Power", "state": "1900", "unit": "VA", "device_class": "apparent_power", "attributes": {}},
                {"entity_id": "sensor.shelly_3em_nibe_total_active_power", "domain": "sensor", "friendly_name": "Shelly Nibe Total Active Power", "state": "1850", "unit": "W", "device_class": "power", "attributes": {}},
                {"entity_id": "sensor.shelly_3em_garage_total_active_power", "domain": "sensor", "friendly_name": "Shelly Garage Total Active Power", "state": "150", "unit": "W", "device_class": "power", "attributes": {}},
            ]
            ha.list_entities = lambda: asyncio.sleep(0, result=single_shelly_entities)  # type: ignore[method-assign,assignment]
            disc_single = await ha.auto_discover(connection_type="nibegw", pump_series="f_series", model_id="f2120_vvm")
            m_single = disc_single["matched_entities"]
            self.assertEqual(m_single.get("pump_power_sensor"), "sensor.shelly_3em_nibe_total_active_power")
            self.assertNotIn("pump_power_sensor_2", m_single)

            # 8. Two sensors sharing the exact same outdoor device stem do not populate both slots
            same_stem_outdoor = [
                {"entity_id": "sensor.shelly_3em_utedel_total_active_power", "domain": "sensor", "friendly_name": "Shelly 3EM Utedel Total Active Power", "state": "860", "unit": "W", "device_class": "power", "attributes": {}},
                {"entity_id": "sensor.shelly_3em_utedel_total_power", "domain": "sensor", "friendly_name": "Shelly 3EM Utedel Total Power", "state": "860", "unit": "W", "device_class": "power", "attributes": {}},
            ]
            ha.list_entities = lambda: asyncio.sleep(0, result=same_stem_outdoor)  # type: ignore[method-assign,assignment]
            disc_stem = await ha.auto_discover(connection_type="nibegw", pump_series="f_series", model_id="f2120_vvm")
            m_stem = disc_stem["matched_entities"]
            self.assertEqual(m_stem.get("pump_power_sensor"), "sensor.shelly_3em_utedel_total_active_power")
            self.assertNotIn("pump_power_sensor_2", m_stem)

            # 9. S735 myUplink: sensor calibration offset (BT12) and cooling offset must NEVER be picked for curve_offset_s1
            s735_offset_entities = [
                {"entity_id": "number.nibe_s735_offset_bt12", "domain": "number", "friendly_name": "Offset BT12", "state": "0", "unit": "°C", "attributes": {}},
                {"entity_id": "number.nibe_s735_cooling_offset_climate_system_1", "domain": "number", "friendly_name": "Cooling offset climate system 1", "state": "0", "unit": "", "attributes": {}},
                {"entity_id": "number.nibe_s735_heating_offset", "domain": "number", "friendly_name": "Heating offset", "state": "0", "unit": "", "attributes": {}},
            ]
            ha.list_entities = lambda: asyncio.sleep(0, result=s735_offset_entities)  # type: ignore[method-assign,assignment]
            disc_s735 = await ha.auto_discover(connection_type="myuplink", pump_series="s_series", model_id="s735")
            self.assertEqual(disc_s735["matched_entities"].get("curve_offset_s1"), "number.nibe_s735_heating_offset")

            # Even when heating_offset is absent, curve_offset_s1 stays empty rather than picking BT12 or cooling offset
            ha.list_entities = lambda: asyncio.sleep(  # type: ignore[method-assign,assignment]
                0, result=s735_offset_entities[:2]
            )
            disc_s735_no_heat = await ha.auto_discover(connection_type="myuplink", pump_series="s_series", model_id="s735")
            self.assertNotIn("curve_offset_s1", disc_s735_no_heat["matched_entities"])

        asyncio.run(_run())

    def test_v194_degree_minutes_write_fallback_and_price_sensor_timestamp_guard(self) -> None:
        from backend.ha_client import HomeAssistantClient

        async def _run() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://mock-ha"
            ha.token = "mock-token"

            entities = [
                {
                    "entity_id": "number.nibe_vvm_s325_degree_minutes",
                    "domain": "number",
                    "friendly_name": "Degree minutes",
                    "state": "-23.0",
                    "unit": "DM",
                    "device_class": "",
                    "attributes": {"friendly_name": "Degree minutes", "unit_of_measurement": "DM"},
                },
                {
                    "entity_id": "sensor.elpriser_se3",
                    "domain": "sensor",
                    "friendly_name": "Elpriser SE3",
                    "state": "2026-12-07T21:00:01.844026+01:00",
                    "unit": "",
                    "device_class": "timestamp",
                    "attributes": {"friendly_name": "Elpriser SE3", "device_class": "timestamp"},
                },
                {
                    "entity_id": "sensor.nordpool_kwh_se3_sek",
                    "domain": "sensor",
                    "friendly_name": "Nordpool kWh SE3 SEK",
                    "state": "0.84",
                    "unit": "SEK/kWh",
                    "device_class": "monetary",
                    "attributes": {"friendly_name": "Nordpool kWh SE3 SEK", "unit_of_measurement": "SEK/kWh", "device_class": "monetary"},
                },
            ]

            state_by_id = {e["entity_id"]: e for e in entities}
            ha.list_entities = lambda: asyncio.sleep(0, result=entities)  # type: ignore[method-assign,assignment]

            async def _fake_http(method: str, path: str, payload=None, timeout: float = 8.0):
                if path.startswith("/states/"):
                    eid = path.split("/states/", 1)[1]
                    st = state_by_id[eid]
                    return {"entity_id": st["entity_id"], "state": st["state"], "attributes": st["attributes"]}
                return {}

            ha._http = _fake_http  # type: ignore[method-assign]

            # 1. degree_minutes falls back to degree_minutes_write, and timestamp elpriser_se3 is skipped for real nordpool sensor
            disc = await ha.auto_discover(connection_type="myuplink", pump_series="s_series", model_id="s2125_vvm_s")
            matched = disc["matched_entities"]
            self.assertEqual(matched.get("degree_minutes_write"), "number.nibe_vvm_s325_degree_minutes")
            self.assertEqual(matched.get("degree_minutes"), "number.nibe_vvm_s325_degree_minutes")
            self.assertEqual(matched.get("price_sensor"), "sensor.nordpool_kwh_se3_sek")

            # 2. When only timestamp sensor exists without price attributes, price_sensor stays empty
            ha.list_entities = lambda: asyncio.sleep(0, result=entities[:2])  # type: ignore[method-assign,assignment]
            disc_ts_only = await ha.auto_discover(connection_type="myuplink", pump_series="s_series", model_id="s2125_vvm_s")
            self.assertNotIn("price_sensor", disc_ts_only["matched_entities"])

            # 3. A sensor whose state is a timestamp WITH a non-empty raw_today price list IS allowed
            ts_with_list = [
                {
                    "entity_id": "sensor.elpris_tibber_se3",
                    "domain": "sensor",
                    "friendly_name": "Elpris Tibber SE3",
                    "state": "2026-12-07T21:00:00+01:00",
                    "unit": "SEK/kWh",
                    "device_class": "timestamp",
                    "attributes": {
                        "raw_today": [{"start": "2026-12-07T21:00:00+01:00", "value": 0.92}],
                    },
                }
            ]
            ha.list_entities = lambda: asyncio.sleep(0, result=ts_with_list)  # type: ignore[method-assign,assignment]
            disc_list = await ha.auto_discover(connection_type="myuplink", pump_series="s_series", model_id="s2125_vvm_s")
            self.assertEqual(disc_list["matched_entities"].get("price_sensor"), "sensor.elpris_tibber_se3")

            # 4. read_telemetry reads degree_minutes from degree_minutes_write when degree_minutes is empty
            tel, _ = await ha.read_telemetry({
                "pump_profile": {"model_id": "s2125_vvm_s", "pump_series": "s_series", "connection_type": "myuplink"},
                "entities": {
                    "degree_minutes": "",
                    "degree_minutes_write": "number.nibe_vvm_s325_degree_minutes",
                },
                "safety": {},
            })
            self.assertEqual(tel["degree_minutes"], -23.0)

        asyncio.run(_run())

    def test_v194_config_validation_corrupt_backup_cache_miss_and_hardening(self) -> None:
        import time
        from unittest import mock
        from backend.ha_client import HomeAssistantClient
        from backend.main import NibePilotApp, route_request

        async def _run() -> None:
            # 1. Corrupt config.json is backed up to config.corrupt.*.json instead of being silently lost
            with tempfile.TemporaryDirectory() as tmpdir:
                cfg_path = Path(tmpdir) / "config.json"
                corrupt_raw = "{not valid json!!!"
                cfg_path.write_text(corrupt_raw, encoding="utf-8")
                cs = ConfigStore(data_dir=tmpdir)
                self.assertIsNotNone(cs.corrupt_backup_path)
                backup_p = Path(cs.corrupt_backup_path or "")
                self.assertTrue(backup_p.exists())
                self.assertIn("config.corrupt.", backup_p.name)
                self.assertEqual(backup_p.read_text(encoding="utf-8"), corrupt_raw)

            # 2. Config validation + 400 Bad Request on invalid patches, malformed JSON, and invalid query params
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                await app.initialize()
                orig_target = app.config_store.get()["indoor"]["target_s1"]

                bad_patches = [
                    json.dumps({"indoor": {"target_s1": "hot"}}).encode("utf-8"),
                    b'{"indoor": {"target_s1": NaN}}',
                    json.dumps({"pump_profile": {"climate_systems": 99}}).encode("utf-8"),
                    json.dumps({"operation_mode": "turbo"}).encode("utf-8"),
                    json.dumps({"rmu40": {"nibegw_host": "bad host/path"}}).encode("utf-8"),
                    b"{malformed json",
                    b"[1, 2, 3]",
                ]
                for payload in bad_patches:
                    res = await route_request(app, "POST", "/api/config", {}, payload)
                    self.assertTrue(res.startswith(b"HTTP/1.1 400"), f"Expected 400 for {payload!r}, got {res[:40]!r}")

                # Stored config must remain untouched after invalid updates
                self.assertEqual(app.config_store.get()["indoor"]["target_s1"], orig_target)

                # Invalid query param returns 400 instead of 500
                res_q = await route_request(app, "GET", "/api/state", {"hours": ["abc"]}, b"")
                self.assertTrue(res_q.startswith(b"HTTP/1.1 400"))

            # 3. _set_number_if_changed fetches from HA on cache miss, clamps/snaps, and skips unavailable
            ha = HomeAssistantClient()
            ha.base_url = "http://supervisor/core/api"
            ha.token = "fake_token"
            ha.mode = "supervisor"
            calls = []

            async def fake_http(method: str, path: str, payload=None):
                calls.append((method, path, payload))
                if method == "GET" and path == "/states/number.offset_uncached":
                    return {
                        "entity_id": "number.offset_uncached",
                        "state": "0",
                        "attributes": {"min": -4, "max": 4, "step": 1},
                    }
                if method == "GET" and path == "/states/number.dead_uncached":
                    return {
                        "entity_id": "number.dead_uncached",
                        "state": "unavailable",
                        "attributes": {"min": -4, "max": 4, "step": 1},
                    }
                return {}

            ha._http = fake_http  # type: ignore[method-assign]
            ha._last_states_cache = {}  # Explicitly empty cache

            cfg_uncached = copy.deepcopy(DEFAULT_CONFIG)
            with nibe_write_context("curve_offset_s1", cfg_uncached):
                # v1.9.15: 99 is outside -4..4 and is refused, not clamped to 4
                changed = await ha._set_number_if_changed("number.offset_uncached", 99.0)
                self.assertFalse(changed)
                self.assertEqual(len([c for c in calls if c[0] == "POST"]), 0)
                changed = await ha._set_number_if_changed("number.offset_uncached", 3.0)
                self.assertTrue(changed)
                write_calls = [c for c in calls if c[0] == "POST"]
                self.assertEqual(len(write_calls), 1)
                self.assertEqual(write_calls[0][2]["value"], 3.0)

                calls.clear()
                changed_dead = await ha._set_number_if_changed("number.dead_uncached", 2.0)
                self.assertFalse(changed_dead)
                self.assertFalse(any(c[0] == "POST" for c in calls))

                # Unreadable/404 entities while connected must abort writes fail-closed (no POST without state/attributes)
                calls.clear()
                self.assertFalse(await ha._set_number_if_changed("number.unreachable", 5.0))
            with nibe_write_context("allow_heating_switch", cfg_uncached):
                self.assertFalse(await ha._trigger_entity_if_changed("switch.unreachable", True))
            with nibe_write_context("hotwater_demand_mode", cfg_uncached):
                self.assertFalse(await ha._select_option_fuzzy_if_changed("select.unreachable", "normal"))
            self.assertFalse(any(c[0] == "POST" for c in calls))

            # 4. PriceProvider Tibber cache key distinguishes tokens sharing the same last 8 chars
            pp = PriceProvider()
            fetch_calls = []

            def fake_tibber(tok: str):
                fetch_calls.append(tok)
                base_ts = int(time.time() // 3600) * 3600
                return [{"start_ts": float(base_ts), "end_ts": float(base_ts + 3600), "price": 1.1 if tok.startswith("a_") else 2.2}]

            pp._fetch_tibber_api_sync = fake_tibber  # type: ignore[method-assign]
            cfg_tb1 = {"operation_mode": "simulation", "price": {"source": "tibber_api", "tibber_api_token": "a_secret_12345678"}, "location": {"price_area": "SE3"}}
            cfg_tb2 = {"operation_mode": "simulation", "price": {"source": "tibber_api", "tibber_api_token": "b_secret_12345678"}, "location": {"price_area": "SE3"}}
            r1 = await pp.get_prices(cfg_tb1)
            r2 = await pp.get_prices(cfg_tb2)
            self.assertEqual(len(fetch_calls), 2)
            self.assertEqual(r1[0]["price"], 1.1)
            self.assertEqual(r2[0]["price"], 2.2)

            # 5. _send_rmu40_nibegw_udp rejects invalid host / out-of-range port without opening UDP socket
            with mock.patch("socket.socket") as sock_cls:
                ha._send_rmu40_nibegw_udp("bad host/path", 9999, 21.0)
                ha._send_rmu40_nibegw_udp("192.168.1.50", 70000, 21.0)
                ha._send_rmu40_nibegw_udp("192.168.1.50", 9999, 120.0)
                sock_cls.assert_not_called()

        asyncio.run(_run())

    def test_v194_vv_ai_normal_fallback_and_second_peak_valley_detection(self) -> None:
        import time
        from backend.tz_util import local_dt

        now = float(local_dt(time.time()).replace(hour=12, minute=0, second=0, microsecond=0).timestamp())
        # 1. Empty/unlearned VV-AI profile falls back to Normal without blocking Period HW
        eng = ControlEngine(data_dir=tempfile.mkdtemp(), seed_demo=False)
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["hotwater"]["enabled"] = True
        cfg["hotwater"]["strategy"] = "vv_ai"
        cfg["hotwater"]["vv_ai_use_price"] = False

        slots = [
            {
                "start_ts": now + h * 3600,
                "end_ts": now + (h + 1) * 3600,
                "price": 0.95,
            }
            for h in range(24)
        ]
        res_empty = eng.evaluate(cfg, {"hotwater_top": 49.0}, [], slots, now_ts=now)
        self.assertFalse(res_empty["vv_ai"]["has_learned_plan"])
        self.assertEqual(res_empty["vv_ai"]["demand_mode"], "normal")
        self.assertFalse(res_empty["vv_ai"]["want_heat"])
        self.assertEqual(res_empty["hotwater"]["demand_mode"], "normal")
        self.assertFalse(res_empty["hotwater"]["block_hw"])
        self.assertFalse(res_empty["hotwater"]["trigger_temp_lux"])
        self.assertEqual(res_empty["schedule"][0]["hw_mode"], "normal")
        self.assertEqual(res_empty["schedule"][0]["hw_mode_code"], 2)

        # A learned peak on a different weekday (+48h) must NOT block today's unlearned weekday
        cur_idx = week_hour_index(now)
        eng.vv_ai.store["profile"][(cur_idx + 48) % 168] = 6.5
        res_other_day = eng.evaluate(cfg, {"hotwater_top": 49.0}, [], slots, now_ts=now)
        self.assertFalse(res_other_day["vv_ai"]["has_learned_plan"])
        self.assertEqual(res_other_day["vv_ai"]["demand_mode"], "normal")
        self.assertFalse(res_other_day["hotwater"]["block_hw"])
        self.assertEqual(res_other_day["schedule"][0]["hw_mode"], "normal")

        # Before full 168h cycle is observed, a single peak does not block the day yet
        eng.vv_ai.store["profile"][(cur_idx + 9) % 168] = 6.5
        res_warming = eng.evaluate(cfg, {"hotwater_top": 49.0}, [], slots, now_ts=now)
        self.assertFalse(res_warming["vv_ai"]["warmup_complete"])
        self.assertFalse(res_warming["vv_ai"]["has_learned_plan"])
        self.assertEqual(res_warming["vv_ai"]["demand_mode"], "normal")
        self.assertFalse(res_warming["hotwater"]["block_hw"])

        # Once full 168h cycle is observed AND the CURRENT weekday has a learned peak, non-planned hours rest as "blocked"
        eng.vv_ai.store["observed_168"] = [True] * 168
        res_learned = eng.evaluate(cfg, {"hotwater_top": 49.0}, [], slots, now_ts=now)
        self.assertTrue(res_learned["vv_ai"]["warmup_complete"])
        self.assertTrue(res_learned["vv_ai"]["has_learned_plan"])
        self.assertEqual(res_learned["vv_ai"]["demand_mode"], "blocked")
        self.assertTrue(res_learned["hotwater"]["block_hw"])

        # 2A. Broad plateau / declining shoulder (08:00..16:00) with no valley -> only 1 charge window
        vv_plateau = VvAiEngine(data_dir=tempfile.mkdtemp(), seed_demo=False)
        for h, drop in zip(range(8, 17), [5.0, 4.6, 4.3, 4.1, 3.9, 3.7, 3.6, 3.5, 3.5]):
            vv_plateau.store["profile"][h] = drop
        hw_cfg = copy.deepcopy(cfg["hotwater"])
        hw_cfg["enabled"] = True
        hw_cfg["vv_ai_learning_enabled"] = False
        hw_cfg["vv_ai_use_price"] = False
        hw_cfg["vv_ai_preheat_hours"] = 2
        res_plateau = vv_plateau.build_plan_and_evaluate(hw_cfg, {"hotwater_top": 50.0}, [], now_ts=now)
        planned_plateau = [m for m in res_plateau["mode_plan_168"][:24] if m > 0]
        self.assertEqual(len(planned_plateau), 2)

        # 2B. Two distinct local peaks (07:00 and 19:00) with a clear valley in between -> 2 windows, capped at Normal (2)
        vv_dual = VvAiEngine(data_dir=tempfile.mkdtemp(), seed_demo=False)
        vv_dual.store["profile"][7] = 5.5
        for h in range(8, 19):
            vv_dual.store["profile"][h] = 0.4
        vv_dual.store["profile"][19] = 4.5
        res_dual = vv_dual.build_plan_and_evaluate(hw_cfg, {"hotwater_top": 50.0}, [], now_ts=now)
        planned_dual = [m for m in res_dual["mode_plan_168"][:24] if m > 0]
        self.assertEqual(len(planned_dual), 4)
        self.assertTrue(all(m == 2 for m in planned_dual))

    def test_v195_p1_rmu40_bad_port_vvai_price_fallback_and_unmeasured_dm_guard(self) -> None:
        import time
        from unittest import mock
        from backend.ha_client import HomeAssistantClient
        from backend.tz_util import local_dt

        # 1. P1 #1: apply_controls with non-numeric / bool RMU-40 UDP port must NOT crash cycle
        async def _run_ha() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://mock-ha"
            ha.token = "mock-token"
            ha.mode = "supervisor"

            cfg_rmu = copy.deepcopy(DEFAULT_CONFIG)
            cfg_rmu["operation_mode"] = "active"
            cfg_rmu["rmu40"] = {
                "enabled": True,
                "mode": "nibegw_udp",
                "s1_enabled": True,
                "s2_enabled": True,
                "s3_enabled": True,
                "nibegw_host": "192.168.1.50",
                "udp_port_s1": "not-a-port",
                "udp_port_s2": True,
                "udp_port_s3": 9999.5,
            }
            ev_rmu = {
                "combined": {"auto_heating_enabled": False, "allow_heating": True},
                "hotwater": {"enabled": False},
                "fan": {"enabled": False},
                "rmu40": {
                    "enabled": True,
                    "mode": "nibegw_udp",
                    "s1_enabled": True,
                    "s1_temp": 21.0,
                    "s2_enabled": True,
                    "s2_temp": 20.5,
                    "s3_enabled": True,
                    "s3_temp": 20.0,
                },
            }
            with mock.patch("socket.socket") as sock_cls:
                actions = await ha.apply_controls(cfg_rmu, ev_rmu)
                self.assertEqual(actions, [])
                sock_cls.assert_not_called()

            # P1 #3 provenance in read_telemetry:
            # A) mapped sensor.* that is unavailable must NOT fall back to degree_minutes_write
            # B) only degree_minutes_write (number.*) sets degree_minutes_is_measured=False
            async def fake_http_dm(method: str, path: str, payload=None):
                if path == "/states/sensor.nibe_dm_40012s":
                    return {"entity_id": "sensor.nibe_dm_40012s", "state": "unavailable", "attributes": {}}
                if path == "/states/number.nibe_dm_40012":
                    return {"entity_id": "number.nibe_dm_40012", "state": "120.0", "attributes": {}}
                return {}

            ha._http = fake_http_dm  # type: ignore[method-assign]
            dm_prof = {"model_id": "s1256", "pump_series": "s_series", "connection_type": "modbus_tcp"}
            tel_sensor_unavail, _ = await ha.read_telemetry({
                "pump_profile": dm_prof,
                "entities": {
                    "degree_minutes": "sensor.nibe_dm_40012s",
                    "degree_minutes_write": "number.nibe_dm_40012",
                },
                "safety": {},
            })
            self.assertIsNone(tel_sensor_unavail["degree_minutes"])
            self.assertFalse(tel_sensor_unavail["degree_minutes_is_measured"])

            tel_write_only, _ = await ha.read_telemetry({
                "pump_profile": dm_prof,
                "entities": {
                    "degree_minutes": "",
                    "degree_minutes_write": "number.nibe_dm_40012",
                },
                "safety": {},
            })
            self.assertEqual(tel_write_only["degree_minutes"], 120.0)
            self.assertFalse(tel_write_only["degree_minutes_is_measured"])

            tel_write_mapped_as_dm, _ = await ha.read_telemetry({
                "pump_profile": dm_prof,
                "entities": {
                    "degree_minutes": "number.nibe_dm_40012",
                    "degree_minutes_write": "number.nibe_dm_40012",
                },
                "safety": {},
            })
            self.assertEqual(tel_write_mapped_as_dm["degree_minutes"], 120.0)
            self.assertFalse(tel_write_mapped_as_dm["degree_minutes_is_measured"])

        asyncio.run(_run_ha())

        # 2. P1 #2: VV-AI unlearned weekday fallback respects spot price when vv_ai_use_price=True
        now = float(local_dt(time.time()).replace(hour=12, minute=0, second=0, microsecond=0).timestamp())
        eng_vv = ControlEngine(data_dir=tempfile.mkdtemp(), seed_demo=False)
        cfg_vv = copy.deepcopy(DEFAULT_CONFIG)
        cfg_vv["hotwater"]["enabled"] = True
        cfg_vv["hotwater"]["strategy"] = "vv_ai"
        cfg_vv["hotwater"]["vv_ai_use_price"] = True
        cfg_vv["price"]["enabled"] = True
        cfg_vv["price"]["pricing_mode"] = "fixed"
        cfg_vv["price"]["fixed_expensive_sek"] = 1.80
        cfg_vv["price"]["fixed_very_expensive_sek"] = 2.80

        exp_slots = [
            {"start_ts": now + h * 3600, "end_ts": now + (h + 1) * 3600, "price": 2.20}
            for h in range(24)
        ]
        res_exp = eng_vv.evaluate(cfg_vv, {"hotwater_top": 49.0}, [], exp_slots, now_ts=now)
        self.assertEqual(res_exp["hotwater"]["demand_mode"], "economy")
        self.assertFalse(res_exp["hotwater"]["block_hw"])
        self.assertEqual(res_exp["schedule"][0]["hw_mode"], "economy")

        vexp_slots = [
            {"start_ts": now + h * 3600, "end_ts": now + (h + 1) * 3600, "price": 3.50}
            for h in range(24)
        ]
        res_vexp = eng_vv.evaluate(cfg_vv, {"hotwater_top": 49.0}, [], vexp_slots, now_ts=now)
        self.assertEqual(res_vexp["hotwater"]["demand_mode"], "blocked")
        self.assertTrue(res_vexp["hotwater"]["block_hw"])
        self.assertEqual(res_vexp["schedule"][0]["hw_mode"], "blocked")

        # Comfort floor still overrides blocked/economy on unlearned weekday when hotwater_top < min_comfort_temp_c
        res_cold_hw = eng_vv.evaluate(cfg_vv, {"hotwater_top": 40.0}, [], vexp_slots, now_ts=now)
        self.assertEqual(res_cold_hw["hotwater"]["demand_mode"], "normal")
        self.assertFalse(res_cold_hw["hotwater"]["block_hw"])

        # Also when heating price steering (price.enabled=False) is OFF while vv_ai_use_price=True,
        # unlearned weekday fallback STILL follows spot price via prepared_slots!
        cfg_vv_heat_off = copy.deepcopy(cfg_vv)
        cfg_vv_heat_off["price"]["enabled"] = False
        res_vexp_heat_off = eng_vv.evaluate(cfg_vv_heat_off, {"hotwater_top": 49.0}, [], vexp_slots, now_ts=now)
        self.assertEqual(res_vexp_heat_off["hotwater"]["demand_mode"], "blocked")
        self.assertTrue(res_vexp_heat_off["hotwater"]["block_hw"])
        self.assertEqual(res_vexp_heat_off["schedule"][0]["hw_mode"], "blocked")

        # 3. P1 #3: Unmeasured DM fallback (degree_minutes_is_measured=False) must NOT trigger fast_start_dm,
        #           heater_guard DM floor, or indoor DM brake/reset
        eng_dm = ControlEngine(data_dir=tempfile.mkdtemp(), seed_demo=False)
        cfg_dm = copy.deepcopy(DEFAULT_CONFIG)
        cfg_dm["indoor"].update({
            "enabled": True,
            "target_s1": 21.0,
            "dm_brake_enabled": True,
            "dm_reset_enabled": True,
            "dm_slow_diff_c": 0.4,
            "dm_stop_diff_c": 0.8,
        })
        cfg_dm["price"].update({
            "enabled": True,
            "pricing_mode": "fixed",
            "fixed_very_cheap_sek": 0.30,
            "fixed_cheap_sek": 0.70,
            "fast_start_dm_enabled": True,
        })
        cfg_dm["safety"].update({
            "heater_guard_enabled": True,
            "heater_start_dm": -400.0,
            "heater_margin_dm": 90.0,
        })
        cheap_slots = [
            {"start_ts": now + h * 3600, "end_ts": now + (h + 1) * 3600, "price": 0.15}
            for h in range(14)
        ]
        tel_unmeasured_pos = {
            "outdoor_temp": 2.0,
            "indoor_temp_s1": 22.5,
            "degree_minutes": 40.0,
            "degree_minutes_is_measured": False,
            "dm_start_heating": -60.0,
            "heater_power": 0.0,
            "priority_mode": "heating",
        }
        ev_pos = eng_dm.evaluate(cfg_dm, tel_unmeasured_pos, [], cheap_slots, now_ts=now)
        self.assertEqual(ev_pos["indoor"]["dm_action"], "none")
        self.assertIsNone(ev_pos["price"]["dm_override"])
        self.assertIsNone(ev_pos["combined"]["dm_override"])

        tel_unmeasured_neg = {
            "outdoor_temp": 2.0,
            "indoor_temp_s1": 20.5,
            "degree_minutes": -500.0,
            "degree_minutes_is_measured": False,
            "heater_power": 0.0,
            "priority_mode": "heating",
        }
        ev_neg = eng_dm.evaluate(cfg_dm, tel_unmeasured_neg, [], cheap_slots, now_ts=now)
        self.assertFalse(ev_neg["combined"]["heater_guard_active"])

        # 4. HistoryStore.record_sample stores None for degree_minutes when degree_minutes_is_measured=False,
        #    and stores the measured value when degree_minutes_is_measured=True

        with tempfile.TemporaryDirectory() as hs_dir:
            hs = HistoryStore(data_dir=hs_dir)
            hs.record_sample(
                {"outdoor_temp": 1.0, "degree_minutes": -120.0, "degree_minutes_is_measured": False},
                {"combined": {}, "price": {}},
                min_interval_sec=0.0,
            )
            time.sleep(0.005)
            hs.record_sample(
                {"outdoor_temp": 1.0, "degree_minutes": -145.0, "degree_minutes_is_measured": True},
                {"combined": {}, "price": {}},
                min_interval_sec=0.0,
            )
            rows = hs.get_history(hours=2)
            self.assertEqual(len(rows), 2)
            self.assertIsNone(rows[0]["degree_minutes"])
            self.assertEqual(rows[1]["degree_minutes"], -145.0)

    def test_v195_partial_review_gaps_config_cache_unknown_and_400s(self) -> None:
        import time
        from backend.ha_client import HomeAssistantClient
        from backend.main import NibePilotApp, route_request

        # 1. Valid JSON config.json containing invalid field value triggers backup + reset to defaults
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "config.json"
            bad_valid_json = json.dumps({"operation_mode": "turbo"})
            cfg_path.write_text(bad_valid_json, encoding="utf-8")
            cs = ConfigStore(data_dir=tmpdir)
            self.assertIsNotNone(cs.corrupt_backup_path)
            self.assertTrue(Path(cs.corrupt_backup_path or "").exists())
            self.assertEqual(cs.get()["operation_mode"], "simulation")

        # 2. /api/config rejects unknown keys & newly bounded out-of-range fields with 400;
        #    routes reject non-positive query params, invalid /api/quick_modes, and invalid /api/discover with 400
        async def _run_http() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                await app.initialize()

                for bad_cfg in (
                    {"bogus_key": 1},
                    {"indoor": {"bogus_nested": 2}},
                    {"pump_settings": {"heat_curve_s1": 99}},
                    {"hotwater": {"shower_drop_c": 99}},
                    {"safety": {"vb_dt_warn_high": 0.1}},
                ):
                    res = await route_request(app, "POST", "/api/config", {}, json.dumps(bad_cfg).encode("utf-8"))
                    self.assertTrue(res.startswith(b"HTTP/1.1 400"), f"Expected 400 for {bad_cfg!r}, got {res[:60]!r}")

                for path, q in (
                    ("/api/state", {"hours": ["0"]}),
                    ("/api/history", {"hours": ["-5"]}),
                    ("/api/history/daily", {"days": ["0"]}),
                    ("/api/export/daily.csv", {"days": ["999999"]}),
                    ("/api/export/telemetry.csv", {"hours": ["0"]}),
                    ("/api/logs", {"limit": ["-1"]}),
                ):
                    res = await route_request(app, "GET", path, q, b"")
                    self.assertTrue(res.startswith(b"HTTP/1.1 400"), f"Expected 400 for {path} {q!r}")

                for ep, body_obj in (
                    ("/api/quick_modes", {"away_hw_mode": "bogus"}),
                    ("/api/quick_modes", {"away_curve_drop_k": True}),
                    ("/api/discover", {"connection_type": 123}),
                    ("/api/discover", {"connection_type": "invalid_conn"}),
                    ("/api/discover", {"pump_series": "x_series"}),
                ):
                    res = await route_request(app, "POST", ep, {}, json.dumps(body_obj).encode("utf-8"))
                    self.assertTrue(res.startswith(b"HTTP/1.1 400"), f"Expected 400 for {ep} {body_obj!r}")

            # 3. ha_client blocks "unknown" entities and evicts/re-fetches stale cache entries (>300s) fail-closed
            ha = HomeAssistantClient()
            ha.base_url = "http://supervisor/core/api"
            ha.token = "fake_token"
            ha.mode = "supervisor"
            calls = []

            async def fake_http(method: str, path: str, payload=None):
                calls.append((method, path, payload))
                if method == "GET" and path == "/states/number.unknown_ent":
                    return {"entity_id": "number.unknown_ent", "state": "unknown", "attributes": {"min": -5, "max": 5}}
                if method == "GET" and path == "/states/switch.unknown_ent":
                    return {"entity_id": "switch.unknown_ent", "state": "unknown", "attributes": {}}
                if method == "GET" and path == "/states/select.unknown_ent":
                    return {"entity_id": "select.unknown_ent", "state": "unknown", "attributes": {"options": ["normal", "economy"]}}
                if method == "GET" and path == "/states/number.stale_ent":
                    raise RuntimeError("HA transient error")
                return {}

            ha._http = fake_http  # type: ignore[method-assign]
            self.assertFalse(await ha._set_number_if_changed("number.unknown_ent", 1.0))
            self.assertFalse(await ha._trigger_entity_if_changed("switch.unknown_ent", True))
            self.assertFalse(await ha._select_option_fuzzy_if_changed("select.unknown_ent", "normal"))
            self.assertFalse(any(c[0] == "POST" for c in calls))

            # Seed stale cache (>300s old) -> must try refetch, fail closed, and evict stale cache entry
            calls.clear()
            ha._last_states_cache["number.stale_ent"] = {
                "entity_id": "number.stale_ent",
                "state": "0",
                "attributes": {"min": -5, "max": 5, "step": 1},
            }
            ha._cache_fetched_at["number.stale_ent"] = time.monotonic() - 400.0
            self.assertFalse(await ha._set_number_if_changed("number.stale_ent", 2.0))
            self.assertNotIn("number.stale_ent", ha._last_states_cache)
            self.assertFalse(any(c[0] == "POST" for c in calls))

            # list_entities() also populates _cache_fetched_at so entries from list_entities expire properly
            async def fake_http_states(method: str, path: str, payload=None, timeout: float = 8.0):
                if path == "/states":
                    return [{"entity_id": "number.listed_ent", "state": "0", "attributes": {"min": -5, "max": 5}}]
                if path == "/states/number.listed_ent":
                    raise RuntimeError("HA transient error")
                return {}

            ha._http = fake_http_states  # type: ignore[method-assign]
            await ha.list_entities()
            self.assertIn("number.listed_ent", ha._cache_fetched_at)
            ha._cache_fetched_at["number.listed_ent"] = time.monotonic() - 400.0
            self.assertFalse(await ha._set_number_if_changed("number.listed_ent", 2.0))
            self.assertNotIn("number.listed_ent", ha._last_states_cache)

            # 4. compressor_state = "unknown" / "unavailable" must fall back to compressor_freq > 5.0
            async def fake_http_cpr(method: str, path: str, payload=None):
                if path == "/states/sensor.cpr_st":
                    return {"entity_id": "sensor.cpr_st", "state": "unknown", "attributes": {}}
                if path == "/states/sensor.cpr_hz":
                    return {"entity_id": "sensor.cpr_hz", "state": "45.0", "attributes": {}}
                return {}

            ha._http = fake_http_cpr  # type: ignore[method-assign]
            tel_cpr, _ = await ha.read_telemetry({
                "pump_profile": {"model_id": "f1255", "pump_series": "f_series", "connection_type": "nibegw"},
                "entities": {"compressor_state": "sensor.cpr_st", "compressor_freq": "sensor.cpr_hz"},
                "safety": {},
            })
            self.assertTrue(tel_cpr["compressor_running"])

            # 5. _sync_pump_readbacks_into_config isolates out-of-range HA readbacks without crashing run_cycle
            with tempfile.TemporaryDirectory() as sync_dir:
                app_sync = NibePilotApp(data_dir=sync_dir)
                await app_sync.initialize()
                app_sync.ha.base_url = "http://mock-ha"
                app_sync.ha.token = "mock-token"
                cfg0 = app_sync.config_store.get()
                synced_cfg = app_sync._sync_pump_readbacks_into_config(
                    cfg0,
                    {"heat_curve_s1": 99.0, "stop_heating_outdoor_c": 18.0},
                )
                self.assertEqual(synced_cfg["pump_settings"]["heat_curve_s1"], cfg0["pump_settings"]["heat_curve_s1"])
                self.assertEqual(synced_cfg["pump_settings"]["stop_heating_outdoor_c"], 18.0)

        asyncio.run(_run_http())

    def test_v195_pump_profile_non_dict_returns_400_and_valid_dict_returns_200(self) -> None:
        from backend.config_store import _normalize_pump_profile
        from backend.main import NibePilotApp, route_request

        # Direct unit checks: ConfigStore.update and _normalize_pump_profile reject non-dict pump_profile with ValueError
        for bad_prof in ("x", None, [], 123, True):
            with self.assertRaises(ValueError):
                _normalize_pump_profile({"pump_profile": bad_prof})

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                cs = ConfigStore(data_dir=tmpdir)
                for bad_prof in ("x", None, [], 123, True):
                    with self.assertRaises(ValueError):
                        cs.update({"pump_profile": bad_prof})

            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                await app.initialize()
                orig_profile = copy.deepcopy(app.config_store.get()["pump_profile"])

                bad_payloads = (
                    {"pump_profile": "x"},
                    {"pump_profile": None},
                    {"pump_profile": []},
                    {"pump_profile": 123},
                    {"pump_profile": True},
                    {"pump_profile": {"model_id": 123}},
                    {"indoor": "x"},
                )
                for payload in bad_payloads:
                    res = await route_request(
                        app,
                        "POST",
                        "/api/config",
                        {},
                        json.dumps(payload).encode("utf-8"),
                    )
                    self.assertTrue(
                        res.startswith(b"HTTP/1.1 400"),
                        f"Expected 400 for {payload!r}, got {res[:80]!r}",
                    )

                self.assertEqual(app.config_store.get()["pump_profile"], orig_profile)

                ok_payload = {"pump_profile": {"model_id": "s1255", "climate_systems": 2}}
                res_ok = await route_request(
                    app,
                    "POST",
                    "/api/config",
                    {},
                    json.dumps(ok_payload).encode("utf-8"),
                )
                self.assertTrue(res_ok.startswith(b"HTTP/1.1 200"), f"Expected 200, got {res_ok[:80]!r}")
                saved_prof = app.config_store.get()["pump_profile"]
                self.assertEqual(saved_prof["model_id"], "s1255")
                self.assertEqual(saved_prof["pump_series"], "s_series")
                self.assertEqual(saved_prof["climate_systems"], 2)

        asyncio.run(_run())

    def test_safety_backup_restore_respects_single_writer_and_mode_gates(self) -> None:
        from backend.ha_client import HomeAssistantClient
        from backend.main import NibePilotApp, route_request

        # 1. Central SafetyValidator helper gates
        cfg_gate = copy.deepcopy(DEFAULT_CONFIG)
        cfg_gate["operation_mode"] = "active"
        self.assertEqual(SafetyValidator.restore_write_block_reason(cfg_gate, require_active=True), "")
        self.assertEqual(
            SafetyValidator.restore_write_block_reason(
                {**cfg_gate, "safety": {**cfg_gate["safety"], "external_controller_active": True}},
                require_active=False,
            ),
            "single-writer-skydd",
        )
        self.assertIn(
            "simulation",
            SafetyValidator.restore_write_block_reason({**cfg_gate, "operation_mode": "simulation"}, require_active=True),
        )
        self.assertEqual(
            SafetyValidator.restore_write_block_reason(cfg_gate, require_active=True, telemetry={"alarm_active": True}),
            "aktivt Nibe-larm",
        )
        self.assertEqual(
            SafetyValidator.restore_write_block_reason(cfg_gate, require_active=True, telemetry={"alarm_unknown": True}),
            "larmstatus okänd",
        )

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                await app.initialize()
                writes: list[tuple[str, Any]] = []

                async def _fake_set_num(eid: str, val: float, tol: float = 0.05):
                    writes.append((eid, float(val)))
                    return True

                async def _fake_sel_opt(eid: str, target: str):
                    writes.append((eid, str(target)))
                    return True

                async def _fake_trig(eid: str, on_val: bool, force_button: bool = False):
                    writes.append((eid, "on" if on_val else "off"))
                    return True

                app.ha._set_number_if_changed = _fake_set_num  # type: ignore[method-assign]
                app.ha._select_option_fuzzy_if_changed = _fake_sel_opt  # type: ignore[method-assign]
                app.ha._trigger_entity_if_changed = _fake_trig  # type: ignore[method-assign]
                orig_prop = HomeAssistantClient.is_connected_to_ha
                type(app.ha).is_connected_to_ha = property(lambda self: True)

                try:
                    app.config_store.update({
                        "entities": {
                            "curve_offset_s1": "number.offset_s1",
                            "hotwater_demand_mode": "select.hw_mode",
                            "hotwater_period": "number.period_hw",
                            "allow_heating_switch": "switch.allow_heat",
                        },
                        "pump_backup_snapshot": {
                            "captured_at": "2026-12-09T09:00:00+00:00",
                            "source": "home_assistant",
                            "base_offset_s1": 1.5,
                            "hotwater_demand_mode": "economy",
                            "hotwater_period": 14.0,
                            "allow_heating": "on",
                        },
                    })

                    # 2. Direct restore_safe_defaults refuses to write when external_controller_active=True
                    cfg_sw = app.config_store.update({
                        "operation_mode": "active",
                        "safety": {"external_controller_active": True},
                    })
                    self.assertEqual(await app.ha.restore_safe_defaults(cfg_sw), [])
                    self.assertEqual(writes, [])

                    # 3. POST /api/backup/restore with external_controller_active=True returns 409, writes nothing, preserves mode
                    for mode_name in ("active", "simulation"):
                        app.config_store.update({
                            "operation_mode": mode_name,
                            "safety": {"external_controller_active": True},
                        })
                        raw = await route_request(app, "POST", "/api/backup/restore", {}, b"{}")
                        self.assertTrue(raw.startswith(b"HTTP/1.1 409"), f"Expected 409 in {mode_name}, got {raw[:80]!r}")
                        body = json.loads(raw.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                        self.assertFalse(body["ok"])
                        self.assertTrue(body["blocked"])
                        self.assertEqual(writes, [])
                        self.assertEqual(app.config_store.get()["operation_mode"], mode_name)

                    # 4. POST /api/backup/restore in simulation or paused returns 409, writes nothing, never activates live mode
                    for mode_name in ("simulation", "paused"):
                        app.config_store.update({
                            "operation_mode": mode_name,
                            "safety": {"external_controller_active": False},
                        })
                        raw = await route_request(app, "POST", "/api/backup/restore", {}, b"{}")
                        self.assertTrue(raw.startswith(b"HTTP/1.1 409"), f"Expected 409 in {mode_name}, got {raw[:80]!r}")
                        body = json.loads(raw.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                        self.assertFalse(body["ok"])
                        self.assertTrue(body["blocked"])
                        self.assertEqual(writes, [])
                        self.assertEqual(app.config_store.get()["operation_mode"], mode_name)

                    # 5. POST /api/backup/restore with active alarm returns 409 and writes nothing
                    app.config_store.update({
                        "operation_mode": "active",
                        "safety": {"external_controller_active": False},
                    })
                    app.latest_telemetry = {"alarm_active": True, "alarm_unknown": False}
                    raw_alarm = await route_request(app, "POST", "/api/backup/restore", {}, b"{}")
                    self.assertTrue(raw_alarm.startswith(b"HTTP/1.1 409"))
                    self.assertEqual(writes, [])
                    self.assertEqual(app.config_store.get()["operation_mode"], "active")
                    app.latest_telemetry = {}

                    # 6. POST /api/mode active -> simulation with external_controller_active=True performs zero restore writes
                    app.config_store.update({
                        "operation_mode": "active",
                        "safety": {"external_controller_active": True},
                    })
                    raw_mode = await route_request(
                        app,
                        "POST",
                        "/api/mode",
                        {},
                        json.dumps({"operation_mode": "simulation"}).encode("utf-8"),
                    )
                    self.assertTrue(raw_mode.startswith(b"HTTP/1.1 200"))
                    self.assertEqual(writes, [])

                    # 7. POST /api/backup/restore succeeds in active mode when single-writer is off and no alarm is active
                    app.config_store.update({
                        "operation_mode": "active",
                        "safety": {"external_controller_active": False},
                    })
                    raw_ok = await route_request(app, "POST", "/api/backup/restore", {}, b"{}")
                    self.assertTrue(raw_ok.startswith(b"HTTP/1.1 200"), f"Expected 200, got {raw_ok[:80]!r}")
                    body_ok = json.loads(raw_ok.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                    self.assertTrue(body_ok["ok"])
                    self.assertEqual(body_ok["config"]["operation_mode"], "simulation")
                    self.assertEqual(dict(writes)["number.offset_s1"], 1.5)
                finally:
                    type(app.ha).is_connected_to_ha = orig_prop

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
