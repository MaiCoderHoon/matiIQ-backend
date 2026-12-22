import pytest
from fastapi.testclient import TestClient

from app.db import get_db
from app.errors import DatabaseError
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
    assert again.json()["error"] == "alreadyJoined"


def test_join_pool_failure_cases() -> None:
    fake_db = _seed_db()
    app.dependency_overrides[get_db] = lambda: fake_db
    client = TestClient(app)

    not_found = client.post("/pools/missing/join", json={"quantityKg": 100})
    assert not_found.status_code == 404
    assert not_found.json()["error"] == "notFound"

    invalid = client.post("/pools/pool-1/join", json={"quantityKg": 0})
    assert invalid.status_code == 400
    assert invalid.json()["error"] == "invalidQuantity"

    full = client.post("/pools/pool-full/join", json={"quantityKg": 100})
    assert full.status_code == 409
    assert full.json()["error"] == "full"


def test_create_pool_and_invalid_quantity() -> None:
    fake_db = _seed_db()
    app.dependency_overrides[get_db] = lambda: fake_db
    client = TestClient(app)

    bad = client.post("/pools", json={"crop": "wheat", "quantityKg": -5})
    assert bad.status_code == 400
    assert bad.json()["error"] == "invalidQuantity"

    created = client.post("/pools", json={"crop": "wheat", "quantityKg": 600})
    assert created.status_code == 201
    body = created.json()
    assert body["crop"] == "wheat"
    assert body["targetKg"] == 10000
    assert body["members"][0]["quantityKg"] == 600
    assert body["members"][0]["isYou"] is True


ME = "11111111-1111-4111-8111-111111111111"
NEIGHBOUR = "22222222-2222-4222-8222-222222222222"


def _client(db) -> TestClient:
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app)


def test_a_farmer_the_database_has_never_seen_can_join_and_create(demo_db) -> None:
    client = _client(demo_db)
    pool = next(p for p in client.get("/pools").json() if p["villageNames"]["english"] == "Bheden")

    joined = client.post(f"/pools/{pool['id']}/join", json={"quantityKg": 200}, headers={"X-User-Id": ME})
    assert joined.status_code == 200
    created = client.post("/pools", json={"crop": "maize", "quantityKg": 200}, headers={"X-User-Id": ME})
    assert created.status_code == 201
    assert [u["id"] for u in demo_db.tables["users"]].count(ME) == 1


def test_two_phones_are_two_farmers(demo_db) -> None:
    client = _client(demo_db)
    pool_id = next(p["id"] for p in client.get("/pools").json() if p["villageNames"]["english"] == "Bheden")
    for farmer in (ME, NEIGHBOUR):
        resp = client.post(f"/pools/{pool_id}/join", json={"quantityKg": 100}, headers={"X-User-Id": farmer})
        assert resp.status_code == 200
        assert len([m for m in resp.json()["members"] if m["isYou"]]) == 1


def test_user_ids_are_not_shown_to_others(demo_db) -> None:
    client = _client(demo_db)
    client.post("/pools", json={"crop": "wheat", "quantityKg": 200}, headers={"X-User-Id": ME})
    assert ME not in client.get("/pools").text


def test_a_user_id_must_be_a_uuid(demo_db) -> None:
    resp = _client(demo_db).get("/pools", headers={"X-User-Id": "ramesh"})
    assert resp.status_code == 422


def test_pools_match_the_app_model(demo_db) -> None:
    pools = _client(demo_db).get("/pools").json()
    sohela = next(p for p in pools if p["villageNames"]["english"] == "Sohela")
    assert sohela["villageNames"]["hindi"] == "सोहेला"
    assert (sohela["targetKg"], sohela["offerPaisePerKg"], sohela["mandiPaisePerKg"]) == (8000, 1900, 1820)
    assert (sohela["buyerCount"], sohela["distanceKm"]) == (2, 12)
    assert sohela["members"][0]["names"]["english"] == "Pramod Behera"
    assert next(p for p in pools if p["crop"] == "wheat")["offerPaisePerKg"] is None
    assert (sohela["truckCostRupees"], sohela["soloRupeesPerQuintal"]) == (3600, 85)


