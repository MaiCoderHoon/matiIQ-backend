from fastapi.testclient import TestClient

from app.district_data import crop_windows, kvk_for
from app.districts import all_districts, find_district
from app.main import app


def _calendar(query: str) -> dict:
    resp = TestClient(app).get(f"/calendar{query}")
    assert resp.status_code == 200
    return resp.json()


def _months(body: dict, crop: str) -> dict:
    return {
        w["task"]: (w["startMonth"], w["endMonth"]) for w in body["windows"] if w["crop"] == crop
    }


def test_the_calendar_is_the_districts_own() -> None:
    body = _calendar("?district=Bargarh&state=Odisha")
    assert body["level"] == "district"
    assert _months(body, "paddy") == {"sow": (5, 6), "care": (7, 8), "harvest": (9, 10)}
    assert body["source"].startswith("https://pmfby.gov.in/")
    # Nothing given counts as Bargarh, as everywhere.
    assert _calendar("")["windows"] == body["windows"]


def test_a_district_the_table_lacks_gets_its_states_months() -> None:
    body = _calendar("?district=Nowhere&state=Odisha")
    assert body["level"] == "state" and body["windows"]


def test_a_state_outside_the_table_has_no_made_up_months() -> None:
    body = _calendar("?district=Ludhiana&state=Punjab")
    assert (body["level"], body["windows"]) == (None, [])


def test_every_listed_month_is_a_month() -> None:
    for place in all_districts():
        for window in crop_windows(place)[1]:
            assert 1 <= window["startMonth"] <= 12 and 1 <= window["endMonth"] <= 12


def test_most_districts_have_their_own_kvk() -> None:
    assert kvk_for(find_district("Bargarh", "Odisha")) == {
        "name": "KVK Baragarh",
        "phone": "9437414979",
    }
    assert kvk_for(find_district("Pune", "Maharashtra"))["phone"]
    assert kvk_for(find_district("Nowhere", "Odisha")) is None
    found = sum(1 for d in all_districts() if kvk_for(d))
    assert found > 600
