import asyncio
from datetime import date, timedelta

import pytest

from app.districts import HOME_STATE, find_district
from app.memory_db import InMemoryDb
from app.services import agent
from app.services.llm import LLMResponse
from app.services.market import Crop, CropMarket, Mandi, MandiQuote, national_msp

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


@pytest.mark.parametrize("price, warns", [(2050, True), (2600, False)])
def test_a_mandi_under_the_msp_is_not_advised(monkeypatch, price, warns) -> None:
    days = [date.today() - timedelta(days=n) for n in range(9, -1, -1)]
    mandi = Mandi(id="m", names={"english": "Muzaffarpur"}, distanceKm=102, transportCostPerKm=1)
    market = CropMarket(
        crop=Crop.paddy, referenceMandi=mandi, history=[price] * 10, historyDays=days,
        asOf=days[-1], quotes=[MandiQuote(mandi=mandi, price=price)],
    )

    async def load(*args):
        return market

    monkeypatch.setattr(agent, "load_market", load)
    place = find_district("Patna", "Bihar")
    text = asyncio.run(
        agent.answer("should I sell my paddy", language="en", district=place, db=InMemoryDb())
    ).text
    assert ("ask there before you sell" in text) is warns
    assert "Muzaffarpur" in text
    facts = agent.Facts(district=place, markets=[market], msp=2441)
    assert (agent._verdict(market, facts) is None) is warns
