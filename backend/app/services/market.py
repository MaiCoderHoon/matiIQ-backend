"""Mandi prices, and the sell advice worked out from them.

The rules are the same as the app's (mandi_repository.dart), so the voice agent
and the Sell Smart screen never disagree.
"""

from datetime import date, timedelta
from enum import Enum
from typing import Any

from pydantic import BaseModel

from app.db import Database

# Supabase returns at most 1000 rows, so ask for the newest ones.
_MAX_ROWS = 1000
# A mandi that has not reported for longer than this has no price "today".
_STALE_AFTER = timedelta(days=7)
VERDICT_LOOKBACK_DAYS = 7
HOLD_RISE_PERCENT = 2


class Crop(str, Enum):
    paddy = "paddy"
    wheat = "wheat"
    maize = "maize"


class Mandi(BaseModel):
    id: str
    names: dict[str, str]
    distanceKm: int
    transportCostPerKm: float


class MandiQuote(BaseModel):
    mandi: Mandi
    price: int

    @property
    def net_price(self) -> float:
        """What the farmer keeps per quintal after the cost of getting there."""
        return self.price - self.mandi.distanceKm * self.mandi.transportCostPerKm


class CropMarket(BaseModel):
    crop: Crop
    referenceMandi: Mandi
    history: list[int]
    quotes: list[MandiQuote]
    # The day of the last price in [history].
    asOf: date


class Verdict(BaseModel):
    action: str  # "sell_now" or "hold"
    reason: str  # "rising", "steady" or "falling"
    week_change_percent: int


def _build_mandi(name: str, meta: dict[str, Any]) -> Mandi:
    cost = meta.get("transport_cost_per_km")
    return Mandi(
        id=str(meta.get("id") or name.lower().replace(" ", "-")),
        names=meta.get("names") or {"english": name},
        distanceKm=int(meta.get("distance_km") or 0),
        transportCostPerKm=float(1.0 if cost is None else cost),
    )


def _day(price_row: dict[str, Any]) -> date:
    return date.fromisoformat(str(price_row["date"])[:10])


async def load_market(db: Database, crop: Crop) -> CropMarket | None:
    """One crop's price history and today's quotes, or None with no prices."""
    rows = await db.select(
        "crop_prices",
        params={"crop": f"eq.{crop.value}", "order": "date.desc", "limit": str(_MAX_ROWS)},
    )
    if not rows:
        return None
    rows.reverse()  # oldest first

    metas = {
        str(row.get("name", "")).strip().lower(): row for row in await db.select("mandis")
    }
    by_mandi: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_mandi.setdefault(str(row["mandi"]).strip(), []).append(row)

    # The history shown is the mandi's with the most days of prices.
    reference = max(by_mandi, key=lambda name: len(by_mandi[name]))
    newest = _day(rows[-1])
    quotes = []
    for name, prices in by_mandi.items():
        meta = metas.get(name.lower(), {})
        age = newest - _day(prices[-1])
        # Without a distance the cost of getting there is unknown. Treating it
        # as 0 km would rank a far mandi first, so it is left out.
        if meta.get("distance_km") is None or age > _STALE_AFTER:
            continue
        quotes.append(
            MandiQuote(
                mandi=_build_mandi(name, meta),
                price=round(float(prices[-1]["price_per_quintal"])),
            )
        )

    return CropMarket(
        crop=crop,
        referenceMandi=_build_mandi(reference, metas.get(reference.lower(), {})),
        history=[round(float(r["price_per_quintal"])) for r in by_mandi[reference]],
        quotes=quotes,
        asOf=_day(by_mandi[reference][-1]),
    )


def rank_by_net_price(quotes: list[MandiQuote]) -> list[MandiQuote]:
    """Best first by what the farmer keeps; ties go to the nearer mandi."""
    return sorted(quotes, key=lambda q: (-q.net_price, q.mandi.distanceKm, q.mandi.id))


def sell_verdict(history: list[int]) -> Verdict | None:
    """Hold when the price rose 2% or more in 7 days, otherwise sell now. None
    with fewer than 8 days of prices."""
    if len(history) <= VERDICT_LOOKBACK_DAYS:
        return None
    today, before = history[-1], history[-1 - VERDICT_LOOKBACK_DAYS]
    if before <= 0:
        return None
    rise = (today - before) * 100
    if rise >= before * HOLD_RISE_PERCENT:
        reason = "rising"
    elif rise <= -before * HOLD_RISE_PERCENT:
        reason = "falling"
    else:
        reason = "steady"
    return Verdict(
        action="hold" if reason == "rising" else "sell_now",
        reason=reason,
        week_change_percent=round(rise / before),
    )
