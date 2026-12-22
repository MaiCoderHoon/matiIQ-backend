"""Today's mandi prices from data.gov.in (Agmarknet).

Render cannot get answers from data.gov.in in time, so the daily import
(scripts/import_prices.py, run by GitHub Actions) copies the prices into the
live_prices table, and the app reads them from there.
"""

from datetime import date
from typing import Any

from pydantic import BaseModel

from app.db import Database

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


def to_live_rows(records: list[dict[str, Any]], state: str) -> list[dict[str, Any]]:
    """The rows for live_prices from data.gov.in records. Column names are
    lower-cased first, because the portal has used both "Modal_Price" and
    "modal_price". Lines that cannot be read are skipped; a line seen twice
    keeps the last."""
    rows: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for raw in records:
        record = {str(k).lower(): v for k, v in raw.items()}
        try:
            day = date.fromisoformat(
                "-".join(reversed(_text(record, "arrival_date").split("/")))
            )
        except ValueError:
            continue
        market, commodity = _text(record, "market"), _text(record, "commodity")
        if _text(record, "state").lower() != state.lower() or not market or not commodity:
            continue
        row = {
            "state": _text(record, "state"),
            "district": _text(record, "district"),
            "market": market,
            "commodity": commodity,
            "variety": _text(record, "variety"),
            "arrival_date": day.isoformat(),
            "min_price": _number(record.get("min_price")),
            "max_price": _number(record.get("max_price")),
            "modal_price": _number(record.get("modal_price")),
        }
        rows[(market, commodity, row["variety"], row["arrival_date"])] = row
    return list(rows.values())


async def load_live_prices(
    db: Database,
    *,
    state: str | None = None,
    district: str | None = None,
    market: str | None = None,
    commodity: str | None = None,
    limit: int = 50,
) -> LivePrices:
    """The stored prices, newest day first. Names match in any letter case."""
    wanted = {"state": state, "district": district, "market": market, "commodity": commodity}
    params = {"order": "arrival_date.desc", "limit": str(limit)}
    for name in FILTERS:
        if wanted[name]:
            params[name] = f"ilike.{wanted[name]}"
    rows = await db.select("live_prices", params=params)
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
