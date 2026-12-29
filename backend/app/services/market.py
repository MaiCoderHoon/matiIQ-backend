"""Mandi prices, and the sell advice worked out from them.

The rules are the same as the app's (mandi_repository.dart), so the voice agent
and the Sell Smart screen never disagree.
"""

from datetime import date, timedelta
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

from app.db import Database

# Supabase returns at most 1000 rows, so ask for the newest ones.
_MAX_ROWS = 1000
# A mandi that has not reported for longer than this has no price "today".
_STALE_AFTER = timedelta(days=7)
VERDICT_LOOKBACK_DAYS = 7
# The sell advice compares today's price with the mandi's average over this
# many days. Checked on real Agmarknet prices, 2024-2026 (scripts/forecast_model.py,
# PR #36): a price 10% or more under its 30-day average rose again within a week
# more often than not, while "it rose this week, so wait" lost money.
AVERAGE_DAYS = 30
HOLD_BELOW_PERCENT = 10
HIGH_ABOVE_PERCENT = 10
MIN_PRICES = 8
# Only used to describe the week's move in alerts. It is not advice.
MOVE_PERCENT = 2


class Crop(str, Enum):
    paddy = "paddy"
    wheat = "wheat"
    maize = "maize"
    # Not in the app yet: only chat, WhatsApp and alerts use these.
    tomato = "tomato"
    onion = "onion"


class Mandi(BaseModel):
    id: str
    names: dict[str, str]
    distanceKm: int
    transportCostPerKm: float
    # "procurement" for the government's buying, which the app words apart.
    kind: str = "market"


class MandiQuote(BaseModel):
    mandi: Mandi
    price: int

    @property
    def net_price(self) -> float:
        """What the farmer keeps per quintal after the cost of getting there."""
        return self.price - self.mandi.distanceKm * self.mandi.transportCostPerKm


class SupportPrice(BaseModel):
    """What the government pays registered farmers, in rupees per quintal."""

    rate: int
    # The part that is the national support price (MSP).
    msp: int
    starts: date
    ends: date


# Odisha pays its own input assistance on top of the MSP, so the MSP alone would
# tell a farmer to accept too little. MSP: PIB release 2260617, 13 May 2026.
# Total and dates: the state's Food and Procurement Policy 2026-27, as reported
# at https://pragativadi.com/odisha-paddy-procurement-2026-27/
# Common grade paddy. Update every season: after [ends] it is no longer given.
_SUPPORT = {
    "paddy": SupportPrice(rate=3100, msp=2441, starts=date(2026, 11, 1), ends=date(2027, 3, 31)),
}


def support_price(crop: "Crop", today: date) -> SupportPrice | None:
    """The government's rate for [crop], while it is buying."""
    support = _SUPPORT.get(crop.value)
    return support if support and support.starts <= today <= support.ends else None


class CropMarket(BaseModel):
    crop: Crop
    referenceMandi: Mandi
    history: list[int]
    quotes: list[MandiQuote]
    # The day of the last price in [history].
    asOf: date
    # The day of each price in [history]. Not sent to the app. Empty means one
    # price a day with no gaps, as in the sample data.
    historyDays: list[date] = Field(default_factory=list, exclude=True)
    # The government's rate, while it is buying this crop.
    procurement: MandiQuote | None = None


class Verdict(BaseModel):
    action: str  # "sell_now" or "hold"
    reason: str  # "low", "normal" or "high": today against the 30-day average
    week_change_percent: int
    # Today's price against the average of the last 30 days, in percent.
    average_gap_percent: int


# The database has place names in English and Hindi only.
PLACES_OR = {
    "Attabira": "ଅତାବିରା", "Bargarh": "ବରଗଡ଼", "Padampur": "ପଦ୍ମପୁର", "Sambalpur": "ସମ୍ବଲପୁର",
    "Jharsuguda": "ଝାରସୁଗୁଡ଼ା", "Koraput": "କୋରାପୁଟ",
}


def _with_odia(names: dict[str, str]) -> dict[str, str]:
    odia = PLACES_OR.get(names.get("english", ""))
    return {**names, "odia": odia} if odia else names


