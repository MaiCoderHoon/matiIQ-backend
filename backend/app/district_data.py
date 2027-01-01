"""Facts that differ from district to district, from official tables.

crop_calendar.json: sowing and harvest months of the main season, from the
government's district crop calendar for the PMFBY crop insurance scheme.
kvk.json: each district's Krishi Vigyan Kendra, from the ICAR telephone
directory of 2026.
"""

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.districts import District

_CROPS = ("paddy", "wheat", "maize")


@lru_cache(maxsize=2)
def _read(name: str) -> dict[str, Any]:
    return json.loads(Path(__file__).with_name(name).read_text(encoding="utf-8"))


def kvk_for(place: District) -> dict[str, str] | None:
    """The district's KVK, or None when the directory has none for it."""
    return _read("kvk.json").get(place.state, {}).get(place.names["english"])


def _care_months(sow_end: int, harvest_start: int) -> tuple[int, int]:
    """The months between sowing and harvest. Where they touch, the last month
    of sowing is also the month of care."""
    if (harvest_start - sow_end) % 12 <= 1:
        return sow_end, sow_end
    return sow_end % 12 + 1, (harvest_start - 2) % 12 + 1


def crop_windows(place: District) -> tuple[str | None, list[dict[str, Any]]]:
    """When to sow, care for and harvest each crop there. The first value says
    how close the months are: "district", "state" where the table lacks the
    district and has only its state, or None where it has neither."""
    state = _read("crop_calendar.json")["states"].get(place.state)
    if state is None:
        return None, []
    district = state["districts"].get(place.names["english"])
    months = district or state["state"]
    windows = []
    for crop in _CROPS:
        if crop not in months:
            continue
        sow_start, sow_end, harvest_start, harvest_end = months[crop]
        for task, (start, end) in (
            ("sow", (sow_start, sow_end)),
            ("care", _care_months(sow_end, harvest_start)),
            ("harvest", (harvest_start, harvest_end)),
        ):
            windows.append({"crop": crop, "task": task, "startMonth": start, "endMonth": end})
    return "district" if district else "state", windows


def calendar_source() -> str:
    return _read("crop_calendar.json")["source"]
