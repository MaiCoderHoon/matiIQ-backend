import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

logger = logging.getLogger(__name__)

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
# MET Norway: free, no key, and asks callers to name themselves. Used when
# Open-Meteo refuses, which its per-address daily limit does on a shared host.
MET_URL = "https://api.met.no/weatherapi/locationforecast/2.0/compact"
MET_AGENT = "BhoomiIQ/1.0 github.com/MaiCoderHoon/matiIQ"
# Every district the app knows is in India.
_IST = timezone(timedelta(hours=5, minutes=30))
# MET's symbol names as the WMO codes Open-Meteo sends, which the app reads.
# Checked in order, so the more telling word wins.
_WMO = (
    ("thunder", 95), ("snow", 73), ("sleet", 73), ("heavyrain", 65),
    ("rainshowers", 80), ("lightrain", 61), ("rain", 63), ("fog", 45),
    ("partlycloudy", 2), ("cloudy", 3), ("fair", 1), ("clearsky", 0),
)
_CACHE_SECONDS = 600
_CACHE_MAX = 200
_cache: dict[tuple[float, float], tuple[float, dict[str, Any]]] = {}


async def fetch_open_meteo(lat: float, lon: float) -> dict[str, Any]:
    """Current weather and a 7-day forecast. Kept for ten minutes, because the
    home screen, the alerts and the voice agent all ask for the same place."""
    key = (round(lat, 2), round(lon, 2))
    cached = _cache.get(key)
    if cached and time.monotonic() - cached[0] < _CACHE_SECONDS:
        return cached[1]

    try:
        data = await _open_meteo(lat, lon)
    except Exception as exc:
        logger.warning("weather: Open-Meteo failed (%s), asking MET Norway", exc)
        data = await _met_norway(lat, lon)
    if len(_cache) >= _CACHE_MAX:
        _cache.clear()
    _cache[key] = (time.monotonic(), data)
    return data


async def _open_meteo(lat: float, lon: float) -> dict[str, Any]:
    params = {
        "latitude": lat,
        "longitude": lon,
        "current": "temperature_2m,relative_humidity_2m,precipitation,weather_code,wind_speed_10m",
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_sum",
        "timezone": "auto",
    }
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(OPEN_METEO_URL, params=params)
        resp.raise_for_status()
        return resp.json()


async def _met_norway(lat: float, lon: float) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=10.0, headers={"User-Agent": MET_AGENT}) as client:
        resp = await client.get(MET_URL, params={"lat": round(lat, 4), "lon": round(lon, 4)})
        resp.raise_for_status()
        return from_met(resp.json(), lat, lon)


def from_met(body: dict[str, Any], lat: float, lon: float) -> dict[str, Any]:
    """MET Norway's time series in the shape of Open-Meteo's answer."""
    series = body["properties"]["timeseries"]
    days: dict[str, dict[str, Any]] = {}
    covered: datetime | None = None
    for step in series:
        at = datetime.fromisoformat(step["time"].replace("Z", "+00:00"))
        data = step["data"]
        day = days.setdefault(
            at.astimezone(_IST).date().isoformat(), {"temps": [], "rain": 0.0}
        )
        day["temps"].append(data["instant"]["details"]["air_temperature"])
        # Steps are hourly at first, then six-hourly. Each hour's rain is
        # counted once.
        if covered and at < covered:
            continue
        for key, hours in (("next_1_hours", 1), ("next_6_hours", 6)):
            if key in data:
                day["rain"] += data[key]["details"].get("precipitation_amount", 0.0)
                covered = at + timedelta(hours=hours)
                break

    first = series[0]["data"]
    now = first["instant"]["details"]
    hour = first.get("next_1_hours") or first.get("next_6_hours") or {}
    symbol = (hour.get("summary") or {}).get("symbol_code", "")
    dates = sorted(days)[:7]
    return {
        "latitude": lat,
        "longitude": lon,
        "timezone": "Asia/Kolkata",
        "current": {
            "temperature_2m": now["air_temperature"],
            "relative_humidity_2m": now.get("relative_humidity"),
            "precipitation": (hour.get("details") or {}).get("precipitation_amount", 0.0),
            "weather_code": next((code for name, code in _WMO if name in symbol), 3),
            # MET gives metres a second; Open-Meteo gives km an hour.
            "wind_speed_10m": round(now.get("wind_speed", 0.0) * 3.6, 1),
        },
        "daily": {
            "time": dates,
            "temperature_2m_max": [max(days[d]["temps"]) for d in dates],
            "temperature_2m_min": [min(days[d]["temps"]) for d in dates],
            "precipitation_sum": [round(days[d]["rain"], 1) for d in dates],
        },
    }
