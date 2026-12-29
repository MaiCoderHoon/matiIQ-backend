import asyncio

from app.services import weather


def _step(time, temp, rain, hours=1, symbol="rain"):
    return {
        "time": time,
        "data": {
            "instant": {"details": {"air_temperature": temp, "wind_speed": 2.0}},
            f"next_{hours}_hours": {
                "summary": {"symbol_code": symbol},
                "details": {"precipitation_amount": rain},
            },
        },
    }


BODY = {
    "properties": {
        "timeseries": [
            _step("2026-12-29T10:00:00Z", 24.0, 1.0, symbol="partlycloudy_day"),
            _step("2026-12-29T19:00:00Z", 15.0, 2.0, hours=6),
            # Inside the six hours already counted.
            _step("2026-12-29T20:00:00Z", 14.0, 5.0),
        ]
    }
}


def test_met_answer_takes_open_meteos_shape():
    data = weather.from_met(BODY, 21.33, 83.62)
    assert data["current"]["weather_code"] == 2
    assert data["current"]["wind_speed_10m"] == 7.2
    assert data["daily"]["time"] == ["2026-12-29", "2026-12-30"]
    assert data["daily"]["temperature_2m_min"] == [24.0, 14.0]
    assert data["daily"]["precipitation_sum"] == [1.0, 2.0]


def test_met_is_asked_when_open_meteo_refuses(monkeypatch):
    async def refuse(lat, lon):
        raise RuntimeError("429")

    async def met(lat, lon):
        return weather.from_met(BODY, lat, lon)

    monkeypatch.setattr(weather, "_open_meteo", refuse)
    monkeypatch.setattr(weather, "_met_norway", met)
    monkeypatch.setattr(weather, "_cache", {})
    data = asyncio.run(weather.fetch_open_meteo(1.0, 2.0))
    assert data["current"]["temperature_2m"] == 24.0
