import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from app.districts import all_districts
from app.main import app
from app.services import agent, places
from app.services.llm import LLMResponse


def _locate(text: str) -> places.Found:
    return asyncio.run(places.locate(text, always_ask_model=True))


@pytest.fixture
def geocoder(monkeypatch):
    results: dict[str, list[dict]] = {}

    async def fake(name):
        return results.get(name, [])

    monkeypatch.setattr(places, "_geocode", fake)
    return results


@pytest.fixture
def model(monkeypatch):
    """What the language model picks out of every question."""
    picked = {"place": "", "district": "", "state": ""}

    async def fake(text, system_prompt):
        return LLMResponse(text=json.dumps(picked), provider="groq")

    monkeypatch.setattr(places, "generate_reply", fake)
    return picked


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


@pytest.mark.parametrize(
    "text, place, district",
    [
        ("पटना में गेहूं का भाव", "Patna", "Patna"),
        ("கோயம்புத்தூரில் தக்காளி விலை", "Coimbatore", "Coimbatore"),
    ],
)
def test_a_district_in_any_script_is_found(geocoder, model, text, place, district) -> None:
    model["place"] = place
    assert _locate(text).district.names["english"] == district


def test_the_model_does_not_decide_where_a_town_is(geocoder, model) -> None:
    model.update(place="Attabira", district="Cuttack")
    geocoder["Attabira"] = [{"name": "Attābira", "admin1": "Odisha", "admin2": "Bargarh"}]
    assert _locate("Attabira paddy rate").district.names["english"] == "Bargarh"


def test_a_place_the_model_names_but_nobody_knows_is_not_guessed(geocoder, model) -> None:
    model.update(place="Xyzpur", district="Cuttack")
    found = _locate("Xyzpur paddy rate")
    assert found.named and found.district is None


def test_the_models_district_is_used_while_the_geocoder_is_down(monkeypatch, model) -> None:
    async def down(name):
        raise RuntimeError("429")

    monkeypatch.setattr(places, "_geocode", down)
    model.update(place="Attabira", district="Bargarh")
    assert _locate("price in Attabira").district.names["english"] == "Bargarh"
    model["district"] = "Nowhere"
    assert _locate("price in Attabira").district is None


def test_words_after_in_that_are_no_place_are_ignored(geocoder, model) -> None:
    assert not _locate("should I invest in seeds").named


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def answered(monkeypatch):
    districts = []

    async def answer(text, *, district, **kwargs):
        districts.append((district.names["english"], district.state))
        return agent.AgentReply(text="ok", language="en", provider="rules")

    monkeypatch.setattr(agent, "answer", answer)
    return districts


@pytest.mark.parametrize(
    "text, expected",
    [
        ("paddy price?", ("Cuttack", "Odisha")),
        ("paddy price in Nashik", ("Nashik", "Maharashtra")),
        ("पटना में गेहूं का भाव", ("Patna", "Bihar")),
        ("பாட்னா தக்காளி விலை", ("Patna", "Bihar")),
        ("ਪਟਨਾ ਟਮਾਟਰ ਭਾਅ", ("Patna", "Bihar")),
    ],
)
def test_the_app_chat_answers_for_the_place_named(
    client, geocoder, model, answered, text, expected
) -> None:
    model["place"] = "Patna"
    client.post("/chat/text", json={"text": text, "district": "Cuttack", "state": "Odisha"})
    assert answered == [expected]


def test_the_app_chat_prefers_the_farmers_state(client, geocoder, answered) -> None:
    body = {"text": "price in Bilaspur", "district": "Shimla", "state": "Himachal Pradesh"}
    client.post("/chat/text", json=body)
    assert answered == [("Bilaspur", "Himachal Pradesh")]
    reply = client.post("/chat/text", json={**body, "district": "Cuttack", "state": "Odisha"})
    assert "Chhattisgarh, Himachal Pradesh" in reply.json()["reply"]
    assert len(answered) == 1


@pytest.mark.parametrize(
    "text, district",
    [
        ("paddy price in Doda, Jammu and Kashmir", "Doda"),
        ("onion price in Aurangabad, Maharashtra", "Chhatrapati Sambhajinagar"),
    ],
)
def test_the_state_named_decides_the_district(geocoder, text, district) -> None:
    assert _locate(text).district.names["english"] == district


def test_every_district_is_found_by_name_and_state(geocoder) -> None:
    for district in all_districts():
        found = _locate(f"paddy price in {district.names['english']}, {district.state}")
        assert found.district == district
