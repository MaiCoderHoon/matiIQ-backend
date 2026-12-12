from fastapi.testclient import TestClient

from app.db import get_db
from app.main import app
from tests.conftest import FakeSupabaseClient


def _seed_db() -> FakeSupabaseClient:
    return FakeSupabaseClient(
        {
            "pools": [
                {
                    "id": "pool-1",
                    "crop": "paddy",
                    "quantity_kg": 9800,
                    "target_kg": 10000,
                    "status": "open",
                    "created_at": "2026-12-10T00:00:00Z",
                },
                {
                    "id": "pool-full",
                    "crop": "maize",
                    "quantity_kg": 5000,
                    "target_kg": 5000,
                    "status": "full",
                    "created_at": "2026-12-09T00:00:00Z",
                },
            ],
            "pool_members": [
                {"id": "m-1", "pool_id": "pool-1", "user_id": "user-a", "quantity_kg": 9800},
                {"id": "m-2", "pool_id": "pool-full", "user_id": "user-b", "quantity_kg": 5000},
            ],
        }
    )


def test_list_pools() -> None:
    app.dependency_overrides[get_db] = _seed_db
    client = TestClient(app)
    resp = client.get("/pools")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 2
    assert data[0]["id"] == "pool-1"
    assert data[0]["members"][0]["quantityKg"] == 9800


def test_join_pool_caps_to_remaining_and_detects_already_joined() -> None:
    fake_db = _seed_db()
    app.dependency_overrides[get_db] = lambda: fake_db
    client = TestClient(app)

    resp = client.post("/pools/pool-1/join", json={"quantityKg": 500})
    assert resp.status_code == 200
    body = resp.json()
    you = [m for m in body["members"] if m["isYou"]]
    assert len(you) == 1
    assert you[0]["quantityKg"] == 200

    # Joining again fails with alreadyJoined.
    again = client.post("/pools/pool-1/join", json={"quantityKg": 100})
    assert again.status_code == 409
    assert again.json()["failure"] == "alreadyJoined"


def test_join_pool_failure_cases() -> None:
    fake_db = _seed_db()
    app.dependency_overrides[get_db] = lambda: fake_db
    client = TestClient(app)

    not_found = client.post("/pools/missing/join", json={"quantityKg": 100})
    assert not_found.status_code == 404
    assert not_found.json()["failure"] == "notFound"

    invalid = client.post("/pools/pool-1/join", json={"quantityKg": 0})
    assert invalid.status_code == 400
    assert invalid.json()["failure"] == "invalidQuantity"

    full = client.post("/pools/pool-full/join", json={"quantityKg": 100})
    assert full.status_code == 409
    assert full.json()["failure"] == "full"


def test_create_pool_and_invalid_quantity() -> None:
    fake_db = _seed_db()
    app.dependency_overrides[get_db] = lambda: fake_db
    client = TestClient(app)

    bad = client.post("/pools", json={"crop": "wheat", "quantityKg": -5})
    assert bad.status_code == 400
    assert bad.json()["failure"] == "invalidQuantity"

    created = client.post("/pools", json={"crop": "wheat", "quantityKg": 600})
    assert created.status_code == 201
    body = created.json()
    assert body["crop"] == "wheat"
    assert body["targetKg"] == 10000
    assert body["members"][0]["quantityKg"] == 600
    assert body["members"][0]["isYou"] is True
