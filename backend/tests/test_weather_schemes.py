from fastapi.testclient import TestClient

from app.db import get_db
from app.main import app
from app.routers import weather as weather_router
from tests.conftest import FakeSupabaseClient


def test_get_weather_from_open_meteo(monkeypatch) -> None:
    async def fake_fetch(lat: float, lon: float):
        return {
            "latitude": lat,
            "longitude": lon,
            "timezone": "Asia/Kolkata",
            "current": {"temperature_2m": 29.4, "precipitation": 0.0},
            "daily": {"temperature_2m_max": [31.0], "temperature_2m_min": [18.5]},
        }

    monkeypatch.setattr(weather_router, "fetch_open_meteo", fake_fetch)

    client = TestClient(app)
    resp = client.get("/weather?lat=21.33&lon=83.62")
    assert resp.status_code == 200
    body = resp.json()
    assert body["timezone"] == "Asia/Kolkata"
    assert body["current"]["temperature_2m"] == 29.4


def test_list_schemes_filters_by_state() -> None:
    fake_db = FakeSupabaseClient(
        {
            "schemes": [
                {
                    "id": "s-1",
                    "name": "KALIA",
                    "description": "Farmer assistance",
                    "benefit": "Rs 4000 per year",
                    "eligibility": "Small farmers",
                    "state": "odisha",
                    "url": "https://kalia.odisha.gov.in",
                },
                {
                    "id": "s-2",
                    "name": "PM-KISAN",
                    "description": "Income support",
                    "benefit": "Rs 6000 per year",
                    "eligibility": "All landholding farmers",
                    "state": "all",
                    "url": "https://pmkisan.gov.in",
                },
                {
                    "id": "s-3",
                    "name": "Other State Scheme",
                    "description": "Regional",
                    "benefit": "Subsidy",
                    "eligibility": "State residents",
                    "state": "punjab",
                    "url": None,
                },
            ]
        }
    )
    app.dependency_overrides[get_db] = lambda: fake_db

    client = TestClient(app)
    resp = client.get("/schemes?state=odisha")
    assert resp.status_code == 200
    names = [item["name"] for item in resp.json()]
    assert names == ["KALIA", "PM-KISAN"]
