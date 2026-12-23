"""v1.9.48: Export full decision log as CSV (/api/export/decisions.csv?hours=168)."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.main import NibePilotApp, route_request  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
EXPECTED_HEADER = ["time_local", "time_utc", "mode", "category", "msg_sv", "msg_en", "details_sv", "details_en"]


def _split_resp(raw: bytes) -> Tuple[bytes, bytes]:
    return raw.split(b"\r\n\r\n", 1)


def _insert_rows(app: NibePilotApp, rows: List[Tuple[float, str, str, str, str]]) -> None:
    with app.history_store._conn_ctx() as conn:
        conn.executemany(
            "INSERT INTO decision_log (ts, mode, category, msg_sv, msg_en) VALUES (?, ?, ?, ?, ?)",
            rows,
        )


def _parse_csv(body: bytes) -> List[List[str]]:
    text = body.decode("utf-8")
    assert text.startswith("\ufeff"), "CSV must start with UTF-8 BOM"
    return list(csv.reader(io.StringIO(text[1:])))


class TestDecisionsCsvExport(unittest.TestCase):
    def _make_app(self, tmpdir: str, tz_name: str = "Europe/Stockholm") -> NibePilotApp:
        app = NibePilotApp(data_dir=tmpdir)
        app.config_store.update({"location": {"time_zone": tz_name}})
        app.history_store.clear_logs()
        return app

    def _get(self, app: NibePilotApp, query: Optional[Dict[str, List[str]]] = None) -> Tuple[bytes, bytes]:
        raw = asyncio.run(route_request(app, "GET", "/api/export/decisions.csv", query or {}, b""))
        return _split_resp(raw)

    def test_empty_decision_log_returns_header_only(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            app = self._make_app(d)
            hdr, body = self._get(app)
            self.assertIn(b"200 OK", hdr)
            self.assertIn(b"Content-Type: text/csv; charset=utf-8", hdr)
            self.assertIn(b'Content-Disposition: attachment; filename="nibepilot_decisions_7d.csv"', hdr)
            rows = _parse_csv(body)
            self.assertEqual(rows, [EXPECTED_HEADER])

    def test_invalid_hours_returns_400(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            app = self._make_app(d)
            for bad in ("0", "-5", "abc", "8761", "999999"):
                hdr, body = self._get(app, {"hours": [bad]})
                self.assertIn(b"400 Bad Request", hdr, f"Expected 400 for hours={bad!r}")
                payload = json.loads(body.decode("utf-8"))
                self.assertIn("error", payload)
            # Default (no hours parameter) uses 168 and returns 200.
            hdr_ok, _ = self._get(app, {})
            self.assertIn(b"200 OK", hdr_ok)

    def test_columns_timestamps_and_hours_filter(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            app = self._make_app(d, tz_name="Europe/Stockholm")
            now = time.time()
            # One old row outside 168h, 120 recent rows inside 168h (>100 limit of diagnostics.json).
            rows_to_add = [
                (now - 200 * 3600.0, "active", "price", "Gammal rad", "Old row"),
            ]
            for i in range(120):
                ts = now - (120 - i) * 60.0
                rows_to_add.append((ts, "simulation", "control", f"Beslut {i}", f"Decision {i}"))
            _insert_rows(app, rows_to_add)

            hdr, body = self._get(app, {"hours": ["168"]})
            self.assertIn(b"200 OK", hdr)
            parsed = _parse_csv(body)
            self.assertEqual(parsed[0], EXPECTED_HEADER)
            data = parsed[1:]
            self.assertEqual(len(data), 120)
            self.assertEqual(data[0][4], "Beslut 0")
            self.assertEqual(data[-1][4], "Beslut 119")
            # Local timestamp carries Stockholm offset (+01:00 or +02:00); UTC carries +00:00.
            self.assertTrue(data[0][0].endswith(("+01:00", "+02:00")), f"Unexpected local tz: {data[0][0]}")
            self.assertTrue(data[0][1].endswith("+00:00"), f"Unexpected UTC tz: {data[0][1]}")
            self.assertEqual(data[0][2], "simulation")
            self.assertEqual(data[0][3], "control")
            self.assertEqual(data[0][5], "Decision 0")

    def test_swedish_chars_quotes_and_newlines(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            app = self._make_app(d)
            now = time.time()
            sv = 'Värmekurva åäöÅÄÖ, "citat"\nRad två'
            en = 'Heat curve, "quoted"\nLine two'
            _insert_rows(app, [(now - 60.0, "active", "indoor", sv, en)])

            hdr, body = self._get(app, {"hours": ["24"]})
            self.assertIn(b"200 OK", hdr)
            parsed = _parse_csv(body)
            self.assertEqual(len(parsed), 2)
            self.assertEqual(len(parsed[1]), 8)
            self.assertEqual(parsed[1][4], sv)
            self.assertEqual(parsed[1][5], en)

    def test_excel_formula_injection_neutralized(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            app = self._make_app(d)
            now = time.time()
            _insert_rows(
                app,
                [
                    (now - 600.0, "=cmd", "+cat", "=SUM(A1:A2)", "@cmd"),
                    (now - 500.0, "active", "price", "+1.0 K", "-2.0 K"),
                    (now - 400.0, "active", "price", " =1+1", "\t=1+1"),
                    (now - 300.0, "active", "price", "Pristopp: -2.0 K", "Price peak: -2.0 K"),
                ],
            )
            _, body = self._get(app, {"hours": ["24"]})
            data = _parse_csv(body)[1:]
            self.assertEqual(data[0][2], "'=cmd")
            self.assertEqual(data[0][3], "'+cat")
            self.assertEqual(data[0][4], "'=SUM(A1:A2)")
            self.assertEqual(data[0][5], "'@cmd")
            self.assertEqual(data[1][4], "'+1.0 K")
            self.assertEqual(data[1][5], "'-2.0 K")
            self.assertEqual(data[2][4], "' =1+1")
            self.assertEqual(data[2][5], "'\t=1+1")
            # Normal text with a hyphen in the middle must NOT be prefixed.
            self.assertEqual(data[3][4], "Pristopp: -2.0 K")
            self.assertEqual(data[3][5], "Price peak: -2.0 K")

    def test_no_tokens_or_urls_exported(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            app = self._make_app(d)
            app.config_store.update({"price": {"tibber_api_token": "secret_tibber_tok_999"}})
            app.ha.token = "secret_ha_tok_888"
            now = time.time()
            msg_sv = (
                "Fel mot http://homeassistant.local:8123/api?token=abc "
                "och https://api.tibber.com/v1-beta/gql "
                "Bearer eyJsecret123 token=mysecret "
                "tok=secret_tibber_tok_999 ha=secret_ha_tok_888"
            )
            msg_en = (
                "Error calling http://homeassistant.local:8123/api?token=abc "
                "Bearer eyJsecret123 token=mysecret"
            )
            _insert_rows(app, [(now - 60.0, "active", "system", msg_sv, msg_en)])

            hdr, body = self._get(app, {"hours": ["24"]})
            self.assertIn(b"200 OK", hdr)
            text = body.decode("utf-8")
            for forbidden in (
                "http://",
                "https://",
                "homeassistant.local",
                "eyJsecret123",
                "mysecret",
                "secret_tibber_tok_999",
                "secret_ha_tok_888",
            ):
                self.assertNotIn(forbidden, text, f"Forbidden secret/URL leaked: {forbidden}")

    def test_ui_button_and_i18n_keys(self) -> None:
        html = (REPO_ROOT / "nibepilot" / "frontend" / "index.html").read_text(encoding="utf-8")
        self.assertIn('./api/export/decisions.csv?hours=168', html)
        self.assertIn('data-i18n="btn_export_decisions_csv"', html)

        i18n = (REPO_ROOT / "nibepilot" / "frontend" / "i18n.js").read_text(encoding="utf-8")
        self.assertEqual(i18n.count("btn_export_decisions_csv:"), 2, "Expected key in both sv and en")


if __name__ == "__main__":
    unittest.main()
