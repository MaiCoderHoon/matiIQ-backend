import httpx
from fastapi.testclient import TestClient

from app.db import get_db
from app.main import app
from app.services import soil
from tests.conftest import FakeSupabaseClient

_REAL_READ = soil.read_soilgrids


def test_get_soil_profile_returns_profile() -> None:
    fake_db = FakeSupabaseClient(
        {
            "soil_profiles": [
                {
                    "district": "bargarh",
                    "ph": 6.6,
                    "organic_carbon_percent": 0.65,
                    "texture": "clay",
                    "nitrogen_kg_ha": 230,
                    "phosphorus_kg_ha": 17,
                    "potassium_kg_ha": 190,
                }
            ]
        }
    )
    app.dependency_overrides[get_db] = lambda: fake_db

    client = TestClient(app)
    resp = client.get("/soil/profile?district=Bargarh")
    assert resp.status_code == 200
    assert resp.json() == {
        "ph": 6.6,
        "organicCarbonPercent": 0.65,
        "texture": "clay",
        # The stored values are samples, so they are not passed on.
        "nitrogenKgHa": None,
        "phosphorusKgHa": None,
        "potassiumKgHa": None,
    }


def test_get_soil_profile_unknown_district_returns_404() -> None:
    app.dependency_overrides[get_db] = lambda: FakeSupabaseClient({"soil_profiles": []})
    client = TestClient(app)
    resp = client.get("/soil/profile?district=unknown")
    assert resp.status_code == 404


def _soilgrids(ph: int | None = 64) -> dict:
    def layer(name: str, value: int | None) -> dict:
        depths = [{"label": d, "values": {"mean": value}} for d in ("0-5cm", "5-15cm", "15-30cm")]
        return {"name": name, "unit_measure": {"d_factor": 10}, "depths": depths}

    values = {"phh2o": ph, "soc": 90, "clay": 400, "sand": 300}
    return {"properties": {"layers": [layer(n, v) for n, v in values.items()]}}


def _answer_with(monkeypatch, *answers: httpx.Response) -> list[str]:
    """Answers SoilGrids requests in turn, and lists the places asked about."""
    asked: list[str] = []
    waiting = list(answers)

    async def get(self, url, params=None):
        asked.append(f"{params['lat']},{params['lon']}")
        response = waiting.pop(0)
        response.request = httpx.Request("GET", url)
        return response

    monkeypatch.setattr(soil, "read_soilgrids", _REAL_READ)
    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    monkeypatch.setattr(soil, "_read_so_far", {})
    app.dependency_overrides[get_db] = lambda: FakeSupabaseClient({"soil_profiles": []})
    return asked


def test_any_district_is_read_from_soilgrids_once(monkeypatch) -> None:
    # The first point is a town, with no soil, so the next one is tried.
    asked = _answer_with(
        monkeypatch,
        httpx.Response(200, json=_soilgrids(None)),
        httpx.Response(200, json=_soilgrids()),
    )
    client = TestClient(app)
    for _ in range(2):
        body = client.get("/soil/profile?district=Pune&state=Maharashtra").json()
        assert (body["ph"], body["organicCarbonPercent"], body["texture"]) == (6.4, 0.9, "clay")
    assert len(asked) == 2


def test_a_busy_soilgrids_is_unavailable_and_asked_again(monkeypatch) -> None:
    asked = _answer_with(
        monkeypatch, httpx.Response(429), httpx.Response(200, json=_soilgrids())
    )
    client = TestClient(app)
    url = "/soil/profile?district=Pune&state=Maharashtra"
    assert client.get(url).status_code == 503
    assert client.get(url).status_code == 200
    assert len(asked) == 2
