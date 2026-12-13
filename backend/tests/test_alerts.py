from datetime import date, timedelta

from fastapi.testclient import TestClient

from app.db import get_optional_db
from app.main import app
from app.routers import alerts as alerts_router
from app.routers import weather as weather_router
from app.services.alerts import weather_alerts


def _client(monkeypatch, db, daily) -> TestClient:
    async def fake(lat, lon):
        if daily is None:
            raise RuntimeError("weather is down")
        return {"daily": daily}

    monkeypatch.setattr(alerts_router, "fetch_open_meteo", fake)
    app.dependency_overrides[get_optional_db] = lambda: db
    return TestClient(app)


def test_rain_and_moving_prices_become_alerts(monkeypatch, demo_db) -> None:
    daily = {"precipitation_sum": [0, 70.5, 20], "temperature_2m_max": [30, 31, 29]}
    alerts = _client(monkeypatch, demo_db, daily).get("/alerts").json()
    # Paddy is steady, which is not news.
    assert [a["titles"]["english"] for a in alerts] == [
        "Heavy rain likely tomorrow",
        "Wheat price is rising",
        "Maize price is falling",
    ]
    assert alerts[0]["titles"]["hindi"] == "कल भारी बारिश की संभावना"
    assert "70.5 mm" in alerts[0]["bodies"]["english"]
    assert "₹2,450" in alerts[1]["bodies"]["hindi"]


def test_rain_and_heat_limits() -> None:
    assert weather_alerts({"precipitation_sum": [15.5], "temperature_2m_max": [39.9]}) == []
    both = weather_alerts({"precipitation_sum": [15.6], "temperature_2m_max": [40]})
    assert [a.titles["english"] for a in both] == ["Rain likely today", "Very hot afternoons ahead"]
    assert weather_alerts({"precipitation_sum": [None, None], "temperature_2m_max": [None]}) == []


def test_old_prices_say_how_old_they_are(monkeypatch, demo_db) -> None:
    for row in demo_db.tables["crop_prices"]:
        row["date"] = (date.fromisoformat(row["date"]) - timedelta(days=2)).isoformat()
    alerts = _client(monkeypatch, demo_db, {}).get("/alerts").json()
    assert {a["hoursAgo"] for a in alerts} == {48}


def test_one_source_down_still_gives_the_other(monkeypatch, demo_db) -> None:
    assert {a["kind"] for a in _client(monkeypatch, demo_db, None).get("/alerts").json()} == {"price"}
    assert _client(monkeypatch, None, {"precipitation_sum": [20]}).get("/alerts").json()[0]["kind"] == "weather"
    assert _client(monkeypatch, None, None).get("/alerts").status_code == 503


def test_weather_alerts_route(monkeypatch) -> None:
    places = []

    async def fake(lat, lon):
        places.append(round(lat))
        return {"daily": {"precipitation_sum": [0, 70.5], "temperature_2m_max": [41, 30]}}

    monkeypatch.setattr(weather_router, "fetch_open_meteo", fake)
    alerts = TestClient(app).get("/weather/alerts?district=koraput").json()
    assert places == [19]
    assert [a["titles"]["english"] for a in alerts] == [
        "Heavy rain likely tomorrow",
        "Very hot afternoons ahead",
    ]
    assert {a["kind"] for a in alerts} == {"weather"}
