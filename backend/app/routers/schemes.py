from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.db import SupabaseClient, get_db

router = APIRouter(tags=["schemes"])


class SchemeOut(BaseModel):
    id: str
    name: str
    description: str
    benefit: str
    eligibility: str
    state: str
    url: str | None = None


@router.get("/schemes", response_model=list[SchemeOut])
async def list_schemes(
    state: str | None = Query(default=None, description="Filter by state"),
    db: SupabaseClient = Depends(get_db),
) -> list[SchemeOut]:
    """Return government schemes stored in the database."""
    params: dict[str, str] = {"order": "name.asc"}
    if state:
        params["or"] = f"(state.eq.{state.strip().lower()},state.eq.all)"

    rows = await db.select("schemes", params=params)
    return [
        SchemeOut(
            id=str(row["id"]),
            name=str(row["name"]),
            description=str(row["description"]),
            benefit=str(row["benefit"]),
            eligibility=str(row["eligibility"]),
            state=str(row.get("state") or "all"),
            url=row.get("url"),
        )
        for row in rows
    ]
