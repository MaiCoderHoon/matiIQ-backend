"""Copies today's real mandi prices from data.gov.in (Agmarknet) into Supabase:
the crop_prices behind the sell advice, and every commodity's live_prices for
the "Today's mandi prices" screen.

Run from backend/:  python -m scripts.import_prices
Needs SUPABASE_URL, SUPABASE_KEY and DATA_GOV_API_KEY (free, from data.gov.in).

The source only has the current day, so run it daily to build the history the
sell advice needs (8 days); scripts/load_recent_prices.py fills in past days. .github/workflows/import-prices.yml does that.
Safe to run twice: a price for the same crop, mandi and day is overwritten.
"""

import asyncio
import sys
from datetime import date, datetime, timedelta
from statistics import median
from typing import Any

import httpx

from app.db import SupabaseClient
from app.districts import HOME_STATE, find_state, match_district
from app.services.live_prices import to_live_rows
from app.services.market import Crop
from config import settings

URL = "https://api.data.gov.in/resource/9ef84268-d588-465a-a308-a864a43d0070"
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
# Rows sent to Supabase at a time.
CHUNK = 500
# How long other states' rows are kept, to stay inside the free database.
KEEP_LIVE_DAYS = 5
KEEP_PRICES_DAYS = 130

# How each crop's commodity name starts, in lower case. "Paddy(Common)" and
# "Paddy(Dhan)(Common)" are both paddy. Basmati is not: it sells for about twice
# as much, so its price would mislead a farmer with common paddy.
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


def _is_basmati(record: dict[str, Any]) -> bool:
    return "basmati" in f"{record.get('commodity')} {record.get('variety')}".lower()


def to_price_rows(
    records: list[dict[str, Any]], *, with_basmati: bool = False
) -> list[dict[str, Any]]:
    """The rows for crop_prices. The table has no state, so outside Odisha the
    mandi and district carry it: "Rampur, Himachal Pradesh". A mandi lists each variety of a crop on its
    own line, so the middle price of them is used. Lines that cannot be read
    are skipped."""
    prices: dict[tuple[str, str, str], dict[str, list[float]]] = {}
    for record in records:
        try:
            crop = _crop(str(record["commodity"]))
            state = find_state(str(record["state"]))
            if crop is None or state is None or (_is_basmati(record) and not with_basmati):
                continue
            district = str(record["district"]).strip()
            place = match_district(district, state)
            mandi = _mandi(str(record["market"]))
            if state != HOME_STATE:
                # Without a place there is no distance, so nobody would see it.
                if place is None:
                    continue
                mandi = f"{mandi}, {state}"
            day = datetime.strptime(str(record["arrival_date"]).strip(), "%d/%m/%Y").date()
            price = float(record["modal_price"])
            key = (crop.value, mandi, day.isoformat())
            where = place.id if place else district.lower()
        except (KeyError, TypeError, ValueError):
            continue
        if price > 0:
            prices.setdefault(key, {}).setdefault(where, []).append(price)
    rows = []
    for (crop, mandi, day), districts in prices.items():
        # The table holds one price for a mandi and day, and the source now and
        # then files one mandi under two districts. The one with more lines wins.
        district, values = max(districts.items(), key=lambda item: len(item[1]))
        rows.append(
            {
                "crop": crop,
                "mandi": mandi,
                "district": district,
                "date": day,
                "price_per_quintal": round(median(values), 2),
            }
        )
    return rows


async def _get_page(
    client: httpx.AsyncClient, api_key: str, state: str | None, offset: int
) -> dict[str, Any]:
    """One page from data.gov.in. The portal is often slow or returns a server
    error, so timeouts and 5xx answers are retried, with a longer wait each time."""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            resp = await client.get(
                URL,
                params={
                    "api-key": api_key,
                    "format": "json",
                    **({"filters[state]": state} if state else {}),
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


async def fetch_records(api_key: str, state: str | None = None) -> list[dict[str, Any]]:
    """Today's lines for [state], or for all of India."""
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


async def save(
    db: SupabaseClient, table: str, rows: list[dict[str, Any]], on_conflict: str
) -> None:
    for start in range(0, len(rows), CHUNK):
        await db.upsert(table, rows[start : start + CHUNK], on_conflict=on_conflict)


async def drop_basmati(db: Any) -> int:
    """Put right the paddy prices that an earlier import worked out with Basmati
    in them, as far back as live_prices goes. Returns how many were deleted for
    having nothing but Basmati behind them."""
    lines: list[dict[str, Any]] = []
    while True:
        page = await db.select(
            "live_prices",
            {
                "commodity": "ilike.paddy*",
                "order": "arrival_date,market,commodity,variety",
                "limit": str(PAGE),
                "offset": str(len(lines)),
            },
        )
        lines += page
        if not page:
            break
    records = [
        {
            **line,
            # live_prices adds the state to a market name that two states share.
            "market": str(line["market"]).removesuffix(f", {line['state']}"),
            "arrival_date": "/".join(reversed(str(line["arrival_date"]).split("-"))),
        }
        for line in lines
    ]
    right = to_price_rows(records)
    known = {(row["mandi"], row["date"]) for row in right}
    wrong: dict[str, list[str]] = {}
    for row in to_price_rows(records, with_basmati=True):
        if (row["mandi"], row["date"]) not in known:
            wrong.setdefault(row["date"], []).append(row["mandi"])
    for day, mandis in wrong.items():
        for start in range(0, len(mandis), 40):
            names = ",".join(f'"{name}"' for name in mandis[start : start + 40])
            await db.prune(
                "crop_prices",
                {"crop": "eq.paddy", "date": f"eq.{day}", "mandi": f"in.({names})"},
            )
    await save(db, "crop_prices", right, "crop,mandi,date")
    return sum(map(len, wrong.values()))


async def main() -> int:
    missing = [
        name
        for name in ("SUPABASE_URL", "SUPABASE_KEY", "DATA_GOV_API_KEY")
        if not getattr(settings, name.lower())
    ]
    if missing:
        print(f"Skipped: not set: {', '.join(missing)}")
        return 0

    db = SupabaseClient(settings.supabase_url, settings.supabase_key)
    # Odisha is saved first, so a failure on the long list does not lose it.
    for state in (HOME_STATE, None):
        records = await fetch_records(settings.data_gov_api_key, state)
        rows, live = to_price_rows(records), to_live_rows(records, state)
        print(f"{state or 'India'}: {len(records)} records, {len(rows)} prices, {len(live)} lines")
        if records and not live:
            # A quiet day is possible, a renamed column is too.
            print(f"Nothing matched. Columns: {sorted(records[0])}")
        await save(db, "crop_prices", rows, "crop,mandi,date")
        await save(db, "live_prices", live, "market,commodity,variety,arrival_date")

    print(f"{await drop_basmati(db)} Basmati prices removed from paddy")

    def before(days: int) -> str:
        return f"lt.{(date.today() - timedelta(days=days)).isoformat()}"

    await db.prune(
        "live_prices", {"state": f"neq.{HOME_STATE}", "arrival_date": before(KEEP_LIVE_DAYS)}
    )
    await db.prune("crop_prices", {"district": "ilike.*,*", "date": before(KEEP_PRICES_DAYS)})
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
