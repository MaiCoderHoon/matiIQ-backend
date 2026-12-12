from enum import Enum
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.db import SupabaseClient, get_db

router = APIRouter(prefix="/mandis", tags=["mandis"])


class Crop(str, Enum):
    paddy = "paddy"
    wheat = "wheat"
    maize = "maize"


class Mandi(BaseModel):
    id: str
    names: dict[str, str]
    distanceKm: int
    transportCostPerKm: float


class MandiQuote(BaseModel):
    mandi: Mandi
    price: int


class CropMarket(BaseModel):
    crop: Crop
    referenceMandi: Mandi
    history: list[int]
    quotes: list[MandiQuote]


def _build_mandi(name: str, mandi_meta: dict[str, dict[str, Any]]) -> Mandi:
    key = name.strip().lower()
    meta = mandi_meta.get(key, {})
    names = meta.get("names") or {"english": name}
    return Mandi(
        id=str(meta.get("id") or key.replace(" ", "-")),
        names=names,
        distanceKm=int(meta.get("distance_km", 0)),
        transportCostPerKm=float(meta.get("transport_cost_per_km", 1.0)),
    )


@router.get("/prices", response_model=CropMarket)
async def get_mandi_prices(
    crop: Crop = Query(..., description="Crop name: paddy, wheat, or maize"),
    db: SupabaseClient = Depends(get_db),
) -> CropMarket:
    """Return market history and latest mandi quotes matching MandiRepository.market(crop)."""
    price_rows = await db.select(
        "crop_prices",
        params={"crop": f"eq.{crop.value}", "order": "date.asc"},
    )
    if not price_rows:
        raise HTTPException(status_code=404, detail=f"No prices found for crop: {crop.value}")

    mandi_rows = await db.select("mandis")
    mandi_meta: dict[str, dict[str, Any]] = {}
    for row in mandi_rows:
        m_name = str(row.get("name", "")).strip()
        if m_name:
            mandi_meta[m_name.lower()] = row

    by_mandi: dict[str, list[dict[str, Any]]] = {}
    for row in price_rows:
        m_name = str(row["mandi"]).strip()
        by_mandi.setdefault(m_name, []).append(row)

    # Prefer the mandi with the longest price history as referenceMandi.
    ref_name = max(by_mandi, key=lambda k: len(by_mandi[k]))
    reference_mandi = _build_mandi(ref_name, mandi_meta)
    history = [round(float(r["price_per_quintal"])) for r in by_mandi[ref_name]]

    quotes = [
        MandiQuote(
            mandi=_build_mandi(m_name, mandi_meta),
            price=round(float(rows[-1]["price_per_quintal"])),
        )
        for m_name, rows in by_mandi.items()
    ]

    return CropMarket(
        crop=crop,
        referenceMandi=reference_mandi,
        history=history,
        quotes=quotes,
    )
