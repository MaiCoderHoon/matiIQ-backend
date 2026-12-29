"""Takes the sample prices and pools of supabase/seed.sql out of the database
and loads real past prices from data/*.csv.

Run from backend/:  python -m scripts.use_real_data          (only reports)
                    python -m scripts.use_real_data --apply  (changes the data)
Needs SUPABASE_URL and SUPABASE_KEY. Safe to run twice.

A price is removed only while it is still the sample number, so a row the
daily import has since written over stays. Pools farmers started stay.
Mandi distances are set to road distances. Schemes and soil values are not
touched.
"""

import asyncio
import sys
from datetime import date, timedelta

from app.db import Database, SupabaseClient
from app.demo_data import demo_tables, real_price_rows
from config import settings

# Enough for the 30-day average and the chart.
HISTORY_DAYS = 120
# Driving km from Bargarh town centre on Google Maps, 29 Dec 2026: to Bargarh's
# RMC market yard, and to the town centre for the rest.
ROAD_KM = {"Attabira": 19, "Bargarh": 10, "Sambalpur": 51, "Jharsuguda": 98}


def recent_prices(today: date) -> list[dict]:
    since = (today - timedelta(days=HISTORY_DAYS)).isoformat()
    rows = {
        (r["crop"], r["mandi"], r["date"]): r for r in real_price_rows() if r["date"] >= since
    }
    return list(rows.values())


async def use_real_data(db: Database, *, apply: bool, today: date) -> dict[str, int]:
    """What was (or without [apply], would be) removed and loaded."""
    sample = demo_tables()
    counts = {"sample prices": 0, "sample pools": 0}
    for row in sample["crop_prices"]:
        match = {
            "id": f"eq.{row['id']}",
            "price_per_quintal": f"eq.{row['price_per_quintal']}",
        }
        found = await (db.delete if apply else db.select)("crop_prices", match)
        counts["sample prices"] += len(found)
    for pool in sample["pools"]:
        found = await (db.delete if apply else db.select)("pools", {"id": f"eq.{pool['id']}"})
        counts["sample pools"] += len(found)

    counts["distances"] = 0
    for name, km in ROAD_KM.items():
        for mandi in await db.select("mandis", {"name": f"eq.{name}"}):
            if mandi.get("distance_km") == km:
                continue
            counts["distances"] += 1
            if apply:
                await db.upsert("mandis", {**mandi, "distance_km": km}, on_conflict="id")

    history = recent_prices(today)
    counts["real prices"] = len(history)
    if apply and history:
        # A price the daily import already stored is left as it is.
        await db.upsert(
            "crop_prices", history, on_conflict="crop,mandi,date", ignore_existing=True
        )
    return counts


async def main() -> int:
    if not (settings.supabase_url and settings.supabase_key):
        print("Set SUPABASE_URL and SUPABASE_KEY")
        return 1
    apply = "--apply" in sys.argv
    db = SupabaseClient(settings.supabase_url, settings.supabase_key)
    counts = await use_real_data(db, apply=apply, today=date.today())
    print("Done:" if apply else "Would do (nothing changed, add --apply):")
    print(f"  remove {counts['sample prices']} sample prices")
    print(f"  remove {counts['sample pools']} sample pools")
    print(f"  correct {counts['distances']} mandi distances")
    print(f"  load up to {counts['real prices']} real prices from data/")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
