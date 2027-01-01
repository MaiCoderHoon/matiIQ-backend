"""Loads every village in India from the Local Government Directory (LGD).

Run from backend/:  python -m scripts.load_villages [state]
Needs SUPABASE_URL, SUPABASE_KEY and DATA_GOV_API_KEY, and migration 0007.
Takes one district at a time, so a failed one is named and the rest are kept.
Safe to run twice: a village is overwritten by its LGD code.
"""

import asyncio
import re
import sys
from typing import Any

import httpx

from app.db import SupabaseClient
from app.districts import HOME_STATE, District, find_state, match_district
from app.errors import DatabaseError
from config import settings
from scripts.import_prices import HEADERS, save

API = "https://api.data.gov.in/resource/"
DISTRICTS_URL = API + "37231365-78ba-44d5-ac22-3deec40b9197"
VILLAGES_URL = API + "c967fe8f-69c4-42df-8afc-8a2c98057437"
PAGE = 1000
# Requests at the same time. More than a few and the portal stops answering.
AT_ONCE = 4
ATTEMPTS = 6

# Districts whose LGD name is too far from ours to be found by spelling.
_OUR_NAME = {
    ("Andhra Pradesh", "Sri Potti Sriramulu Nellore"): "S.P.S. Nellore",
    ("Andhra Pradesh", "Y.S.R."): "Y.S.R. Kadapa",
    ("Assam", "Kamrup Metro"): "Kamrup Metropolitan",
    ("Bihar", "Pashchim Champaran"): "West Champaran",
    ("Bihar", "Purbi Champaran"): "East Champaran",
    ("Chhattisgarh", "Balodabazar-Bhatapara"): "Baloda Bazar",
    ("Chhattisgarh", "Balrampur-Ramanujganj"): "Balrampur",
    ("Chhattisgarh", "Korea"): "Koriya",
    ("Gujarat", "Kachchh"): "Kutch",
    ("Jammu and Kashmir", "Poonch"): "Punch",
    ("Ladakh", "Leh Ladakh"): "Leh",
    ("Lakshadweep", "Lakshadweep District"): "Lakshadweep",
    ("Odisha", "Baleshwar"): "Balasore",
    ("Telangana", "Kumuram Bheem Asifabad"): "Komaram Bheem",
    ("Uttar Pradesh", "Kheri"): "Lakhimpur Kheri",
}

Record = dict[str, Any]


async def _page(client: httpx.AsyncClient, url: str, params: Record) -> Record:
    problem = ""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            resp = await client.get(url, params=params)
            if resp.status_code in (401, 403):
                sys.exit(f"data.gov.in refused the API key: HTTP {resp.status_code}")
            body = resp.json() if resp.status_code == 200 else {}
            if isinstance(body.get("records"), list):
                return body
            problem = str(body.get("message") or f"HTTP {resp.status_code}")
        except (httpx.HTTPError, ValueError) as error:
            problem = type(error).__name__  # never the URL: it holds the key
        if attempt < ATTEMPTS:
            await asyncio.sleep(5 * attempt)
    raise RuntimeError(f"data.gov.in kept failing: {problem}")


async def fetch_all(
    client: httpx.AsyncClient, key: str, url: str, filters: Record | None = None
) -> list[Record]:
    """Every record of [url] under [filters], with its column names in lower case."""
    records: list[Record] = []
    while True:
        body = await _page(
            client,
            url,
            {
                "api-key": key,
                "format": "json",
                "limit": PAGE,
                "offset": len(records),
                **(filters or {}),
            },
        )
        batch = body["records"]
        records += [{k.lower(): v for k, v in record.items()} for record in batch]
        total = int(body.get("total") or 0)
        if len(records) >= total:
            return records
        if not batch:
            raise RuntimeError(f"only {len(records)} of {total} records came")