def test_every_demo_pool_has_its_truck_costs(demo_db) -> None:
    pools = _client(demo_db).get("/pools").json()
    costs = {p["villageNames"]["english"]: (p["truckCostRupees"], p["soloRupeesPerQuintal"]) for p in pools}
    assert costs == {
        "Bheden": (4500, 90),
        "Sohela": (3600, 85),
        "Bijepur": (2400, 80),
        "Attabira": (3800, 80),
        "Bhatli": (2600, 70),
    }


def test_a_pool_without_costs_leaves_them_out(demo_db) -> None:
    # The app then hides the transport card. 0 is no cost the app can use.
    pool = demo_db.tables["pools"][0]
    pool["truck_cost_rupees"], pool["solo_rupees_per_quintal"] = None, 0
    body = next(p for p in _client(demo_db).get("/pools").json() if p["id"] == pool["id"])
    assert (body["truckCostRupees"], body["soloRupeesPerQuintal"]) == (None, None)


def test_a_new_pool_gets_the_bheden_truck_costs(demo_db) -> None:
    resp = _client(demo_db).post("/pools", json={"crop": "wheat", "quantityKg": 700})
    assert resp.status_code == 201
    assert (resp.json()["truckCostRupees"], resp.json()["soloRupeesPerQuintal"]) == (4500, 90)
    joined = _client(demo_db).post(
        f"/pools/{resp.json()['id']}/join",
        json={"quantityKg": 300},
        headers={"X-User-Id": "22222222-2222-4222-8222-222222222222"},
    )
    assert joined.json()["truckCostRupees"] == 4500


def test_a_pool_is_made_on_a_database_without_the_cost_columns(demo_db, monkeypatch) -> None:
    insert = demo_db.insert

    async def old_schema(table, payload):
        if table == "pools" and "truck_cost_rupees" in payload:
            raise DatabaseError("Could not find the 'truck_cost_rupees' column", code="PGRST204")
        return await insert(table, payload)

    monkeypatch.setattr(demo_db, "insert", old_schema)
    resp = _client(demo_db).post("/pools", json={"crop": "paddy", "quantityKg": 500})
    assert resp.status_code == 201
    assert resp.json()["truckCostRupees"] is None


def test_empty_lists_are_answers_not_errors(demo_db) -> None:
    # The app keeps the last good list; "no data yet" must not look like a failure.
    demo_db.tables["pool_members"].clear()
    demo_db.tables["pools"].clear()
    demo_db.tables["schemes"].clear()
    client = _client(demo_db)
    assert (client.get("/pools").status_code, client.get("/pools").json()) == (200, [])
    assert (client.get("/schemes").status_code, client.get("/schemes").json()) == (200, [])


@pytest.mark.parametrize(("code", "failure"), [("23505", "alreadyJoined"), ("PFULL", "full")])
def test_a_join_that_loses_a_race_is_refused_cleanly(demo_db, monkeypatch, code, failure) -> None:
    client = _client(demo_db)
    pool_id = next(p["id"] for p in client.get("/pools").json() if p["villageNames"]["english"] == "Bheden")

    async def lose(table, payload):
        raise DatabaseError("lost the race", code=code)

    monkeypatch.setattr(demo_db, "insert", lose)
    demo_db.tables["users"].append({"id": ME})
    resp = client.post(f"/pools/{pool_id}/join", json={"quantityKg": 10}, headers={"X-User-Id": ME})
    assert resp.status_code == 409
    assert resp.json()["error"] == failure


def test_a_pool_id_the_database_cannot_read_is_not_found(demo_db, monkeypatch) -> None:
    async def invalid(table, params=None):
        raise DatabaseError("invalid input syntax for type uuid", code="22P02")

    monkeypatch.setattr(demo_db, "select", invalid)
    resp = _client(demo_db).post("/pools/nope/join", json={"quantityKg": 10})
    assert resp.status_code == 404
    assert resp.json()["error"] == "notFound"
