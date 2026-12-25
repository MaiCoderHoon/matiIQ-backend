"""Copies today's real mandi prices from data.gov.in (Agmarknet) into Supabase:
the crop_prices behind the sell advice, and every commodity's live_prices for
the "Today's mandi prices" screen.

Run from backend/:  python -m scripts.import_prices
Needs SUPABASE_URL, SUPABASE_KEY and DATA_GOV_API_KEY (free, from data.gov.in).

The source only has the current day, so run it daily to build the history the
sell advice needs (8 days). .github/workflows/import-prices.yml does that.
Safe to run twice: a price for the same crop, mandi and day is overwritten.
"""

import asyncio
import sys
from datetime import datetime
from statistics import median
from typing import Any

import httpx

from app.db import SupabaseClient
from app.services.live_prices import to_live_rows
from app.services.market import Crop
from config import settings

URL = "https://api.data.gov.in/resource/9ef84268-d588-465a-a308-a864a43d0070"
STATE = "odisha"
# data.gov.in leaves a request unanswered, with no error, unless it looks like
# it came from a browser. Every timeout seen so far was this, not a slow server.
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
    "Accept": "application/json,text/plain,*/*",
}
PAGE = 1000
MAX_PAGES = 60
# data.gov.in is slow to answer some requests. Each try waits this long, and a
# timeout is tried again up to ATTEMPTS times.
TIMEOUT_SECONDS = 150.0
ATTEMPTS = 3

# How each crop's commodity name starts, in lower case. "Paddy(Common)" and
# "Paddy(Dhan)(Basmati)" are both paddy.
_COMMODITIES = {crop.value: crop for crop in Crop}
# Other goods whose names start the same way, like "Wheat Atta" and "Onion Green".
_NOT_THE_CROP = ("atta", "flour", "seed", "straw", "green")


def _crop(commodity: str) -> Crop | None:
    name = commodity.strip().lower()
    if any(word in name for word in _NOT_THE_CROP):
        return None
    return next((crop for start, crop in _COMMODITIES.items() if name.startswith(start)), None)


def _mandi(market: str) -> str:
    """"Bargarh APMC" and "Bargarh" are the same place."""
    name = market.strip()
    return name[: -len(" apmc")].strip() if name.lower().endswith(" apmc") else name


def to_price_rows(records: list[dict[str, Any]], state: str = STATE) -> list[dict[str, Any]]:
    """The rows for crop_prices. A mandi lists each variety of a crop on its
    own line, so the middle price of them is used. Lines that cannot be read
    are skipped."""
    prices: dict[tuple[str, str, str, str], list[float]] = {}
    for record in records:
        try:
            crop = _crop(str(record["commodity"]))
            if crop is None or str(record["state"]).strip().lower() != state:
                continue
            day = datetime.strptime(str(record["arrival_date"]).strip(), "%d/%m/%Y").date()
            price = float(record["modal_price"])
            key = (
                crop.value,
                _mandi(str(record["market"])),
                str(record["district"]).strip().lower(),
                day.isoformat(),
            )
        except (KeyError, TypeError, ValueError):
            continue
        if price > 0:
            prices.setdefault(key, []).append(price)
    return [
        {
            "crop": crop,
            "mandi": mandi,
            "district": district,
            "date": day,
            "price_per_quintal": round(median(values), 2),
        }
        for (crop, mandi, district, day), values in prices.items()
    ]


async def _get_page(client: httpx.AsyncClient, api_key: str, state: str, offset: int) -> dict[str, Any]:
    """One page from data.gov.in. The portal is often slow or returns a server
    error, so timeouts and 5xx answers are retried, with a longer wait each time."""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            resp = await client.get(
                URL,
                params={
                    "api-key": api_key,
                    "format": "json",
                    "filters[state]": state.title(),
                    "limit": PAGE,
                    "offset": offset,
                },
            )
        except httpx.TimeoutException:
            problem = "timed out"
        else:
            if not resp.is_error:
                return resp.json()
            if resp.status_code < 500:
                # Not raise_for_status: its message holds the URL, with the key.
                raise RuntimeError(f"data.gov.in returned HTTP {resp.status_code}")
            problem = f"returned HTTP {resp.status_code}"
        if attempt == ATTEMPTS:
            raise RuntimeError(f"data.gov.in {problem} {ATTEMPTS} times")
        print(f"data.gov.in {problem}, trying again ({attempt}/{ATTEMPTS})")
        await asyncio.sleep(10 * attempt)
    raise RuntimeError("unreachable")


async def fetch_records(api_key: str, state: str = STATE) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    timeout = httpx.Timeout(TIMEOUT_SECONDS, connect=20.0)
    async with httpx.AsyncClient(headers=HEADERS, timeout=timeout) as client:
        for _ in range(MAX_PAGES):
            body = await _get_page(client, api_key, state, len(records))
            batch = body.get("records") or []
            records += batch
            if not batch or len(records) >= int(body.get("total") or 0):
                break
    return records


async def main() -> int:
    missing = [
        name
        for name in ("SUPABASE_URL", "SUPABASE_KEY", "DATA_GOV_API_KEY")
        if not getattr(settings, name.lower())
    ]
    if missing:
        print(f"Skipped: not set: {', '.join(missing)}")
        return 0

    records = await fetch_records(settings.data_gov_api_key)
    rows = to_price_rows(records)
    print(f"{len(records)} records read, {len(rows)} prices for {STATE}")
    if records and not rows:
        # A quiet day is possible, a renamed column is too.
        print(f"Nothing matched. Columns: {sorted(records[0])}")
    live = to_live_rows(records, STATE)
    print(f"{len(live)} lines for the live prices screen")
    db = SupabaseClient(settings.supabase_url, settings.supabase_key)
    if rows:
        await db.upsert("crop_prices", rows, on_conflict="crop,mandi,date")
    if live:
        await db.upsert(
            "live_prices", live, on_conflict="market,commodity,variety,arrival_date"
        )
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
