import re

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.scheme_catalogue import schemes_for

router = APIRouter(tags=["schemes"])


class SchemeText(BaseModel):
    name: str
    benefit: str
    about: str
    apply: str


class SchemeOut(BaseModel):
    id: str
    code: str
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
    # The papers to keep ready, by the app's names for them.
    documents: list[str] = []
    # By the app's language code (en, hi, bn, mr, or, te).
    texts: dict[str, SchemeText] = {}
    # The day the words were last checked against the government's pages.
    checked: str | None = None


@router.get("/schemes", response_model=list[SchemeOut])
async def list_schemes(
    state: str | None = Query(default=None, description="Filter by state"),
) -> list[SchemeOut]:
    """Return the government schemes, all of them or those open in [state]."""
    wanted = (state or "").strip().lower()
    if wanted and not re.fullmatch(r"[a-z][a-z &]{0,40}", wanted):
        raise HTTPException(status_code=422, detail="Not a state name")

    return [
        SchemeOut(
            id=s["code"],
            code=s["code"],
            name=s["name"],
            description=s["description"],
            benefit=s["benefit"],
            eligibility=s["eligibility"],
            state=s["state"],
            crops=s["crops"],
            maxLandHectares=s["max_land_hectares"],
            url=s["url"],
            documents=s["documents"],
            texts=s["texts"],
            checked=s["checked"],
        )
        for s in schemes_for(wanted)
    ]
