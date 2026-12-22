from fastapi.testclient import TestClient

from app.db import get_db
from app.main import app
from app.services.live_prices import to_live_rows
from tests.conftest import FakeSupabaseClient

RECORD = {
    "state": "Odisha", "district": "Bargarh", "market": "Bargarh APMC", "commodity": "Rice",
    "variety": "Common", "grade": "FAQ", "arrival_date": "22/12/2026",
    "min_price": "3000", "max_price": "3400", "modal_price": "3200",
}


def _row(**changes):
    return {
        "state": "Odisha", "district": "Bargarh", "market": "Bargarh APMC", "commodity": "Rice",
        "variety": "Common", "arrival_date": "2026-12-22",
        "min_price": 3000, "max_price": 3400, "modal_price": 3200, **changes,
    }


def _get(rows, query=""):
    app.dependency_overrides[get_db] = lambda: FakeSupabaseClient({"live_prices": rows})
    return TestClient(app).get(f"/mandis/live{query}")


def test_a_record_becomes_a_stored_line() -> None:
    assert to_live_rows([RECORD], "odisha") == [_row()]


def test_capitalised_columns_work_and_an_unreported_price_is_null() -> None:
    record = {k.title(): v for k, v in RECORD.items()}
    record["Min_Price"] = "NA"
    assert to_live_rows([record], "Odisha") == [_row(min_price=None)]


def test_the_same_line_twice_is_kept_once() -> None:
    assert len(to_live_rows([RECORD, RECORD], "Odisha")) == 1


def test_other_states_and_unreadable_lines_are_skipped() -> None:
    bad = [{**RECORD, "state": "Bihar"}, {**RECORD, "arrival_date": "soon"}, {**RECORD, "market": ""}]
    assert to_live_rows(bad, "Odisha") == []


def test_prices_are_read_with_the_app_field_names() -> None:
    resp = _get([_row()], "?state=odisha&commodity=rice")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert body["prices"][0] == {
        "state": "Odisha", "district": "Bargarh", "market": "Bargarh APMC",
        "commodity": "Rice", "variety": "Common", "arrivalDate": "22/12/2026",
        "minPrice": 3000, "maxPrice": 3400, "modalPrice": 3200,
    }


def test_filters_and_limit_apply_and_newest_comes_first() -> None:
    rows = [
        _row(arrival_date="2026-12-20"),
        _row(commodity="Maize"),
        _row(arrival_date="2026-12-22", market="Attabira APMC"),
    ]
    body = _get(rows, "?commodity=Rice").json()
    assert [p["arrivalDate"] for p in body["prices"]] == ["22/12/2026", "20/12/2026"]
    assert len(_get(rows, "?limit=1").json()["prices"]) == 1
    assert _get(rows, "?market=attabira*").json()["total"] == 1


def test_nothing_stored_is_an_empty_list_not_an_error() -> None:
    resp = _get([])
    assert resp.status_code == 200
    assert resp.json() == {"prices": [], "total": 0}
