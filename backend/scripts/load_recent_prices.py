"""Loads the last weeks of prices for the sell advice's crops, for all of India.

Run from backend/:  python -m scripts.load_recent_prices [days]
Needs SUPABASE_URL, SUPABASE_KEY and DATA_GOV_API_KEY. The advice needs 8 days
of prices, and the daily import only has the current day. Safe to run twice.
"""

import asyncio
import sys
from datetime import date, timedelta
from typing import Any

import httpx

from app.db import SupabaseClient
from config import settings
from scripts.fetch_history import ALIASES, PAGE, URL
from scripts.import_prices import HEADERS, save, to_price_rows

DAYS = 35
COMMODITIES = [
    "Tomato",
    "Onion",
    "Paddy(Common)",
    "Paddy(Dhan)(Common)",
    "Wheat",
    "Maize",
]
# Requests at the same time. More than a few and the portal stops answering.
AT_ONCE = 4
ATTEMPTS = 6


async def _page(client: httpx.AsyncClient, params: dict[str, Any]) -> dict[str, Any]:
    problem = ""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            resp = await client.get(URL, params=params)
            if resp.status_code in (401, 403):
                sys.exit(f"data.gov.in refused the API key: HTTP {resp.status_code}")
            body = resp.json() if resp.status_code == 200 else {}
            if body.get("status") == "ok":
                return body
            problem = str(body.get("message") or f"HTTP {resp.status_code}")
        except (httpx.HTTPError, ValueError) as error:
            problem = type(error).__name__  # never the URL: it holds the key
        await asyncio.sleep(5 * attempt)
    raise RuntimeError(f"data.gov.in kept failing: {problem}")


async def fetch_day(
    client: httpx.AsyncClient, key: str, commodity: str, day: date
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    while True:
        body = await _page(
            client,
            {
                "api-key": key,
                "format": "json",
                "limit": PAGE,
                "offset": len(records),
                "filters[Commodity]": commodity,
                "range[Arrival_Date][gte]": day.isoformat(),
                "range[Arrival_Date][lte]": day.isoformat(),
            },
        )
        batch = body.get("records") or []
        # This source writes "Modal_Price", the daily one "modal_price".
        records += [{k.lower(): v for k, v in record.items()} for record in batch]
        if not batch or len(records) >= int(body.get("total") or 0):
            break
    for record in records:
        market = str(record.get("market", ""))
        record["market"] = ALIASES.get(market.removesuffix(" APMC"), market)
    return records


async def main() -> int:
    key, url, secret = settings.data_gov_api_key, settings.supabase_url, settings.supabase_key
    if not (key and url and secret):
        print("Skipped: SUPABASE_URL, SUPABASE_KEY and DATA_GOV_API_KEY are needed")
        return 0
    days = int(sys.argv[1]) if len(sys.argv) > 1 else DAYS
    db = SupabaseClient(url, secret)
    slots = asyncio.Semaphore(AT_ONCE)
    failed: list[str] = []
    saved = 0

    async def load(client: httpx.AsyncClient, day: date) -> None:
        nonlocal saved
        async with slots:
            records = []
            for commodity in COMMODITIES:
                try:
                    records += await fetch_day(client, key, commodity, day)
                except RuntimeError as error:
                    failed.append(f"{day} {commodity}: {error}")
            rows = to_price_rows(records)
            await save(db, "crop_prices", rows, "crop,mandi,date")
            saved += len(rows)
            print(f"{day}: {len(records)} records, {len(rows)} prices", flush=True)

    timeout = httpx.Timeout(120.0, connect=30.0)
    async with httpx.AsyncClient(headers=HEADERS, timeout=timeout) as client:
        today = date.today()
        # Newest first, so a run that is cut short still leaves the useful days.
        await asyncio.gather(*(load(client, today - timedelta(days=n)) for n in range(1, days + 1)))
    print(f"{saved} prices saved, {len(failed)} requests failed")
    print("\n".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
