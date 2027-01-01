import asyncio
from datetime import date

import pytest

from app.districts import HOME_STATE, find_district
from app.services import agent
from app.services.llm import LLMResponse
from app.services.market import Crop, national_msp

DAY = date(2027, 1, 1)


@pytest.fixture(autouse=True)
def in_season(monkeypatch) -> None:
    """The answers use today's date, which will pass the season's end."""
    monkeypatch.setattr(
        agent, "national_msp", lambda crop, day, state: national_msp(crop, DAY, state)
    )


def _answer(question: str, state: str = "Uttar Pradesh", language: str = "en") -> str:
    place = find_district("Bareilly" if state != HOME_STATE else "Cuttack", state)
    return asyncio.run(
        agent.answer(question, language=language, district=place, db=None)
    ).text


def test_the_msp_is_for_paddy_outside_odisha_in_season() -> None:
    assert national_msp(Crop.paddy, DAY, "Punjab") == 2441
    assert national_msp(Crop.paddy, DAY, HOME_STATE) is None
    assert national_msp(Crop.paddy, DAY, "") is None
    assert national_msp(Crop.wheat, DAY, "Punjab") is None
    assert national_msp(Crop.paddy, date(2027, 10, 1), "Punjab") is None


@pytest.mark.parametrize("language", ["en", "hi", "or"])
def test_paddy_in_another_state_gets_the_msp(language) -> None:
    text = _answer("paddy price", language=language)
    assert "2,441" in text and "MSP" in text
    assert "3,100" not in text


def test_other_crops_and_odisha_do_not_get_it() -> None:
    assert "2,441" not in _answer("tomato price")
    assert "2,441" not in _answer("paddy price", HOME_STATE)


@pytest.mark.parametrize(
    "said, times", [("I do not have that information.", 1), ("The MSP is ₹2,441.", 1)]
)
def test_a_model_that_leaves_it_out_gets_it_added_once(monkeypatch, said, times) -> None:
    async def model(question, system_prompt):
        return LLMResponse(text=said, provider="groq")

    monkeypatch.setattr(agent, "generate_reply", model)
    text = _answer("paddy price")
    assert text.startswith(said)
    assert text.count("2,441") == times
