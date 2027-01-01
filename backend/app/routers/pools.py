from enum import Enum
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.db import Database, get_db
from app.errors import DatabaseError, error_response
from app.services.market import Crop

router = APIRouter(prefix="/pools", tags=["pools"])

NEW_POOL_TARGET_KG = 10000
DEFAULT_USER_ID = "00000000-0000-0000-0000-000000000001"
# Postgres error codes. The last is raised by add_pool_member() in the schema.
_INVALID_TEXT = "22P02"
_UNIQUE_VIOLATION = "23505"
_POOL_FULL = "PFULL"
# For a farmer who has not given a village.
DEFAULT_VILLAGE_NAMES = {"english": "Unnamed village", "hindi": "बिना नाम का गाँव"}
# Kept with the names of a village that the farmer typed and nobody checked.
_TYPED = "typed"


class PoolJoinFailure(str, Enum):
    """The app's PoolJoinFailure. Sent as the "error" of a refusal."""

    notFound = "notFound"
    full = "full"
    alreadyJoined = "alreadyJoined"
    invalidQuantity = "invalidQuantity"
    unavailable = "unavailable"


_FAILURE_STATUS = {
    PoolJoinFailure.notFound: 404,
    PoolJoinFailure.invalidQuantity: 400,
    PoolJoinFailure.alreadyJoined: 409,
    PoolJoinFailure.full: 409,
    PoolJoinFailure.unavailable: 503,
}


class PoolJoinError(Exception):
    """Raised when a pool join or create violates PoolRepository rules."""

    def __init__(self, failure: PoolJoinFailure, detail: str) -> None:
        self.failure = failure
        self.detail = detail
        self.status_code = _FAILURE_STATUS[failure]
        super().__init__(detail)


async def pool_join_error_handler(_request: Request, exc: PoolJoinError) -> JSONResponse:
    return error_response(exc.status_code, exc.detail, error=exc.failure.value)


class PoolMemberOut(BaseModel):
    id: str
    quantityKg: int
    names: dict[str, str] = {}
    isYou: bool = False


class PoolOut(BaseModel):
    id: str
    crop: Crop
    villageNames: dict[str, str]
    # True when the farmer typed the village and it is not from the directory.
    villageUnverified: bool = False
    targetKg: int
    offerPaisePerKg: int | None = None
    mandiPaisePerKg: int | None = None
    buyerCount: int = 0
    distanceKm: int = 0
    members: list[PoolMemberOut]


class JoinPoolRequest(BaseModel):
    quantityKg: int
    userId: str | None = None


class CreatePoolRequest(BaseModel):
    villageName: str | None = Field(default=None, max_length=80)
    # The village's number in the Local Government Directory, when picked there.
    villageCode: int | None = None
    # Only the crops the app knows: one pool of another crop would stop its whole
    # pool list from loading.
    crop: Literal[Crop.paddy, Crop.wheat, Crop.maize]
    quantityKg: int
    userId: str | None = None


def _resolve_user_id(body_user_id: str | None, header_user_id: str | None) -> str:
    """The farmer's id: a random one the app makes on first use, as there is no
    sign in yet. It identifies a phone, it does not prove who is holding it.
    Callers that send none share one guest."""
    raw = (body_user_id or header_user_id or DEFAULT_USER_ID).strip()
    try:
        return str(UUID(raw))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="The user id must be a UUID") from exc


async def _ensure_user(db: Database, user_id: str) -> None:
    """Pool members must be rows in users, and a guest has none until now."""
    await db.upsert("users", {"id": user_id}, on_conflict="id", ignore_existing=True)


async def _village_names(db: Database, body: CreatePoolRequest) -> dict[str, str]:
    """The name from the directory for a known code, else what the farmer typed."""
    if body.villageCode is not None:
        try:
            rows = await db.select(
                "villages",
                {"select": "name", "code": f"eq.{body.villageCode}", "limit": "1"},
            )
        except DatabaseError:  # the villages are not loaded yet
            rows = []
        if rows:
            return {"english": rows[0]["name"]}
    typed = " ".join((body.villageName or "").split())
    return {"english": typed, _TYPED: "yes"} if typed else dict(DEFAULT_VILLAGE_NAMES)


async def _add_member(
    db: Database, pool_id: str, user_id: str, quantity_kg: int
) -> dict[str, Any]:
    """Adds the farmer. The database updates the pool's total, and refuses a
    join that lost a race with someone else's."""
    try:
        rows = await db.insert(
            "pool_members",
            {"pool_id": pool_id, "user_id": user_id, "quantity_kg": quantity_kg},
        )
    except DatabaseError as exc:
        if exc.code == _UNIQUE_VIOLATION:
            raise PoolJoinError(PoolJoinFailure.alreadyJoined, "Already joined this pool") from exc
        if exc.code == _POOL_FULL:
            raise PoolJoinError(PoolJoinFailure.full, "Pool is already full") from exc
        raise
    return rows[0]


