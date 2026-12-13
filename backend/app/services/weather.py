import time
from typing import Any

import httpx

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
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
        data = resp.json()
    if len(_cache) >= _CACHE_MAX:
        _cache.clear()
    _cache[key] = (time.monotonic(), data)
    return data
