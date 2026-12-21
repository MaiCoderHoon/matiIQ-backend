"""Mandi prices, and the sell advice worked out from them.

The rules are the same as the app's (mandi_repository.dart), so the voice agent
and the Sell Smart screen never disagree.
"""

import logging
import math
from datetime import date, timedelta
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.db import Database
from app.errors import DatabaseError

logger = logging.getLogger(__name__)

# Supabase returns at most 1000 rows, so ask for the newest ones.
_MAX_ROWS = 1000
# A mandi that has not reported for longer than this has no price "today".
_STALE_AFTER = timedelta(days=7)
VERDICT_LOOKBACK_DAYS = 7
HOLD_RISE_PERCENT = 2
# The forecast, as in the app's price_forecast.dart: the last 8 days' trend,
# with a 90% range from the spread of the daily changes.
FORECAST_HORIZON_DAYS = 7
_FORECAST_MIN_HISTORY = 8
_Z90 = 1.645


class Crop(str, Enum):
    paddy = "paddy"
    wheat = "wheat"
    maize = "maize"


MandiKind = Literal["market", "procurement"]


class Mandi(BaseModel):
    id: str
    names: dict[str, str]
    distanceKm: int
    transportCostPerKm: float
    # "procurement" is a government centre paying the minimum support price.
    kind: MandiKind = "market"
    # Rupees to keep one quintal until it is sold there.
    storageCostPerQuintal: float = Field(default=0, ge=0)
    # Commission and market fees, as a percent of the price.
    feePercent: float = Field(default=0, ge=0, lt=100)


class MandiQuote(BaseModel):
    mandi: Mandi
    price: int

    @property
    def net_price(self) -> float:
        """What the farmer takes home per quintal, as the app works it out:
        the price less transport, storage and fees."""
        mandi = self.mandi
        return (
            self.price
            - mandi.distanceKm * mandi.transportCostPerKm
            - mandi.storageCostPerQuintal
            - self.price * mandi.feePercent / 100
        )


class PriceForecast(BaseModel):
    """The price at the reference mandi in [horizonDays] days, rupees per
    quintal, with a 90% range."""

    expected: int
    low: int
    high: int
    horizonDays: int = FORECAST_HORIZON_DAYS


class CropMarket(BaseModel):
    crop: Crop
    referenceMandi: Mandi
    history: list[int]
    quotes: list[MandiQuote]
    # The day of the last price in [history].
    asOf: date
    # The nearest government procurement centre and the minimum support price
    # it pays. None for a crop with no MSP purchase nearby.
    procurement: MandiQuote | None = None
    forecast: PriceForecast | None = None


class Verdict(BaseModel):
    action: str  # "sell_now" or "hold"
    reason: str  # "rising", "steady" or "falling"
    week_change_percent: int


def _number(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _build_mandi(name: str, meta: dict[str, Any]) -> Mandi:
    cost = meta.get("transport_cost_per_km")
    fee = _number(meta.get("fee_percent"))
    return Mandi(
        id=str(meta.get("id") or name.lower().replace(" ", "-")),
        names=meta.get("names") or {"english": name},
        distanceKm=int(meta.get("distance_km") or 0),
        transportCostPerKm=float(1.0 if cost is None else cost),
        kind="procurement" if meta.get("kind") == "procurement" else "market",
        storageCostPerQuintal=max(0.0, _number(meta.get("storage_cost_per_quintal"))),
        # A fee of 100% or more is a typo, not a market: it counts as none.
        feePercent=fee if 0 <= fee < 100 else 0.0,
    )


def _is_procurement(meta: dict[str, Any]) -> bool:
    return meta.get("kind") == "procurement"


async def load_procurement(
    db: Database, crop: Crop, mandi_rows: list[dict[str, Any]]
) -> MandiQuote | None:
    """The nearest procurement centre with the crop's minimum support price, or
    None when the crop has no MSP in the database or no centre is known."""
    try:
        msp_rows = await db.select("msp_prices", params={"crop": f"eq.{crop.value}"})
    except DatabaseError as exc:
        # The field is optional, so a database without the table (migration
        # 0005 not run yet) still gets its prices.
        logger.warning("no MSP prices: %s", exc)
        return None
    if not msp_rows:
        return None
    # The newest season, if the table keeps more than one.
    msp = max(msp_rows, key=lambda r: str(r.get("season") or ""))
    price = _number(msp.get("price_per_quintal"))
    centres = [
        m for m in mandi_rows if _is_procurement(m) and m.get("distance_km") is not None
    ]
    if price <= 0 or not centres:
        return None
    nearest = min(centres, key=lambda m: (int(m["distance_km"]), str(m.get("name", ""))))
    return MandiQuote(
        mandi=_build_mandi(str(nearest.get("name", "")), nearest), price=round(price)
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

    mandi_rows = await db.select("mandis")
    metas = {str(row.get("name", "")).strip().lower(): row for row in mandi_rows}
    by_mandi: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        name = str(row["mandi"]).strip()
        # A procurement centre pays the MSP, not a market price: it is sent
        # apart, as [CropMarket.procurement], never as a quote.
        if _is_procurement(metas.get(name.lower(), {})):
            continue
        by_mandi.setdefault(name, []).append(row)
    if not by_mandi:
        return None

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

    history = [round(float(r["price_per_quintal"])) for r in by_mandi[reference]]
    return CropMarket(
        crop=crop,
        referenceMandi=_build_mandi(reference, metas.get(reference.lower(), {})),
        history=history,
        quotes=quotes,
        asOf=_day(by_mandi[reference][-1]),
        procurement=await load_procurement(db, crop, mandi_rows),
        forecast=forecast_from_history(history),
    )


def forecast_from_history(
    history: list[int], horizon_days: int = FORECAST_HORIZON_DAYS
) -> PriceForecast | None:
    """The app's forecastFromHistory, step for step, so the server and the app
    never show two forecasts. The expected price continues the last 8 days'
    least-squares trend; the range is 1.645 standard deviations of the daily
    changes over the last 30 days, grown with the square root of the days
    ahead. None with fewer than 8 days of prices."""
    if len(history) < _FORECAST_MIN_HISTORY or horizon_days <= 0:
        return None
    recent = history[-_FORECAST_MIN_HISTORY:]
    today = history[-1]

    n = len(recent)
    mean_x = (n - 1) / 2
    mean_y = sum(recent) / n
    num = sum((i - mean_x) * (recent[i] - mean_y) for i in range(n))
    den = sum((i - mean_x) ** 2 for i in range(n))
    slope = num / den

    window = history[-31:] if len(history) > 30 else history
    changes = [window[i] - window[i - 1] for i in range(1, len(window))]
    mean_change = sum(changes) / len(changes)
    variance = sum((c - mean_change) ** 2 for c in changes) / len(changes)
    spread = _Z90 * math.sqrt(variance * horizon_days)

    expected = round_half_up(today + slope * horizon_days)
    return PriceForecast(
        expected=expected,
        low=math.floor(expected - spread),
        high=math.ceil(expected + spread),
        horizonDays=horizon_days,
    )


def round_half_up(value: float) -> int:
    """Dart's round(): halves go away from zero. Python's round() sends them to
    the even number, which would put the two a rupee apart."""
    return int(math.floor(abs(value) + 0.5)) * (1 if value >= 0 else -1)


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
