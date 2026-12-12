"""Electricity price provider supporting HA sensors (Nord Pool, Tibber, EDS) & free Spot API."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from backend.tz_util import get_tzinfo, local_dt

logger = logging.getLogger("nibepilot.price")


def _parse_iso_ts(val: Any) -> Optional[float]:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    try:
        clean = str(val).strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(clean)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return None


class PriceProvider:
    """Provides 15-minute or 60-minute electricity price slots in SEK/EUR/NOK/DKK per kWh."""

    def __init__(self) -> None:
        self._cache: List[Dict[str, Any]] = []
        self._cache_until: float = 0.0
        self._cache_area: str = ""
        self._tibber_cache: List[Dict[str, Any]] = []
        self._tibber_cache_until: float = 0.0
        self._tibber_token_hash: str = ""
        # v1.9.15: which source the last price list really came from, and
        # why another source was skipped, so the UI and log can say it.
        self.last_source: str = ""
        self.last_note_sv: str = ""
        self.last_note_en: str = ""

    async def get_prices(
        self,
        config: Dict[str, Any],
        ha_price_state: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        p_cfg = config.get("price", {})
        loc = config.get("location", {})
        source = p_cfg.get("source", "auto")
        self.last_note_sv = ""
        self.last_note_en = ""
        tibber_token = str(p_cfg.get("tibber_api_token") or "").strip()
        area = str(loc.get("price_area", "SE3")).upper()
        tz_name = loc.get("time_zone")

        # 1. Direct Tibber GraphQL API (when source is "tibber_api", or in "auto" when token is set & no HA sensor)
        now = time.time()
        tibber_failed = False
        if tibber_token and (source == "tibber_api" or (source == "auto" and not ha_price_state)):
            tok_key = hashlib.sha256(tibber_token.encode("utf-8")).hexdigest()[:16]
            if self._tibber_cache and now < self._tibber_cache_until and self._tibber_token_hash == tok_key:
                self.last_source = "tibber_api"
                return self._tibber_cache
            fetched_tb = await asyncio.to_thread(self._fetch_tibber_api_sync, tibber_token)
            if fetched_tb:
                self._tibber_cache = fetched_tb
                self._tibber_cache_until = now + 1800
                self._tibber_token_hash = tok_key
                self.last_source = "tibber_api"
                return fetched_tb
            # P3-8 (v1.9.13): a failed Tibber fetch used to end here with
            # [] when source=tibber_api. Fall through to the spot API
            # below instead — a real spot price is safer than no prices,
            # and the fallback is logged.
            tibber_failed = True
            logger.warning("Tibber API returned no prices — falling back to spot API")

        # 2. Parse HA sensor attributes (Nord Pool, Tibber, Energi Data Service)
        if source in ("auto", "ha_sensor") and ha_price_state:
            parsed = self._parse_ha_price_sensor(ha_price_state, tz_name=tz_name)
            if parsed:
                self.last_source = "ha_sensor"
                return parsed
            # v1.9.15: Home Assistant's built-in Nord Pool and Tibber
            # integrations no longer put the day's price list in the
            # sensor's attributes (only "price now"), so there is no plan
            # to read. Say so instead of failing silently.
            eid = str(ha_price_state.get("entity_id") or "")
            self.last_note_sv = (
                f"Din elprissensor ({eid}) visar bara priset just nu, inte dagens prislista. "
                "Det gäller Home Assistants inbyggda Nord Pool och Tibber. NibePilot hämtar därför priserna från en annan källa."
            )
            self.last_note_en = (
                f"Your price sensor ({eid}) only shows the current price, not the day's price list. "
                "That is how Home Assistant's built-in Nord Pool and Tibber work, so NibePilot gets prices from another source."
            )
            logger.info("Price sensor %s has no price list attributes; falling back", eid)
            if source == "ha_sensor" and area in ("SE1", "SE2", "SE3", "SE4"):
                # Fall through to the spot API instead of having no prices.
                source = "spot_api"

        # 3. Built-in free spot price API (elprisetjustnu.se for SE1-SE4)
        if (source in ("auto", "spot_api") or (source == "tibber_api" and tibber_failed)) and area in ("SE1", "SE2", "SE3", "SE4"):
            if self._cache and now < self._cache_until and self._cache_area == area:
                self.last_source = "spot_api"
                return self._cache
            fetched = await asyncio.to_thread(self._fetch_elprisetjustnu_sync, area, tz_name)
            if fetched:
                self._cache = fetched
                self._cache_until = now + 1800
                self._cache_area = area
                self.last_source = "spot_api"
                return fetched

        # 4. Demo curve only. In Skarp drift a failed fetch must not invent prices for the pump.
        if str(config.get("operation_mode", "simulation")) != "active":
            self.last_source = "demo"
            return self._synthetic_prices(tz_name=tz_name)
        self.last_source = "none"
        logger.warning("Price sources unavailable in active mode — price control stays neutral")
        return []

    def _fetch_tibber_api_sync(self, token: str) -> List[Dict[str, Any]]:
        """Fetch today & tomorrow total electricity prices directly from Tibber GraphQL API."""
        query = (
            "{ viewer { homes { currentSubscription { priceInfo(resolution: QUARTER_HOURLY) "
            "{ today { total startsAt } tomorrow { total startsAt } } } } } }"
        )
        payload = json.dumps({"query": query}).encode("utf-8")
        req = urllib.request.Request(
            "https://api.tibber.com/v1-beta/gql",
            data=payload,
            method="POST",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "User-Agent": "NibePilot/1.1",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            logger.warning("Tibber API fetch failed: %s", exc)
            return []

        slots: List[Dict[str, Any]] = []
        homes = (((data or {}).get("data") or {}).get("viewer") or {}).get("homes") or []
        for home in homes:
            sub = home.get("currentSubscription") or {}
            pinfo = sub.get("priceInfo") or {}
            raw = list(pinfo.get("today") or []) + list(pinfo.get("tomorrow") or [])
            if not raw:
                continue
            for item in raw:
                st = _parse_iso_ts(item.get("startsAt"))
                val = item.get("total")
                if st is not None and val is not None:
                    # P2-4 (v1.9.13): a non-numeric Tibber value used to
                    # crash price fetching (float() outside try/except).
                    # Skip the bad slot instead.
                    try:
                        price_val = round(float(val), 4)
                    except (TypeError, ValueError):
                        logger.warning("Skipping non-numeric Tibber price value: %r", val)
                        continue
                    slots.append({
                        "start_ts": st,
                        "end_ts": st + 900.0,
                        "price": price_val,
                    })
            if slots:
                break
        slots.sort(key=lambda s: s["start_ts"])
        # v1.9.15: quarter-hourly since the Nordic market moved to 15-minute
        # prices; if Tibber still answers hourly, stretch each slot to the next.
        for i in range(len(slots) - 1):
            gap = slots[i + 1]["start_ts"] - slots[i]["start_ts"]
            if 600 <= gap <= 3600:
                slots[i]["end_ts"] = slots[i + 1]["start_ts"]
        if len(slots) >= 2:
            last_gap = slots[-1]["start_ts"] - slots[-2]["start_ts"]
            if 600 <= last_gap <= 3600:
                slots[-1]["end_ts"] = slots[-1]["start_ts"] + last_gap
        return slots

    def _parse_ha_price_sensor(
        self, state_obj: Dict[str, Any], tz_name: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        attrs = state_obj.get("attributes", {})
        unit = str(attrs.get("unit_of_measurement", "")).lower()
        scale = 0.01 if ("öre" in unit or "ore" in unit or "cent" in unit or "c/kwh" in unit) else 1.0
        if "mwh" in unit:
            scale = 0.001

        raw_entries: List[Any] = []
        for today_key, tom_key in (("raw_today", "raw_tomorrow"), ("today", "tomorrow"), ("prices", "")):
            td = attrs.get(today_key)
            if isinstance(td, list):
                raw_entries.extend(td)
            if tom_key:
                tm = attrs.get(tom_key)
                if isinstance(tm, list):
                    raw_entries.extend(tm)
            if raw_entries:
                break

        slots: List[Dict[str, Any]] = []
        tzinfo = get_tzinfo(tz_name)
        for idx, item in enumerate(raw_entries):
            if isinstance(item, dict):
                start_ts = _parse_iso_ts(
                    item.get("start") or item.get("startsAt") or item.get("hour") or item.get("from")
                )
                end_ts = _parse_iso_ts(item.get("end") or item.get("endsAt") or item.get("to"))
                val = item.get("value")
                if val is None:
                    val = item.get("price")
                if val is None:
                    val = item.get("total")
                if start_ts is not None and val is not None:
                    if end_ts is None:
                        end_ts = start_ts + 3600
                    # P2-4 (v1.9.13): skip non-numeric HA price values
                    # instead of crashing the whole price fetch.
                    try:
                        price_val = round(float(val) * scale, 4)
                    except (TypeError, ValueError):
                        logger.warning("Skipping non-numeric HA price value: %r", val)
                        continue
                    slots.append({
                        "start_ts": start_ts,
                        "end_ts": end_ts,
                        "price": price_val,
                    })
            elif isinstance(item, (int, float)):
                now_dt = datetime.now(tz=tzinfo).replace(hour=0, minute=0, second=0, microsecond=0)
                step_sec = 900 if len(raw_entries) >= 90 else 3600
                st = now_dt.timestamp() + idx * step_sec
                # P2-4 (v1.9.13): guard the numeric conversion (a bool
                # or NaN/inf sneaking in as a "number" must not crash).
                try:
                    price_val = round(float(item) * scale, 4)
                except (TypeError, ValueError):
                    continue
                if not math.isfinite(price_val):
                    continue
                slots.append({
                    "start_ts": st,
                    "end_ts": st + step_sec,
                    "price": price_val,
                })

        slots.sort(key=lambda s: s["start_ts"])
        for i in range(len(slots) - 1):
            gap = slots[i + 1]["start_ts"] - slots[i]["start_ts"]
            if 600 <= gap <= 3600:
                slots[i]["end_ts"] = slots[i + 1]["start_ts"]
        return slots

    def _fetch_elprisetjustnu_sync(self, area: str, tz_name: Optional[str] = None) -> List[Dict[str, Any]]:
        now_local = datetime.now(tz=get_tzinfo(tz_name))
        dates = [now_local.date(), (now_local + timedelta(days=1)).date()]
        slots: List[Dict[str, Any]] = []
        for d in dates:
            url = f"https://www.elprisetjustnu.se/api/v1/prices/{d.year}/{d.month:02d}-{d.day:02d}_{area}.json"
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "NibePilot-HA-Addon/1.0"})
                with urllib.request.urlopen(req, timeout=6) as resp:
                    items = json.loads(resp.read().decode("utf-8"))
                for it in items:
                    st = _parse_iso_ts(it.get("time_start"))
                    et = _parse_iso_ts(it.get("time_end"))
                    sek = it.get("SEK_per_kWh")
                    if st is not None and sek is not None:
                        # P2-4 (v1.9.13): skip non-numeric spot prices.
                        try:
                            price_val = round(float(sek), 4)
                        except (TypeError, ValueError):
                            logger.warning("Skipping non-numeric spot price value: %r", sek)
                            continue
                        slots.append({
                            "start_ts": st,
                            "end_ts": et if et is not None else st + 900,
                            "price": price_val,
                        })
            except Exception as exc:
                logger.debug("Spot API fetch skipped/failed for %s (%s): %s", d, area, exc)
                continue
        slots.sort(key=lambda s: s["start_ts"])
        return slots

    def _synthetic_prices(self, tz_name: Optional[str] = None) -> List[Dict[str, Any]]:
        """Generate realistic Nordic 15-minute spot prices (night trough + 08:00 & 18:00 local peaks)."""
        base_slot = int(time.time() // 900) * 900 - 6 * 3600
        slots: List[Dict[str, Any]] = []
        for i in range(144):  # 36 hours of 15-min intervals
            st = float(base_slot + i * 900)
            dt_loc = local_dt(st, tz_name)
            h_frac = (dt_loc.hour + dt_loc.minute / 60.0) % 24.0
            morning_peak = 0.65 * math.exp(-((h_frac - 8.0) ** 2) / 3.2)
            evening_peak = 1.05 * math.exp(-((h_frac - 18.0) ** 2) / 4.0)
            night_dip = -0.32 * math.exp(-((h_frac - 3.0) ** 2) / 5.5)
            ripple = 0.05 * math.sin(i * 0.7)
            price = max(0.12, round(0.68 + morning_peak + evening_peak + night_dip + ripple, 3))
            slots.append({
                "start_ts": st,
                "end_ts": st + 900.0,
                "price": price,
            })
        return slots
