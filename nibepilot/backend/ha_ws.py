"""Minimal, read-only Home Assistant WebSocket client (stdlib only).

v1.9.22: used for one thing only: counting Nibe/myUplink entities that are
disabled in the entity registry, so the "no entities found" message can say
"N entities are disabled" instead of guessing. The REST API (/states) never
shows registry-disabled entities, which is why this exists.

Sends exactly two messages (auth, config/entity_registry/list) and closes.
It never writes anything to Home Assistant. Every failure raises; callers
treat any exception as "count unknown" and fall back to the generic text.
"""
from __future__ import annotations

import base64
import json
import os
import socket
import ssl
import struct
import urllib.parse
from typing import Any, Dict, Optional, Tuple

PUMP_PLATFORMS = ("nibe_heatpump", "myuplink")
_MAX_MESSAGE = 64 * 1024 * 1024


def websocket_url(base_url: str) -> str:
    """REST base url -> WebSocket url.

    http://supervisor/core/api -> ws://supervisor/core/websocket
    http://host:8123/api       -> ws://host:8123/api/websocket
    """
    u = urllib.parse.urlsplit(base_url.rstrip("/"))
    scheme = "wss" if u.scheme == "https" else "ws"
    path = u.path
    if u.hostname == "supervisor" and path.endswith("/core/api"):
        path = path[: -len("/api")] + "/websocket"
    elif path.endswith("/api"):
        path = path + "/websocket"
    else:
        path = path.rstrip("/") + "/api/websocket"
    return urllib.parse.urlunsplit((scheme, u.netloc, path, "", ""))


class _Conn:
    def __init__(self, url: str, timeout: float) -> None:
        u = urllib.parse.urlsplit(url)
        secure = u.scheme == "wss"
        host = u.hostname or ""
        port = u.port or (443 if secure else 80)
        raw = socket.create_connection((host, port), timeout=timeout)
        if secure:
            raw = ssl.create_default_context().wrap_socket(raw, server_hostname=host)
        self.sock = raw
        self.sock.settimeout(timeout)
        self._buf = bytearray()
        key = base64.b64encode(os.urandom(16)).decode()
        host_hdr = u.netloc
        req = (
            f"GET {u.path or '/'} HTTP/1.1\r\nHost: {host_hdr}\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode())
        head = self._read_until(b"\r\n\r\n")
        status = head.split(b"\r\n", 1)[0]
        if b" 101 " not in status + b" ":
            raise ConnectionError(f"WebSocket upgrade refused: {status[:80]!r}")

    def _recv(self) -> bytes:
        chunk = self.sock.recv(65536)
        if not chunk:
            raise ConnectionError("WebSocket closed")
        return chunk

    def _read_until(self, marker: bytes) -> bytes:
        while marker not in self._buf:
            if len(self._buf) > 65536:
                raise ConnectionError("WebSocket handshake too long")
            self._buf += self._recv()
        idx = self._buf.index(marker)
        head = bytes(self._buf[:idx])
        del self._buf[: idx + len(marker)]
        return head

    def _read_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            self._buf += self._recv()
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def send_json(self, obj: Dict[str, Any]) -> None:
        data = json.dumps(obj).encode()
        n = len(data)
        if n < 126:
            hdr = struct.pack("!BB", 0x81, 0x80 | n)
        elif n < 65536:
            hdr = struct.pack("!BBH", 0x81, 0x80 | 126, n)
        else:
            hdr = struct.pack("!BBQ", 0x81, 0x80 | 127, n)
        mask = os.urandom(4)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.sock.sendall(hdr + mask + masked)

    def _frame(self) -> Tuple[bool, int, bytes]:
        b1, b2 = self._read_exact(2)
        fin, op = bool(b1 & 0x80), b1 & 0x0F
        n = b2 & 0x7F
        if n == 126:
            n = struct.unpack("!H", self._read_exact(2))[0]
        elif n == 127:
            n = struct.unpack("!Q", self._read_exact(8))[0]
        if n > _MAX_MESSAGE:
            raise ConnectionError("WebSocket message too large")
        mask = self._read_exact(4) if b2 & 0x80 else b""
        data = self._read_exact(n)
        if mask:
            data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        return fin, op, data

    def recv_json(self) -> Dict[str, Any]:
        parts = []
        total = 0
        while True:
            fin, op, data = self._frame()
            if op == 0x8:
                raise ConnectionError("WebSocket closed by server")
            if op in (0x9, 0xA):  # ping/pong: ignore (short-lived client)
                continue
            parts.append(data)
            total += len(data)
            if total > _MAX_MESSAGE:
                raise ConnectionError("WebSocket message too large")
            if fin:
                return json.loads(b"".join(parts).decode("utf-8"))

    def close(self) -> None:
        try:
            self.sock.sendall(struct.pack("!BB", 0x88, 0x80) + os.urandom(4))
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass


def fetch_entity_registry(base_url: str, token: str, timeout: float = 6.0) -> list:
    conn = _Conn(websocket_url(base_url), timeout)
    try:
        first = conn.recv_json()
        if first.get("type") != "auth_required":
            raise ConnectionError(f"Unexpected first message: {first.get('type')}")
        conn.send_json({"type": "auth", "access_token": token})
        auth = conn.recv_json()
        if auth.get("type") != "auth_ok":
            raise PermissionError("WebSocket auth failed")
        conn.send_json({"id": 1, "type": "config/entity_registry/list"})
        while True:
            msg = conn.recv_json()
            if msg.get("id") == 1 and msg.get("type") == "result":
                if not msg.get("success"):
                    raise ConnectionError("entity_registry/list failed")
                res = msg.get("result")
                return res if isinstance(res, list) else []
    finally:
        conn.close()


def count_disabled_pump_entities(entries: list) -> Dict[str, int]:
    """Count registry entries of the Nibe integrations that are disabled."""
    out: Dict[str, int] = {p: 0 for p in PUMP_PLATFORMS}
    for e in entries or []:
        if not isinstance(e, dict):
            continue
        plat = str(e.get("platform") or "")
        if plat in out and e.get("disabled_by"):
            out[plat] += 1
    out["total"] = sum(out[p] for p in PUMP_PLATFORMS)
    return out


def disabled_pump_entity_counts(base_url: str, token: str, timeout: float = 6.0) -> Optional[Dict[str, int]]:
    return count_disabled_pump_entities(fetch_entity_registry(base_url, token, timeout))


# v1.9.24: myUplink offers a pump point as a writable HA number entity
# only when the cloud marks it writable. The registry unique_id is
# "<device id>-<point id>"; 3671 is heating offset S1 on the S series,
# 47011 on the F series (both "Heating offset climate system 1").
MYUPLINK_OFFSET_POINTS = ("3671", "47011")


def find_myuplink_offset_entries(entries: list) -> list:
    """myUplink number entities for curve offset S1, enabled ones first."""
    found = []
    for e in entries or []:
        if not isinstance(e, dict) or str(e.get("platform") or "") != "myuplink":
            continue
        eid = str(e.get("entity_id") or "")
        point = str(e.get("unique_id") or "").rsplit("-", 1)[-1]
        if eid.startswith("number.") and point in MYUPLINK_OFFSET_POINTS:
            found.append({"entity_id": eid, "point": point, "disabled": bool(e.get("disabled_by"))})
    found.sort(key=lambda x: (x["disabled"], MYUPLINK_OFFSET_POINTS.index(x["point"]), x["entity_id"]))
    return found


def myuplink_offset_entries(base_url: str, token: str, timeout: float = 6.0) -> list:
    return find_myuplink_offset_entries(fetch_entity_registry(base_url, token, timeout))
