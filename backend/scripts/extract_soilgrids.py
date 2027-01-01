"""Writes supabase/soilgrids.sql: real pH, organic carbon and texture for each
district in the database, from ISRIC SoilGrids 2.0 (CC BY 4.0).

Run by hand from backend/, and again only after adding a district:
    python -m scripts.extract_soilgrids

The SoilGrids API allows about five requests a minute, so this is slow on
purpose. SoilGrids has no plant-available
nitrogen, phosphorus or potassium, so those columns are left as they are.
"""

import time
from datetime import date
from pathlib import Path
from typing import Any

import httpx

from app.districts import DISTRICTS, District
from app.services.soil import (
    LAYERS,
    OFFSETS,
    PROPERTIES,
    SOILGRIDS_URL,
    texture,
    to_row,
    top_soil,
)

SQL_FILE = Path(__file__).resolve().parents[2] / "supabase" / "soilgrids.sql"
_PAUSE_SECONDS = 13


def soilgrids_sql(rows: dict[str, dict[str, Any]], day: date) -> str:
    parts = [
        "-- Soil pH, organic carbon and texture of the top 30 cm, from ISRIC SoilGrids 2.0\n"
        f"-- (CC BY 4.0, https://soilgrids.org), extracted on {day.isoformat()}.\n"
        "-- Written by backend/scripts/extract_soilgrids.py: do not edit.\n"
        "-- Run after seed.sql. Nitrogen, phosphorus and potassium stay sample values.\n"
    ]
    for district, row in rows.items():
        parts.append(
            "update soil_profiles\n"
            f"set ph = {row['ph']}, organic_carbon_percent = {row['organic_carbon_percent']}, "
            f"texture = '{row['texture']}', updated_at = now()\n"
            f"where district = '{district}';\n"
        )
    return "\n".join(parts)


def _read(district: District) -> dict[str, Any]:
    points = []
    for north, east in OFFSETS:
        resp = httpx.get(
            SOILGRIDS_URL,
            params={
                "lat": round(district.latitude + north, 4),
                "lon": round(district.longitude + east, 4),
                "property": PROPERTIES,
                "depth": list(LAYERS),
                "value": "mean",
            },
            timeout=60,
        )
        resp.raise_for_status()
        if point := top_soil(resp.json()):
            points.append(point)
        time.sleep(_PAUSE_SECONDS)
    if len(points) < 3:
        raise SystemExit(f"SoilGrids has too little soil data around {district.id}")
    return to_row(points)


def main() -> None:
    rows = {}
    for district in DISTRICTS.values():
        rows[district.id] = _read(district)
        print(district.id, rows[district.id], flush=True)
    SQL_FILE.write_text(soilgrids_sql(rows, date.today()), encoding="utf-8", newline="\n")
    print(f"wrote {SQL_FILE}")


if __name__ == "__main__":
    main()
