"""v1.9.49 (#72): Show default value and per-field reset button from DEFAULT_CONFIG."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import DEFAULT_CONFIG  # noqa: E402
from backend.main import NibePilotApp, route_request  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestConfigDefaultsExport(unittest.TestCase):
    def test_bootstrap_includes_sanitized_config_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            app = NibePilotApp(data_dir=d)
            app.config_store.update({"price": {"tibber_api_token": "secret_tibber_value_123"}})
            raw = asyncio.run(route_request(app, "GET", "/api/bootstrap", {}, b""))
            hdr, body = raw.split(b"\r\n\r\n", 1)
            self.assertIn(b"200 OK", hdr)
            boot = json.loads(body.decode("utf-8"))

        self.assertIn("config_defaults", boot)
        defs = boot["config_defaults"]
        for sec in (
            "quick_modes",
            "house_profile",
            "rmu40",
            "indoor",
            "weather",
            "price",
            "solar",
            "safety",
            "hotwater",
            "fan",
            "ha_publish",
        ):
            self.assertIn(sec, defs, f"Missing defaults section {sec}")

        self.assertEqual(
            defs["safety"]["min_write_interval_min"],
            DEFAULT_CONFIG["safety"]["min_write_interval_min"],
        )
        self.assertEqual(
            defs["price"]["max_indoor_offset_c"],
            DEFAULT_CONFIG["price"]["max_indoor_offset_c"],
        )

        # Excluded sections & top-level keys must never appear.
        for forbidden_sec in (
            "entities",
            "pump_profile",
            "pump_settings",
            "location",
            "pump_backup_snapshot",
            "wizard_completed",
            "operation_mode",
            "language",
            "energy_counter_since",
            "beta_notice_ack",
            "report_frequency",
        ):
            self.assertNotIn(forbidden_sec, defs, f"Forbidden section leaked: {forbidden_sec}")

        # Excluded sensitive/user-specific keys.
        self.assertNotIn("tibber_api_token", defs["price"])
        self.assertNotIn("nibegw_host", defs["rmu40"])
        self.assertNotIn("away_return_at", defs["quick_modes"])
        self.assertNotIn("away_mode_enabled", defs["quick_modes"])
        self.assertNotIn("acknowledged_alarm_codes", defs["safety"])
        self.assertNotIn("extra_room_1_label", defs["house_profile"])
        self.assertNotIn("extra_room_2_label", defs["house_profile"])

        # Secret token must never appear anywhere in config_defaults.
        self.assertNotIn("secret_tibber_value_123", json.dumps(defs))

    def test_export_defaults_returns_fresh_copy(self) -> None:
        from backend.config_store import export_config_defaults_for_client

        first = export_config_defaults_for_client()
        orig = DEFAULT_CONFIG["safety"]["min_write_interval_min"]
        first["safety"]["min_write_interval_min"] = 999
        second = export_config_defaults_for_client()
        self.assertEqual(DEFAULT_CONFIG["safety"]["min_write_interval_min"], orig)
        self.assertEqual(second["safety"]["min_write_interval_min"], orig)


class TestFrontendDefaultsContract(unittest.TestCase):
    def test_frontend_uses_server_defaults_and_has_i18n(self) -> None:
        app_js = (REPO_ROOT / "nibepilot" / "frontend" / "app.js").read_text(encoding="utf-8")
        forms_js = (REPO_ROOT / "nibepilot" / "frontend" / "js" / "forms.js").read_text(encoding="utf-8")
        utils_js = (REPO_ROOT / "nibepilot" / "frontend" / "js" / "utils.js").read_text(encoding="utf-8")
        i18n_js = (REPO_ROOT / "nibepilot" / "frontend" / "i18n.js").read_text(encoding="utf-8")
        css = (REPO_ROOT / "nibepilot" / "frontend" / "styles.css").read_text(encoding="utf-8")

        self.assertIn("configDefaults: null", utils_js)
        self.assertIn("boot.config_defaults", app_js)
        self.assertIn("[data-reset-field]", app_js)
        # Verify reset handler does not auto-POST config directly.
        reset_idx = app_js.index("[data-reset-field]")
        reset_block = app_js[reset_idx : reset_idx + 1200]
        self.assertNotIn('api("config"', reset_block)

        for sym in ("getDefaultForPath", "renderDefaultHint", "refreshFieldDefaultRow", "SKIP_DEFAULT_PREFIXES"):
            self.assertIn(sym, forms_js, f"Missing {sym} in forms.js")
        for prefix in ("pump_profile.", "pump_settings.", "entities.", "location."):
            self.assertIn(f'"{prefix}"', forms_js, f"Missing skip prefix {prefix} in forms.js")
        # Must not duplicate DEFAULT_CONFIG in JS.
        self.assertNotIn("DEFAULT_CONFIG", forms_js)

        for key in ("lbl_default_prefix:", "btn_reset_field:", "val_on:", "val_off:"):
            self.assertEqual(i18n_js.count(key), 2, f"Expected {key} in both sv and en")

        self.assertIn(".field-default-row", css)
        self.assertIn(".field-default-row.hidden", css)


if __name__ == "__main__":
    unittest.main()
