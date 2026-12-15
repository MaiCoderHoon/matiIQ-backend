import logging
from datetime import date
from enum import Enum
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.db import Database, get_db
from app.districts import DISTRICTS
from app.services.crops import CropAdvice, Season, advise_crops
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
    nitrogenKgHa: float = Field(..., ge=0.0)
    phosphorusKgHa: float = Field(..., ge=0.0)
    potassiumKgHa: float = Field(..., ge=0.0)


async def _read_soil(db: Database, district: str) -> dict[str, Any]:
    """The district's row in soil_profiles. SoilGrids itself is never called:
    its values were extracted beforehand by scripts/extract_soilgrids.py."""
    normalized = district.strip().lower()
    rows = await db.select(
        "soil_profiles",
        params={"district": f"eq.{normalized}", "limit": "1"},
    )
    if not rows:
        raise HTTPException(status_code=404, detail=f"No soil profile for {normalized}")
    return rows[0]


@router.get("/profile", response_model=SoilProfileOut)
async def get_soil_profile(
    district: str = Query(..., min_length=1, description="District name"),
    db: Database = Depends(get_db),
) -> SoilProfileOut:
    """Return pre-extracted SoilGrids profile for a district from the database."""
    row = await _read_soil(db, district)
    return SoilProfileOut(
        ph=float(row["ph"]),
        organicCarbonPercent=float(row["organic_carbon_percent"]),
        texture=SoilTexture(row["texture"]),
        nitrogenKgHa=float(row["nitrogen_kg_ha"]),
        phosphorusKgHa=float(row["phosphorus_kg_ha"]),
        potassiumKgHa=float(row["potassium_kg_ha"]),
    )


@router.get("/advice", response_model=CropAdvice)
async def get_crop_advice(
    district: str = Query(..., min_length=1, description="District name"),
    season: Season | None = Query(default=None, description="The current season when left out"),
    db: Database = Depends(get_db),
) -> CropAdvice:
    """Suggest crops by fixed rules, from the district's soil, the season, the
    forecast and what each crop needs. Without a forecast the soil still counts."""
    soil = await _read_soil(db, district)
    weather = None
    if place := DISTRICTS.get(str(soil["district"])):
        try:
            weather = await fetch_open_meteo(place.latitude, place.longitude)
        except Exception as exc:
            logger.warning("crop advice: no weather: %s", type(exc).__name__)
    return advise_crops(soil, today=date.today(), season=season, weather=weather)
