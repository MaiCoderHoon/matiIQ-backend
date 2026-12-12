from enum import Enum
from typing import Any

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.db import SupabaseClient, get_db
from app.routers.mandis import Crop

router = APIRouter(prefix="/pools", tags=["pools"])

NEW_POOL_TARGET_KG = 10000
DEFAULT_USER_ID = "00000000-0000-0000-0000-000000000001"
DEFAULT_VILLAGE_NAMES = {"english": "Bheden", "hindi": "भेडेन"}


class PoolJoinFailure(str, Enum):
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
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail, "failure": exc.failure.value},
    )


class PoolMemberOut(BaseModel):
    id: str
    quantityKg: int
    names: dict[str, str] = {}
    isYou: bool = False


class PoolOut(BaseModel):
    id: str
    crop: Crop
    villageNames: dict[str, str]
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
    crop: Crop
    quantityKg: int
    userId: str | None = None


def _resolve_user_id(body_user_id: str | None, header_user_id: str | None) -> str:
    return (body_user_id or header_user_id or DEFAULT_USER_ID).strip()


def _to_pool_out(
    pool_row: dict[str, Any],
    member_rows: list[dict[str, Any]],
    current_user_id: str,
) -> PoolOut:
    members = [
        PoolMemberOut(
            id=str(m["user_id"]),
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
        villageNames=village_names,
        targetKg=int(pool_row.get("target_kg") or NEW_POOL_TARGET_KG),
        offerPaisePerKg=pool_row.get("offer_paise_per_kg"),
        mandiPaisePerKg=pool_row.get("mandi_paise_per_kg"),
        buyerCount=int(pool_row.get("buyer_count") or 0),
        distanceKm=int(pool_row.get("distance_km") or 0),
        members=members,
    )


async def _load_pool_members(
    db: SupabaseClient, pool_id: str | None = None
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
    db: SupabaseClient = Depends(get_db),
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
    db: SupabaseClient = Depends(get_db),
) -> PoolOut:
    """Join an existing pool, capping quantity to remaining truck capacity."""
    current_user_id = _resolve_user_id(body.userId, x_user_id)
    pool_rows = await db.select("pools", params={"id": f"eq.{pool_id}"})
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
    inserted = await db.insert(
        "pool_members",
        {"pool_id": pool_id, "user_id": current_user_id, "quantity_kg": added_kg},
    )
    new_total = total_kg + added_kg
    new_status = "full" if new_total >= target_kg else pool_row.get("status", "open")
    await db.update(
        "pools",
        {"quantity_kg": new_total, "status": new_status},
        params={"id": f"eq.{pool_id}"},
    )

    updated_members = [*member_rows, *(inserted or [{"user_id": current_user_id, "quantity_kg": added_kg}])]
    return _to_pool_out(pool_row, updated_members, current_user_id)


@router.post("", response_model=PoolOut, status_code=201)
async def create_pool(
    body: CreatePoolRequest,
    x_user_id: str | None = Header(default=None),
    db: SupabaseClient = Depends(get_db),
) -> PoolOut:
    """Start a new pool for a crop with the farmer's initial quantity."""
    if body.quantityKg <= 0:
        raise PoolJoinError(PoolJoinFailure.invalidQuantity, "Quantity must be positive")

    current_user_id = _resolve_user_id(body.userId, x_user_id)
    initial_kg = min(body.quantityKg, NEW_POOL_TARGET_KG)
    status = "full" if initial_kg >= NEW_POOL_TARGET_KG else "open"

    created_pools = await db.insert(
        "pools",
        {"crop": body.crop.value, "quantity_kg": initial_kg, "status": status},
    )
    pool_row = created_pools[0]
    pool_id = str(pool_row["id"])
    inserted_members = await db.insert(
        "pool_members",
        {"pool_id": pool_id, "user_id": current_user_id, "quantity_kg": initial_kg},
    )
    return _to_pool_out(
        pool_row,
        inserted_members or [{"user_id": current_user_id, "quantity_kg": initial_kg}],
        current_user_id,
    )
