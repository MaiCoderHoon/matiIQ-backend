"""Downloads past mandi prices from data.gov.in into data/*.csv.

Run from backend/:  python -m scripts.fetch_history
Needs only DATA_GOV_API_KEY in backend/.env. Does not touch Supabase.
"""

import csv
import json
import sys
import time
from datetime import date
from enum import Enum
from pathlib import Path
from typing import Any

import httpx

from config import settings
from scripts import import_prices

# "Variety-wise Daily Market Prices Data of Commodity": the historical one.
URL = "https://api.data.gov.in/resource/35985678-0d79-46b4-9ed6-6f13308a1d24"
START = "2024-01-01"
DISTRICTS = ["Bargarh", "Sambalpur", "Jharsuguda"]
# Paddy was renamed when Agmarknet 2.0 launched, so both names are needed.
# Tomato first: it is the crop the forecast needs most.
COMMODITIES = {
    "tomato": ["Tomato"],
    "paddy": ["Paddy(Dhan)(Common)", "Paddy(Common)"],
    "onion": ["Onion"],
}
# The same mandi, spelled two ways by the source.
ALIASES = {"Godbhaga": "Godabhaga"}
DATA = Path(__file__).resolve().parents[2] / "data"
# data.gov.in stalls requests that do not look like a browser.
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
    "Accept": "application/json,text/plain,*/*",
}
# Small pages answer fast; 1000 rows at a time timed out.
PAGE = 200
COLUMNS = ["crop", "mandi", "district", "price_per_quintal", "date"]


class Vegetable(str, Enum):
    tomato = "tomato"
    onion = "onion"


# to_price_rows() only knows grains. Teach it these two for this script.
import_prices._COMMODITIES.update({v.value: v for v in Vegetable})


def get_page(client: httpx.Client, params: dict[str, Any]) -> dict[str, Any]:
    problem = ""
    for attempt in range(8):
        try:
            resp = client.get(URL, params=params)
            if resp.status_code in (401, 403):
                sys.exit(f"HTTP {resp.status_code}: the API key was refused. Check backend/.env")
            if resp.status_code == 200:
                body = resp.json()
                if body.get("status") == "ok":
                    return body
                problem = str(body.get("message"))
            else:
                problem = f"HTTP {resp.status_code}"
        except (httpx.HTTPError, ValueError) as error:
            problem = type(error).__name__  # never print the URL: it holds the key
        print(f"    {problem}, trying again", flush=True)
        time.sleep(5 * (attempt + 1))
    sys.exit(f"data.gov.in kept failing: {problem}")


def fetch(client: httpx.Client, key: str, district: str, commodity: str) -> list[dict[str, Any]]:
    """One district and commodity. Saved to data/raw/, so a rerun skips it."""
    saved = DATA / "raw" / f"{district}_{commodity}.json".replace("(", "_").replace(")", "")
    if saved.exists():
        records = json.loads(saved.read_text(encoding="utf-8"))
        print(f"  {district:<11} {commodity:<20} {len(records)} already saved", flush=True)
        return records
    records: list[dict[str, Any]] = []
    while True:
        body = get_page(client, {
            "api-key": key,
            "format": "json",
            "limit": PAGE,
            "offset": len(records),
            "filters[State]": "Odisha",
            "filters[District]": district,
            "filters[Commodity]": commodity,
            "range[Arrival_Date][gte]": START,
            "range[Arrival_Date][lte]": date.today().isoformat(),
        })
        batch = body.get("records") or []
        records += batch
        total = int(body.get("total") or 0)
        print(f"  {district:<11} {commodity:<20} {len(records)}/{total}", flush=True)
        if not batch or len(records) >= total:
            saved.parent.mkdir(parents=True, exist_ok=True)
            saved.write_text(json.dumps(records), encoding="utf-8")
            return records


def main() -> int:
    key = (settings.data_gov_api_key or "").strip()
    if not key:
        sys.exit("DATA_GOV_API_KEY is empty. Put it in backend/.env and run from backend/")
    DATA.mkdir(exist_ok=True)
    with httpx.Client(headers=HEADERS, timeout=httpx.Timeout(120.0, connect=30.0)) as client:
        for crop, names in COMMODITIES.items():
            print(crop)
            raw = [r for d in DISTRICTS for n in names for r in fetch(client, key, d, n)]
            # This source writes "Modal_Price", the daily one "modal_price".
            records = [{k.lower(): v for k, v in r.items()} for r in raw]
            for r in records:
                name = import_prices._mandi(str(r.get("market", "")))
                r["market"] = ALIASES.get(name, name)
            rows = import_prices.to_price_rows(records)
            rows.sort(key=lambda r: (r["mandi"], r["date"]))
            path = DATA / f"odisha_{crop}_prices.csv"
            with path.open("w", newline="", encoding="utf-8") as file:
                writer = csv.DictWriter(file, COLUMNS)
                writer.writeheader()
                writer.writerows(rows)
            print(f"  saved {len(rows)} rows to {path}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
