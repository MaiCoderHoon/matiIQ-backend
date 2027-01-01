from fastapi.testclient import TestClient

from app.db import get_db
from app.districts import all_districts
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


def _codes(query: str = "") -> set[str]:
    resp = TestClient(app).get(f"/schemes{query}")
    assert resp.status_code == 200
    return {s["code"] for s in resp.json()}


NATIONAL = {"pmKisan", "pmfby", "kcc", "soilHealthCard", "oilseedsMission"}


def test_list_schemes_filters_by_state() -> None:
    assert _codes("?state=odisha") == NATIONAL | {"kalia"}
    assert _codes("?state=West%20Bengal") == NATIONAL | {"krishakBandhu"}
    assert _codes("?state=goa") == NATIONAL
    assert _codes() > NATIONAL | {"kalia", "krishakBandhu"}


def test_every_scheme_belongs_to_a_real_state() -> None:
    known = {d.state.lower() for d in all_districts()} | {"all"}
    for scheme in TestClient(app).get("/schemes").json():
        assert scheme["state"] in known, scheme["code"]


def test_weather_down_returns_503() -> None:
    assert TestClient(app).get("/weather").status_code == 503


def test_schemes_carry_the_rules_the_app_filters_with() -> None:
    by_code = {s["code"]: s for s in TestClient(app).get("/schemes").json()}
    assert (by_code["kalia"]["state"], by_code["kalia"]["maxLandHectares"]) == ("odisha", 2)
    assert by_code["oilseedsMission"]["crops"] == ["groundnut", "mustard"]
    assert (by_code["pmKisan"]["state"], by_code["pmKisan"]["crops"]) == ("all", [])


def test_a_state_must_be_a_name() -> None:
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


def test_schemes_carry_their_words_in_every_language() -> None:
    for scheme in TestClient(app).get("/schemes").json():
        assert set(scheme["texts"]) == {"en", "hi", "bn", "mr", "or", "te"}, scheme["code"]
        assert all(all(text.values()) for text in scheme["texts"].values())
        assert scheme["name"] == scheme["texts"]["en"]["name"]
        assert scheme["documents"] and scheme["checked"]
