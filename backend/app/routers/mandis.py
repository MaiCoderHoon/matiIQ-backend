from fastapi import APIRouter, Depends, HTTPException, Query

from app.db import Database, get_db
from app.services.market import Crop, CropMarket, load_market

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
