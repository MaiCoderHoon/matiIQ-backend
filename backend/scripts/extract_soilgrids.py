"""Writes supabase/soilgrids.sql: real pH, organic carbon and texture for each
district, from ISRIC SoilGrids 2.0 (CC BY 4.0).

Run by hand from backend/, and again only after adding a district:
    python -m scripts.extract_soilgrids

The SoilGrids API allows about five requests a minute, so this is slow on
purpose, and the server itself never calls it. SoilGrids has no plant-available
nitrogen, phosphorus or potassium, so those columns are left as they are.
"""

import time
from datetime import date
from pathlib import Path
from typing import Any

import httpx

from app.districts import DISTRICTS, District

SOILGRIDS_URL = "https://rest.isric.org/soilgrids/v2.0/properties/query"
SQL_FILE = Path(__file__).resolve().parents[2] / "supabase" / "soilgrids.sql"

# The top 30 cm, where most roots are, with the thickness of each layer in cm.
LAYERS = {"0-5cm": 5, "5-15cm": 10, "15-30cm": 15}
PROPERTIES = ("phh2o", "soc", "clay", "sand")
# About 9 km around the district's main town. The town itself has no soil data.
_OFFSETS = ((0.08, 0.0), (-0.08, 0.0), (0.0, 0.08), (0.0, -0.08), (0.06, 0.06))
_PAUSE_SECONDS = 13


def top_soil(answer: dict[str, Any]) -> dict[str, float] | None:
    """The mean of each property over the top 30 cm, or None where SoilGrids
    has no soil, such as in a town or on water."""
    result = {}
    for layer in answer["properties"]["layers"]:
        means = {d["label"]: d["values"]["mean"] for d in layer["depths"]}
        if any(means.get(label) is None for label in LAYERS):
            return None
        total = sum(means[label] * thickness for label, thickness in LAYERS.items())
        result[layer["name"]] = total / sum(LAYERS.values()) / layer["unit_measure"]["d_factor"]
    return result if set(PROPERTIES) <= set(result) else None


def texture(clay: float, sand: float) -> str:
    """The FAO coarse, medium and fine classes, from percentages."""
    if clay > 35:
        return "clay"
    return "sandy" if clay < 18 and sand > 65 else "loam"


def to_row(points: list[dict[str, float]]) -> dict[str, Any]:
    mean = {name: sum(p[name] for p in points) / len(points) for name in PROPERTIES}
    return {
        "ph": round(mean["phh2o"], 1),
        # From grams per kilogram to percent.
        "organic_carbon_percent": round(mean["soc"] / 10, 2),
        "texture": texture(mean["clay"], mean["sand"]),
    }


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
    for north, east in _OFFSETS:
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
