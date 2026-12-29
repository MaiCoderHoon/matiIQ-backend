import logging
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query

from app.db import Database, get_optional_db
from app.districts import find_district
from app.services.alerts import AlertOut, price_alert, weather_alerts
from app.services.market import Crop, load_market
from app.services.weather import fetch_open_meteo

logger = logging.getLogger(__name__)

router = APIRouter(tags=["alerts"])


@router.get("/alerts", response_model=list[AlertOut])
async def list_alerts(
    district: str | None = Query(default=None, description="District name; Bargarh when left out"),
    state: str | None = Query(default=None, max_length=60),
    db: Database | None = Depends(get_optional_db),
) -> list[AlertOut]:
    """Weather warnings from the live forecast, and crops whose price is moving.

    An empty list means there is nothing to warn about. When one source is down
    the other's alerts are still returned; 503 when both are.
    """
    place = find_district(district, state)
    alerts: list[AlertOut] = []
    failures = 0

    try:
        if place.located:
            weather = await fetch_open_meteo(place.latitude, place.longitude)
            alerts += weather_alerts(weather.get("daily") or {})
    except Exception as exc:
        logger.warning("alerts: no weather: %s", type(exc).__name__)
        failures += 1

    try:
        if db is None:
            raise RuntimeError("no database")
        for crop in Crop:
            market = await load_market(db, crop, place)
            alert = price_alert(market, date.today(), place.state) if market else None
            if alert:
                alerts.append(alert)
    except Exception as exc:
        logger.warning("alerts: no prices: %s", type(exc).__name__)
        failures += 1

    if failures == 2:
        raise HTTPException(status_code=503, detail="Alerts are unavailable")
    return sorted(alerts, key=lambda a: a.hoursAgo)