def place_districts(records: list[Record]) -> tuple[dict[str, District], list[str]]:
    """Our district for each LGD district code, and the LGD names left out.

    A name that is only close to one of ours is used when no other LGD district
    has that one. Otherwise a new district's villages would land in a neighbour's.
    """
    places: dict[str, District] = {}
    unsure: list[tuple[str, str, str]] = []
    for record in records:
        code = str(record["district_code"])
        name = str(record["district_name_english"]).strip()
        state = find_state(str(record["state_name_english"]).strip())
        if state == "Delhi":  # one district in the app, eleven in the LGD
            name = "Delhi"
        name = _OUR_NAME.get((state or "", name), name)
        place = match_district(name, state, guess=False) if state else None
        if place:
            places[code] = place
        else:
            unsure.append((code, name, state or str(record["state_name_english"]).strip()))
    left_out = []
    for code, name, state in unsure:
        place = match_district(name, state)
        if place and place.id not in {p.id for p in places.values()}:
            print(f"Taking {name}, {state} as {place.names['english']}")
            places[code] = place
        else:
            left_out.append(f"{name}, {state}")
    return places, left_out


def to_village_rows(records: list[Record], district: District) -> list[Record]:
    """The rows for villages, one for each LGD code."""
    rows = {}
    for record in records:
        try:
            code = int(record["villagecode"])
        except (KeyError, TypeError, ValueError):
            continue
        name = " ".join(str(record.get("villagenameenglish") or "").split())
        # Odisha's police stations come as "Burdenp.S.".
        block = re.sub(
            r"\s*p\.\s?s\.?$",
            "",
            " ".join(str(record.get("subdistrictnameenglish") or "").split()),
            flags=re.IGNORECASE,
        )
        if name:
            rows[code] = {"code": code, "name": name, "block": block, "district": district.id}
    return list(rows.values())


async def main() -> int:
    key, url, secret = settings.data_gov_api_key, settings.supabase_url, settings.supabase_key
    if not (key and url and secret):
        print("Skipped: SUPABASE_URL, SUPABASE_KEY and DATA_GOV_API_KEY are needed")
        return 0
    asked = sys.argv[1].strip() if len(sys.argv) > 1 else ""
    only = find_state(asked)
    if asked and not only:
        sys.exit(f"Not a state: {asked}")
    db = SupabaseClient(url, secret)
    try:
        await db.select("villages", {"select": "code", "limit": "1"})
    except DatabaseError as error:
        sys.exit(f"The villages table cannot be read. Has migration 0007 been run? {error}")

    slots = asyncio.Semaphore(AT_ONCE)
    failed: list[str] = []
    empty: list[str] = []
    saved = 0

    async def load(client: httpx.AsyncClient, code: str, place: District) -> None:
        nonlocal saved
        name = f"{place.names['english']}, {place.state}"
        async with slots:
            try:
                records = await fetch_all(
                    client, key, VILLAGES_URL, {"filters[districtCode]": code}
                )
                rows = to_village_rows(records, place)
                await save(db, "villages", rows, "code")
            except (RuntimeError, DatabaseError) as error:
                failed.append(f"{name}: {error}")
                return
            if not rows:
                empty.append(name)
            saved += len(rows)
            print(f"{name}: {len(rows)} villages", flush=True)

    timeout = httpx.Timeout(120.0, connect=30.0)
    async with httpx.AsyncClient(headers=HEADERS, timeout=timeout) as client:
        places, left_out = place_districts(await fetch_all(client, key, DISTRICTS_URL))
        wanted = [(c, p) for c, p in places.items() if only in (None, p.state)]
        # Our own state first, so a run that is cut short still leaves it.
        wanted.sort(key=lambda item: (item[1].state != HOME_STATE, item[1].id))
        await asyncio.gather(*(load(client, code, place) for code, place in wanted))

    print(f"{saved} villages saved for {len(wanted)} districts, {len(failed)} districts failed")
    print("\n".join(failed))
    if empty:
        print(f"No villages listed in: {'; '.join(empty)}")
    if left_out:
        print(f"Not in the app's district list: {'; '.join(left_out)}")
    return 1 if failed or not saved else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
