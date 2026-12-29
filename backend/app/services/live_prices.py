"""Today's mandi prices from data.gov.in (Agmarknet).

Render cannot get answers from data.gov.in in time, so the daily import
(scripts/import_prices.py, run by GitHub Actions) copies the prices into the
live_prices table, and the app reads them from there.
"""

from datetime import date
from typing import Any

from pydantic import BaseModel

from app.db import Database
from app.districts import HOME_STATE, find_state, match_district

FILTERS = ("state", "district", "market", "commodity")


class LivePrice(BaseModel):
    state: str
    district: str
    market: str
    commodity: str
    variety: str
    arrivalDate: str
    minPrice: int | None
    maxPrice: int | None
    modalPrice: int | None


class LivePrices(BaseModel):
    prices: list[LivePrice]
    total: int


def _number(value: Any) -> int | None:
    try:
        return round(float(value))
    except (TypeError, ValueError):
        return None


def _text(record: dict[str, Any], name: str) -> str:
    return str(record.get(name) or "").strip()


def to_live_rows(records: list[dict[str, Any]], state: str | None = None) -> list[dict[str, Any]]:
    """The rows for live_prices from data.gov.in records. Column names are
    lower-cased first, because the portal has used both "Modal_Price" and
    "modal_price". Lines that cannot be read are skipped; a line seen twice
    keeps the last. Only [state]'s lines when it is given."""
    rows: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    lowered = [{str(k).lower(): v for k, v in raw.items()} for raw in records]
    # The table has one line per market, and two states can share a name.
    states: dict[str, set[str]] = {}
    for record in lowered:
        states.setdefault(_text(record, "market"), set()).add(_text(record, "state").lower())
    for record in lowered:
        try:
            day = date.fromisoformat(
                "-".join(reversed(_text(record, "arrival_date").split("/")))
            )
        except ValueError:
            continue
        market, commodity = _text(record, "market"), _text(record, "commodity")
        name = _text(record, "state")
        if (state and name.lower() != state.lower()) or not market or not commodity:
            continue
        name = find_state(name) or name
        place = match_district(_text(record, "district"), name)
        variety = _text(record, "variety")
        if len(states[market]) > 1 and name != HOME_STATE:
            market = f"{market}, {name}"
        row = {
            "state": name,
            "district": place.names["english"] if place else _text(record, "district"),
            "market": market,
            "commodity": commodity,
            "variety": variety,
            "arrival_date": day.isoformat(),
            "min_price": _number(record.get("min_price")),
            "max_price": _number(record.get("max_price")),
            "modal_price": _number(record.get("modal_price")),
        }
        rows[(market, commodity, variety, day.isoformat())] = row
    return list(rows.values())


async def load_live_prices(
    db: Database,
    *,
    state: str | None = None,
    district: str | None = None,
    market: str | None = None,
    commodity: str | None = None,
    near: str | None = None,
    limit: int = 50,
) -> LivePrices:
    """The stored prices, newest day first, and of those the lines from the
    district [near] first. Names match in any letter case."""
    wanted = {"state": state, "district": district, "market": market, "commodity": commodity}
    params = {"order": "arrival_date.desc", "limit": str(limit)}
    for name in FILTERS:
        if wanted[name]:
            params[name] = f"ilike.{wanted[name]}"
    rows = await db.select("live_prices", params=params)
    if near and not district:
        local = await db.select("live_prices", params={**params, "district": f"ilike.{near}"})
        day = max((str(r["arrival_date"]) for r in rows), default="")
        local = [r for r in local if str(r["arrival_date"]) == day]
        rows = (local + [r for r in rows if r not in local])[:limit]
    prices = [
        LivePrice(
            state=row["state"],
            district=row.get("district") or "",
            market=row["market"],
            commodity=row["commodity"],
            variety=row.get("variety") or "",
            arrivalDate=date.fromisoformat(str(row["arrival_date"])[:10]).strftime("%d/%m/%Y"),
            minPrice=_number(row.get("min_price")),
            maxPrice=_number(row.get("max_price")),
            modalPrice=_number(row.get("modal_price")),
        )
        for row in rows
    ]
    return LivePrices(prices=prices, total=len(prices))
