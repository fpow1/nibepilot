"""Timezone & structured logging helpers using pure Python 3.9+ stdlib."""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from typing import Optional

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore[assignment]


_DEFAULT_TZ_NAME: Optional[str] = os.environ.get("TZ") or None


def configure_logging() -> logging.Logger:
    level_str = os.environ.get("NIBEPILOT_LOG_LEVEL", "info").strip().upper()
    level = getattr(logging, level_str, logging.INFO)
    root = logging.getLogger("nibepilot")
    if not root.handlers:
        handler = logging.StreamHandler()
        formatter = logging.Formatter(
            fmt="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        handler.setFormatter(formatter)
        root.addHandler(handler)
    root.setLevel(level)
    return root


def set_default_timezone(tz_name: Optional[str]) -> None:
    global _DEFAULT_TZ_NAME
    if tz_name and str(tz_name).strip():
        _DEFAULT_TZ_NAME = str(tz_name).strip()


def get_tzinfo(tz_name: Optional[str] = None):
    candidate = (tz_name or _DEFAULT_TZ_NAME or "").strip()
    if candidate and ZoneInfo is not None:
        try:
            return ZoneInfo(candidate)
        except Exception:
            pass
    # Fallback to system local timezone
    return datetime.now().astimezone().tzinfo or timezone.utc


def local_dt(ts: float, tz_name: Optional[str] = None) -> datetime:
    return datetime.fromtimestamp(ts, tz=get_tzinfo(tz_name))
