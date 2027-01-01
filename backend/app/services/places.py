"""The district a question is about, for channels that have no location.

District names are matched first. A town or village after "in", "at" or "near"
is looked up with Open-Meteo's geocoder (free, no key) and placed in its district.
"""

import logging
import math
import re
import unicodedata
from dataclasses import dataclass
from typing import Any

import httpx

from app.districts import District, all_districts, find_state, match_district, place_in_text
from app.services import agent
from app.services.llm import describe_error

logger = logging.getLogger(__name__)

GEOCODER_URL = "https://geocoding-api.open-meteo.com/v1/search"
# A town this big is meant when smaller places share its name.
_BIG_TOWN = 100_000
_AFTER_PLACE_WORD = re.compile(r"\b(?:in|at|near)\s+([A-Za-z][A-Za-z .'-]{1,60})", re.IGNORECASE)
# Words that follow "in" without being part of a place name.
_NOT_A_PLACE = {
    "a", "an", "the", "my", "our", "this", "next", "last", "today", "tomorrow", "now", "week",
    "month", "season", "mandi", "market", "village", "district", "area", "india", "rupees",
    "english", "hindi", "odia", "detail", "general", "advance", "morning", "evening",
}


@dataclass(frozen=True)
class Found:
    district: District | None = None
    # States that each have a place of the name asked for, when one must be picked.
    states: tuple[str, ...] = ()
    # True when the question names somewhere, found or not.
    named: bool = False


def _fold(name: str) -> str:
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z]+", " ", plain.lower()).strip()


def _named_state(text: str) -> str | None:
    padded = f" {_fold(text)} "
    states = {d.state for d in all_districts()}
    return next((s for s in states if f" {_fold(s)} " in padded), None)


def _candidate(text: str) -> str:
    """The words after "in", "at" or "near" that could be a town, or ""."""
    for match in _AFTER_PLACE_WORD.finditer(text):
        words: list[str] = []
        for word in match.group(1).split():
            if word.lower().strip(".") in _NOT_A_PLACE or agent.detect_crops(word):
                break
            words.append(word)
            if len(words) == 3:
                break
        name = " ".join(words).strip(" .'-")
        if name and not find_state(name):
            return name
    return ""


async def _geocode(name: str) -> list[dict[str, Any]]:
    async with httpx.AsyncClient(timeout=6.0) as client:
        resp = await client.get(
            GEOCODER_URL,
            params={"name": name, "count": 10, "countryCode": "IN", "language": "en"},
        )
        resp.raise_for_status()
    return resp.json().get("results") or []


def _district_of(result: dict[str, Any]) -> District | None:
    state = find_state(result.get("admin1"))
    if not state:
        return None
    name = re.sub(r"\s+district$", "", str(result.get("admin2") or ""), flags=re.IGNORECASE)
    if name and (found := match_district(_fold(name), state)):
        return found
    # The geocoder spells some districts differently. Take the nearest one.
    latitude, longitude = result.get("latitude"), result.get("longitude")
    if latitude is None or longitude is None:
        return None
    return min(
        (d for d in all_districts() if d.state == state),
        key=lambda d: math.dist((d.latitude, d.longitude), (latitude, longitude)),
        default=None,
    )


async def locate(text: str) -> Found:
    state = _named_state(text)
    district = place_in_text(text)
    if district:
        name = district.names["english"]
        same = {d.state: d for d in all_districts() if d.names["english"] == name}
        if len(same) > 1:
            if state in same:
                return Found(same[state], named=True)
            return Found(states=tuple(sorted(same)), named=True)
        return Found(district, named=True)
    name = _candidate(text.split(",")[0])
    if not name:
        return Found()
    try:
        results = await _geocode(name)
    except Exception as exc:
        logger.warning("place not looked up: %s", describe_error(exc))
        return Found(named=True)
    # The geocoder matches loosely, so keep the same name, or a big town it is another name for.
    results = [
        r for r in results
        if _fold(r.get("name", "")) == _fold(name) or (r.get("population") or 0) >= _BIG_TOWN
    ]
    if state:
        results = [r for r in results if find_state(r.get("admin1")) == state]
    big = [r for r in results if (r.get("population") or 0) >= _BIG_TOWN]
    results = big or results
    places: dict[str, District] = {}
    for result in results:
        if found := _district_of(result):
            places.setdefault(found.state, found)
    if len(places) > 1:
        return Found(states=tuple(sorted(places)), named=True)
    return Found(next(iter(places.values()), None), named=True)
