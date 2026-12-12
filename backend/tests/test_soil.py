from fastapi.testclient import TestClient

from app.db import get_db
from app.main import app
from tests.conftest import FakeSupabaseClient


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
        "nitrogenKgHa": 230.0,
        "phosphorusKgHa": 17.0,
        "potassiumKgHa": 190.0,
    }


def test_get_soil_profile_unknown_district_returns_404() -> None:
    app.dependency_overrides[get_db] = lambda: FakeSupabaseClient({"soil_profiles": []})
    client = TestClient(app)
    resp = client.get("/soil/profile?district=unknown")
    assert resp.status_code == 404
