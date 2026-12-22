"""v1.9.55 (Del B): 45 min foreign-change pause, migration, auto-release on return, HA notifications."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import ConfigStore, DEFAULT_CONFIG  # noqa: E402
from backend.ha_client import HomeAssistantClient  # noqa: E402
from backend.main import NibePilotApp, route_request  # noqa: E402

EID = "number.heat_offset_s1_47011"
DAY0 = 1_766_400_000.0


def _st(val: str):
    return {EID: {"entity_id": EID, "state": val}}


def _active_cfg(pause_h: float = 0.75, lang: str = "sv", notify_on: bool = False, max_per_h: int = 6):
    return {
        "operation_mode": "active",
        "language": lang,
        "entities": {"curve_offset_s1": EID},
        "safety": {
            "foreign_change_pause_hours": pause_h,
            "write_notify_enabled": notify_on,
            "write_notify_target": "notify.mobile_app_phone" if notify_on else "",
            "write_notify_max_per_hour": max_per_h,
        },
    }


class TestForeignChangePauseMigration(unittest.TestCase):
    def test_default_is_075_and_migrates_6_once(self) -> None:
        self.assertEqual(DEFAULT_CONFIG["safety"]["foreign_change_pause_hours"], 0.75)

        with tempfile.TemporaryDirectory() as d:
            cfg_path = Path(d) / "config.json"
            cfg_path.write_text(
                json.dumps({"safety": {"foreign_change_pause_hours": 6.0}}),
                encoding="utf-8",
            )
            with self.assertLogs("nibepilot.config", level="INFO") as logs:
                store = ConfigStore(data_dir=d)
            self.assertEqual(store.get()["safety"]["foreign_change_pause_hours"], 0.75)
            self.assertTrue(store.get().get("foreign_pause_migrated_1955"))
            self.assertEqual(store.load_warnings, [])
            self.assertTrue(any("0.75" in msg for msg in logs.output))

            # Reloading after user explicitly sets 6.0 must keep 6.0.
            store.update({"safety": {"foreign_change_pause_hours": 6.0}})
            reloaded = ConfigStore(data_dir=d)
            self.assertEqual(reloaded.get()["safety"]["foreign_change_pause_hours"], 6.0)

        # Custom non-6.0 value is left untouched by migration.
        with tempfile.TemporaryDirectory() as d:
            cfg_path = Path(d) / "config.json"
            cfg_path.write_text(
                json.dumps({"safety": {"foreign_change_pause_hours": 2.0}}),
                encoding="utf-8",
            )
            store = ConfigStore(data_dir=d)
            self.assertEqual(store.get()["safety"]["foreign_change_pause_hours"], 2.0)
            self.assertTrue(store.get().get("foreign_pause_migrated_1955"))


class TestForeignChangePauseAndNotifications(unittest.TestCase):
    def _make_app(self, data_dir: str, cfg_patch: dict) -> NibePilotApp:
        app = NibePilotApp(data_dir=data_dir)
        app.ha.base_url = "http://mock-ha/api"
        app.ha.token = "tok"
        app.ha.mode = "supervisor"
        app.config_store.update(cfg_patch)
        return app

    def test_foreign_change_pauses_45_min_notifies_once_and_mirrors_within_cap(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as d:
                app = self._make_app(d, _active_cfg(pause_h=0.75, lang="sv", notify_on=True, max_per_h=1))
                cfg = app.config_store.get()
                created: list[tuple[str, str, str]] = []
                mirrored: list[tuple[str, str, str]] = []

                async def fake_create(title: str, message: str, nid: str) -> bool:
                    created.append((title, message, nid))
                    return True

                async def fake_mirror(target: str, title: str, message: str) -> bool:
                    mirrored.append((target, title, message))
                    return True

                app.ha.create_notification = fake_create  # type: ignore[method-assign]
                app.ha.call_notify_target = fake_mirror  # type: ignore[method-assign]

                t0 = time.monotonic()
                with patch("backend.ha_client.time.monotonic", return_value=t0):
                    app.ha.detect_foreign_changes(cfg, _st("-1"))
                    found = app.ha.detect_foreign_changes(cfg, _st("-2"))
                self.assertEqual(len(found), 1)
                self.assertIn("45 minuter", found[0]["message_sv"])
                until, _cnt, reason = app.ha._write_fail_backoff[EID]
                self.assertEqual(reason, "foreign_change")
                self.assertAlmostEqual(until - t0, 0.75 * 3600.0, delta=0.1)

                app._handle_new_foreign_changes(cfg)
                await app._process_foreign_change_notifications(cfg, now_ts=DAY0)
                await asyncio.gather(*list(app._pending_notify_tasks))

                self.assertEqual(len(created), 1)
                title, msg, nid = created[0]
                self.assertEqual(nid, "nibepilot_foreign_change_s1")
                self.assertEqual(title, "NibePilot: Kurvjusteringen ändrades utanför NibePilot")
                self.assertEqual(
                    msg,
                    "S1 ändrades från -1 till -2, t.ex. på pumpens display, i myUplink eller av en automation. "
                    "NibePilot styr inte S1 de närmaste 45 minuterna, eller tills värdet är tillbaka på -1. "
                    "Spara inställningarna för att fortsätta direkt.",
                )
                self.assertEqual(len(mirrored), 1)
                self.assertEqual(mirrored[0], ("notify.mobile_app_phone", title, msg))

                # Same cap applies to confirmed write notifications.
                app.ha._confirmed_writes_queue.append({
                    "entity_id": EID,
                    "key": "curve_offset_s1",
                    "from": "-1",
                    "to": "0",
                    "ts": DAY0 + 10,
                })
                self.assertEqual(await app._dispatch_write_notifications(cfg, now_ts=DAY0 + 10), 0)

                # Same value next cycle -> no new notification and no extra decision log entry.
                dec_before = len(app.history_store.get_logs(limit=50))
                with patch("backend.ha_client.time.monotonic", return_value=t0 + 60.0):
                    self.assertEqual(app.ha.detect_foreign_changes(cfg, _st("-2")), [])
                app._handle_new_foreign_changes(cfg)
                await app._process_foreign_change_notifications(cfg, now_ts=DAY0 + 60.0)
                self.assertEqual(len(created), 1)
                self.assertEqual(len(app.history_store.get_logs(limit=50)), dec_before)

        asyncio.run(_run())

    def test_english_and_pause_zero_messages(self) -> None:
        title_en, msg_en = NibePilotApp._format_foreign_change_notification(1, -1, -2, 0.75, True)
        self.assertEqual(title_en, "NibePilot: Curve offset changed outside NibePilot")
        self.assertIn("45 minutes", msg_en)
        self.assertIn("back at -1", msg_en)

        _, msg_sv_zero = NibePilotApp._format_foreign_change_notification(1, -1, -2, 0.0, False)
        self.assertIn("NibePilot styr vidare vid nästa cykel.", msg_sv_zero)

    def test_return_to_our_value_releases_pause_dismisses_and_syncs_governor(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as d:
                app = self._make_app(d, _active_cfg(pause_h=0.75))
                cfg = app.config_store.get()
                created: list[str] = []
                dismissed: list[str] = []

                async def fake_create(title: str, message: str, nid: str) -> bool:
                    created.append(nid)
                    return True

                async def fake_dismiss(nid: str) -> bool:
                    dismissed.append(nid)
                    return True

                app.ha.create_notification = fake_create  # type: ignore[method-assign]
                app.ha.dismiss_notification = fake_dismiss  # type: ignore[method-assign]

                t0 = time.monotonic()
                with patch("backend.ha_client.time.monotonic", return_value=t0):
                    app.ha.detect_foreign_changes(cfg, _st("-1"))
                    app.ha.detect_foreign_changes(cfg, _st("-2"))
                app._handle_new_foreign_changes(cfg)
                await app._process_foreign_change_notifications(cfg, now_ts=DAY0)
                self.assertEqual(created, ["nibepilot_foreign_change_s1"])
                self.assertIn(EID, app.ha._write_fail_backoff)

                # Pump returns to -1 within the pause window.
                sync_calls: list[tuple[int, float]] = []
                orig_sync = app.engine.governor.sync

                def spy_sync(sys_idx: int, value: float, ts: float):
                    sync_calls.append((sys_idx, value))
                    return orig_sync(sys_idx, value, ts)

                app.engine.governor.sync = spy_sync  # type: ignore[method-assign]
                with patch("backend.ha_client.time.monotonic", return_value=t0 + 120.0):
                    found = app.ha.detect_foreign_changes(cfg, _st("-1.0"))
                self.assertEqual(found, [])  # must NOT be flagged as a new foreign change
                self.assertNotIn(EID, app.ha._write_fail_backoff)
                self.assertNotIn(EID, app.ha._foreign_hold)

                app._handle_new_foreign_changes(cfg)
                await app._process_foreign_change_notifications(cfg, now_ts=DAY0 + 120.0)
                self.assertEqual(dismissed, ["nibepilot_foreign_change_s1"])
                self.assertIn((1, -1.0), sync_calls)
                msgs = [r["msg_sv"] for r in app.history_store.get_logs(limit=20)]
                self.assertTrue(
                    any("Kurvjusteringen är tillbaka på NibePilots värde, styrningen fortsätter" in m for m in msgs)
                )

        asyncio.run(_run())

    def test_expiry_clears_pause_and_dismisses_notification(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as d:
                app = self._make_app(d, _active_cfg(pause_h=0.75))
                cfg = app.config_store.get()
                dismissed: list[str] = []

                async def fake_create(title: str, message: str, nid: str) -> bool:
                    return True

                async def fake_dismiss(nid: str) -> bool:
                    dismissed.append(nid)
                    return True

                app.ha.create_notification = fake_create  # type: ignore[method-assign]
                app.ha.dismiss_notification = fake_dismiss  # type: ignore[method-assign]

                t0 = time.monotonic()
                with patch("backend.ha_client.time.monotonic", return_value=t0):
                    app.ha.detect_foreign_changes(cfg, _st("-1"))
                    app.ha.detect_foreign_changes(cfg, _st("1"))
                app._handle_new_foreign_changes(cfg)
                await app._process_foreign_change_notifications(cfg, now_ts=DAY0)

                # Advance past 45 min.
                with patch("backend.ha_client.time.monotonic", return_value=t0 + 0.75 * 3600.0 + 5.0):
                    self.assertEqual(app.ha.detect_foreign_changes(cfg, _st("1")), [])
                self.assertNotIn(EID, app.ha._write_fail_backoff)
                self.assertNotIn(EID, app.ha._foreign_hold)
                await app._process_foreign_change_notifications(cfg, now_ts=DAY0 + 2705.0)
                self.assertEqual(dismissed, ["nibepilot_foreign_change_s1"])

        asyncio.run(_run())

    def test_verify_failure_pause_is_never_released_by_b2(self) -> None:
        ha = HomeAssistantClient()
        cfg = _active_cfg(pause_h=0.75)
        t0 = time.monotonic()
        with patch("backend.ha_client.time.monotonic", return_value=t0):
            ha.detect_foreign_changes(cfg, _st("-1"))
            ha.detect_foreign_changes(cfg, _st("1"))
            # Overwrite with a verify failure pause while a hold exists with ours="-1".
            # Even when the pump reads "-1" (matching hold["ours"]), B2 must NOT release
            # the verify-failure pause or emit a release event.
            ha._known_values[EID] = "-1"
            ha._write_fail_backoff[EID] = (t0 + 1800.0, 1, "Pumpen tog inte värdet: test")
            ha.detect_foreign_changes(cfg, _st("-1"))
        self.assertIn(EID, ha._write_fail_backoff)
        self.assertTrue(ha._write_fail_backoff[EID][2].startswith("Pumpen tog inte värdet"))
        self.assertEqual(ha.pop_foreign_release_events(), [])

    def test_simulation_never_pauses_or_notifies(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as d:
                app = self._make_app(d, _active_cfg(pause_h=0.75))
                cfg = app.config_store.update({"operation_mode": "simulation"})
                created: list[str] = []

                async def fake_create(title: str, message: str, nid: str) -> bool:
                    created.append(nid)
                    return True

                app.ha.create_notification = fake_create  # type: ignore[method-assign]
                app.ha.detect_foreign_changes(cfg, _st("-1"))
                self.assertEqual(app.ha.detect_foreign_changes(cfg, _st("2")), [])
                app._handle_new_foreign_changes(cfg)
                await app._process_foreign_change_notifications(cfg, now_ts=DAY0)
                self.assertNotIn(EID, app.ha._write_fail_backoff)
                self.assertEqual(created, [])

        asyncio.run(_run())

    def test_save_config_clears_pause_and_dismisses_notification(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as d:
                app = self._make_app(d, _active_cfg(pause_h=0.75))
                cfg = app.config_store.get()
                dismissed: list[str] = []

                async def fake_create(title: str, message: str, nid: str) -> bool:
                    return True

                async def fake_dismiss(nid: str) -> bool:
                    dismissed.append(nid)
                    return True

                app.ha.create_notification = fake_create  # type: ignore[method-assign]
                app.ha.dismiss_notification = fake_dismiss  # type: ignore[method-assign]

                t0 = time.monotonic()
                with patch("backend.ha_client.time.monotonic", return_value=t0):
                    app.ha.detect_foreign_changes(cfg, _st("-1"))
                    app.ha.detect_foreign_changes(cfg, _st("2"))
                app._handle_new_foreign_changes(cfg)
                await app._process_foreign_change_notifications(cfg, now_ts=DAY0)

                with patch.object(app, "run_cycle", return_value={}):
                    raw = await route_request(app, "POST", "/api/config", {}, b"{}")
                self.assertIn(b"200 OK", raw.split(b"\r\n\r\n", 1)[0])
                self.assertNotIn(EID, app.ha._write_fail_backoff)
                self.assertEqual(dismissed, ["nibepilot_foreign_change_s1"])

        asyncio.run(_run())

    def test_create_notification_failure_retries_after_10_min_without_crashing(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as d:
                app = self._make_app(d, _active_cfg(pause_h=0.75))
                cfg = app.config_store.get()
                attempts = 0

                async def flaky_create(title: str, message: str, nid: str) -> bool:
                    nonlocal attempts
                    attempts += 1
                    if attempts == 1:
                        raise RuntimeError("HA unavailable")
                    return True

                app.ha.create_notification = flaky_create  # type: ignore[method-assign]

                t0 = time.monotonic()
                with patch("backend.ha_client.time.monotonic", return_value=t0):
                    app.ha.detect_foreign_changes(cfg, _st("-1"))
                    app.ha.detect_foreign_changes(cfg, _st("2"))
                app._handle_new_foreign_changes(cfg)

                # First attempt raises -> swallowed cleanly.
                await app._process_foreign_change_notifications(cfg, now_ts=DAY0)
                self.assertEqual(attempts, 1)

                # Before 10 min -> no retry.
                await app._process_foreign_change_notifications(cfg, now_ts=DAY0 + 300.0)
                self.assertEqual(attempts, 1)

                # After 10 min -> retries and succeeds, then stops retrying.
                await app._process_foreign_change_notifications(cfg, now_ts=DAY0 + 601.0)
                self.assertEqual(attempts, 2)
                await app._process_foreign_change_notifications(cfg, now_ts=DAY0 + 1300.0)
                self.assertEqual(attempts, 2)

        asyncio.run(_run())

    def test_restart_preserves_remaining_pause_and_handles_return_expiry_save_and_corrupt(self) -> None:
        async def _run() -> None:
            # 1) Restart while pause is active: remaining time is NOT extended;
            #    returning to ours releases immediately, dismisses alert, and removes file.
            with tempfile.TemporaryDirectory() as d:
                holds_path = Path(d) / "foreign_holds.json"
                app1 = self._make_app(d, _active_cfg(pause_h=0.75))
                cfg = app1.config_store.get()
                t0_wall = time.time()
                t0_mono = time.monotonic()
                with (
                    patch("backend.ha_client.time.time", return_value=t0_wall),
                    patch("backend.ha_client.time.monotonic", return_value=t0_mono),
                ):
                    app1.ha.detect_foreign_changes(cfg, _st("-1"))
                    app1.ha.detect_foreign_changes(cfg, _st("-2"))
                self.assertTrue(holds_path.is_file())
                saved = json.loads(holds_path.read_text(encoding="utf-8"))
                self.assertEqual(saved[EID]["ours"], "-1")
                self.assertEqual(saved[EID]["to"], "-2")
                self.assertFalse(saved[EID]["notified"])
                self.assertAlmostEqual(saved[EID]["until_wall"], t0_wall + 0.75 * 3600.0, delta=0.5)

                async def fake_create1(title: str, message: str, nid: str) -> bool:
                    return True

                app1.ha.create_notification = fake_create1  # type: ignore[method-assign]
                app1._handle_new_foreign_changes(cfg)
                await app1._process_foreign_change_notifications(cfg, now_ts=t0_wall)
                saved_after_send = json.loads(holds_path.read_text(encoding="utf-8"))
                self.assertTrue(saved_after_send[EID]["notified"])

                # Restart 15 min later (30 min left, must NOT reset to 45 min).
                t1_wall = t0_wall + 900.0
                t1_mono = t0_mono + 900.0
                with (
                    patch("backend.ha_client.time.time", return_value=t1_wall),
                    patch("backend.ha_client.time.monotonic", return_value=t1_mono),
                ):
                    app2 = self._make_app(d, _active_cfg(pause_h=0.75))
                self.assertIn(EID, app2.ha._write_fail_backoff)
                until_mono, _cnt, reason = app2.ha._write_fail_backoff[EID]
                self.assertEqual(reason, "foreign_change")
                self.assertAlmostEqual(until_mono - t1_mono, 1800.0, delta=1.0)
                self.assertEqual(app2.ha._foreign_hold[EID]["ours"], "-1")

                created2: list[str] = []
                dismissed2: list[str] = []

                async def fake_create2(title: str, message: str, nid: str) -> bool:
                    created2.append(nid)
                    return True

                async def fake_dismiss2(nid: str) -> bool:
                    dismissed2.append(nid)
                    return True

                app2.ha.create_notification = fake_create2  # type: ignore[method-assign]
                app2.ha.dismiss_notification = fake_dismiss2  # type: ignore[method-assign]

                # Still on -2 -> pause continues, no duplicate notification.
                with patch("backend.ha_client.time.monotonic", return_value=t1_mono + 60.0):
                    self.assertEqual(app2.ha.detect_foreign_changes(cfg, _st("-2")), [])
                app2._handle_new_foreign_changes(cfg)
                await app2._process_foreign_change_notifications(cfg, now_ts=t1_wall + 60.0)
                self.assertIn(EID, app2.ha._write_fail_backoff)
                self.assertEqual(created2, [])

                # Back to -1 -> releases immediately, dismisses HA alert, removes file, no new pause.
                with patch("backend.ha_client.time.monotonic", return_value=t1_mono + 120.0):
                    self.assertEqual(app2.ha.detect_foreign_changes(cfg, _st("-1.0")), [])
                app2._handle_new_foreign_changes(cfg)
                await app2._process_foreign_change_notifications(cfg, now_ts=t1_wall + 120.0)
                self.assertNotIn(EID, app2.ha._write_fail_backoff)
                self.assertFalse(holds_path.exists())
                self.assertEqual(dismissed2, ["nibepilot_foreign_change_s1"])

            # 2) Restart after pause expired while NibePilot was stopped:
            #    no pause, HA alert dismissed on first cycle, file removed.
            with tempfile.TemporaryDirectory() as d:
                holds_path = Path(d) / "foreign_holds.json"
                holds_path.write_text(
                    json.dumps({
                        EID: {
                            "key": "curve_offset_s1",
                            "ours": "-1",
                            "to": "-2",
                            "until_wall": time.time() - 60.0,
                        }
                    }),
                    encoding="utf-8",
                )
                app = self._make_app(d, _active_cfg(pause_h=0.75))
                dismissed: list[str] = []

                async def fake_dismiss(nid: str) -> bool:
                    dismissed.append(nid)
                    return True

                app.ha.dismiss_notification = fake_dismiss  # type: ignore[method-assign]
                self.assertNotIn(EID, app.ha._write_fail_backoff)
                self.assertFalse(holds_path.exists())
                await app._process_foreign_change_notifications(app.config_store.get(), now_ts=DAY0)
                self.assertEqual(dismissed, ["nibepilot_foreign_change_s1"])

            # 3) Save / leaving active mode after restart clears file and dismisses alert.
            for action in ("save", "leave_active"):
                with tempfile.TemporaryDirectory() as d:
                    holds_path = Path(d) / "foreign_holds.json"
                    holds_path.write_text(
                        json.dumps({
                            EID: {
                                "key": "curve_offset_s1",
                                "ours": "-1",
                                "to": "-2",
                                "until_wall": time.time() + 1800.0,
                            }
                        }),
                        encoding="utf-8",
                    )
                    app = self._make_app(d, _active_cfg(pause_h=0.75))
                    dismissed = []

                    async def fake_dismiss_s(nid: str) -> bool:
                        dismissed.append(nid)
                        return True

                    app.ha.dismiss_notification = fake_dismiss_s  # type: ignore[method-assign]
                    payload = b"{}" if action == "save" else b'{"operation_mode":"simulation"}'
                    with patch.object(app, "run_cycle", return_value={}):
                        raw = await route_request(app, "POST", "/api/config", {}, payload)
                    self.assertIn(b"200 OK", raw.split(b"\r\n\r\n", 1)[0])
                    self.assertNotIn(EID, app.ha._write_fail_backoff)
                    self.assertFalse(holds_path.exists())
                    self.assertEqual(dismissed, ["nibepilot_foreign_change_s1"])

            # 4) Corrupt or missing foreign_holds.json starts cleanly without crashing.
            for content in (
                None,
                "not json",
                "[]",
                json.dumps({EID: "bad"}),
                json.dumps({EID: {"key": "curve_offset_s1", "ours": "-1", "to": "-2", "until_wall": "nan"}}),
                json.dumps({EID: {"key": "curve_offset_s1", "ours": "-1", "to": "-2", "until_wall": True}}),
            ):
                with tempfile.TemporaryDirectory() as d:
                    if content is not None:
                        (Path(d) / "foreign_holds.json").write_text(content, encoding="utf-8")
                    app = self._make_app(d, _active_cfg(pause_h=0.75))
                    self.assertNotIn(EID, app.ha._write_fail_backoff)
                    self.assertEqual(app.ha._foreign_hold, {})

        asyncio.run(_run())

    def test_second_foreign_change_keeps_ours_in_notification_and_release(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as d:
                app = self._make_app(d, _active_cfg(pause_h=0.75, lang="sv"))
                cfg = app.config_store.get()
                created: list[tuple[str, str, str]] = []
                dismissed: list[str] = []

                async def fake_create(title: str, message: str, nid: str) -> bool:
                    created.append((title, message, nid))
                    return True

                async def fake_dismiss(nid: str) -> bool:
                    dismissed.append(nid)
                    return True

                app.ha.create_notification = fake_create  # type: ignore[method-assign]
                app.ha.dismiss_notification = fake_dismiss  # type: ignore[method-assign]

                t0 = time.monotonic()
                with patch("backend.ha_client.time.monotonic", return_value=t0):
                    app.ha.detect_foreign_changes(cfg, _st("-1"))
                    app.ha.detect_foreign_changes(cfg, _st("-2"))
                app._handle_new_foreign_changes(cfg)
                await app._process_foreign_change_notifications(cfg, now_ts=DAY0)

                # Second external change: -2 -> -3. Return target must STILL be -1!
                with patch("backend.ha_client.time.monotonic", return_value=t0 + 60.0):
                    found2 = app.ha.detect_foreign_changes(cfg, _st("-3"))
                self.assertEqual(len(found2), 1)
                self.assertEqual(found2[0]["ours"], "-1")
                app._handle_new_foreign_changes(cfg)
                await app._process_foreign_change_notifications(cfg, now_ts=DAY0 + 60.0)

                self.assertEqual(len(created), 2)
                self.assertIn("S1 ändrades från -2 till -3", created[1][1])
                self.assertIn("tills värdet är tillbaka på -1.", created[1][1])
                self.assertNotIn("tills värdet är tillbaka på -2", created[1][1])

                _, msg_en = NibePilotApp._format_foreign_change_notification(1, "-2", "-3", 0.75, True, ours_v="-1")
                self.assertIn("S1 changed from -2 to -3", msg_en)
                self.assertIn("back at -1.", msg_en)

                # Returning to -2 must NOT release the pause.
                with patch("backend.ha_client.time.monotonic", return_value=t0 + 120.0):
                    app.ha.detect_foreign_changes(cfg, _st("-2"))
                self.assertIn(EID, app.ha._write_fail_backoff)

                # Returning to -1 releases the pause immediately.
                with patch("backend.ha_client.time.monotonic", return_value=t0 + 180.0):
                    self.assertEqual(app.ha.detect_foreign_changes(cfg, _st("-1")), [])
                self.assertNotIn(EID, app.ha._write_fail_backoff)
                await app._process_foreign_change_notifications(cfg, now_ts=DAY0 + 180.0)
                self.assertEqual(dismissed, ["nibepilot_foreign_change_s1"])

        asyncio.run(_run())

    def test_pause_zero_logs_but_creates_no_persistent_notification(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as d:
                holds_path = Path(d) / "foreign_holds.json"
                app = self._make_app(d, _active_cfg(pause_h=0.0, lang="sv"))
                cfg = app.config_store.get()
                created: list[str] = []

                async def fake_create(title: str, message: str, nid: str) -> bool:
                    created.append(nid)
                    return True

                app.ha.create_notification = fake_create  # type: ignore[method-assign]
                app.ha.detect_foreign_changes(cfg, _st("-1"))
                found = app.ha.detect_foreign_changes(cfg, _st("-2"))
                self.assertEqual(len(found), 1)
                app._handle_new_foreign_changes(cfg)
                await app._process_foreign_change_notifications(cfg, now_ts=DAY0)

                self.assertEqual(created, [])
                self.assertNotIn(EID, app.ha._write_fail_backoff)
                self.assertFalse(holds_path.exists())
                msgs = [r["msg_sv"] for r in app.history_store.get_logs(limit=20)]
                self.assertTrue(any("ändrades utanför NibePilot" in m for m in msgs))

        asyncio.run(_run())

    def test_shutdown_restore_skips_active_foreign_hold_and_preserves_remaining(self) -> None:
        from backend.engine.safety_validator import SafetyValidator

        EID_S2 = "number.heat_offset_s2_47010"
        HW_EID = "select.hw_mode_47041"

        def _setup_mock_ha(app: NibePilotApp, states: dict) -> list[tuple[str, dict]]:
            app.ha._last_states_cache.update(states)
            writes: list[tuple[str, dict]] = []

            async def fake_http(method: str, path: str, payload=None):
                if method == "POST":
                    writes.append((path, dict(payload or {})))
                return {}

            async def fake_ensure(eid: str):
                return app.ha._last_states_cache.get(eid)

            app.ha._http = fake_http  # type: ignore[method-assign]
            app.ha._ensure_entity_cached = fake_ensure  # type: ignore[method-assign]
            return writes

        def _cfg_1z() -> dict:
            return {
                "operation_mode": "active",
                "language": "sv",
                "pump_profile": {
                    "model_id": "f1245",
                    "pump_series": "f_series",
                    "connection_type": "nibegw",
                    "climate_systems": 1,
                },
                "pump_settings": {"base_offset_s1": 0.0, "base_offset_s2": 0.0},
                "entities": {
                    "curve_offset_s1": EID,
                    "hotwater_demand_mode": HW_EID,
                },
                "safety": {"foreign_change_pause_hours": 0.75},
            }

        async def _run() -> None:
            orig_allow = SafetyValidator.entity_target_allowed
            SafetyValidator.entity_target_allowed = staticmethod(lambda k, e, **kw: bool(e))
            try:
                # 1) base=0, ours=-1, to=-2: shutdown restore skips S1, restores HW,
                #    and after restart + grace there is no false foreign change or new alert.
                with tempfile.TemporaryDirectory() as d:
                    cfg = _cfg_1z()
                    app1 = self._make_app(d, cfg)
                    states = {
                        EID: {"entity_id": EID, "state": "-2.0", "attributes": {"min": -10, "max": 10, "step": 1}},
                        HW_EID: {"entity_id": HW_EID, "state": "economy", "attributes": {"options": ["economy", "normal", "luxury"]}},
                    }
                    writes = _setup_mock_ha(app1, states)
                    t0_wall = time.time()
                    t0_mono = time.monotonic()
                    with (
                        patch("backend.ha_client.time.time", return_value=t0_wall),
                        patch("backend.ha_client.time.monotonic", return_value=t0_mono),
                    ):
                        app1.ha.detect_foreign_changes(cfg, _st("-1"))
                        app1.ha.detect_foreign_changes(cfg, _st("-2"))

                    with patch("backend.ha_client.time.monotonic", return_value=t0_mono + 60.0):
                        with self.assertLogs("nibepilot.ha", level="INFO") as logs:
                            await app1.ha.restore_safe_defaults(
                                app1.config_store.get(),
                                telemetry={"alarm_active": False, "alarm_unknown": False},
                                prefer_base_offset=True,
                            )
                    self.assertFalse(any(p[1].get("entity_id") == EID for p in writes))
                    self.assertTrue(any(p[1].get("entity_id") == HW_EID for p in writes))
                    self.assertEqual(len(app1.ha.restore_skipped_foreign), 1)
                    self.assertIn("S1", app1.ha.restore_skipped_foreign[0]["msg_sv"])
                    self.assertIn("S1", app1.ha.restore_skipped_foreign[0]["msg_en"])
                    self.assertTrue(any("Shutdown failsafe: leaving curve offset S1" in m for m in logs.output))

                    # Verify pause_h persisted in foreign_holds.json and mark notified before restart.
                    async def fake_create1(title: str, message: str, nid: str) -> bool:
                        return True

                    app1.ha.create_notification = fake_create1  # type: ignore[method-assign]
                    app1._handle_new_foreign_changes(cfg)
                    await app1._process_foreign_change_notifications(cfg, now_ts=t0_wall)
                    saved = json.loads((Path(d) / "foreign_holds.json").read_text(encoding="utf-8"))
                    self.assertAlmostEqual(saved[EID]["pause_h"], 0.75, places=4)
                    self.assertTrue(saved[EID]["notified"])

                    # Restart 10 min later: remaining ~35 min continues, and after
                    # FOREIGN_WRITE_GRACE_SEC there is NO new foreign change and NO new alert.
                    t1_wall = t0_wall + 600.0
                    t1_mono = t0_mono + 600.0
                    with (
                        patch("backend.ha_client.time.time", return_value=t1_wall),
                        patch("backend.ha_client.time.monotonic", return_value=t1_mono),
                    ):
                        app2 = self._make_app(d, cfg)
                    created2: list[str] = []

                    async def fake_create2(title: str, message: str, nid: str) -> bool:
                        created2.append(nid)
                        return True

                    app2.ha.create_notification = fake_create2  # type: ignore[method-assign]
                    until_mono, _cnt, reason = app2.ha._write_fail_backoff[EID]
                    self.assertEqual(reason, "foreign_change")
                    self.assertAlmostEqual(until_mono - t1_mono, 2100.0, delta=2.0)

                    with patch("backend.ha_client.time.monotonic", return_value=t1_mono + app2.ha.FOREIGN_WRITE_GRACE_SEC + 60.0):
                        found = app2.ha.detect_foreign_changes(cfg, _st("-2"))
                    self.assertEqual(found, [])
                    app2._handle_new_foreign_changes(cfg)
                    await app2._process_foreign_change_notifications(cfg, now_ts=t1_wall + 700.0)
                    self.assertEqual(created2, [])

                # 2) Without active foreign_hold: shutdown restore writes base offset as before.
                with tempfile.TemporaryDirectory() as d:
                    cfg = _cfg_1z()
                    app = self._make_app(d, cfg)
                    writes = _setup_mock_ha(app, {
                        EID: {"entity_id": EID, "state": "-2.0", "attributes": {"min": -10, "max": 10, "step": 1}},
                    })
                    await app.ha.restore_safe_defaults(
                        app.config_store.get(),
                        telemetry={"alarm_active": False, "alarm_unknown": False},
                        prefer_base_offset=True,
                    )
                    self.assertTrue(any(p[1].get("entity_id") == EID and p[1].get("value") == 0.0 for p in writes))

                # 3) Non-shutdown restore (prefer_base_offset=False) still writes S1 even with active hold.
                with tempfile.TemporaryDirectory() as d:
                    cfg = _cfg_1z()
                    app = self._make_app(d, cfg)
                    writes = _setup_mock_ha(app, {
                        EID: {"entity_id": EID, "state": "-2.0", "attributes": {"min": -10, "max": 10, "step": 1}},
                    })
                    app.ha.detect_foreign_changes(cfg, _st("-1"))
                    app.ha.detect_foreign_changes(cfg, _st("-2"))
                    await app.ha.restore_safe_defaults(
                        app.config_store.get(),
                        telemetry={"alarm_active": False, "alarm_unknown": False},
                        prefer_base_offset=False,
                    )
                    self.assertTrue(any(p[1].get("entity_id") == EID and p[1].get("value") == 0.0 for p in writes))

                # 4) Two zones, pause only on S1: S2 is restored, S1 is left untouched.
                with tempfile.TemporaryDirectory() as d:
                    cfg2 = _cfg_1z()
                    cfg2["pump_profile"]["climate_systems"] = 2
                    cfg2["entities"]["curve_offset_s2"] = EID_S2
                    cfg2["pump_settings"]["base_offset_s2"] = 1.0
                    app = self._make_app(d, cfg2)
                    writes = _setup_mock_ha(app, {
                        EID: {"entity_id": EID, "state": "-2.0", "attributes": {"min": -10, "max": 10, "step": 1}},
                        EID_S2: {"entity_id": EID_S2, "state": "3.0", "attributes": {"min": -10, "max": 10, "step": 1}},
                    })
                    app.ha.detect_foreign_changes(cfg2, _st("-1"))
                    app.ha.detect_foreign_changes(cfg2, _st("-2"))
                    await app.ha.restore_safe_defaults(
                        app.config_store.get(),
                        telemetry={"alarm_active": False, "alarm_unknown": False},
                        prefer_base_offset=True,
                    )
                    self.assertFalse(any(p[1].get("entity_id") == EID for p in writes))
                    self.assertTrue(any(p[1].get("entity_id") == EID_S2 and p[1].get("value") == 1.0 for p in writes))
            finally:
                SafetyValidator.entity_target_allowed = orig_allow

        asyncio.run(_run())

    def test_clock_skew_caps_loaded_hold_to_saved_pause_h(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            holds_path = Path(d) / "foreign_holds.json"
            now_wall = time.time()
            now_mono = time.monotonic()
            holds_path.write_text(
                json.dumps({
                    EID: {
                        "key": "curve_offset_s1",
                        "ours": "-1",
                        "to": "-2",
                        "until_wall": now_wall + 10.0 * 3600.0,
                        "pause_h": 0.75,
                    }
                }),
                encoding="utf-8",
            )
            with (
                patch("backend.ha_client.time.time", return_value=now_wall),
                patch("backend.ha_client.time.monotonic", return_value=now_mono),
            ):
                app = self._make_app(d, _active_cfg(pause_h=0.75))
            until_mono, _cnt, reason = app.ha._write_fail_backoff[EID]
            self.assertEqual(reason, "foreign_change")
            self.assertAlmostEqual(until_mono - now_mono, 0.75 * 3600.0, delta=1.0)
            saved = json.loads(holds_path.read_text(encoding="utf-8"))
            self.assertAlmostEqual(saved[EID]["until_wall"], now_wall + 0.75 * 3600.0, delta=1.0)

    def test_restart_retries_notification_when_unsent_before_restart(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as d:
                holds_path = Path(d) / "foreign_holds.json"
                cfg = _active_cfg(pause_h=0.75, lang="sv")
                app1 = self._make_app(d, cfg)
                t0_wall = time.time()
                t0_mono = time.monotonic()

                async def failing_create(title: str, message: str, nid: str) -> bool:
                    raise RuntimeError("HA down")

                app1.ha.create_notification = failing_create  # type: ignore[method-assign]
                with (
                    patch("backend.ha_client.time.time", return_value=t0_wall),
                    patch("backend.ha_client.time.monotonic", return_value=t0_mono),
                ):
                    app1.ha.detect_foreign_changes(cfg, _st("-1"))
                    app1.ha.detect_foreign_changes(cfg, _st("-2"))
                app1._handle_new_foreign_changes(cfg)
                await app1._process_foreign_change_notifications(cfg, now_ts=t0_wall)

                saved = json.loads(holds_path.read_text(encoding="utf-8"))
                self.assertFalse(saved[EID]["notified"])

                # Restart before notification succeeded -> retried on first cycle, then marked notified.
                created2: list[tuple[str, str, str]] = []

                async def ok_create(title: str, message: str, nid: str) -> bool:
                    created2.append((title, message, nid))
                    return True

                with (
                    patch("backend.ha_client.time.time", return_value=t0_wall + 60.0),
                    patch("backend.ha_client.time.monotonic", return_value=t0_mono + 60.0),
                ):
                    app2 = self._make_app(d, cfg)
                app2.ha.create_notification = ok_create  # type: ignore[method-assign]
                await app2._process_foreign_change_notifications(cfg, now_ts=t0_wall + 60.0)
                self.assertEqual(len(created2), 1)
                self.assertEqual(created2[0][2], "nibepilot_foreign_change_s1")
                self.assertIn("S1 ändrades från -1 till -2", created2[0][1])
                self.assertIn("45 minuterna", created2[0][1])
                saved2 = json.loads(holds_path.read_text(encoding="utf-8"))
                self.assertTrue(saved2[EID]["notified"])

                # Next cycle sends no duplicate.
                await app2._process_foreign_change_notifications(cfg, now_ts=t0_wall + 120.0)
                self.assertEqual(len(created2), 1)

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
