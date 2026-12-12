from enum import Enum

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.db import SupabaseClient, get_db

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


@router.get("/profile", response_model=SoilProfileOut)
async def get_soil_profile(
    district: str = Query(..., min_length=1, description="District name"),
    db: SupabaseClient = Depends(get_db),
) -> SoilProfileOut:
    """Return pre-extracted SoilGrids profile for a district from the database."""
    normalized = district.strip().lower()
    rows = await db.select(
        "soil_profiles",
        params={"district": f"eq.{normalized}", "limit": "1"},
    )
    if not rows:
        raise HTTPException(status_code=404, detail=f"no soil profile for {normalized}")

    row = rows[0]
    return SoilProfileOut(
        ph=float(row["ph"]),
        organicCarbonPercent=float(row["organic_carbon_percent"]),
        texture=SoilTexture(row["texture"]),
        nitrogenKgHa=float(row["nitrogen_kg_ha"]),
        phosphorusKgHa=float(row["phosphorus_kg_ha"]),
        potassiumKgHa=float(row["potassium_kg_ha"]),
    )
