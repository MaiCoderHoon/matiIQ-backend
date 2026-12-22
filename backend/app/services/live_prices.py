"""Today's mandi prices straight from data.gov.in (Agmarknet), cached.

The key stays on the server. Answers are kept for an hour per search, so the
free quota is not used up by many phones asking the same thing.
"""

import time
from typing import Any

import httpx
from pydantic import BaseModel

URL = "https://api.data.gov.in/resource/9ef84268-d588-465a-a308-a864a43d0070"
CACHE_SECONDS = 3600
MAX_CACHE_ENTRIES = 200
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


class PriceSourceError(Exception):
    """data.gov.in could not be reached or refused the request."""


_cache: dict[tuple, tuple[float, LivePrices]] = {}


def clear_cache() -> None:
    _cache.clear()


def _number(value: Any) -> int | None:
    try:
        return round(float(value))
    except (TypeError, ValueError):
        return None


def _text(record: dict[str, Any], name: str) -> str:
    return str(record.get(name) or "").strip()


def parse_records(body: dict[str, Any]) -> LivePrices:
    """Reads a data.gov.in answer. Column names are lower-cased first, because
    the portal has used both "Modal_Price" and "modal_price"."""
    prices = []
    for raw in body.get("records") or []:
        record = {str(k).lower(): v for k, v in raw.items()}
        prices.append(
            LivePrice(
                state=_text(record, "state"),
                district=_text(record, "district"),
                market=_text(record, "market"),
                commodity=_text(record, "commodity"),
                variety=_text(record, "variety"),
                arrivalDate=_text(record, "arrival_date"),
                minPrice=_number(record.get("min_price")),
                maxPrice=_number(record.get("max_price")),
                modalPrice=_number(record.get("modal_price")),
            )
        )
    return LivePrices(prices=prices, total=int(body.get("total") or len(prices)))


async def fetch_live_prices(
    api_key: str,
    *,
    state: str | None = None,
    district: str | None = None,
    market: str | None = None,
    commodity: str | None = None,
    limit: int = 50,
    client: httpx.AsyncClient | None = None,
) -> LivePrices:
    wanted = {"state": state, "district": district, "market": market, "commodity": commodity}
    key = (*(wanted[name] and wanted[name].lower() for name in FILTERS), limit)
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
        return hit[1]

    params: dict[str, Any] = {"api-key": api_key, "format": "json", "limit": limit}
    for name in FILTERS:
        if wanted[name]:
            params[f"filters[{name}]"] = wanted[name]
    try:
        if client is None:
            async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=10.0)) as own:
                resp = await own.get(URL, params=params)
        else:
            resp = await client.get(URL, params=params)
        if resp.is_error:
            # Not raise_for_status: its message holds the URL, with the key.
            raise PriceSourceError(f"data.gov.in returned HTTP {resp.status_code}")
        result = parse_records(resp.json())
    except httpx.HTTPError as exc:
        # The class name (ConnectTimeout, ReadTimeout...) says why. httpx messages
        # can hold the URL, with the key, so they are not shown.
        raise PriceSourceError(
            f"data.gov.in could not be reached ({type(exc).__name__})"
        ) from exc
    except ValueError as exc:
        raise PriceSourceError("data.gov.in sent an unreadable answer") from exc

    if len(_cache) >= MAX_CACHE_ENTRIES:
        _cache.pop(next(iter(_cache)))
    _cache[key] = (time.monotonic(), result)
    return result
