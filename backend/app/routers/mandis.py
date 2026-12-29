from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query

from app.db import Database, get_db
from app.districts import find_district, find_state
from app.services.live_prices import LivePrices, load_live_prices
from app.services.market import Crop, CropMarket, load_market, with_procurement

router = APIRouter(prefix="/mandis", tags=["mandis"])


@router.get("/prices", response_model=CropMarket)
async def get_mandi_prices(
    crop: Crop = Query(..., description="Crop name: paddy, wheat, maize, tomato or onion"),
    district: str | None = Query(None, max_length=60, description="Bargarh when left out"),
    state: str | None = Query(None, max_length=60),
    db: Database = Depends(get_db),
) -> CropMarket:
    """Return market history and latest mandi quotes matching MandiRepository.market(crop)."""
    place = find_district(district, state)
    market = with_procurement(
        crop, await load_market(db, crop, place), date.today(), place.state
    )
    if market is None:
        raise HTTPException(status_code=404, detail=f"No prices found for crop: {crop.value}")
    return market


@router.get("/live", response_model=LivePrices)
async def get_live_prices(
    state: str | None = Query(None, max_length=60),
    district: str | None = Query(None, max_length=60),
    market: str | None = Query(None, max_length=60),
    commodity: str | None = Query(None, max_length=60),
    near: str | None = Query(None, max_length=60, description="District to list first"),
    limit: int = Query(50, ge=1, le=200),
    db: Database = Depends(get_db),
) -> LivePrices:
    """Today's prices from data.gov.in, as the daily import last stored them."""
    return await load_live_prices(
        db,
        state=find_state(state) or state,
        district=district,
        market=market,
        commodity=commodity,
        near=near,
        limit=limit,
    )
