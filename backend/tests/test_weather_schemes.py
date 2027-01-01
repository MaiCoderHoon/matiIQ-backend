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


def test_weather_down_returns_503() -> None:
    assert TestClient(app).get("/weather").status_code == 503


def test_schemes_carry_the_rules_the_app_filters_with(demo_db) -> None:
    app.dependency_overrides[get_db] = lambda: demo_db
    by_code = {s["code"]: s for s in TestClient(app).get("/schemes").json()}
    assert set(by_code) == {"pmKisan", "pmfby", "kcc", "soilHealthCard", "kalia", "oilseedsMission"}
    assert (by_code["kalia"]["state"], by_code["kalia"]["maxLandHectares"]) == ("odisha", 2)
    assert by_code["oilseedsMission"]["crops"] == ["groundnut", "mustard"]
    assert (by_code["pmKisan"]["state"], by_code["pmKisan"]["crops"]) == ("all", [])


def test_a_state_cannot_change_the_database_filter(demo_db) -> None:
    app.dependency_overrides[get_db] = lambda: demo_db
    resp = TestClient(app).get("/schemes", params={"state": "odisha),or(id.neq.0"})
    assert resp.status_code == 422


def test_weather_by_district_names_the_place(monkeypatch) -> None:
    asked = []

    async def fake(lat, lon):
        asked.append((lat, lon))
        return {"current": {"temperature_2m": 21.0, "weather_code": 0}, "daily": {}}

    monkeypatch.setattr(weather_router, "fetch_open_meteo", fake)
    client = TestClient(app)
    assert client.get("/weather?district=Koraput").json()["names"]["hindi"] == "कोरापुट"
    assert client.get("/weather").json()["names"]["english"] == "Bargarh"
    assert client.get("/weather?lat=1&lon=2").json()["names"] is None
    assert asked == [(18.8135, 82.7123), (21.3347, 83.6194), (1.0, 2.0)]
    assert client.get("/weather?lat=1").status_code == 422


def test_schemes_carry_their_words_in_every_language(demo_db) -> None:
    app.dependency_overrides[get_db] = lambda: demo_db
    for scheme in TestClient(app).get("/schemes").json():
        assert set(scheme["texts"]) == {"en", "hi", "bn", "mr", "or", "te"}
        assert scheme["name"] == scheme["texts"]["en"]["name"]
        assert scheme["checked"]


def test_an_old_database_row_cannot_show_a_replaced_scheme() -> None:
    old = {
        "id": "s-1",
        "code": "kalia",
        "name": "KALIA (Odisha)",
        "description": "Old",
        "benefit": "Old",
        "eligibility": "Old",
        "state": "odisha",
        "url": "https://kalia.odisha.gov.in",
    }
    app.dependency_overrides[get_db] = lambda: FakeSupabaseClient({"schemes": [old]})
    [scheme] = TestClient(app).get("/schemes").json()
    assert scheme["name"] == "CM-KISAN (Odisha)"
    assert scheme["url"] == "https://cmkisan.odisha.gov.in"
