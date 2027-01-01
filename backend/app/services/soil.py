"""A district's soil: pH, organic carbon and texture.

A row in soil_profiles is used where there is one. Any other district is read
from ISRIC SoilGrids 2.0 (CC BY 4.0, https://soilgrids.org) when first asked
for, and kept while the server runs. SoilGrids has no plant-available
nitrogen, phosphorus or potassium, so none is reported.
"""

from typing import Any

import httpx

from app.db import Database
from app.districts import District

SOILGRIDS_URL = "https://rest.isric.org/soilgrids/v2.0/properties/query"
# The top 30 cm, where most roots are, with the thickness of each layer in cm.
LAYERS = {"0-5cm": 5, "5-15cm": 10, "15-30cm": 15}
PROPERTIES = ("phh2o", "soc", "clay", "sand")
# About 9 km around the district's middle. Towns and water have no soil data.
OFFSETS = ((0.08, 0.0), (-0.08, 0.0), (0.0, 0.08), (0.0, -0.08), (0.06, 0.06))
# SoilGrids allows about five requests a minute, so one farmer may not try all.
_MOST_TRIES = 3

_read_so_far: dict[str, dict[str, Any]] = {}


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


async def read_soilgrids(place: District) -> dict[str, Any] | None:
    """The soil near [place], or None where the points tried have none. Raises
    httpx.HTTPError when SoilGrids cannot be reached or is busy."""
    async with httpx.AsyncClient(timeout=30) as client:
        for north, east in OFFSETS[:_MOST_TRIES]:
            resp = await client.get(
                SOILGRIDS_URL,
                params={
                    "lat": round(place.latitude + north, 4),
                    "lon": round(place.longitude + east, 4),
                    "property": PROPERTIES,
                    "depth": list(LAYERS),
                    "value": "mean",
                },
            )
            resp.raise_for_status()
            if point := top_soil(resp.json()):
                return to_row([point])
    return None


async def soil_for(db: Database, place: District, *, fetch: bool = True) -> dict[str, Any] | None:
    """The soil of [place] as district, ph, organic_carbon_percent and texture.
    With [fetch] off, only what is already here is used, for a quick answer."""
    if not place.id:
        return None
    rows = await db.select("soil_profiles", params={"district": f"eq.{place.id}", "limit": "1"})
    if rows:
        found = rows[0]
    else:
        found = _read_so_far.get(place.id)
        if found is None and fetch and place.located:
            found = await read_soilgrids(place)
            if found:
                _read_so_far[place.id] = found
    if not found:
        return None
    return {
        "district": place.id,
        **{k: found[k] for k in ("ph", "organic_carbon_percent", "texture")},
    }