def _build_mandi(name: str, meta: dict[str, Any]) -> Mandi:
    cost = meta.get("transport_cost_per_km")
    return Mandi(
        id=str(meta.get("id") or name.lower().replace(" ", "-")),
        names=_with_odia(meta.get("names") or {"english": name}),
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

    def distance_known(name: str) -> bool:
        return metas.get(name.lower(), {}).get("distance_km") is not None

    # The history shown is the mandi's with the most days of prices, out of those
    # we know the way to: the source also lists mandis the app has no details of.
    reference = max(by_mandi, key=lambda name: (distance_known(name), len(by_mandi[name])))
    newest = _day(rows[-1])
    quotes = []
    for name, prices in by_mandi.items():
        meta = metas.get(name.lower(), {})
        age = newest - _day(prices[-1])
        # Without a distance the cost of getting there is unknown. Treating it
        # as 0 km would rank a far mandi first, so it is left out.
        if not distance_known(name) or age > _STALE_AFTER:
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
        historyDays=[_day(r) for r in by_mandi[reference]],
    )


# No distance: a farmer sells through the village's own PACS.
_GOVERNMENT = Mandi(
    id="government-procurement",
    names={"english": "Government procurement", "hindi": "सरकारी खरीद", "odia": "ସରକାରୀ କ୍ରୟ"},
    distanceKm=0,
    transportCostPerKm=0,
    kind="procurement",
)


def with_procurement(
    crop: Crop, market: CropMarket | None, today: date
) -> CropMarket | None:
    """[market] with the government's rate when it is buying [crop]. A mandi
    price too old to act on is left out then, so only the rate is shown."""
    support = support_price(crop, today)
    if support is None:
        return market
    quote = MandiQuote(mandi=_GOVERNMENT, price=support.rate)
    if market is None or not is_current(market, today):
        return CropMarket(
            crop=crop,
            referenceMandi=_GOVERNMENT,
            history=[],
            quotes=[],
            asOf=today,
            procurement=quote,
        )
    return market.model_copy(update={"procurement": quote})


def is_current(market: CropMarket, today: date) -> bool:
    """Whether the last price is recent enough to give advice on. Some crops,
    like paddy outside the buying season, go months without one."""
    return today - market.asOf <= timedelta(days=AVERAGE_DAYS)


def rank_by_net_price(quotes: list[MandiQuote]) -> list[MandiQuote]:
    """Best first by what the farmer keeps; ties go to the nearer mandi."""
    return sorted(quotes, key=lambda q: (-q.net_price, q.mandi.distanceKm, q.mandi.id))


def sell_verdict(history: list[int], days: list[date] | None = None) -> Verdict | None:
    """Hold when today's price is 10% or more under the mandi's 30-day average,
    otherwise sell now. [days] gives the date of each price; without it the
    prices are taken as one a day, today last. Mandis skip days, so counting
    prices instead of days would compare with the wrong week.

    None with fewer than 8 prices in the last 30 days."""
    if not history:
        return None
    if not days or len(days) != len(history):
        end = date.today()
        days = [end - timedelta(days=len(history) - 1 - i) for i in range(len(history))]
    today, price = days[-1], history[-1]
    month = [p for d, p in zip(days, history) if today - d < timedelta(days=AVERAGE_DAYS)]
    if len(month) < MIN_PRICES or price <= 0:
        return None
    average = sum(month) / len(month)
    gap = (price - average) * 100 / average
    if gap <= -HOLD_BELOW_PERCENT:
        reason = "low"
    elif gap >= HIGH_ABOVE_PERCENT:
        reason = "high"
    else:
        reason = "normal"
    week_ago = [p for d, p in zip(days, history) if timedelta(days=VERDICT_LOOKBACK_DAYS) <= today - d]
    before = week_ago[-1] if week_ago else price
    return Verdict(
        action="hold" if reason == "low" else "sell_now",
        reason=reason,
        week_change_percent=round((price - before) * 100 / before) if before > 0 else 0,
        average_gap_percent=round(gap),
    )
