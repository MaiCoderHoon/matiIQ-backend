from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

router = APIRouter(tags=["weather"])

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"


class WeatherOut(BaseModel):
    latitude: float
    longitude: float
    timezone: str
    current: dict[str, Any]
    daily: dict[str, Any]


async def fetch_open_meteo(lat: float, lon: float) -> dict[str, Any]:
    params = {
        "latitude": lat,
        "longitude": lon,
        "current": "temperature_2m,relative_humidity_2m,precipitation,wind_speed_10m",
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_sum",
        "timezone": "auto",
    }
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(OPEN_METEO_URL, params=params)
        resp.raise_for_status()
        return resp.json()


@router.get("/weather", response_model=WeatherOut)
async def get_weather(
    lat: float = Query(default=21.3347, ge=-90.0, le=90.0),
    lon: float = Query(default=83.6194, ge=-180.0, le=180.0),
) -> WeatherOut:
    """Return current and daily forecast from Open-Meteo."""
    try:
        data = await fetch_open_meteo(lat, lon)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Weather service unavailable") from exc

    return WeatherOut(
        latitude=float(data.get("latitude", lat)),
        longitude=float(data.get("longitude", lon)),
        timezone=str(data.get("timezone", "UTC")),
        current=data.get("current") or {},
        daily=data.get("daily") or {},
    )
