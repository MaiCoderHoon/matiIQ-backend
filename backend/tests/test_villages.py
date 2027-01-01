import asyncio

import httpx
from fastapi.testclient import TestClient

from app.db import get_db
from app.districts import find_district
from app.errors import DatabaseError
from app.main import app
from scripts import load_villages
from scripts.load_villages import fetch_all, place_districts, to_village_rows
from tests.conftest import FakeSupabaseClient


def _village(code: int, name: str, district: str = "bargarh", block: str = "Bheden") -> dict:
    return {"code": code, "name": name, "block": block, "district": district}


def _client(db: FakeSupabaseClient) -> TestClient:
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app)


def test_lists_only_the_districts_villages() -> None:
    db = FakeSupabaseClient(
        {
            "villages": [
                _village(2, "Remunda"),
                _village(1, "Attabira", block="Attabira"),
                _village(3, "Loni", "pune, maharashtra", "Haveli"),
            ]
        }
    )
    client = _client(db)
    bargarh = client.get("/villages", params={"state": "Odisha", "district": "Bargarh"})
    assert [v["name"] for v in bargarh.json()] == ["Attabira", "Remunda"]
    assert bargarh.json()[0] == {"code": 1, "name": "Attabira", "block": "Attabira"}
    pune = client.get("/villages", params={"state": "Maharashtra", "district": "Pune"})
    assert [v["name"] for v in pune.json()] == ["Loni"]
    nowhere = client.get("/villages", params={"state": "Odisha", "district": "Atlantis"})
    assert nowhere.json() == []


def test_lists_more_villages_than_one_database_page() -> None:
    db = FakeSupabaseClient({"villages": [_village(n, f"V{n:04}") for n in range(2500)]})
    found = _client(db).get("/villages", params={"state": "Odisha", "district": "Bargarh"})
    assert len({v["code"] for v in found.json()}) == 2500


def test_a_new_pool_takes_the_directory_name_over_the_typed_one() -> None:
    client = _client(FakeSupabaseClient({"villages": [_village(7, "Remunda")]}))
    made = client.post(
        "/pools",
        json={"crop": "paddy", "quantityKg": 100, "villageCode": 7, "villageName": "Other"},
    ).json()
    assert made["villageNames"] == {"english": "Remunda"}
    assert made["villageUnverified"] is False


def test_a_typed_or_unknown_village_is_marked_on_the_pool() -> None:
    client = _client(FakeSupabaseClient({"villages": []}))
    for extra in ({}, {"villageCode": 99}):
        made = client.post(
            "/pools",
            json={"crop": "paddy", "quantityKg": 100, "villageName": "  My   Place ", **extra},
        ).json()
        assert made["villageNames"] == {"english": "My Place"}
        assert made["villageUnverified"] is True
    assert all(p["villageUnverified"] for p in client.get("/pools").json())


def test_a_pool_without_a_village_names_no_real_one() -> None:
    client = _client(FakeSupabaseClient({}))
    made = client.post("/pools", json={"crop": "paddy", "quantityKg": 100}).json()
    assert made["villageNames"]["english"] == "Unnamed village"
    assert made["villageUnverified"] is False


def test_a_pool_can_start_before_the_villages_are_loaded() -> None:
    class NoTable(FakeSupabaseClient):
        async def select(self, table, params=None):
            if table == "villages":
                raise DatabaseError("relation does not exist", code="42P01")
            return await super().select(table, params)

    made = _client(NoTable({})).post(
        "/pools",
        json={"crop": "paddy", "quantityKg": 100, "villageCode": 7, "villageName": "Remunda"},
    )
    assert made.status_code == 201
    assert made.json()["villageUnverified"] is True


def _district(code: int, name: str, state: str = "Odisha") -> dict:
    return {"district_code": code, "district_name_english": name, "state_name_english": state}


def test_a_near_name_never_takes_another_districts_place() -> None:
    places, left_out = place_districts(
        [
            _district(1, "Bargarhh"),  # close to Bargarh, which is there itself
            _district(2, "Bargarh"),
            _district(3, "Sambalpurr"),  # close, and nobody else is Sambalpur
            _district(4, "Keonjhar"),  # a known other name
            _district(5, "Atlantis"),
            _district(6, "Baleshwar"),
            _district(7, "North East", "Delhi"),
            _district(8, "South", "Delhi"),
        ]
    )
    assert {code: p.id for code, p in places.items()} == {
        "2": "bargarh",
        "3": "sambalpur",
        "4": "kendujhar",
        "6": "balasore",
        "7": "delhi, delhi",
        "8": "delhi, delhi",
    }
    assert left_out == ["Bargarhh, Odisha", "Atlantis, Odisha"]


def test_village_rows_are_cleaned_and_unique() -> None:
    record = {
        "villagecode": 380893,
        "villagenameenglish": " Attabira ",
        "subdistrictnameenglish": "Burdenp.S.",
    }
    rows = to_village_rows(
        [record, record, {**record, "villagecode": 5, "villagenameenglish": ""}, {}],
        find_district("Bargarh"),
    )
    assert rows == [_village(380893, "Attabira", block="Burden")]


def test_reads_every_page_even_when_the_portal_sends_fewer(monkeypatch) -> None:
    monkeypatch.setattr(load_villages.asyncio, "sleep", lambda _s: _nothing())
    calls = []

    def answer(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params["offset"])
        calls.append(offset)
        if len(calls) == 2:
            return httpx.Response(429)
        codes = range(offset, min(offset + 10, 25))
        return httpx.Response(200, json={"total": 25, "records": [{"villageCode": c} for c in codes]})

    async def run() -> list[dict]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            return await fetch_all(client, "key", "https://example.test/x")

    assert [r["villagecode"] for r in asyncio.run(run())] == list(range(25))
    assert calls == [0, 10, 10, 20]


async def _nothing() -> None:
    return None
