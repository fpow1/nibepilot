"""The virtual RMU-40 mirror is removed: old configs are migrated off once."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import (  # noqa: E402
    DEFAULT_CONFIG,
    RMU40_REMOVED_NOTICE,
    ConfigStore,
    export_config_defaults_for_client,
)
from backend.engine.controller import ControlEngine  # noqa: E402
from backend.entity_specs import CONNECTION_PROFILES, resolve_mapping_profile  # noqa: E402


def _write(tmpdir: str, cfg: dict) -> None:
    Path(tmpdir, "config.json").write_text(json.dumps(cfg), encoding="utf-8")


class TestRmu40Removed(unittest.TestCase):
    def test_defaults_and_profiles_have_no_rmu40(self) -> None:
        self.assertNotIn("rmu40", DEFAULT_CONFIG)
        self.assertNotIn("rmu40", export_config_defaults_for_client())
        for idx in (1, 2, 3, 4):
            self.assertNotIn(f"rmu40_sensor_s{idx}", DEFAULT_CONFIG["entities"])
        for prof in CONNECTION_PROFILES.values():
            self.assertNotIn("supports_rmu40", prof)
            self.assertFalse(any(k.startswith("rmu40") for k in prof["writable_keys"]))
        prof = resolve_mapping_profile({"pump_profile": {"connection_type": "nibegw", "pump_series": "f_series"}})
        self.assertFalse(any(k.startswith("rmu40") for k in prof["writable_keys"]))

    def test_enabled_rmu40_is_migrated_off_with_one_time_notice_and_preserves_room_sensor(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            _write(tmpdir, {
                "operation_mode": "active",
                "rmu40": {"enabled": True, "mode": "nibegw_udp", "s1_enabled": True, "nibegw_host": "192.168.1.50"},
                "entities": {
                    "rmu40_sensor_s1": "number.nibe_rmu_10060",
                    "outdoor_temp": "sensor.nibe_40004",
                    "indoor_temp_s1": "sensor.bt50_room_temp_s1",
                    "room_sensor_use_s1": "select.room_sensor_use_s1_47394",
                    "room_sensor_factor_s1": "number.room_sensor_factor_s1_47402",
                },
            })
            cs = ConfigStore(data_dir=tmpdir)
            cfg = cs.get()
            self.assertNotIn("rmu40", cfg)
            self.assertNotIn("rmu40_sensor_s1", cfg["entities"])
            self.assertEqual(cfg["entities"]["outdoor_temp"], "sensor.nibe_40004")
            self.assertEqual(cfg["entities"]["indoor_temp_s1"], "sensor.bt50_room_temp_s1")
            self.assertEqual(cfg["entities"]["room_sensor_use_s1"], "select.room_sensor_use_s1_47394")
            self.assertEqual(cfg["entities"]["room_sensor_factor_s1"], "number.room_sensor_factor_s1_47402")
            # Removing the mirror is not a safety problem: Active control stays on.
            self.assertEqual(cfg["operation_mode"], "active")
            self.assertTrue(cs.rmu40_removed_notice)
            self.assertIn(RMU40_REMOVED_NOTICE, cs.load_warnings)
            self.assertIn("BT50", RMU40_REMOVED_NOTICE)
            self.assertIn("5.2", RMU40_REMOVED_NOTICE)
            self.assertFalse(any("Okänd konfigurationsnyckel" in w for w in cs.load_warnings))
            on_disk = json.loads(Path(tmpdir, "config.json").read_text(encoding="utf-8"))
            self.assertNotIn("rmu40", on_disk)
            self.assertNotIn("rmu40_sensor_s1", on_disk.get("entities", {}))
            self.assertEqual(on_disk["entities"]["indoor_temp_s1"], "sensor.bt50_room_temp_s1")

            # Next start: nothing left to migrate, so no notice again.
            cs2 = ConfigStore(data_dir=tmpdir)
            self.assertFalse(cs2.rmu40_removed_notice)
            self.assertNotIn(RMU40_REMOVED_NOTICE, cs2.load_warnings)

    def test_controller_still_reads_room_sensor_and_respects_pump_room_lock(self) -> None:
        cfg = json.loads(json.dumps(DEFAULT_CONFIG))
        cfg["indoor"]["enabled"] = True
        cfg["indoor"]["target_s1"] = 21.0
        cfg["entities"]["indoor_temp_s1"] = "sensor.bt50_room_temp_s1"
        cfg["entities"]["room_sensor_use_s1"] = "select.room_sensor_use_s1_47394"
        cfg["entities"]["room_sensor_factor_s1"] = "number.room_sensor_factor_s1_47402"

        ev = ControlEngine(seed_demo=False).evaluate(
            cfg,
            {"indoor_temp_s1": 19.5, "room_sensor_use_s1": "on", "room_sensor_factor_s1": 2.0},
            [],
            [],
        )
        self.assertNotIn("rmu40", ev)
        self.assertEqual(ev["indoor"]["indoor_temp_s1"], 19.5)
        self.assertIn(1, ev["combined"]["curve_blocked_zones"])
        self.assertTrue(any("Rumsgivaren styr S1" in str(a.get("sv", "")) for a in ev["diagnostics"]["alerts"]))

    def test_notice_lands_in_decision_log_once(self) -> None:
        from backend.main import NibePilotApp

        with tempfile.TemporaryDirectory() as tmpdir:
            _write(tmpdir, {"rmu40": {"enabled": True, "s1_enabled": True}})
            app = NibePilotApp(data_dir=tmpdir)
            hits = [r for r in app.history_store.get_logs(200) if "RMU-40" in str(r.get("msg_sv", ""))]
            self.assertEqual(len(hits), 1)
            self.assertIn("BT50", str(hits[0].get("msg_sv", "")))
            self.assertIn("5.2", str(hits[0].get("msg_sv", "")))
            self.assertIn("BT50", str(hits[0].get("msg_en", "")))
            self.assertIn("5.2", str(hits[0].get("msg_en", "")))
            app2 = NibePilotApp(data_dir=tmpdir)
            hits2 = [r for r in app2.history_store.get_logs(200) if "RMU-40" in str(r.get("msg_sv", ""))]
            self.assertEqual(len(hits2), 1)

    def test_disabled_rmu40_is_dropped_silently(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            _write(tmpdir, {"rmu40": {"enabled": False, "mode": "ha_register"}})
            cs = ConfigStore(data_dir=tmpdir)
            self.assertNotIn("rmu40", cs.get())
            self.assertFalse(cs.rmu40_removed_notice)
            self.assertEqual(cs.load_warnings, [])
            on_disk = json.loads(Path(tmpdir, "config.json").read_text(encoding="utf-8"))
            self.assertNotIn("rmu40", on_disk)

    def test_notice_also_on_sanitize_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            _write(tmpdir, {
                "indoor": {"target_s1": "hot"},
                "rmu40": {"enabled": True, "s1_enabled": True},
            })
            cs = ConfigStore(data_dir=tmpdir)
            self.assertNotIn("rmu40", cs.get())
            self.assertTrue(cs.rmu40_removed_notice)
            self.assertIn(RMU40_REMOVED_NOTICE, cs.load_warnings)

    def test_patch_with_rmu40_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cs = ConfigStore(data_dir=tmpdir)
            with self.assertRaises(ValueError):
                cs.update({"rmu40": {"enabled": True}})

    def test_evaluation_has_no_rmu40(self) -> None:
        ev = ControlEngine(seed_demo=False).evaluate(DEFAULT_CONFIG, {"indoor_temp_s1": 21.0}, [], [])
        self.assertNotIn("rmu40", ev)


if __name__ == "__main__":
    unittest.main()
