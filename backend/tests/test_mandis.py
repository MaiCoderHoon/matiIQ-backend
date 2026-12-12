from fastapi.testclient import TestClient

from app.db import get_db
from app.main import app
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
