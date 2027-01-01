from typing import Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from app.district_data import calendar_source, crop_windows
from app.districts import find_district

router = APIRouter(tags=["calendar"])


class CropWindowOut(BaseModel):
    crop: Literal["paddy", "wheat", "maize"]
    task: Literal["sow", "care", "harvest"]
    startMonth: int = Field(..., ge=1, le=12)
    endMonth: int = Field(..., ge=1, le=12)


class CalendarOut(BaseModel):
    # None when the official table has nothing for the state.
    level: Literal["district", "state"] | None
    windows: list[CropWindowOut]
    source: str


@router.get("/calendar", response_model=CalendarOut)
async def get_calendar(
    district: str | None = Query(default=None, description="Bargarh when nothing is given"),
    state: str | None = Query(default=None),
) -> CalendarOut:
    """The main season's sowing, care and harvest months where the farmer is."""
    level, windows = crop_windows(find_district(district, state))
    return CalendarOut(level=level, windows=windows, source=calendar_source())
