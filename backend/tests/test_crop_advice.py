from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.db import get_db
from app.main import app
from app.routers import soil as soil_router
from app.services.crops import Season, advise_crops, season_on

WINTER, SUMMER = date(2026, 12, 13), date(2026, 4, 20)
SOIL = {
    "district": "bargarh",
    "ph": 6.6,
    "organic_carbon_percent": 0.65,
    "texture": "clay",
    "nitrogen_kg_ha": 230,
    "phosphorus_kg_ha": 17,
    "potassium_kg_ha": 190,
}


def _weather(high, low, rain=0.0):
    return {
        "daily": {
            "temperature_2m_max": [high] * 7,
            "temperature_2m_min": [low] * 7,
            "precipitation_sum": [rain] + [0] * 6,
        }
    }


def _crops(advice) -> list[str]:
    return [m.crop.value for m in advice.matches]


@pytest.mark.parametrize(
    ("month", "season"),
    [(1, "rabi"), (3, "rabi"), (4, "zaid"), (5, "zaid"), (6, "kharif"), (10, "kharif"), (11, "rabi")],
)
def test_seasons(month, season) -> None:
    assert season_on(date(2026, month, 1)).value == season


def test_the_best_soil_match_is_first_with_what_holds_the_others_back() -> None:
    advice = advise_crops(SOIL, today=WINTER, weather=_weather(28, 12))
    assert advice.season == Season.rabi and advice.isCurrentSeason
    assert _crops(advice) == ["wheat", "mustard", "chickpea"]
    wheat, mustard, chickpea = advice.matches
    assert (wheat.score, wheat.reason, wheat.forecastFit) == (1.0, None, "good")
    assert (mustard.reason.factor, mustard.reason.miss) == ("texture", "notSuited")
    assert (chickpea.reason.factor, chickpea.reason.miss) == ("nitrogen", "high")


def test_a_crop_the_weather_is_too_hot_for_goes_last() -> None:
    # An average of 29.5 is over wheat's limit of 27, and fine for the others.
    advice = advise_crops(SOIL, today=WINTER, weather=_weather(38, 21))
    assert _crops(advice) == ["mustard", "chickpea", "wheat"]
    assert advice.matches[-1].forecastFit == "tooHot"
    assert advice.matches[-1].score == 1.0
    cold = advise_crops(SOIL, today=WINTER, weather=_weather(8, 2))
    assert {m.crop.value: m.forecastFit for m in cold.matches} == {
        "wheat": "good", "mustard": "tooCold", "chickpea": "tooCold",
    }


def test_heavy_rain_soon_is_flagged() -> None:
    assert advise_crops(SOIL, today=WINTER, weather=_weather(28, 12, 64.5)).forecast.heavyRainSoon
    dry = advise_crops(SOIL, today=WINTER, weather=_weather(28, 12, 64.4)).forecast
    assert not dry.heavyRainSoon and dry.rainMm == 64.4


def test_this_weeks_weather_is_not_used_for_another_season() -> None:
    advice = advise_crops(SOIL, today=WINTER, season=Season.kharif, weather=_weather(8, 2))
    assert not advice.isCurrentSeason and advice.forecast is None
    assert _crops(advice) == ["paddy", "maize", "groundnut"]
    assert {m.forecastFit for m in advice.matches} == {"unknown"}


def test_soil_that_suits_nothing_gets_no_suggestion() -> None:
    advice = advise_crops({**SOIL, "ph": 3.0}, today=SUMMER)
    assert (advice.status, advice.matches) == ("noMatch", [])


def test_the_route_reads_soil_and_forecast(monkeypatch, demo_db) -> None:
    async def fake(lat, lon):
        return _weather(30, 18)

    monkeypatch.setattr(soil_router, "fetch_open_meteo", fake)
    app.dependency_overrides[get_db] = lambda: demo_db
    client = TestClient(app)
    body = client.get("/soil/advice?district= Bargarh ").json()
    assert body["isCurrentSeason"] is True
    assert body["forecast"] == {"averageCelsius": 24.0, "rainMm": 0.0, "heavyRainSoon": False}
    assert set(body["matches"][0]) == {"crop", "score", "reason", "forecastFit"}
    rabi = client.get("/soil/advice?district=bargarh&season=rabi").json()
    assert rabi["matches"][0]["crop"] == "wheat"
    missing = client.get("/soil/advice?district=atlantis")
    assert (missing.status_code, missing.json()["error"]) == (404, "notFound")


def test_the_route_works_without_the_weather(demo_db) -> None:
    app.dependency_overrides[get_db] = lambda: demo_db
    body = TestClient(app).get("/soil/advice?district=koraput&season=kharif").json()
    assert [m["crop"] for m in body["matches"]] == ["groundnut", "paddy"]
    assert body["forecast"] is None
