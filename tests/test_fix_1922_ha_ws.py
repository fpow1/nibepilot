"""v1.9.22: read-only WebSocket count of disabled Nibe entities."""
import base64
import hashlib
import json
import os
import socket
import struct
import sys
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "nibepilot"))

from backend import ha_ws  # noqa: E402


def _send(conn, obj, split=False):
    data = json.dumps(obj).encode()
    chunks = [data[: len(data) // 2], data[len(data) // 2:]] if split else [data]
    for i, c in enumerate(chunks):
        op = 0x1 if i == 0 else 0x0
        fin = 0x80 if i == len(chunks) - 1 else 0
        n = len(c)
        if n < 126:
            hdr = struct.pack("!BB", fin | op, n)
        elif n < 65536:
            hdr = struct.pack("!BBH", fin | op, 126, n)
        else:
            hdr = struct.pack("!BBQ", fin | op, 127, n)
        conn.sendall(hdr + c)


def _recv(conn):
    def exact(n):
        b = b""
        while len(b) < n:
            b += conn.recv(n - len(b))
        return b
    b1, b2 = exact(2)
    n = b2 & 0x7F
    if n == 126:
        n = struct.unpack("!H", exact(2))[0]
    elif n == 127:
        n = struct.unpack("!Q", exact(8))[0]
    mask = exact(4)
    data = bytes(b ^ mask[i % 4] for i, b in enumerate(exact(n)))
    return json.loads(data) if (b1 & 0x0F) == 1 else None


class FakeHA(threading.Thread):
    def __init__(self, entries, token="good"):
        super().__init__(daemon=True)
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(1)
        self.port = self.srv.getsockname()[1]
        self.entries = entries
        self.token = token
        self.received = []

    def run(self):
        conn, _ = self.srv.accept()
        req = b""
        while b"\r\n\r\n" not in req:
            req += conn.recv(4096)
        key = [l.split(b": ", 1)[1] for l in req.split(b"\r\n") if l.lower().startswith(b"sec-websocket-key")][0]
        acc = base64.b64encode(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
        conn.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: " + acc + b"\r\n\r\n")
        _send(conn, {"type": "auth_required"})
        auth = _recv(conn)
        self.received.append(auth)
        if auth.get("access_token") != self.token:
            _send(conn, {"type": "auth_invalid"})
            conn.close()
            return
        _send(conn, {"type": "auth_ok"})
        cmd = _recv(conn)
        self.received.append(cmd)
        _send(conn, {"id": cmd["id"], "type": "result", "success": True, "result": self.entries}, split=True)
        try:
            _recv(conn)
        except Exception:
            pass
        conn.close()


class TestHaWs(unittest.TestCase):
    def test_url_mapping(self):
        self.assertEqual(ha_ws.websocket_url("http://supervisor/core/api"), "ws://supervisor/core/websocket")
        self.assertEqual(ha_ws.websocket_url("http://ha.local:8123/api"), "ws://ha.local:8123/api/websocket")
        self.assertEqual(ha_ws.websocket_url("https://x.example/api"), "wss://x.example/api/websocket")

    def test_counts_disabled_nibe_entities_read_only(self):
        entries = [{"entity_id": f"sensor.nibe_{i}_4{i:04d}", "platform": "nibe_heatpump", "disabled_by": "integration"} for i in range(300)]
        entries += [
            {"entity_id": "sensor.bt1_30002", "platform": "nibe_heatpump", "disabled_by": None},
            {"entity_id": "sensor.myup_x", "platform": "myuplink", "disabled_by": "user"},
            {"entity_id": "sensor.other", "platform": "sensibo", "disabled_by": "integration"},
        ]
        srv = FakeHA(entries)
        srv.start()
        got = ha_ws.disabled_pump_entity_counts(f"http://127.0.0.1:{srv.port}/api", "good", 5.0)
        srv.join(5)
        self.assertEqual(got, {"nibe_heatpump": 300, "myuplink": 1, "total": 301})
        self.assertEqual([m.get("type") for m in srv.received], ["auth", "config/entity_registry/list"])

    def test_bad_token_raises(self):
        srv = FakeHA([], token="good")
        srv.start()
        with self.assertRaises(Exception):
            ha_ws.disabled_pump_entity_counts(f"http://127.0.0.1:{srv.port}/api", "bad", 5.0)
        srv.join(5)

    def test_client_returns_none_in_demo_and_on_error(self):
        import asyncio
        from backend.ha_client import HomeAssistantClient

        ha = HomeAssistantClient()
        self.assertIsNone(asyncio.run(ha.disabled_pump_entity_counts()))
        ha.base_url, ha.token = "http://127.0.0.1:1/api", "x"
        self.assertIsNone(asyncio.run(ha.disabled_pump_entity_counts()))

    def test_route_returns_null_counts_in_demo(self):
        import asyncio
        import tempfile
        from backend.main import NibePilotApp, route_request

        async def _run():
            with tempfile.TemporaryDirectory() as d:
                app = NibePilotApp(data_dir=d)
                raw = await route_request(app, "GET", "/api/disabled_pump_entities", {}, b"")
                head, body = raw.split(b"\r\n\r\n", 1)
                self.assertIn(b"200 OK", head)
                self.assertEqual(json.loads(body.decode("utf-8")), {"counts": None})

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
