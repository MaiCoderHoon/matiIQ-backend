"""DEMO_DATA=real, and answers from prices with gaps and old days in them."""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app import db as db_module
from app import demo_data
from app.db import get_db, get_optional_db
from app.main import app
from app.services import agent
from app.services.alerts import price_alert
from app.services.market import Crop, CropMarket, Mandi
from config import Settings, settings


@pytest.fixture(autouse=True)
def _no_weather(monkeypatch):
    async def down(lat, lon):
        raise RuntimeError("weather is down")

    monkeypatch.setattr(agent, "fetch_open_meteo", down)


@pytest.fixture
def real(monkeypatch):
    monkeypatch.setattr(settings, "demo_data", "real")
    db_module._demo_db.cache_clear()
    yield TestClient(app)
    db_module._demo_db.cache_clear()


def _tomato_db(demo_db, *, last_day: date, last_price: int = 1500):
    """Bargarh fell to [last_price] on [last_day]. Jharsuguda pays 3000, and an
    unknown mandi has more days of prices than either."""
    def row(mandi, price, days_ago):
        day = (last_day - timedelta(days=days_ago)).isoformat()
        return {"crop": "tomato", "mandi": mandi, "price_per_quintal": price, "date": day}

    demo_db.tables["crop_prices"] = (
        [row("Kuchinda", 9000, n) for n in range(25)]
        + [row("Bargarh", 2500, n) for n in range(1, 15)]
        + [row("Bargarh", last_price, 0), row("Jharsuguda", 3000, 0)]
    )
    app.dependency_overrides[get_db] = lambda: demo_db
    app.dependency_overrides[get_optional_db] = lambda: demo_db
    return TestClient(app)


def _ask(client, text):
    return client.post("/chat/text", json={"text": text}).json()["reply"]


@pytest.mark.parametrize(("value", "expected"), [("true", True), ("false", False), ("real", "real")])
def test_the_setting(monkeypatch, value, expected) -> None:
    monkeypatch.setenv("DEMO_DATA", value)
    assert Settings(_env_file=None).demo_data == expected


def test_real_mode_has_real_prices_and_sample_pools(real) -> None:
    assert real.get("/status").json()["data"] == "demo"
    assert real.get("/pools").json()
    for crop in ("tomato", "onion"):
        body = real.get(f"/mandis/prices?crop={crop}").json()
        # Only our mandis have a Hindi name. The files hold others too.
        assert "hindi" in body["referenceMandi"]["names"]
        assert len(body["quotes"]) >= 2
    # There is no real wheat, so none is made up.
    assert real.get("/mandis/prices?crop=wheat").status_code == 404


def test_real_mode_without_files_is_a_503(real, monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(demo_data, "PRICE_FILES", tmp_path)
    assert real.get("/mandis/prices?crop=tomato").status_code == 503


def test_the_main_mandi_is_one_we_know_the_way_to(demo_db) -> None:
    body = _tomato_db(demo_db, last_day=date.today()).get("/mandis/prices?crop=tomato").json()
    assert body["referenceMandi"]["names"]["english"] == "Bargarh"
    assert 9000 not in {q["price"] for q in body["quotes"]}


def test_advice_to_wait_says_where_to_sell_if_you_cannot(demo_db) -> None:
    reply = _ask(_tomato_db(demo_db, last_day=date.today()), "Should I sell my tomatoes?")
    assert reply.startswith("The price at Bargarh is well below its usual level there")
    assert "Tomato is ₹1,500 per quintal at Bargarh mandi." in reply
    assert "If you need to sell now, you keep the most at Jharsuguda after transport: ₹2,856" in reply


def test_an_older_price_is_given_with_its_day(demo_db) -> None:
    day = date.today() - timedelta(days=5)
    client = _tomato_db(demo_db, last_day=day)
    assert f"Tomato was ₹1,500 per quintal at Bargarh mandi on {day.day} {day:%B}." in _ask(
        client, "Price of tomato?"
    )
    hindi = _ask(client, "टमाटर बेचूं?")
    assert f"{day.day} {agent._MONTHS_HI[day.month - 1]} को बरगढ़ मंडी में टमाटर का भाव ₹1,500" in hindi
    assert "{mandi}" not in hindi


@pytest.mark.parametrize(("age", "answered"), [(30, True), (31, False)])
def test_a_price_over_30_days_old_is_not_used(demo_db, age, answered) -> None:
    client = _tomato_db(demo_db, last_day=date.today() - timedelta(days=age))
    assert ("₹1,500" in _ask(client, "Should I sell my tomatoes?")) is answered


def test_an_old_price_is_not_an_alert() -> None:
    today = date(2026, 12, 25)
    market = CropMarket(
        crop=Crop.onion,
        referenceMandi=Mandi(id="b", names={"english": "Bargarh"}, distanceKm=42, transportCostPerKm=1),
        history=[4000] * 10 + [2000],
        quotes=[],
        asOf=today,
    )
    assert price_alert(market, today).titles["hindi"].startswith("प्याज")
    assert price_alert(market, today + timedelta(days=31)) is None


def test_no_pools_for_crops_the_app_does_not_know(demo_db) -> None:
    app.dependency_overrides[get_db] = lambda: demo_db
    resp = TestClient(app).post("/pools", json={"crop": "tomato", "quantityKg": 200})
    assert resp.status_code == 422
