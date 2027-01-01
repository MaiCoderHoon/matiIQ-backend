import asyncio

import pytest

from app.services import places


def _locate(text: str) -> places.Found:
    return asyncio.run(places.locate(text))


@pytest.fixture
def geocoder(monkeypatch):
    results: dict[str, list[dict]] = {}

    async def fake(name):
        return results.get(name, [])

    monkeypatch.setattr(places, "_geocode", fake)
    return results


def test_a_town_is_placed_in_its_district(geocoder) -> None:
    geocoder["Attabira"] = [{"name": "Attābira", "admin1": "Odisha", "admin2": "Bargarh"}]
    assert _locate("paddy price in Attabira today").district.names["english"] == "Bargarh"


def test_a_district_in_two_states_asks_which(geocoder) -> None:
    assert _locate("paddy price in Bilaspur").states == ("Chhattisgarh", "Himachal Pradesh")
    found = _locate("paddy price in Bilaspur, Himachal Pradesh")
    assert found.district.state == "Himachal Pradesh"


def test_an_odia_district_name_is_found(geocoder) -> None:
    assert _locate("କଟକରେ ଧାନ ଦର").district.names["english"] == "Cuttack"


def test_an_unknown_place_is_not_guessed(geocoder) -> None:
    found = _locate("paddy price in Xyzpur")
    assert found.named and found.district is None and not found.states


def test_a_question_without_a_place_names_none(geocoder) -> None:
    for text in ("paddy price?", "which crop grows best in this season", "price in Odisha"):
        assert not _locate(text).named
