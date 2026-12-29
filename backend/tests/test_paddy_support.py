"""Paddy while the government is buying it at its own rate."""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.db import get_optional_db
from app.main import app
from app.services import agent, market
from app.services.alerts import price_alert
from app.services.llm import LLMResponse
from app.services.market import Crop, CropMarket, Mandi, SupportPrice, support_price

# Read before conftest empties it for each test.
REAL = dict(market._SUPPORT)


@pytest.fixture
def buying(monkeypatch):
    today = date.today()
    support = SupportPrice(
        rate=3100, msp=2441, starts=today - timedelta(days=5), ends=today + timedelta(days=5)
    )
    monkeypatch.setattr(market, "_SUPPORT", {"paddy": support})

    async def down(lat, lon):
        raise RuntimeError("weather is down")

    monkeypatch.setattr(agent, "fetch_open_meteo", down)
    return TestClient(app)


def _ask(client, text):
    return client.post("/chat/text", json={"text": text}).json()


@pytest.mark.parametrize(
    ("day", "buys"),
    [
        (date(2026, 10, 31), False),
        (date(2026, 11, 1), True),
        (date(2027, 3, 31), True),
        (date(2027, 4, 1), False),
    ],
)
def test_only_while_the_government_buys(monkeypatch, day, buys) -> None:
    monkeypatch.setattr(market, "_SUPPORT", REAL)
    assert (support_price(Crop.paddy, day) is not None) is buys
    assert support_price(Crop.tomato, day) is None


def test_paddy_is_answered_without_a_mandi_price(buying) -> None:
    for question in ("Should I sell my paddy?", "What is the price of paddy?"):
        reply = _ask(buying, question)["reply"]
        assert "₹3,100 per quintal" in reply and "Do not sell for less" in reply
        assert "do not have" not in reply
    assert "₹3,100 प्रति क्विंटल" in _ask(buying, "क्या मुझे धान बेचना चाहिए?")["reply"]


def test_a_lower_mandi_price_is_never_a_good_time_to_sell(buying, demo_db) -> None:
    app.dependency_overrides[get_optional_db] = lambda: demo_db
    reply = _ask(buying, "Should I sell my paddy now?")["reply"]
    assert reply.index("₹3,100") < reply.index("₹2,090")
    assert "good time to sell" not in reply
    assert "₹3,100" not in _ask(buying, "Should I sell my wheat now?")["reply"]


def test_the_model_gets_the_rate_and_no_verdict(buying, demo_db, monkeypatch) -> None:
    app.dependency_overrides[get_optional_db] = lambda: demo_db
    seen = []

    async def model(question, *, system_prompt):
        seen.append(system_prompt)
        return LLMResponse(text="Do not sell below ₹3,100 per quintal.", provider="groq")

    monkeypatch.setattr(agent, "generate_reply", model)
    assert _ask(buying, "Should I sell my paddy?")["provider"] == "groq"
    assert '"rupees_per_quintal": 3100' in seen[0] and '"verdict": null' in seen[0]


def test_no_paddy_price_alert_while_buying(buying) -> None:
    today = date.today()
    paddy = CropMarket(
        crop=Crop.paddy,
        referenceMandi=Mandi(id="b", names={"english": "Bargarh"}, distanceKm=42, transportCostPerKm=1),
        history=[2369] * 10 + [2000],
        quotes=[],
        asOf=today,
    )
    assert price_alert(paddy, today) is None
    assert price_alert(paddy, today + timedelta(days=6)) is not None


@pytest.mark.parametrize("question", ["Should I sell my paddy?", "क्या मैं अपना धान बेचूं?"])
def test_a_reply_without_the_rate_is_not_used(buying, monkeypatch, question):
    async def model(*args, **kwargs):
        return LLMResponse(text="I do not have that information.", provider="groq")

    monkeypatch.setattr(agent, "generate_reply", model)
    answer = _ask(buying, question)
    assert answer["provider"] == "rules"
    assert "3,100" in answer["reply"]
