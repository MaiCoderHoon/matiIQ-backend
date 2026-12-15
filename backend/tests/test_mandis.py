import pytest
from fastapi.testclient import TestClient

from app.db import get_db
from app.main import app
from app.services.market import sell_verdict
from tests.conftest import FakeSupabaseClient


def test_get_mandi_prices_returns_crop_market_shape() -> None:
    fake_db = FakeSupabaseClient(
        {
            "mandis": [
                {"id": "bargarh", "name": "Bargarh", "district": "Bargarh", "distance_km": 42, "transport_cost_per_km": 1.0},
                {"id": "attabira", "name": "Attabira", "district": "Bargarh", "distance_km": 18, "transport_cost_per_km": 1.0},
            ],
            "crop_prices": [
                {"crop": "paddy", "mandi": "Bargarh", "district": "Bargarh", "price_per_quintal": 2080, "date": "2026-12-01"},
                {"crop": "paddy", "mandi": "Bargarh", "district": "Bargarh", "price_per_quintal": 2090, "date": "2026-12-02"},
                {"crop": "paddy", "mandi": "Attabira", "district": "Bargarh", "price_per_quintal": 2055, "date": "2026-12-02"},
            ],
        }
    )
    app.dependency_overrides[get_db] = lambda: fake_db

    client = TestClient(app)
    resp = client.get("/mandis/prices?crop=paddy")
    assert resp.status_code == 200
    body = resp.json()
    assert body["crop"] == "paddy"
    assert body["referenceMandi"]["id"] == "bargarh"
    assert body["history"] == [2080, 2090]
    assert len(body["quotes"]) == 2
    assert "forecast" not in body


def test_get_mandi_prices_missing_crop_returns_404() -> None:
    app.dependency_overrides[get_db] = lambda: FakeSupabaseClient({"crop_prices": [], "mandis": []})
    client = TestClient(app)
    resp = client.get("/mandis/prices?crop=wheat")
    assert resp.status_code == 404


def test_get_mandi_prices_invalid_crop_returns_422() -> None:
    app.dependency_overrides[get_db] = lambda: FakeSupabaseClient()
    client = TestClient(app)
    resp = client.get("/mandis/prices?crop=cotton")
    assert resp.status_code == 422


def test_demo_prices_match_the_app_model(demo_db) -> None:
    app.dependency_overrides[get_db] = lambda: demo_db
    body = TestClient(app).get("/mandis/prices?crop=paddy").json()
    assert len(body["history"]) == 31
    assert body["history"][-1] == 2090
    quote = next(q for q in body["quotes"] if q["mandi"]["names"]["english"] == "Jharsuguda")
    assert quote["price"] == 2100
    assert quote["mandi"]["names"]["hindi"] == "झारसुगुड़ा"
    assert (quote["mandi"]["distanceKm"], quote["mandi"]["transportCostPerKm"]) == (96, 1.5)


def test_mandis_without_a_distance_or_a_recent_price_are_not_ranked(demo_db) -> None:
    demo_db.tables["mandis"][0]["distance_km"] = None  # Attabira
    for row in demo_db.tables["crop_prices"]:
        if row["mandi"] == "Sambalpur":
            row["date"] = "2020-01-01"
    app.dependency_overrides[get_db] = lambda: demo_db
    quotes = TestClient(app).get("/mandis/prices?crop=paddy").json()["quotes"]
    assert {q["mandi"]["names"]["english"] for q in quotes} == {"Bargarh", "Padampur", "Jharsuguda"}


@pytest.mark.parametrize(
    ("week", "action", "reason"),
    [
        ([1000] * 7 + [1020], "hold", "rising"),
        ([1000] * 7 + [1019], "sell_now", "steady"),
        ([1000] * 7 + [981], "sell_now", "steady"),
        ([1000] * 7 + [980], "sell_now", "falling"),
    ],
)
def test_sell_verdict_boundaries(week, action, reason) -> None:
    verdict = sell_verdict(week)
    assert (verdict.action, verdict.reason) == (action, reason)


def test_sell_verdict_needs_eight_days() -> None:
    assert sell_verdict([1000] * 7) is None
