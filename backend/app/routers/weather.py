import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.districts import District, find_district
from app.services.alerts import AlertOut, weather_alerts
from app.services.weather import fetch_open_meteo

logger = logging.getLogger(__name__)
router = APIRouter(tags=["weather"])


class WeatherOut(BaseModel):
    latitude: float
    longitude: float
    timezone: str
    # The district's name in each language; None when asked by coordinates.
    names: dict[str, str] | None = None
    current: dict[str, Any]
    daily: dict[str, Any]


def _require_located(place: District) -> None:
    if not place.located:
        raise HTTPException(status_code=404, detail="We do not know this district")


async def _forecast(lat: float, lon: float) -> dict[str, Any]:
    try:
        return await fetch_open_meteo(lat, lon)
    except Exception as exc:
        # The status is what tells a blocked or rate-limited server from a
        # network fault.
        status = getattr(getattr(exc, "response", None), "status_code", None)
        logger.warning("weather: Open-Meteo failed: %s status=%s", type(exc).__name__, status)
        raise HTTPException(status_code=503, detail="Weather service unavailable") from exc


@router.get("/weather", response_model=WeatherOut)
async def get_weather(
    district: str | None = Query(default=None, description="District name; Bargarh when left out"),
    state: str | None = Query(default=None, max_length=60),
    lat: float | None = Query(default=None, ge=-90.0, le=90.0),
    lon: float | None = Query(default=None, ge=-180.0, le=180.0),
) -> WeatherOut:
    """Return current and daily forecast from Open-Meteo, for a district or for
    a point (lat and lon together)."""
    if (lat is None) != (lon is None):
        raise HTTPException(status_code=422, detail="Give both lat and lon, or neither")
    place = find_district(district, state)
    names = place.names if lat is None else None
    if lat is None or lon is None:
        _require_located(place)
        lat, lon = place.latitude, place.longitude
    data = await _forecast(lat, lon)
    return WeatherOut(
        latitude=float(data.get("latitude", lat)),
        longitude=float(data.get("longitude", lon)),
        timezone=str(data.get("timezone", "UTC")),
        names=names,
        current=data.get("current") or {},
        daily=data.get("daily") or {},
    )


@router.get("/weather/alerts", response_model=list[AlertOut])
async def get_weather_alerts(
    district: str | None = Query(default=None, description="District name; Bargarh when left out"),
    state: str | None = Query(default=None, max_length=60),
) -> list[AlertOut]:
    """Rain and heat warnings for the next three days. Empty when there is
    nothing to warn about. GET /alerts has these and the price alerts."""
    place = find_district(district, state)
    _require_located(place)
    data = await _forecast(place.latitude, place.longitude)
    return weather_alerts(data.get("daily") or {})
