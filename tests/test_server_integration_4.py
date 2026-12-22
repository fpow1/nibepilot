"""NibePilot server integration tests, part 4 of 4 (split from test_nibepilot.py in v1.9.22)."""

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
from backend.ha_client import HomeAssistantClient  # noqa: E402
from backend.engine.safety_validator import SafetyValidator  # noqa: E402
from backend.main import (  # noqa: E402
    HttpRequestError,
    NibePilotApp,
    _read_http_request,
    route_request,
)



class NibePilotServerIntegrationTests4(unittest.TestCase):
    def test_http_server_hardening_trailers_early_auth_path_relative_and_generic_500(self) -> None:
        import time
        import backend.main as main_mod
        from backend.main import MAX_TRAILER_BYTES, MAX_TRAILER_LINES, handle_http_client

        class _FakeWriter:
            def __init__(self, peer_ip: str = "203.0.113.10") -> None:
                self._peer = (peer_ip, 54321)
                self.buf = bytearray()
                self.closed = False

            def get_extra_info(self, name: str):
                if name == "peername":
                    return self._peer
                return None

            def write(self, data: bytes) -> None:
                self.buf.extend(data)

            async def drain(self) -> None:
                return None

            def close(self) -> None:
                self.closed = True

            async def wait_closed(self) -> None:
                return None

        async def _run() -> None:
            # 1. Chunked trailers: valid trailer OK, too many lines / too large bytes -> 413, slow body -> 408
            r_ok = asyncio.StreamReader()
            r_ok.feed_data(
                b"POST /api/config HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n"
                b"2\r\n{}\r\n0\r\nX-Trailer: ok\r\n\r\n"
            )
            r_ok.feed_eof()
            _, _, _, body_ok = await _read_http_request(r_ok)  # type: ignore[misc]
            self.assertEqual(body_ok, b"{}")

            r_many = asyncio.StreamReader()
            trailers_many = b"".join(f"X-T-{i}: 1\r\n".encode("ascii") for i in range(MAX_TRAILER_LINES + 1))
            r_many.feed_data(
                b"POST /api/config HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n"
                b"0\r\n" + trailers_many + b"\r\n"
            )
            r_many.feed_eof()
            with self.assertRaises(HttpRequestError) as ctx_many:
                await _read_http_request(r_many)
            self.assertEqual(ctx_many.exception.status, 413)

            r_big = asyncio.StreamReader()
            big_trailer = b"X-Big: " + (b"a" * (MAX_TRAILER_BYTES + 16)) + b"\r\n"
            r_big.feed_data(
                b"POST /api/config HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n"
                b"0\r\n" + big_trailer + b"\r\n"
            )
            r_big.feed_eof()
            with self.assertRaises(HttpRequestError) as ctx_big:
                await _read_http_request(r_big)
            self.assertEqual(ctx_big.exception.status, 413)

            r_slow = asyncio.StreamReader()
            r_slow.feed_data(b"POST /api/config HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nab")
            # Intentionally no EOF and incomplete chunk to trigger total request timeout
            with self.assertRaises(HttpRequestError) as ctx_slow:
                await _read_http_request(r_slow, total_timeout=0.05)
            self.assertEqual(ctx_slow.exception.status, 408)

            # 2. Early auth BEFORE reading body/trailers in supervisor (403) and external (401), /api/health & valid Bearer allowed
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                await app.initialize()

                # Supervisor mode rejects non-ingress peer before waiting for 500 KB body
                app.ha.mode = "supervisor"
                r_sup = asyncio.StreamReader()
                r_sup.feed_data(b"POST /api/config HTTP/1.1\r\nHost: localhost\r\nContent-Length: 500000\r\n\r\n")
                w_sup = _FakeWriter("198.51.100.42")
                t0 = time.monotonic()
                await asyncio.wait_for(handle_http_client(app, r_sup, w_sup), timeout=1.0)
                self.assertLess(time.monotonic() - t0, 1.0)
                self.assertTrue(bytes(w_sup.buf).startswith(b"HTTP/1.1 403 Forbidden"))

                # External mode rejects unauthenticated non-ingress peer before body
                app.ha.mode = "external"
                app.ha.token = "secret-ha-token"
                r_ext = asyncio.StreamReader()
                r_ext.feed_data(
                    b"POST /api/config HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer wrong\r\nContent-Length: 500000\r\n\r\n"
                )
                w_ext = _FakeWriter("198.51.100.42")
                await asyncio.wait_for(handle_http_client(app, r_ext, w_ext), timeout=1.0)
                self.assertTrue(bytes(w_ext.buf).startswith(b"HTTP/1.1 401 Unauthorized"))

                # GET /api/health still succeeds unauthenticated from non-ingress peer
                r_health = asyncio.StreamReader()
                r_health.feed_data(b"GET /api/health HTTP/1.1\r\nHost: localhost\r\n\r\n")
                r_health.feed_eof()
                w_health = _FakeWriter("198.51.100.42")
                await handle_http_client(app, r_health, w_health)
                self.assertTrue(bytes(w_health.buf).startswith(b"HTTP/1.1 200 OK"))

                # POST /api/health does NOT bypass auth and rejects before body
                app.ha.mode = "supervisor"
                r_post_health_sup = asyncio.StreamReader()
                r_post_health_sup.feed_data(b"POST /api/health HTTP/1.1\r\nHost: localhost\r\nContent-Length: 500000\r\n\r\n")
                w_post_health_sup = _FakeWriter("198.51.100.42")
                await asyncio.wait_for(handle_http_client(app, r_post_health_sup, w_post_health_sup), timeout=1.0)
                self.assertTrue(bytes(w_post_health_sup.buf).startswith(b"HTTP/1.1 403 Forbidden"))

                app.ha.mode = "external"
                r_post_health_ext = asyncio.StreamReader()
                r_post_health_ext.feed_data(b"POST /api/health HTTP/1.1\r\nHost: localhost\r\nContent-Length: 500000\r\n\r\n")
                w_post_health_ext = _FakeWriter("198.51.100.42")
                await asyncio.wait_for(handle_http_client(app, r_post_health_ext, w_post_health_ext), timeout=1.0)
                self.assertTrue(bytes(w_post_health_ext.buf).startswith(b"HTTP/1.1 401 Unauthorized"))

                # External mode with valid Bearer token proceeds cleanly
                r_auth_ok = asyncio.StreamReader()
                r_auth_ok.feed_data(
                    b"GET /api/config HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer secret-ha-token\r\n\r\n"
                )
                r_auth_ok.feed_eof()
                w_auth_ok = _FakeWriter("198.51.100.42")
                await handle_http_client(app, r_auth_ok, w_auth_ok)
                self.assertTrue(bytes(w_auth_ok.buf).startswith(b"HTTP/1.1 200 OK"))

                # 3. Path traversal containment with relative_to() blocks sibling prefix dir (frontend-extra)
                fe_root = Path(tmpdir) / "frontend"
                fe_extra = Path(tmpdir) / "frontend-extra"
                fe_root.mkdir()
                fe_extra.mkdir()
                (fe_root / "index.html").write_text("<html>ok</html>", encoding="utf-8")
                (fe_extra / "secret.txt").write_text("SECRET_DATA", encoding="utf-8")
                orig_fe = main_mod.FRONTEND_DIR
                main_mod.FRONTEND_DIR = fe_root
                try:
                    raw_sib = await route_request(app, "GET", "/../frontend-extra/secret.txt", {}, b"")
                    self.assertIn(b"404 Not Found", raw_sib.split(b"\r\n\r\n", 1)[0])
                    self.assertNotIn(b"SECRET_DATA", raw_sib)
                    raw_idx = await route_request(app, "GET", "/index.html", {}, b"")
                    self.assertIn(b"200 OK", raw_idx.split(b"\r\n\r\n", 1)[0])
                finally:
                    main_mod.FRONTEND_DIR = orig_fe

                # 4. Generic 500 error omits internal exception string (paths/tokens)
                app.ha.mode = "demo_simulator"
                orig_route = main_mod.route_request

                async def _boom(*args, **kwargs):
                    raise RuntimeError("/secret/internal/path HA_TOKEN=leaked")

                main_mod.route_request = _boom  # type: ignore[assignment]
                try:
                    r_500 = asyncio.StreamReader()
                    r_500.feed_data(b"GET /api/config HTTP/1.1\r\nHost: localhost\r\n\r\n")
                    r_500.feed_eof()
                    w_500 = _FakeWriter("127.0.0.1")
                    with self.assertLogs("nibepilot", level="ERROR"):
                        await handle_http_client(app, r_500, w_500)
                    raw_500 = bytes(w_500.buf)
                    self.assertTrue(raw_500.startswith(b"HTTP/1.1 500 Internal Server Error"))
                    payload_500 = json.loads(raw_500.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                    self.assertEqual(payload_500, {"error": "Internal server error"})
                    self.assertNotIn(b"/secret/internal/path", raw_500)
                    self.assertNotIn(b"HA_TOKEN", raw_500)
                finally:
                    main_mod.route_request = orig_route  # type: ignore[assignment]

        asyncio.run(_run())

    def test_nibe_write_helpers_require_write_context_and_away_helper_isolated(self) -> None:
        async def _run() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://mock-ha"
            ha.token = "mock-token"
            ha.mode = "supervisor"
            ha._last_states_cache = {
                "number.offset_s1": {
                    "entity_id": "number.offset_s1",
                    "state": "0",
                    "attributes": {"friendly_name": "Offset S1", "min": -10, "max": 10, "step": 1},
                },
                "switch.allow_heating": {
                    "entity_id": "switch.allow_heating",
                    "state": "off",
                    "attributes": {"friendly_name": "Allow heating"},
                },
                "select.s1256_hw_mode": {
                    "entity_id": "select.s1256_hw_mode",
                    "state": "Normal",
                    "attributes": {"friendly_name": "Hot water mode", "options": ["Economy", "Normal", "Luxury"]},
                },
                "input_boolean.home_away": {
                    "entity_id": "input_boolean.home_away",
                    "state": "off",
                    "attributes": {"friendly_name": "Home Away"},
                },
            }
            posts = []

            async def _fake_http(method: str, path: str, payload=None):
                if method == "POST":
                    posts.append((path, payload))
                if method == "GET" and path.startswith("/states/"):
                    return ha._last_states_cache.get(path.split("/states/", 1)[1]) or {}
                return {}

            ha._http = _fake_http  # type: ignore[method-assign]

            # 1. Direct calls to Nibe write helpers without _WRITE_CTX fail closed (0 POSTs)
            self.assertFalse(await ha._set_number_if_changed("number.offset_s1", 2.0))
            self.assertFalse(await ha._trigger_entity_if_changed("switch.allow_heating", True))
            self.assertFalse(await ha._select_option_fuzzy_if_changed("select.s1256_hw_mode", "economy"))
            self.assertEqual(posts, [])

            # 2. away_mode_entity uses isolated helper cleanly without affecting Nibe context guard
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["operation_mode"] = "active"
            cfg["entities"]["away_mode_entity"] = "input_boolean.home_away"
            await ha.sync_quick_modes_to_ha(cfg, {"away_mode_enabled": True}, telemetry={"alarm_active": False, "alarm_unknown": False})
            self.assertEqual(posts, [("/services/input_boolean/turn_on", {"entity_id": "input_boolean.home_away"})])

            # Non-switch/input_boolean domain in away_mode_entity (e.g. Nibe number.*) is ignored
            posts.clear()
            cfg["entities"]["away_mode_entity"] = "number.offset_s1"
            await ha.sync_quick_modes_to_ha(cfg, {"away_mode_enabled": False}, telemetry={"alarm_active": False, "alarm_unknown": False})
            self.assertEqual(posts, [])

        asyncio.run(_run())

    def test_fix_197_p1_auto_connection_migrates_to_model_default(self) -> None:
        """P1 (v1.9.7): legacy connection_type 'auto' must not block all writes.

        At load/update time 'auto' resolves to the pump model's default local
        connection (F1245 -> nibegw, S1256 -> modbus_tcp) and the profile
        verifies; a custom/unknown model keeps 'auto' (fail-closed). An
        unambiguous discovery also persists the detected connection.
        """
        from backend.entity_specs import resolve_mapping_profile
        from backend.main import NibePilotApp, route_request

        # 1. Load-time migration from a raw config.json with "auto"
        with tempfile.TemporaryDirectory() as tmpdir:
            Path(tmpdir, "config.json").write_text(
                json.dumps({
                    "operation_mode": "active",
                    "pump_profile": {
                        "model_id": "f1245",
                        "model_name": "Nibe F1245",
                        "pump_series": "f_series",
                        "connection_type": "auto",
                    },
                }),
                encoding="utf-8",
            )
            cs = ConfigStore(data_dir=tmpdir)
            loaded = cs.get()
            self.assertEqual(loaded["pump_profile"]["connection_type"], "nibegw")
            self.assertTrue(resolve_mapping_profile(loaded)["verified"])

        with tempfile.TemporaryDirectory() as tmpdir:
            Path(tmpdir, "config.json").write_text(
                json.dumps({
                    "pump_profile": {
                        "model_id": "s1256",
                        "model_name": "Nibe S1256",
                        "pump_series": "s_series",
                        "connection_type": "auto",
                    },
                }),
                encoding="utf-8",
            )
            cs = ConfigStore(data_dir=tmpdir)
            loaded = cs.get()
            self.assertEqual(loaded["pump_profile"]["connection_type"], "modbus_tcp")
            self.assertTrue(resolve_mapping_profile(loaded)["verified"])

        # 2. Custom/unknown model: "auto" stays "auto" and unverified
        with tempfile.TemporaryDirectory() as tmpdir:
            Path(tmpdir, "config.json").write_text(
                json.dumps({
                    "pump_profile": {
                        "model_id": "custom",
                        "model_name": "Annan",
                        "pump_series": "auto",
                        "connection_type": "auto",
                    },
                }),
                encoding="utf-8",
            )
            cs = ConfigStore(data_dir=tmpdir)
            loaded = cs.get()
            self.assertEqual(loaded["pump_profile"]["connection_type"], "auto")
            self.assertFalse(resolve_mapping_profile(loaded)["verified"])

        # 3. update() migrates "auto" as well, and explicit choices are kept
        with tempfile.TemporaryDirectory() as tmpdir:
            cs = ConfigStore(data_dir=tmpdir)
            updated = cs.update({"pump_profile": {"connection_type": "auto"}})
            self.assertEqual(updated["pump_profile"]["connection_type"], "nibegw")
            updated = cs.update({"pump_profile": {"connection_type": "myuplink"}})
            self.assertEqual(updated["pump_profile"]["connection_type"], "myuplink")

        # 4. /api/discover persists an unambiguously detected profile for a
        # stored "auto" config (custom model, F-signature entities only)
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                await app.initialize()
                app.config_store.update({
                    "pump_profile": {
                        "model_id": "custom",
                        "model_name": "Annan",
                        "pump_series": "auto",
                        "connection_type": "auto",
                    },
                })
                self.assertEqual(
                    app.config_store.get()["pump_profile"]["connection_type"], "auto"
                )

                async def _fake_list():
                    return [
                        {"entity_id": "sensor.nibe_40004", "friendly_name": "Nibe F Outdoor 40004", "unit": "°C"},
                        {"entity_id": "number.nibe_47011", "friendly_name": "Nibe F Curve offset 47011", "unit": ""},
                        {"entity_id": "sensor.nibe_43005", "friendly_name": "Nibe F Degree minutes 43005", "unit": "DM"},
                        {"entity_id": "sensor.nibe_45001", "friendly_name": "Nibe F Alarm 45001", "unit": ""},
                    ]

                app.ha.list_entities = _fake_list  # type: ignore[method-assign]
                raw = await route_request(app, "POST", "/api/discover", {}, b"{}")
                body = json.loads(raw.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                self.assertEqual(body["detected_connection"], "nibegw")
                self.assertTrue(body["profile_verified"])
                self.assertEqual(body.get("connection_type_migrated_from_auto"), "nibegw")
                self.assertEqual(
                    app.config_store.get()["pump_profile"]["connection_type"], "nibegw"
                )
                # The detected series is persisted too: nibegw only verifies
                # with a known F-series.
                self.assertEqual(
                    app.config_store.get()["pump_profile"]["pump_series"], "f_series"
                )
                self.assertTrue(
                    resolve_mapping_profile(app.config_store.get())["verified"]
                )

        asyncio.run(_run())

    def test_fix_199_myuplink_auto_migration(self) -> None:
        """v1.9.9: a myUplink user with connection_type 'auto' must NOT flip
        to the model default (modbus_tcp for S-series).

        Reported after 1.9.8 (Oscar Sandstedt, F2050 + VVM S325): all
        entities and graphs disappeared, because 'auto' migrated blindly
        to modbus_tcp and myUplink ids then failed profile validation.
        The migration now checks the already-configured entities first:
        name-based myUplink parameters (no register number) migrate to
        'myuplink'; without such traces the model default still applies;
        F1245 still migrates to nibegw. Discovery with myUplink entities
        also persists 'myuplink'.
        """
        import asyncio

        from backend.entity_specs import (
            detect_myuplink_config_entities,
            resolve_mapping_profile,
        )
        from backend.ha_client import HomeAssistantClient
        from backend.main import NibePilotApp, route_request

        myuplink_entities = {
            "outdoor_temp": "sensor.nibe_s325_current_outd_temp_bt1",
            "supply_temp_s1": "sensor.nibe_s325_supply_line_bt2",
            "calc_supply_s1": "sensor.nibe_s325_calculated_supply_climate_system_1",
            "degree_minutes": "sensor.nibe_s325_degree_minutes",
            "degree_minutes_write": "number.nibe_s325_current_value",
            "curve_offset_s1": "number.nibe_s325_heating_offset_climate_system_1",
            "hotwater_demand_mode": "select.nibe_s325_comfort_mode",
            "allow_heating_switch": "switch.nibe_s325_allow_heating",
        }
        modbus_entities = {
            "outdoor_temp": "sensor.nibe_30002",
            "supply_temp_s1": "sensor.nibe_30005",
            "degree_minutes": "sensor.degree_minutes_40012",
            "curve_offset_s1": "number.nibe_40031",
        }

        # Detection helper, unit level
        self.assertTrue(detect_myuplink_config_entities(myuplink_entities)[0])
        self.assertFalse(detect_myuplink_config_entities(modbus_entities)[0])
        self.assertFalse(detect_myuplink_config_entities({})[0])
        # A single bare register id (valid under both profiles) must NOT
        # decide the migration on its own.
        self.assertFalse(
            detect_myuplink_config_entities(
                {"degree_minutes": "sensor.degree_minutes_40012"}
            )[0]
        )
        # Mixed myUplink + local ids stay ambiguous -> model default.
        mixed = dict(myuplink_entities)
        mixed["outdoor_temp"] = "sensor.nibe_30002"
        self.assertFalse(detect_myuplink_config_entities(mixed)[0])

        def _load_auto_config(model_id, entities):
            with tempfile.TemporaryDirectory() as tmpdir:
                Path(tmpdir, "config.json").write_text(
                    json.dumps({
                        "pump_profile": {
                            "model_id": model_id,
                            "connection_type": "auto",
                        },
                        "entities": entities,
                    }),
                    encoding="utf-8",
                )
                return ConfigStore(data_dir=tmpdir).get()

        # (a) S1256 + F2050/VVM S325 with 'auto' + myUplink entities
        #     -> myuplink, profile verified.
        for model_id in ("s1256", "f2050_vvm_s"):
            loaded = _load_auto_config(model_id, myuplink_entities)
            self.assertEqual(
                loaded["pump_profile"]["connection_type"], "myuplink", model_id
            )
            self.assertTrue(resolve_mapping_profile(loaded)["verified"], model_id)

        # (a2) F1245 with 'auto' + myUplink entities -> myuplink too.
        loaded = _load_auto_config("f1245", myuplink_entities)
        self.assertEqual(loaded["pump_profile"]["connection_type"], "myuplink")
        self.assertTrue(resolve_mapping_profile(loaded)["verified"])

        # (b) Same S-models with 'auto' and no myUplink traces
        #     -> model default modbus_tcp, as before.
        for entities in ({}, modbus_entities):
            loaded = _load_auto_config("s1256", entities)
            self.assertEqual(loaded["pump_profile"]["connection_type"], "modbus_tcp")
            self.assertTrue(resolve_mapping_profile(loaded)["verified"])
            loaded = _load_auto_config("f2050_vvm_s", entities)
            self.assertEqual(loaded["pump_profile"]["connection_type"], "modbus_tcp")

        # (c) F1245 with 'auto' and no myUplink traces -> nibegw, as before.
        loaded = _load_auto_config("f1245", {})
        self.assertEqual(loaded["pump_profile"]["connection_type"], "nibegw")
        self.assertTrue(resolve_mapping_profile(loaded)["verified"])

        # (a3) After the myUplink migration, discovery actually finds the
        #      myUplink entities (the 1.9.8 symptom was zero matches).
        async def _discover_myuplink() -> None:
            ha = HomeAssistantClient()
            ha.base_url = "http://mock-ha"
            ha.token = "mock-token"
            fake_list = [
                {
                    "entity_id": "number.nibe_s325_current_value",
                    "friendly_name": "current value",
                    "unit": "DM",
                },
                {
                    "entity_id": "number.nibe_s325_heating_offset_climate_system_1",
                    "friendly_name": "Heating offset climate system 1",
                    "unit": "",
                },
                {
                    "entity_id": "select.nibe_s325_comfort_mode",
                    "friendly_name": "comfort mode",
                    "unit": "",
                },
                {
                    "entity_id": "sensor.nibe_s325_calculated_supply_climate_system_1",
                    "friendly_name": "Calculated supply climate system 1",
                    "unit": "°C",
                },
                {
                    "entity_id": "sensor.nibe_s325_supply_line_bt2",
                    "friendly_name": "Supply line (BT2)",
                    "unit": "°C",
                },
                {
                    "entity_id": "sensor.nibe_s325_degree_minutes",
                    "friendly_name": "Degree minutes",
                    "unit": "DM",
                },
                {
                    "entity_id": "sensor.nibe_s325_current_outd_temp_bt1",
                    "friendly_name": "Current outd temp (BT1)",
                    "unit": "°C",
                },
                {
                    "entity_id": "switch.nibe_s325_allow_heating",
                    "friendly_name": "Allow heating",
                    "unit": "",
                },
            ]

            async def _fake_list():
                return list(fake_list)

            ha.list_entities = _fake_list  # type: ignore[method-assign]
            disc = await ha.auto_discover(
                connection_type="myuplink",
                pump_series="s_series",
                model_id="f2050_vvm_s",
            )
            matched = disc["matched_entities"]
            self.assertEqual(
                matched.get("supply_temp_s1"), "sensor.nibe_s325_supply_line_bt2"
            )
            self.assertEqual(
                matched.get("calc_supply_s1"),
                "sensor.nibe_s325_calculated_supply_climate_system_1",
            )
            self.assertEqual(
                matched.get("degree_minutes"), "sensor.nibe_s325_degree_minutes"
            )
            self.assertEqual(
                matched.get("degree_minutes_write"), "number.nibe_s325_current_value"
            )
            self.assertEqual(
                matched.get("curve_offset_s1"),
                "number.nibe_s325_heating_offset_climate_system_1",
            )

        asyncio.run(_discover_myuplink())

        # (d) /api/discover persists 'myuplink' for a stored 'auto' config,
        #     and also when the request itself asked for 'auto' even though
        #     the stored value is already a (wrong) v1.9.8 migration guess.
        async def _run_discover() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                await app.initialize()
                app.config_store.update({
                    "pump_profile": {
                        "model_id": "custom",
                        "model_name": "Annan",
                        "pump_series": "auto",
                        "connection_type": "auto",
                    },
                })

                async def _fake_list():
                    return [
                        {
                            "entity_id": "sensor.nibe_s325_supply_line_bt2",
                            "friendly_name": "Supply line (BT2)",
                            "unit": "°C",
                        },
                        {
                            "entity_id": "number.nibe_s325_heating_offset_climate_system_1",
                            "friendly_name": "Heating offset climate system 1",
                            "unit": "",
                        },
                        {
                            "entity_id": "sensor.nibe_s325_calculated_supply_climate_system_1",
                            "friendly_name": "Calculated supply climate system 1",
                            "unit": "°C",
                        },
                        {
                            "entity_id": "sensor.nibe_s325_degree_minutes",
                            "friendly_name": "Degree minutes",
                            "unit": "DM",
                        },
                    ]

                app.ha.list_entities = _fake_list  # type: ignore[method-assign]
                raw = await route_request(app, "POST", "/api/discover", {}, b"{}")
                body = json.loads(raw.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                self.assertEqual(body["detected_connection"], "myuplink")
                self.assertTrue(body["profile_verified"])
                self.assertEqual(
                    body.get("connection_type_migrated_from_auto"), "myuplink"
                )
                self.assertEqual(
                    app.config_store.get()["pump_profile"]["connection_type"],
                    "myuplink",
                )
                self.assertTrue(
                    resolve_mapping_profile(app.config_store.get())["verified"]
                )

            # Stored value is the v1.9.8 guess (modbus_tcp) but the guide
            # asked for 'auto' -> live HA evidence wins, myuplink persists.
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                await app.initialize()
                app.config_store.update({
                    "pump_profile": {
                        "model_id": "f2050_vvm_s",
                        "model_name": "Nibe F2050 + VVM S320/S325/S500",
                        "pump_series": "s_series",
                        "connection_type": "modbus_tcp",
                    },
                })
                app.ha.list_entities = _fake_list  # type: ignore[method-assign]
                raw = await route_request(
                    app,
                    "POST",
                    "/api/discover",
                    {},
                    json.dumps({"connection_type": "auto"}).encode("utf-8"),
                )
                body = json.loads(raw.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
                self.assertEqual(body["detected_connection"], "myuplink")
                self.assertEqual(
                    app.config_store.get()["pump_profile"]["connection_type"],
                    "myuplink",
                )

        asyncio.run(_run_discover())

    def test_fix_1910_curve_offset_celsius_and_co2_intensity_excluded(self) -> None:
        """v1.9.10: curve offset accepts °C (Freddie's F1245 + NibeGW), grid
        CO2-intensity sensors are never discovered as indoor co2_sensor,
        and discovery never assigns the S1 offset register (47011) to S4.

        Background: since v1.9.7 the curve_offset specs forbade unit °C,
        so the real NibeGW entity number.heat_offset_s1_47011 (unit °C)
        was deactivated in Diagnostics and curve steering stopped working.
        Discovery also picked sensor.electricity_maps_co2_intensitet
        (37 g/kWh grid intensity, a normal Swedish value) as co2_sensor,
        whose spec is indoor air CO2 in ppm (200..10000). The S4 mapping
        to the S1 entity was NOT a discovery bug: the S4 rules cannot
        match 47011 and profile validation rejects register 47011 for S4
        (verified register is 47008) -- the duplicate came from a manual
        mapping, so S4 must simply be left empty with one climate system.
        """
        import asyncio

        from backend.entity_specs import (
            resolve_mapping_profile,
            validate_entity_candidate,
            validate_entity_for_profile,
            validate_runtime_entity_value,
        )
        from backend.ha_client import HomeAssistantClient

        # (a) A number entity with unit °C and register 47011 is a valid
        # curve_offset_s1 candidate and passes runtime validation.
        offset_s1 = {
            "entity_id": "number.heat_offset_s1_47011",
            "domain": "number",
            "friendly_name": "Heat offset S1",
            "state": "0",
            "unit": "°C",
            "attributes": {},
        }
        ok, reason = validate_entity_candidate(
            "curve_offset_s1", offset_s1, strict_semantic=True
        )
        self.assertTrue(ok, reason)
        value, err = validate_runtime_entity_value("curve_offset_s1", offset_s1, 2.0)
        self.assertEqual(value, 2.0)
        self.assertIsNone(err)
        # The -15..15 guard still applies: 20 is out of range.
        value, err = validate_runtime_entity_value("curve_offset_s1", offset_s1, 20.0)
        self.assertIsNone(value)
        self.assertIn("outside expected range", err or "")
        # Same for S4 with its own register 47008.
        offset_s4 = {
            "entity_id": "number.heat_offset_s4_47008",
            "domain": "number",
            "friendly_name": "Heat offset S4",
            "state": "-1",
            "unit": "°C",
            "attributes": {},
        }
        ok, reason = validate_entity_candidate(
            "curve_offset_s4", offset_s4, strict_semantic=True
        )
        self.assertTrue(ok, reason)
        # Profile validation accepts 47011 for S1 but rejects it for S4.
        profile = resolve_mapping_profile(
            {
                "pump_profile": {
                    "connection_type": "nibegw",
                    "pump_series": "f_series",
                    "model_id": "f1245",
                    "climate_systems": 1,
                }
            }
        )
        self.assertTrue(profile["verified"])
        ok, reason = validate_entity_for_profile("curve_offset_s1", offset_s1, profile)
        self.assertTrue(ok, reason)
        ok, _reason = validate_entity_for_profile("curve_offset_s4", offset_s1, profile)
        self.assertFalse(ok)

        async def _run_discover() -> None:
            ha = HomeAssistantClient()
            entities = [
                {
                    "entity_id": "sensor.nibe_40004",
                    "friendly_name": "Nibe F Outdoor 40004",
                    "unit": "°C",
                    "state": "-3.0",
                },
                {
                    "entity_id": "number.heat_offset_s1_47011",
                    "friendly_name": "Heat offset S1",
                    "unit": "°C",
                    "state": "0",
                },
                {
                    "entity_id": "number.heat_offset_s4_47008",
                    "friendly_name": "Heat offset S4",
                    "unit": "°C",
                    "state": "0",
                },
                {
                    "entity_id": "sensor.electricity_maps_co2_intensitet",
                    "friendly_name": "Electricity Maps CO2 intensitet",
                    "unit": "gCO2/kWh",
                    "state": "37",
                },
                {
                    "entity_id": "sensor.vardagsrum_co2",
                    "friendly_name": "Vardagsrum CO2",
                    "unit": "ppm",
                    "state": "720",
                },
            ]

            async def _fake_list():
                return entities

            ha.list_entities = _fake_list  # type: ignore[method-assign]
            # v1.9.11: CO2 discovery needs ventilation and the S4 offset
            # needs 4 climate systems -- state both preconditions here.
            disc = await ha.auto_discover(
                connection_type="nibegw", pump_series="f_series", model_id="f1245",
                climate_systems=4, gate_ctx={"has_flm": True},
            )
            m = disc["matched_entities"]
            # (a) Curve offset S1 is found despite the °C unit.
            self.assertEqual(m.get("curve_offset_s1"), "number.heat_offset_s1_47011")
            # (c) S4 gets its own register, never the S1 entity.
            self.assertEqual(m.get("curve_offset_s4"), "number.heat_offset_s4_47008")
            # (b) Indoor CO2 wins; the grid intensity sensor is never picked.
            self.assertEqual(m.get("co2_sensor"), "sensor.vardagsrum_co2")

            # Only the intensity sensor present: co2_sensor stays empty.
            only_intensity = [
                e for e in entities if e["entity_id"] != "sensor.vardagsrum_co2"
            ]

            async def _fake_list2():
                return only_intensity

            ha.list_entities = _fake_list2  # type: ignore[method-assign]
            disc2 = await ha.auto_discover(
                connection_type="nibegw", pump_series="f_series", model_id="f1245",
                climate_systems=4, gate_ctx={"has_flm": True},
            )
            self.assertNotIn("co2_sensor", disc2["matched_entities"])

            # Only the S1 offset entity present: S4 stays empty, it is
            # never filled with the S1 entity.
            only_s1 = [
                e
                for e in entities
                if e["entity_id"] != "number.heat_offset_s4_47008"
            ]

            async def _fake_list3():
                return only_s1

            ha.list_entities = _fake_list3  # type: ignore[method-assign]
            disc3 = await ha.auto_discover(
                connection_type="nibegw", pump_series="f_series", model_id="f1245",
                climate_systems=4, gate_ctx={"has_flm": True},
            )
            m3 = disc3["matched_entities"]
            self.assertEqual(m3.get("curve_offset_s1"), "number.heat_offset_s1_47011")
            self.assertNotIn("curve_offset_s4", m3)

        asyncio.run(_run_discover())

    def test_fix_1911_co2_logic_gated_discovery_and_load_cleanup(self) -> None:
        """v1.9.11: gated discovery + load cleanup for disabled functions.

        Verified re-mapping path (Freddie, F1245 + NibeGW): the backend
        1.9.10 exclude already kept sensor.electricity_maps_co2_intensitet
        out of auto_discover, and the frontend has no auto-assign -- the
        mapping came back because the CO2 field is hidden when the pump
        has no ventilation, so "clear all" could not clear it: the hidden
        value survived in the draft, discovery only fills empty keys, and
        saving re-persisted it. The frontend picker DID still recommend
        the grid sensor (its co2 filter matched "co2" in the id).
        Fixes: (1) the picker filter excludes grid/intensity sensors,
        (2) discovery skips every key whose function is disabled, using
        the same activation conditions as the UI field list, (3) loading
        clears a stored grid-CO2 mapping and any mapping for a currently
        disabled function, with a visible load warning, and (4) a gated
        field with a stored mapping is still shown in the UI so it can
        be cleared (forms.js; the shared gate helpers are covered here).
        """
        import asyncio
        import json
        import tempfile
        from pathlib import Path

        from backend.entity_specs import entity_key_active, gate_context_from_config
        from backend.ha_client import HomeAssistantClient

        # --- discovery gating: Freddie-like F1245 + extras ---
        entities = [
            {"entity_id": "sensor.nibe_bt1_outdoor_40004", "friendly_name": "Nibe BT1 40004", "unit": "°C", "state": "-7.0"},
            {"entity_id": "number.heat_offset_s1_47011", "friendly_name": "Heat offset S1", "unit": "°C", "state": "2"},
            {"entity_id": "number.heat_offset_s2_47010", "friendly_name": "Heat offset S2", "unit": "°C", "state": "0"},
            {"entity_id": "sensor.electricity_maps_co2_intensitet", "friendly_name": "Electricity Maps CO2 intensitet", "unit": "gCO2/kWh", "state": "35"},
            {"entity_id": "sensor.vardagsrum_co2", "friendly_name": "Vardagsrum CO2", "unit": "ppm", "state": "720"},
            {"entity_id": "sensor.badrum_humidity", "friendly_name": "Badrum humidity", "unit": "%", "state": "55"},
            {"entity_id": "sensor.nibe_bt20_franluft_40025", "friendly_name": "BT20 Frånluft", "unit": "°C", "state": "21.0"},
            {"entity_id": "sensor.nibe_bt21_avluft_40026", "friendly_name": "BT21 Avluft", "unit": "°C", "state": "5.0"},
            {"entity_id": "select.nibe_fan_speed_47260", "friendly_name": "Fan speed", "unit": "", "state": "Normal"},
            {"entity_id": "sensor.borrhal_2_in", "friendly_name": "Köldbärare in borrhål 2", "unit": "°C", "state": "3.0"},
            {"entity_id": "sensor.borrhal_2_ut", "friendly_name": "Köldbärare ut borrhål 2", "unit": "°C", "state": "0.2"},
            {"entity_id": "sensor.compressor_state_43427", "friendly_name": "Compressor State EP14 43427", "unit": "", "state": "60"},
            {"entity_id": "sensor.compressor_freq_43136", "friendly_name": "Compressor frequency 43136", "unit": "Hz", "state": "55.0"},
            {"entity_id": "number.stop_temperature_hw_eco_47049", "friendly_name": "Stopptemp Ekonomi 47049", "unit": "°C", "state": "46"},
            {"entity_id": "number.period_hw_47134", "friendly_name": "Period HW 47134", "unit": "", "state": "0"},
            {"entity_id": "number.nibe_rmu_10060", "friendly_name": "Nibe RMU S1 10060", "unit": "°C", "state": "21.0"},
        ]

        async def _run_discover() -> None:
            ha = HomeAssistantClient()

            async def _fake_list():
                return list(entities)

            ha.list_entities = _fake_list  # type: ignore[method-assign]
            base = dict(connection_type="nibegw", pump_series="f_series", model_id="f1245")

            # Default Freddie setup: ground source, 1 climate system,
            # 1 borehole, no FLM, VV-AI, RMU-40 off.
            disc = await ha.auto_discover(**base)
            m = disc["matched_entities"]
            self.assertEqual(m.get("curve_offset_s1"), "number.heat_offset_s1_47011")
            self.assertEqual(m.get("outdoor_temp"), "sensor.nibe_bt1_outdoor_40004")
            self.assertEqual(m.get("compressor_state"), "sensor.compressor_state_43427")
            self.assertEqual(m.get("hotwater_period"), "number.period_hw_47134")
            self.assertEqual(m.get("hw_stop_eco"), "number.stop_temperature_hw_eco_47049")
            # Disabled functions are never mapped, even when a matching
            # entity exists -- including the grid CO2 sensor.
            self.assertNotIn("co2_sensor", m)
            self.assertNotIn("humidity_sensor", m)
            self.assertNotIn("exhaust_temp", m)
            self.assertNotIn("extract_temp", m)
            self.assertNotIn("fan_speed_mode", m)
            self.assertNotIn("curve_offset_s2", m)
            self.assertNotIn("brine_in_2", m)
            self.assertNotIn("brine_out_2", m)
            self.assertNotIn("compressor_freq", m)
            self.assertNotIn("rmu40_sensor_s1", m)

            # Ventilation on (FLM): the real indoor CO2 sensor is found,
            # the grid intensity sensor is still never picked.
            disc_vent = await ha.auto_discover(**base, gate_ctx={"has_flm": True})
            mv = disc_vent["matched_entities"]
            self.assertEqual(mv.get("co2_sensor"), "sensor.vardagsrum_co2")
            self.assertEqual(mv.get("humidity_sensor"), "sensor.badrum_humidity")
            self.assertEqual(mv.get("exhaust_temp"), "sensor.nibe_bt20_franluft_40025")
            self.assertEqual(mv.get("extract_temp"), "sensor.nibe_bt21_avluft_40026")
            self.assertEqual(mv.get("fan_speed_mode"), "select.nibe_fan_speed_47260")

            # Only the grid sensor present, ventilation on: still empty.
            only_grid = [e for e in entities if e["entity_id"] != "sensor.vardagsrum_co2"]

            async def _fake_grid():
                return only_grid

            ha.list_entities = _fake_grid  # type: ignore[method-assign]
            disc_grid = await ha.auto_discover(**base, gate_ctx={"has_flm": True})
            self.assertNotIn("co2_sensor", disc_grid["matched_entities"])

            # 2 climate systems + 2 boreholes + RMU-40 on: S2, borehole 2
            # and RMU-40 are discovered.
            ha.list_entities = _fake_list  # type: ignore[method-assign]
            disc2 = await ha.auto_discover(
                **base,
                climate_systems=2,
                gate_ctx={"boreholes": 2, "rmu_enabled": True},
            )
            m2 = disc2["matched_entities"]
            self.assertEqual(m2.get("curve_offset_s2"), "number.heat_offset_s2_47010")
            self.assertEqual(m2.get("brine_in_2"), "sensor.borrhal_2_in")
            self.assertEqual(m2.get("rmu40_sensor_s1"), "number.nibe_rmu_10060")

            # price_levels hot-water strategy: hotwater_period stays active on
            # NibeGW for every strategy (v1.9.45, #69), while VV-AI-only stop
            # temps stay empty.
            disc_pl = await ha.auto_discover(**base, gate_ctx={"hw_strategy": "price_levels"})
            mpl = disc_pl["matched_entities"]
            self.assertEqual(mpl.get("hotwater_period"), "number.period_hw_47134")
            self.assertNotIn("hw_stop_eco", mpl)

            # Gate helpers mirror the UI conditions directly.
            ctx_off = gate_context_from_config({"pump_profile": {"model_id": "f1245"}})
            self.assertFalse(entity_key_active("co2_sensor", ctx_off))
            self.assertFalse(entity_key_active("curve_offset_s2", ctx_off))
            self.assertTrue(entity_key_active("curve_offset_s1", ctx_off))
            self.assertTrue(entity_key_active("brine_in", ctx_off))
            ctx_on = gate_context_from_config(
                {"pump_profile": {"model_id": "f1245", "has_flm": True, "climate_systems": 2}}
            )
            self.assertTrue(entity_key_active("co2_sensor", ctx_on))
            self.assertTrue(entity_key_active("curve_offset_s2", ctx_on))

        asyncio.run(_run_discover())

        # --- load cleanup: stale mappings are cleared with warnings ---
        def _load_raw(raw):
            with tempfile.TemporaryDirectory() as tmpdir:
                Path(tmpdir, "config.json").write_text(json.dumps(raw), encoding="utf-8")
                cs = ConfigStore(data_dir=tmpdir)
                return cs.get(), list(cs.load_warnings)

        raw = {
            "operation_mode": "active",
            "pump_profile": {
                "model_id": "f1245",
                "model_name": "Nibe F1245",
                "pump_series": "f_series",
                "pump_type": "ground",
                "compressor_type": "on_off",
                "connection_type": "nibegw",
                "climate_systems": 1,
                "boreholes": 1,
                "has_flm": False,
            },
            "entities": {
                "co2_sensor": "sensor.electricity_maps_co2_intensitet",
                "curve_offset_s1": "number.heat_offset_s1_47011",
                "curve_offset_s2": "number.heat_offset_s2_47010",
                "exhaust_temp": "sensor.nibe_bt20_franluft_40025",
                "outdoor_temp": "sensor.nibe_bt1_outdoor_40004",
            },
        }
        loaded, warnings = _load_raw(raw)
        ent = loaded["entities"]
        # Grid CO2 mapping and disabled-function mappings are cleared...
        self.assertEqual(ent["co2_sensor"], "")
        self.assertEqual(ent["curve_offset_s2"], "")
        self.assertEqual(ent["exhaust_temp"], "")
        # ...with a visible (not silent) warning each...
        self.assertTrue(any("'co2_sensor'" in w for w in warnings))
        self.assertTrue(any("'curve_offset_s2'" in w for w in warnings))
        self.assertTrue(any("'exhaust_temp'" in w for w in warnings))
        # ...while mappings for enabled functions survive untouched...
        self.assertEqual(ent["curve_offset_s1"], "number.heat_offset_s1_47011")
        self.assertEqual(ent["outdoor_temp"], "sensor.nibe_bt1_outdoor_40004")
        # ...and a harmless cleanup does not force simulation.
        self.assertEqual(loaded["operation_mode"], "active")

        # A real indoor CO2 sensor survives load when ventilation is on,
        # but the grid sensor is cleared even then.
        raw_vent = copy.deepcopy(raw)
        raw_vent["pump_profile"]["has_flm"] = True
        raw_vent["entities"]["co2_sensor"] = "sensor.vardagsrum_co2"
        raw_vent["entities"]["curve_offset_s2"] = ""
        raw_vent["entities"]["exhaust_temp"] = ""
        loaded_v, _warnings_v = _load_raw(raw_vent)
        self.assertEqual(loaded_v["entities"]["co2_sensor"], "sensor.vardagsrum_co2")
        raw_vent["entities"]["co2_sensor"] = "sensor.electricity_maps_co2_intensitet"
        loaded_g, warnings_g = _load_raw(raw_vent)
        self.assertEqual(loaded_g["entities"]["co2_sensor"], "")
        self.assertTrue(any("'co2_sensor'" in w for w in warnings_g))

    def test_fix_1912_persist_load_cleanup(self) -> None:
        """v1.9.12: startup cleanup is persisted to disk (Freddie, F1245).

        1.9.11 cleared stale mappings only in memory: the stale values
        stayed in config.json, so every restart re-read them, cleared
        them again and showed the warnings again -- saving in the UI
        and restarting did not remove them (verified live 2026-12-11:
        the 3 config warnings recurred at every start). Fixes: (1)
        _load() writes the cleaned config back to disk whenever the
        cleanup removed something (normal path and sanitize path), so
        the warnings appear once and are gone at the next start; (2)
        update() runs the same cleanup before saving, so a save cannot
        re-persist a stale mapping from a frontend draft.
        """
        import json
        import os
        import tempfile
        from pathlib import Path


        raw = {
            "operation_mode": "active",
            "pump_profile": {
                "model_id": "f1245",
                "model_name": "Nibe F1245",
                "pump_series": "f_series",
                "pump_type": "ground",
                "compressor_type": "on_off",
                "connection_type": "nibegw",
                "climate_systems": 1,
                "boreholes": 1,
                "has_flm": False,
            },
            "entities": {
                "co2_sensor": "sensor.electricity_maps_co2_intensitet",
                "curve_offset_s1": "number.heat_offset_s1_47011",
                "curve_offset_s2": "number.heat_offset_s2_47010",
                "exhaust_temp": "sensor.nibe_bt20_franluft_40025",
                "brine_in_2": "sensor.borrhal_2_in",
                "brine_out_2": "sensor.borrhal_2_ut",
                "outdoor_temp": "sensor.nibe_bt1_outdoor_40004",
            },
        }

        def _disk_entities(tmpdir):
            return json.loads(Path(tmpdir, "config.json").read_text(encoding="utf-8"))["entities"]

        # (a) Load cleans in memory AND writes the cleaned config to disk.
        with tempfile.TemporaryDirectory() as tmpdir:
            Path(tmpdir, "config.json").write_text(json.dumps(raw), encoding="utf-8")
            cs = ConfigStore(data_dir=tmpdir)
            self.assertTrue(cs.load_warnings)
            self.assertEqual(cs.get()["entities"]["brine_in_2"], "")
            self.assertEqual(cs.get()["entities"]["co2_sensor"], "")
            disk = _disk_entities(tmpdir)
            self.assertEqual(disk["brine_in_2"], "")
            self.assertEqual(disk["brine_out_2"], "")
            self.assertEqual(disk["co2_sensor"], "")
            self.assertEqual(disk["curve_offset_s2"], "")
            self.assertEqual(disk["exhaust_temp"], "")
            # Valid mappings for enabled functions survive on disk.
            self.assertEqual(disk["curve_offset_s1"], "number.heat_offset_s1_47011")
            self.assertEqual(disk["outdoor_temp"], "sensor.nibe_bt1_outdoor_40004")
            self.assertEqual(cs.get()["operation_mode"], "active")

            # (b) A second load afterwards produces zero warnings.
            cs2 = ConfigStore(data_dir=tmpdir)
            self.assertEqual(cs2.load_warnings, [])
            self.assertEqual(cs2.get()["entities"]["brine_in_2"], "")

            # (c) update() with stale mappings in the patch does not
            # save them -- e.g. a frontend draft holding the old value.
            cs2.update({"entities": {
                "co2_sensor": "sensor.electricity_maps_co2_intensitet",
                "brine_in_2": "sensor.borrhal_2_in",
            }})
            disk = _disk_entities(tmpdir)
            self.assertEqual(disk["co2_sensor"], "")
            self.assertEqual(disk["brine_in_2"], "")
            self.assertEqual(cs2.get()["entities"]["co2_sensor"], "")

            # (d) A valid mapping survives update() untouched.
            cs2.update({"entities": {"curve_offset_s1": "number.heat_offset_s1_47011"}})
            self.assertEqual(
                _disk_entities(tmpdir)["curve_offset_s1"],
                "number.heat_offset_s1_47011",
            )

        # (e) Sanitize path (invalid config value): the cleanup is
        # persisted there too, so the next start is warning-free.
        with tempfile.TemporaryDirectory() as tmpdir:
            raw_bad = copy.deepcopy(raw)
            raw_bad["location"] = {"latitude": 999.0}
            Path(tmpdir, "config.json").write_text(json.dumps(raw_bad), encoding="utf-8")
            cs_bad = ConfigStore(data_dir=tmpdir)
            self.assertTrue(cs_bad.load_warnings)
            disk = _disk_entities(tmpdir)
            self.assertEqual(disk["brine_in_2"], "")
            self.assertEqual(disk["co2_sensor"], "")
            self.assertEqual(
                json.loads(Path(tmpdir, "config.json").read_text(encoding="utf-8"))["location"]["latitude"],
                DEFAULT_CONFIG["location"]["latitude"],
            )
            cs_bad2 = ConfigStore(data_dir=tmpdir)
            self.assertEqual(cs_bad2.load_warnings, [])

        # (f) No write when there is nothing to clean: a clean config
        # file is left untouched on disk.
        with tempfile.TemporaryDirectory() as tmpdir:
            clean = copy.deepcopy(raw)
            clean["entities"] = {
                "curve_offset_s1": "number.heat_offset_s1_47011",
                "outdoor_temp": "sensor.nibe_bt1_outdoor_40004",
            }
            cfg_path = Path(tmpdir, "config.json")
            cfg_path.write_text(json.dumps(clean), encoding="utf-8")
            os.utime(cfg_path, (1_000_000_000, 1_000_000_000))
            cs_clean = ConfigStore(data_dir=tmpdir)
            self.assertEqual(cs_clean.load_warnings, [])
            self.assertEqual(cfg_path.stat().st_mtime, 1_000_000_000)
            self.assertEqual(
                _disk_entities(tmpdir)["curve_offset_s1"],
                "number.heat_offset_s1_47011",
            )

    def test_fix_197_p2_restore_via_snapshot_profile_fan_min_one_and_load_warnings(self) -> None:
        """P2 (v1.9.7): failsafe restore via snapshot profile, fan min>0, load warnings.

        1. A mode-exit restore still runs when the current profile is
           unverified, if the backup snapshot records a last verified profile
           for the same pump — but stays blocked on alarm/single-writer, and
           stays blocked when the snapshot has no recorded profile.
        2. A number.* fan entity with range 1..4 accepts writes, clamping the
           wanted step into [min, max]; a 1..100 range still fails closed.
        3. A harmless load warning (e.g. location) no longer forces
           simulation; a safety-relevant one (entities) still does.
        """
        from backend.config_store import _is_safety_relevant_load_warning
        from backend.ha_client import HomeAssistantClient
        from backend.main import NibePilotApp, route_request

        # 3. Warning classification (pure helper, no I/O)
        self.assertFalse(_is_safety_relevant_load_warning(
            "Out-of-range value 999 for 'location.latitude' — reverted to 59.3293"
        ))
        self.assertFalse(_is_safety_relevant_load_warning(
            "Invalid value 'xx' for 'language' — reverted to 'auto'"
        ))
        self.assertTrue(_is_safety_relevant_load_warning(
            "Invalid domain for 'entities.curve_offset_s1' — cleared"
        ))
        self.assertTrue(_is_safety_relevant_load_warning(
            "Out-of-range value 99.0 for 'indoor.gain_s1' — reverted to 1.0"
        ))
        self.assertTrue(_is_safety_relevant_load_warning(
            "Invalid rmu40.nibegw_host 'bad host' — cleared"
        ))
        self.assertTrue(_is_safety_relevant_load_warning("Something unexpected happened"))

        # 3. Load: harmless warning keeps Active; safety-relevant forces simulation
        with tempfile.TemporaryDirectory() as tmpdir:
            Path(tmpdir, "config.json").write_text(
                json.dumps({
                    "operation_mode": "active",
                    "location": {"latitude": 999.0},
                }),
                encoding="utf-8",
            )
            cs = ConfigStore(data_dir=tmpdir)
            self.assertTrue(cs.load_warnings)
            self.assertEqual(cs.get()["operation_mode"], "active")
            self.assertEqual(cs.get()["location"]["latitude"], DEFAULT_CONFIG["location"]["latitude"])

        with tempfile.TemporaryDirectory() as tmpdir:
            Path(tmpdir, "config.json").write_text(
                json.dumps({
                    "operation_mode": "active",
                    "entities": {"curve_offset_s1": "sensor.wrong_domain"},
                }),
                encoding="utf-8",
            )
            cs = ConfigStore(data_dir=tmpdir)
            self.assertTrue(cs.load_warnings)
            self.assertEqual(cs.get()["operation_mode"], "simulation")
            self.assertEqual(cs.get()["entities"]["curve_offset_s1"], "")

        async def _run() -> None:
            # 1. Restore via snapshot profile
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
                    snapshot = {
                        "captured_at": "2026-12-09T09:00:00+00:00",
                        "source": "home_assistant",
                        "profile_id": "nibegw",
                        "connection_type": "nibegw",
                        "pump_series": "f_series",
                        "model_id": "f1245",
                        "base_offset_s1": 1.5,
                        "hotwater_demand_mode": "economy",
                        "hotwater_period": 14.0,
                        "allow_heating": "on",
                    }
                    app.config_store.update({
                        "entities": {
                            "curve_offset_s1": "number.offset_s1",
                            "hotwater_demand_mode": "select.hw_mode",
                            "hotwater_period": "number.period_hw",
                            "allow_heating_switch": "switch.allow_heat",
                        },
                        "pump_backup_snapshot": snapshot,
                        "operation_mode": "active",
                    })
                    # Current profile becomes unverified (custom model +
                    # unknown series) -- but keeps connection "nibegw":
                    # the hotwater_period gate (VV-AI + NibeGW) must stay
                    # satisfied, otherwise the 1.9.12 update() cleanup --
                    # like the 1.9.11 load cleanup -- legitimately clears
                    # the mapping and the restore has no period target.
                    cfg_unverified = app.config_store.update({
                        "pump_profile": {
                            "model_id": "custom",
                            "model_name": "Annan",
                            "pump_series": "auto",
                            "connection_type": "nibegw",
                        },
                    })
                    self.assertEqual(
                        SafetyValidator.restore_write_block_reason(cfg_unverified, require_active=False),
                        "",
                    )
                    self.assertIsNotNone(SafetyValidator.restore_snapshot_profile(cfg_unverified))

                    # Mode exit active -> simulation restores the saved offset
                    raw_mode = await route_request(
                        app, "POST", "/api/mode", {},
                        json.dumps({"operation_mode": "simulation"}).encode("utf-8"),
                    )
                    self.assertTrue(raw_mode.startswith(b"HTTP/1.1 200"))
                    self.assertEqual(dict(writes)["number.offset_s1"], 1.5)
                    self.assertIn("number.period_hw", dict(writes))

                    # ... but an active alarm still blocks the restore
                    writes.clear()
                    app.config_store.update({
                        "operation_mode": "active",
                        "pump_profile": {
                            "model_id": "custom",
                            "model_name": "Annan",
                            "pump_series": "auto",
                            "connection_type": "nibegw",
                        },
                    })
                    app.latest_telemetry = {"alarm_active": True, "alarm_unknown": False}
                    raw_alarm = await route_request(
                        app, "POST", "/api/mode", {},
                        json.dumps({"operation_mode": "simulation"}).encode("utf-8"),
                    )
                    self.assertTrue(raw_alarm.startswith(b"HTTP/1.1 200"))
                    self.assertEqual(writes, [])
                    app.latest_telemetry = {}

                finally:
                    type(app.ha).is_connected_to_ha = orig_prop

            # ... and a snapshot without a recorded profile stays blocked
            # (separate app: ConfigStore.update deep-merges snapshots, so a
            # profile recorded once cannot be removed by patching it away)
            with tempfile.TemporaryDirectory() as tmpdir:
                app2 = NibePilotApp(data_dir=tmpdir)
                await app2.initialize()
                writes2: list[tuple[str, Any]] = []

                async def _fake_set_num2(eid: str, val: float, tol: float = 0.05):
                    writes2.append((eid, float(val)))
                    return True

                app2.ha._set_number_if_changed = _fake_set_num2  # type: ignore[method-assign]
                app2.ha._select_option_fuzzy_if_changed = _fake_sel_opt  # type: ignore[method-assign]
                app2.ha._trigger_entity_if_changed = _fake_trig  # type: ignore[method-assign]
                orig_prop2 = HomeAssistantClient.is_connected_to_ha
                type(app2.ha).is_connected_to_ha = property(lambda self: True)
                try:
                    snap_no_profile = {k: v for k, v in snapshot.items()
                                       if k not in ("profile_id", "connection_type", "pump_series", "model_id")}
                    app2.config_store.update({
                        "entities": {
                            "curve_offset_s1": "number.offset_s1",
                            "hotwater_demand_mode": "select.hw_mode",
                            "hotwater_period": "number.period_hw",
                            "allow_heating_switch": "switch.allow_heat",
                        },
                        "pump_backup_snapshot": snap_no_profile,
                        "operation_mode": "active",
                        "pump_profile": {
                            "model_id": "custom",
                            "model_name": "Annan",
                            "pump_series": "auto",
                            "connection_type": "nibegw",
                        },
                    })
                    cfg_no_profile = app2.config_store.get()
                    self.assertIsNone(SafetyValidator.restore_snapshot_profile(cfg_no_profile))
                    self.assertNotEqual(
                        SafetyValidator.restore_write_block_reason(cfg_no_profile, require_active=False),
                        "",
                    )
                    raw_blocked = await route_request(
                        app2, "POST", "/api/mode", {},
                        json.dumps({"operation_mode": "simulation"}).encode("utf-8"),
                    )
                    self.assertTrue(raw_blocked.startswith(b"HTTP/1.1 200"))
                    self.assertEqual(writes2, [])
                finally:
                    type(app2.ha).is_connected_to_ha = orig_prop2

            # 2. Fan number.* with min=1, range 1..4
            with tempfile.TemporaryDirectory() as tmpdir:
                app = NibePilotApp(data_dir=tmpdir)
                await app.initialize()
                ha = app.ha
                ha.base_url = "http://mock-ha"
                ha.token = "mock-token"
                posts: list[tuple[str, str, Any]] = []

                async def _fake_http(method: str, path: str, payload=None):
                    if method == "GET" and path == "/states/number.fan_1_4":
                        return {"entity_id": "number.fan_1_4", "state": "1",
                                "attributes": {"min": 1, "max": 4, "step": 1}}
                    if method == "GET" and path == "/states/number.fan_1_100":
                        return {"entity_id": "number.fan_1_100", "state": "50",
                                "attributes": {"min": 1, "max": 100, "step": 1}}
                    if method == "POST":
                        posts.append((method, path, payload))
                    return {}

                ha._http = _fake_http  # type: ignore[method-assign]
                orig_prop = HomeAssistantClient.is_connected_to_ha
                type(ha).is_connected_to_ha = property(lambda self: True)
                try:
                    cfg_fan = copy.deepcopy(DEFAULT_CONFIG)
                    cfg_fan["operation_mode"] = "active"
                    # v1.9.15: S-series is monitor-only; fan step logic tested on F730 via NibeGW
                    cfg_fan["pump_profile"].update({
                        "model_id": "f730", "pump_series": "f_series",
                        "pump_type": "exhaust", "connection_type": "nibegw",
                    })
                    cfg_fan["entities"]["fan_speed_mode"] = "number.fan_1_4"
                    ev_fan = {"combined": {}, "hotwater": {}, "rmu40": {},
                              "fan": {"applicable": True, "enabled": True, "target_speed": "speed_2"}}
                    await ha.apply_controls(cfg_fan, ev_fan)
                    self.assertEqual(
                        [p for m, _, p in posts if m == "POST"],
                        [{"entity_id": "number.fan_1_4", "value": 2.0}],
                    )

                    # "normal" (step 0) clamps to min 1 instead of being skipped
                    posts.clear()
                    ha._last_states_cache["number.fan_1_4"] = {
                        "entity_id": "number.fan_1_4", "state": "2",
                        "attributes": {"min": 1, "max": 4, "step": 1},
                    }
                    ev_fan["fan"]["target_speed"] = "normal"
                    await ha.apply_controls(cfg_fan, ev_fan)
                    self.assertEqual(
                        [p for m, _, p in posts if m == "POST"],
                        [{"entity_id": "number.fan_1_4", "value": 1.0}],
                    )

                    # 1..100 range still fails closed (max above the 0..4 step scale)
                    posts.clear()
                    cfg_fan["entities"]["fan_speed_mode"] = "number.fan_1_100"
                    ev_fan["fan"]["target_speed"] = "speed_4"
                    await ha.apply_controls(cfg_fan, ev_fan)
                    self.assertEqual([p for m, _, p in posts if m == "POST"], [])
                finally:
                    type(ha).is_connected_to_ha = orig_prop

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
