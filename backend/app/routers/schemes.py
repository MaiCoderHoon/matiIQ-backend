import re

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.db import Database, get_db
from app.scheme_catalogue import with_catalogue

router = APIRouter(tags=["schemes"])


class SchemeText(BaseModel):
    name: str
    benefit: str
    about: str
    apply: str


class SchemeOut(BaseModel):
    id: str
    # The app's SchemeId, or None for a scheme the app has no words for yet.
    code: str | None = None
    name: str
    description: str
    benefit: str
    eligibility: str
    state: str
    # Empty means every crop.
    crops: list[str] = []
    # None means no land limit.
    maxLandHectares: float | None = None
    url: str | None = None
    # By the app's language code (en, hi, bn, mr, or, te).
    texts: dict[str, SchemeText] = {}
    # The day the words were last checked against the government's pages.
    checked: str | None = None


@router.get("/schemes", response_model=list[SchemeOut])
async def list_schemes(
    state: str | None = Query(default=None, description="Filter by state"),
    db: Database = Depends(get_db),
) -> list[SchemeOut]:
    """Return government schemes stored in the database."""
    params: dict[str, str] = {"order": "name.asc"}
    if state:
        wanted = state.strip().lower()
        # It goes into a filter expression, so nothing but a name is let in.
        if not re.fullmatch(r"[a-z][a-z &]{0,40}", wanted):
            raise HTTPException(status_code=422, detail="Not a state name")
        params["or"] = f"(state.eq.{wanted},state.eq.all)"

    rows = await db.select("schemes", params=params)
    return [
        SchemeOut(
            id=str(row["id"]),
            code=row.get("code"),
            name=str(row["name"]),
            description=str(row["description"]),
            benefit=str(row["benefit"]),
            eligibility=str(row["eligibility"]),
            state=str(row.get("state") or "all"),
            crops=row.get("crops") or [],
            maxLandHectares=row.get("max_land_hectares"),
            url=row.get("url"),
            texts=row.get("texts") or {},
            checked=row.get("checked"),
        )
        for row in with_catalogue(rows)
    ]