def _to_pool_out(
    pool_row: dict[str, Any],
    member_rows: list[dict[str, Any]],
    current_user_id: str,
) -> PoolOut:
    members = [
        PoolMemberOut(
            # Not the user id: that is what a phone signs its requests with.
            id=str(m["id"]),
            quantityKg=round(float(m["quantity_kg"])),
            names=m.get("names") or {},
            isYou=str(m["user_id"]) == current_user_id,
        )
        for m in member_rows
    ]
    village_names = pool_row.get("village_names")
    if not village_names:
        v_name = pool_row.get("village_name")
        village_names = {"english": str(v_name)} if v_name else dict(DEFAULT_VILLAGE_NAMES)

    return PoolOut(
        id=str(pool_row["id"]),
        crop=Crop(pool_row["crop"]),
        villageNames={k: v for k, v in village_names.items() if k != _TYPED},
        villageUnverified=_TYPED in village_names,
        targetKg=int(pool_row.get("target_kg") or NEW_POOL_TARGET_KG),
        offerPaisePerKg=pool_row.get("offer_paise_per_kg"),
        mandiPaisePerKg=pool_row.get("mandi_paise_per_kg"),
        buyerCount=int(pool_row.get("buyer_count") or 0),
        distanceKm=int(pool_row.get("distance_km") or 0),
        members=members,
    )


async def _load_pool_members(
    db: Database, pool_id: str | None = None
) -> dict[str, list[dict[str, Any]]]:
    params = {"pool_id": f"eq.{pool_id}"} if pool_id else None
    rows = await db.select("pool_members", params=params)
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(str(row["pool_id"]), []).append(row)
    return grouped


@router.get("", response_model=list[PoolOut])
async def list_pools(
    x_user_id: str | None = Header(default=None),
    db: Database = Depends(get_db),
) -> list[PoolOut]:
    """Return all village pools with their members."""
    current_user_id = _resolve_user_id(None, x_user_id)
    pool_rows = await db.select("pools", params={"order": "created_at.desc"})
    members_by_pool = await _load_pool_members(db)
    return [
        _to_pool_out(p, members_by_pool.get(str(p["id"]), []), current_user_id)
        for p in pool_rows
    ]


@router.post("/{pool_id}/join", response_model=PoolOut)
async def join_pool(
    pool_id: str,
    body: JoinPoolRequest,
    x_user_id: str | None = Header(default=None),
    db: Database = Depends(get_db),
) -> PoolOut:
    """Join an existing pool, capping quantity to remaining truck capacity."""
    current_user_id = _resolve_user_id(body.userId, x_user_id)
    try:
        pool_rows = await db.select("pools", params={"id": f"eq.{pool_id}"})
    except DatabaseError as exc:
        if exc.code != _INVALID_TEXT:  # an id that is not a UUID
            raise
        pool_rows = []
    if not pool_rows:
        raise PoolJoinError(PoolJoinFailure.notFound, "Pool not found")

    if body.quantityKg <= 0:
        raise PoolJoinError(PoolJoinFailure.invalidQuantity, "Quantity must be positive")

    pool_row = pool_rows[0]
    member_rows = (await _load_pool_members(db, pool_id)).get(pool_id, [])

    if any(str(m["user_id"]) == current_user_id for m in member_rows):
        raise PoolJoinError(PoolJoinFailure.alreadyJoined, "Already joined this pool")

    target_kg = int(pool_row.get("target_kg") or NEW_POOL_TARGET_KG)
    total_kg = sum(round(float(m["quantity_kg"])) for m in member_rows)
    if total_kg >= target_kg:
        raise PoolJoinError(PoolJoinFailure.full, "Pool is already full")

    added_kg = min(body.quantityKg, target_kg - total_kg)
    await _ensure_user(db, current_user_id)
    member = await _add_member(db, pool_id, current_user_id, added_kg)
    return _to_pool_out(pool_row, [*member_rows, member], current_user_id)


@router.post("", response_model=PoolOut, status_code=201)
async def create_pool(
    body: CreatePoolRequest,
    x_user_id: str | None = Header(default=None),
    db: Database = Depends(get_db),
) -> PoolOut:
    """Start a new pool for a crop with the farmer's initial quantity."""
    if body.quantityKg <= 0:
        raise PoolJoinError(PoolJoinFailure.invalidQuantity, "Quantity must be positive")

    current_user_id = _resolve_user_id(body.userId, x_user_id)
    initial_kg = min(body.quantityKg, NEW_POOL_TARGET_KG)
    # First, so a failure here does not leave a pool with nobody in it.
    await _ensure_user(db, current_user_id)
    pool_row = (
        await db.insert(
            "pools",
            {
                "crop": body.crop.value,
                "target_kg": NEW_POOL_TARGET_KG,
                "village_names": await _village_names(db, body),
            },
        )
    )[0]
    member = await _add_member(db, str(pool_row["id"]), current_user_id, initial_kg)
    return _to_pool_out(pool_row, [member], current_user_id)
