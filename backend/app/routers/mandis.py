from fastapi import APIRouter, Depends, HTTPException, Query

from app.db import Database, get_db
from app.services.live_prices import LivePrices, PriceSourceError, fetch_live_prices
from app.services.market import Crop, CropMarket, load_market
from config import settings

router = APIRouter(prefix="/mandis", tags=["mandis"])


@router.get("/prices", response_model=CropMarket)
async def get_mandi_prices(
    crop: Crop = Query(..., description="Crop name: paddy, wheat, or maize"),
    db: Database = Depends(get_db),
) -> CropMarket:
    """Return market history and latest mandi quotes matching MandiRepository.market(crop)."""
    market = await load_market(db, crop)
    if market is None:
        raise HTTPException(status_code=404, detail=f"No prices found for crop: {crop.value}")
    return market


@router.get("/live", response_model=LivePrices)
async def get_live_prices(
    state: str | None = Query(None, max_length=60),
    district: str | None = Query(None, max_length=60),
    market: str | None = Query(None, max_length=60),
    commodity: str | None = Query(None, max_length=60),
    limit: int = Query(50, ge=1, le=200),
) -> LivePrices:
    """Today's prices from data.gov.in, kept for an hour per search."""
    if not settings.data_gov_api_key:
        raise HTTPException(status_code=503, detail="Live prices are not set up on this server")
    try:
        return await fetch_live_prices(
            settings.data_gov_api_key,
            state=state,
            district=district,
            market=market,
            commodity=commodity,
            limit=limit,
        )
    except PriceSourceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
