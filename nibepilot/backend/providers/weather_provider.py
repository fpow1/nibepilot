"""Weather forecast provider supporting Home Assistant weather entities and Open-Meteo/SMHI."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time
import urllib.parse
import urllib.request
from datetime import datetime
from typing import Any, Dict, List, Optional

from backend.tz_util import get_tzinfo, local_dt

logger = logging.getLogger("nibepilot.weather")


def _iso_to_ts(iso_str: str, tz_name: Optional[str] = None) -> Optional[float]:
    if not iso_str:
        return None
    try:
        clean = iso_str.replace("Z", "+00:00")
        dt = datetime.fromisoformat(clean)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=get_tzinfo(tz_name))
        return dt.timestamp()
    except Exception:
        return None


def _format_coords(lat: float, lon: float) -> str:
    ns = "N" if lat >= 0 else "S"
    ew = "E" if lon >= 0 else "W"
    return f"{abs(lat):.2f}°{ns}, {abs(lon):.2f}°{ew}"


def _extract_service_forecast(data: Any, entity_id: str) -> List[Dict[str, Any]]:
    """Pull the hourly list out of a weather.get_forecasts response."""
    if not isinstance(data, dict):
        return []
    body = data.get("service_response", data)
    if not isinstance(body, dict):
        return []
    node = body.get(entity_id) or next(iter(body.values()), None)
    if isinstance(node, dict):
        raw = node.get("forecast")
        if isinstance(raw, list):
            return raw
    if isinstance(node, list):
        return node
    return []


def _estimate_solar_from_condition(cond: str, ts: float, tz_name: Optional[str] = None) -> float:
    """Estimate solar irradiance (W/m²) using local solar hour when HA lacks explicit radiation."""
    hour = local_dt(ts, tz_name).hour
    if hour < 6 or hour > 18:
        return 0.0
    day_curve = math.sin(((hour - 6) / 12.0) * math.pi)
    c = (cond or "").lower()
    if "sunny" in c or "clear" in c:
        peak = 520.0
    elif "partlycloudy" in c or "partly" in c:
        peak = 310.0
    elif "cloudy" in c:
        peak = 110.0
    else:
        peak = 75.0
    return round(peak * max(0.0, day_curve), 0)


class WeatherProvider:
    """Fetches hourly temperature, wind (m/s), and solar radiation (W/m²) with caching."""

    def __init__(self) -> None:
        self._cache: List[Dict[str, Any]] = []
        self._cache_until: float = 0.0
        self._cache_key: str = ""
        self.last_source: str = "none"
        self.last_source_detail: str = ""

    async def get_forecast(
        self,
        config: Dict[str, Any],
        ha_weather_state: Optional[Dict[str, Any]] = None,
        current_outdoor: Optional[float] = None,
        ha_client: Any = None,
    ) -> List[Dict[str, Any]]:
        w_cfg = config.get("weather", {})
        loc = config.get("location", {})
        source = w_cfg.get("source", "auto")
        lat = float(loc.get("latitude", 59.3293))
        lon = float(loc.get("longitude", 18.0686))
        tz_name = loc.get("time_zone")
        is_default_stockholm = abs(lat - 59.3293) < 1e-4 and abs(lon - 18.0686) < 1e-4

        async def _try_ha_entity() -> List[Dict[str, Any]]:
            if not ha_weather_state:
                return []
            eid = str(ha_weather_state.get("entity_id") or "")
            parsed = self._parse_ha_weather(ha_weather_state, tz_name=tz_name)
            if not parsed and eid:
                parsed = await self._forecast_via_ha_service(
                    ha_client,
                    eid,
                    tz_name,
                    state_attrs=ha_weather_state.get("attributes"),
                )
            return parsed

        # 1. Try HA weather entity when explicitly chosen OR when in auto with an untouched Stockholm default
        if ha_weather_state and (source == "ha_entity" or (source == "auto" and is_default_stockholm)):
            parsed = await _try_ha_entity()
            if parsed:
                self.last_source = "ha_entity"
                self.last_source_detail = str(ha_weather_state.get("entity_id") or "")
                return parsed

        # 2. Try Open-Meteo (MET Nordic / SMHI models in Scandinavia, includes exact W/m² solar)
        now = time.time()
        if source in ("auto", "coordinates"):
            cache_key = f"{lat:.3f},{lon:.3f}"
            if self._cache and now < self._cache_until and self._cache_key == cache_key:
                self.last_source = "open_meteo"
                self.last_source_detail = _format_coords(lat, lon)
                return self._cache
            fetched = await asyncio.to_thread(self._fetch_open_meteo_sync, lat, lon)
            if fetched:
                self._cache = fetched
                self._cache_until = now + 1800  # 30 min cache
                self._cache_key = cache_key
                self.last_source = "open_meteo"
                self.last_source_detail = _format_coords(lat, lon)
                return fetched

        # 3. Fallback to HA weather state if Open-Meteo was unreachable (e.g. offline LAN)
        if ha_weather_state and source != "ha_entity":
            parsed = await _try_ha_entity()
            if parsed:
                self.last_source = "ha_entity"
                self.last_source_detail = str(ha_weather_state.get("entity_id") or "")
                return parsed

        # 4. Demo forecast only. In Skarp drift a failed fetch must not invent a cold front.
        if str(config.get("operation_mode", "simulation")) != "active":
            self.last_source = "demo"
            self.last_source_detail = ""
            return self._synthetic_forecast(current_outdoor, tz_name=tz_name)
        logger.warning("Weather sources unavailable in active mode — weather offset stays at 0")
        self.last_source = "none"
        self.last_source_detail = ""
        return []

    async def _forecast_via_ha_service(
        self,
        ha_client: Any,
        entity_id: str,
        tz_name: Optional[str],
        state_attrs: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """HA 2024.3 removed the forecast attribute. The weather.get_forecasts service replaces it."""
        if ha_client is None or not getattr(ha_client, "is_connected_to_ha", False) or not entity_id:
            return []
        try:
            data = await ha_client._http(
                "POST",
                "/services/weather/get_forecasts?return_response",
                {"entity_id": entity_id, "type": "hourly"},
            )
        except Exception as exc:
            logger.warning("HA weather.get_forecasts failed for %s: %s", entity_id, exc)
            return []
        forecast = _extract_service_forecast(data, entity_id)
        if not forecast:
            return []
        cached_attrs = ((getattr(ha_client, "_last_states_cache", {}) or {}).get(entity_id) or {}).get("attributes")
        attrs = dict(cached_attrs or state_attrs or {})
        attrs["forecast"] = forecast
        return self._parse_ha_weather(
            {"entity_id": entity_id, "attributes": attrs},
            tz_name=tz_name,
        )

    def _parse_ha_weather(
        self, state_obj: Dict[str, Any], tz_name: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        attrs = state_obj.get("attributes", {})
        raw_fc = attrs.get("forecast")
        if not isinstance(raw_fc, list) or not raw_fc:
            return []
        result: List[Dict[str, Any]] = []
        wind_unit = str(attrs.get("wind_speed_unit", "m/s")).lower()
        temp_unit = str(attrs.get("temperature_unit", "°C")).strip().lower()
        is_fahrenheit = "f" in temp_unit
        for item in raw_fc:
            # P2-4 (v1.9.13): a malformed HA forecast item (non-numeric
            # temperature/wind/solar) used to crash weather fetching.
            # Skip the bad hour instead.
            try:
                ts = _iso_to_ts(str(item.get("datetime", "")), tz_name=tz_name)
                if ts is None:
                    continue
                wind = float(item.get("wind_speed") or 0.0)
                if "km/h" in wind_unit:
                    wind = wind / 3.6
                solar = item.get("solar_radiation")
                if solar is None:
                    solar = _estimate_solar_from_condition(str(item.get("condition", "")), ts, tz_name=tz_name)
                else:
                    solar = float(solar)
                temp = float(item["temperature"]) if item.get("temperature") is not None else None
                if temp is not None and is_fahrenheit:
                    temp = round((temp - 32.0) * 5.0 / 9.0, 1)
            except (TypeError, ValueError, AttributeError):
                logger.warning("Skipping malformed HA forecast item: %r", item)
                continue
            result.append({
                "ts": ts,
                "temp": temp,
                "wind_ms": round(wind, 1),
                "solar_wm2": float(solar),
            })
        result.sort(key=lambda x: x["ts"])
        return result

    def _fetch_open_meteo_sync(self, lat: float, lon: float) -> List[Dict[str, Any]]:
        params = urllib.parse.urlencode({
            "latitude": round(lat, 4),
            "longitude": round(lon, 4),
            "hourly": "temperature_2m,wind_speed_10m,shortwave_radiation",
            "wind_speed_unit": "ms",
            "forecast_days": 3,
            "timezone": "UTC",
        })
        url = f"https://api.open-meteo.com/v1/forecast?{params}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "NibePilot-HA-Addon/1.0"})
            with urllib.request.urlopen(req, timeout=6) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            hourly = data.get("hourly", {})
            times = hourly.get("time", [])
            temps = hourly.get("temperature_2m", [])
            winds = hourly.get("wind_speed_10m", [])
            solars = hourly.get("shortwave_radiation", [])
            out: List[Dict[str, Any]] = []
            for idx, t_str in enumerate(times):
                ts = _iso_to_ts(t_str if t_str.endswith("Z") else f"{t_str}:00+00:00")
                if ts is None:
                    continue
                # P2-4 (v1.9.13): guard non-numeric Open-Meteo values.
                try:
                    temp_v = float(temps[idx]) if idx < len(temps) and temps[idx] is not None else None
                    wind_v = float(winds[idx]) if idx < len(winds) and winds[idx] is not None else 0.0
                    solar_v = float(solars[idx]) if idx < len(solars) and solars[idx] is not None else 0.0
                except (TypeError, ValueError):
                    logger.warning("Skipping malformed Open-Meteo hour %r", t_str)
                    continue
                out.append({
                    "ts": ts,
                    "temp": temp_v,
                    "wind_ms": wind_v,
                    "solar_wm2": solar_v,
                })
            return out
        except Exception as exc:
            logger.debug("Open-Meteo fetch skipped/failed (falling back): %s", exc)
            return []

    def _synthetic_forecast(
        self, current_outdoor: Optional[float], tz_name: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        base_temp = float(current_outdoor) if current_outdoor is not None else -2.0
        now_hour = int(time.time() // 3600) * 3600
        h0 = local_dt(float(now_hour), tz_name).hour
        diurnal_0 = -3.2 * math.cos(((h0 - 4) / 24.0) * 2.0 * math.pi)
        pts: List[Dict[str, Any]] = []
        for h in range(-2, 34):
            ts = float(now_hour + h * 3600)
            local_h = local_dt(ts, tz_name).hour
            diurnal = -3.2 * math.cos(((local_h - 4) / 24.0) * 2.0 * math.pi) - diurnal_0
            front_trend = -1.6 * math.sin(max(0, h) / 9.0)
            temp = round(base_temp + diurnal * 0.55 + front_trend, 1)
            wind = round(4.2 + 3.4 * abs(math.sin((h + 3) / 7.0)), 1)
            solar = 0.0
            if 8 <= local_h <= 16:
                solar = round(340.0 * math.sin(((local_h - 8) / 8.0) * math.pi), 0)
            pts.append({
                "ts": ts,
                "temp": temp,
                "wind_ms": wind,
                "solar_wm2": max(0.0, solar),
            })
        return pts
