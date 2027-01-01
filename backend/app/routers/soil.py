import logging
from datetime import date
from enum import Enum
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.db import Database, get_db
from app.districts import District, find_district
from app.services.crops import CropAdvice, Season, advise_crops
from app.services.soil import soil_for
from app.services.weather import fetch_open_meteo

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/soil", tags=["soil"])


class SoilTexture(str, Enum):
    sandy = "sandy"
    loam = "loam"
    clay = "clay"


class SoilProfileOut(BaseModel):
    ph: float = Field(..., ge=0.0, le=14.0)
    organicCarbonPercent: float = Field(..., ge=0.0)
    texture: SoilTexture
    # Always null: there is no measured source for these yet.
    nitrogenKgHa: float | None = None
    phosphorusKgHa: float | None = None
    potassiumKgHa: float | None = None


async def _read_soil(db: Database, place: District) -> dict[str, Any]:
    try:
        soil = await soil_for(db, place)
    except httpx.HTTPError as exc:
        logger.warning("no soil from SoilGrids: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Soil data is not available right now")
    if soil is None:
        name = place.names["english"]
        raise HTTPException(status_code=404, detail=f"No soil profile for {name}")
    return soil


@router.get("/profile", response_model=SoilProfileOut)
async def get_soil_profile(
    district: str = Query(..., min_length=1, description="District name"),
    state: str | None = Query(default=None),
    db: Database = Depends(get_db),
) -> SoilProfileOut:
    """The district's soil, from the database or SoilGrids."""
    row = await _read_soil(db, find_district(district, state))
    return SoilProfileOut(
        ph=float(row["ph"]),
        organicCarbonPercent=float(row["organic_carbon_percent"]),
        texture=SoilTexture(row["texture"]),
    )


@router.get("/advice", response_model=CropAdvice)
async def get_crop_advice(
    district: str = Query(..., min_length=1, description="District name"),
    state: str | None = Query(default=None),
    season: Season | None = Query(default=None, description="The current season when left out"),
    db: Database = Depends(get_db),
) -> CropAdvice:
    """Suggest crops by fixed rules, from the district's soil, the season, the
    forecast and what each crop needs. Without a forecast the soil still counts."""
    place = find_district(district, state)
    soil = await _read_soil(db, place)
    weather = None
    if place.located:
        try:
            weather = await fetch_open_meteo(place.latitude, place.longitude)
        except Exception as exc:
            logger.warning("crop advice: no weather: %s", type(exc).__name__)
    return advise_crops(soil, today=date.today(), season=season, weather=weather)
