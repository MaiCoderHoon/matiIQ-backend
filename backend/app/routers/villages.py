from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.db import Database, get_db
from app.districts import find_district

router = APIRouter(tags=["villages"])

# The most rows Supabase gives in one answer.
_PAGE = 1000


class VillageOut(BaseModel):
    # The village's number in the Local Government Directory.
    code: int
    name: str
    block: str


@router.get("/villages", response_model=list[VillageOut])
async def list_villages(
    state: str = Query(max_length=60),
    district: str = Query(min_length=1, max_length=60),
    db: Database = Depends(get_db),
) -> list[VillageOut]:
    """Every village of a district in the government's directory, by name. Empty
    for a district that is not known or not loaded."""
    place = find_district(district, state)
    if not place.id:
        return []
    villages: list[VillageOut] = []
    while True:
        page = await db.select(
            "villages",
            {
                "select": "code,name,block",
                "district": f"eq.{place.id}",
                "order": "name.asc,code.asc",
                "limit": str(_PAGE),
                "offset": str(len(villages)),
            },
        )
        villages += [VillageOut(**row) for row in page]
        if len(page) < _PAGE:
            return villages
