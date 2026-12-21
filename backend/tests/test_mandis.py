import pytest
from fastapi.testclient import TestClient

from app.db import get_db
from app.main import app
from app.errors import DatabaseError
from app.services.market import (
    Mandi,
    MandiQuote,
    forecast_from_history,
    rank_by_net_price,
    round_half_up,
    sell_verdict,
)
from tests.conftest import FakeSupabaseClient


def test_get_mandi_prices_returns_crop_market_shape() -> None:
    fake_db = FakeSupabaseClient(
        {
            "mandis": [
                {"id": "bargarh", "name": "Bargarh", "district": "Bargarh", "distance_km": 42, "transport_cost_per_km": 1.0},
                {"id": "attabira", "name": "Attabira", "district": "Bargarh", "distance_km": 18, "transport_cost_per_km": 1.0},
            ],
            "crop_prices": [
                {"crop": "paddy", "mandi": "Bargarh", "district": "Bargarh", "price_per_quintal": 2080, "date": "2026-12-01"},
                {"crop": "paddy", "mandi": "Bargarh", "district": "Bargarh", "price_per_quintal": 2090, "date": "2026-12-02"},
                {"crop": "paddy", "mandi": "Attabira", "district": "Bargarh", "price_per_quintal": 2055, "date": "2026-12-02"},
            ],
        }
    )
    app.dependency_overrides[get_db] = lambda: fake_db

    client = TestClient(app)
    resp = client.get("/mandis/prices?crop=paddy")
    assert resp.status_code == 200
    body = resp.json()
    assert body["crop"] == "paddy"
    assert body["referenceMandi"]["id"] == "bargarh"
    assert body["history"] == [2080, 2090]
    assert len(body["quotes"]) == 2
    # Two days of prices are too few for a forecast, and paddy has no MSP here.
    assert body["forecast"] is None
    assert body["procurement"] is None
    # A database without the new columns still answers, with the app's defaults.
    assert {k: body["referenceMandi"][k] for k in ("kind", "storageCostPerQuintal", "feePercent")} == {
        "kind": "market",
        "storageCostPerQuintal": 0,
        "feePercent": 0,
    }


def test_get_mandi_prices_missing_crop_returns_404() -> None:
    app.dependency_overrides[get_db] = lambda: FakeSupabaseClient({"crop_prices": [], "mandis": []})
    client = TestClient(app)
    resp = client.get("/mandis/prices?crop=wheat")
    assert resp.status_code == 404


def test_get_mandi_prices_invalid_crop_returns_422() -> None:
    app.dependency_overrides[get_db] = lambda: FakeSupabaseClient()
    client = TestClient(app)
    resp = client.get("/mandis/prices?crop=cotton")
    assert resp.status_code == 422


def test_demo_prices_match_the_app_model(demo_db) -> None:
    app.dependency_overrides[get_db] = lambda: demo_db
    body = TestClient(app).get("/mandis/prices?crop=paddy").json()
    assert len(body["history"]) == 31
    assert body["history"][-1] == 2090
    quote = next(q for q in body["quotes"] if q["mandi"]["names"]["english"] == "Jharsuguda")
    assert quote["price"] == 2100
    assert quote["mandi"]["names"]["hindi"] == "झारसुगुड़ा"
    assert (quote["mandi"]["distanceKm"], quote["mandi"]["transportCostPerKm"]) == (96, 1.5)


def test_mandis_without_a_distance_or_a_recent_price_are_not_ranked(demo_db) -> None:
    demo_db.tables["mandis"][0]["distance_km"] = None  # Attabira
    for row in demo_db.tables["crop_prices"]:
        if row["mandi"] == "Sambalpur":
            row["date"] = "2020-01-01"
    app.dependency_overrides[get_db] = lambda: demo_db
    quotes = TestClient(app).get("/mandis/prices?crop=paddy").json()["quotes"]
    assert {q["mandi"]["names"]["english"] for q in quotes} == {"Bargarh", "Padampur", "Jharsuguda"}


@pytest.mark.parametrize(
    ("week", "action", "reason"),
    [
        ([1000] * 7 + [1020], "hold", "rising"),
        ([1000] * 7 + [1019], "sell_now", "steady"),
        ([1000] * 7 + [981], "sell_now", "steady"),
        ([1000] * 7 + [980], "sell_now", "falling"),
    ],
)
def test_sell_verdict_boundaries(week, action, reason) -> None:
    verdict = sell_verdict(week)
    assert (verdict.action, verdict.reason) == (action, reason)


def test_sell_verdict_needs_eight_days() -> None:
    assert sell_verdict([1000] * 7) is None


# Take-home, procurement and forecast (new_backend-requirements.md) ----------


def _paddy(demo_db) -> dict:
    app.dependency_overrides[get_db] = lambda: demo_db
    return TestClient(app).get("/mandis/prices?crop=paddy").json()


def test_every_mandi_says_its_kind_storage_and_fees(demo_db) -> None:
    body = _paddy(demo_db)
    bargarh = body["referenceMandi"]
    assert (bargarh["kind"], bargarh["storageCostPerQuintal"], bargarh["feePercent"]) == ("market", 5, 1.5)
    jharsuguda = next(q["mandi"] for q in body["quotes"] if q["mandi"]["names"]["english"] == "Jharsuguda")
    assert (jharsuguda["kind"], jharsuguda["storageCostPerQuintal"], jharsuguda["feePercent"]) == ("market", 12, 1.5)


def test_paddy_has_the_nearest_procurement_centre_at_the_msp(demo_db) -> None:
    procurement = _paddy(demo_db)["procurement"]
    assert procurement["price"] == 2441
    mandi = procurement["mandi"]
    assert mandi["kind"] == "procurement"
    assert mandi["names"]["english"] == "Government procurement (MSP)"
    assert (mandi["distanceKm"], mandi["transportCostPerKm"]) == (12, 1.0)
    assert (mandi["storageCostPerQuintal"], mandi["feePercent"]) == (0, 0)


@pytest.mark.parametrize("crop", ["wheat", "maize"])
def test_a_crop_without_an_msp_has_no_procurement(demo_db, crop) -> None:
    app.dependency_overrides[get_db] = lambda: demo_db
    assert TestClient(app).get(f"/mandis/prices?crop={crop}").json()["procurement"] is None


def test_a_procurement_centre_is_never_a_market_quote(demo_db) -> None:
    # Even when an import has given it prices.
    for days_ago in range(40):
        demo_db.tables["crop_prices"].append(
            {"crop": "paddy", "mandi": "Bargarh procurement centre", "district": "bargarh",
             "price_per_quintal": 2441, "date": f"2026-11-{days_ago % 28 + 1:02d}"}
        )
    body = _paddy(demo_db)
    assert body["referenceMandi"]["kind"] == "market"
    assert all(q["mandi"]["kind"] == "market" for q in body["quotes"])
    assert body["procurement"]["price"] == 2441


def test_the_nearest_centre_and_the_newest_msp_are_used(demo_db) -> None:
    demo_db.tables["mandis"].append(
        {"id": "far-centre", "name": "Far centre", "district": "bargarh", "names": {"english": "Far"},
         "distance_km": 50, "transport_cost_per_km": 1.0, "kind": "procurement"}
    )
    demo_db.tables["msp_prices"].append({"crop": "paddy", "season": "2025-26", "price_per_quintal": 2369})
    procurement = _paddy(demo_db)["procurement"]
    assert (procurement["mandi"]["distanceKm"], procurement["price"]) == (12, 2441)


def test_prices_still_load_when_the_msp_table_is_missing(demo_db, monkeypatch) -> None:
    select = demo_db.select

    async def without_msp(table, params=None):
        if table == "msp_prices":
            raise DatabaseError("relation msp_prices does not exist", code="PGRST205")
        return await select(table, params)

    monkeypatch.setattr(demo_db, "select", without_msp)
    body = _paddy(demo_db)
    assert body["procurement"] is None
    assert body["history"][-1] == 2090


def test_odd_costs_in_the_database_fall_back_to_none(demo_db) -> None:
    bargarh = next(m for m in demo_db.tables["mandis"] if m["name"] == "Bargarh")
    bargarh.update(fee_percent=100, storage_cost_per_quintal=-4, kind="warehouse")
    mandi = _paddy(demo_db)["referenceMandi"]
    assert (mandi["kind"], mandi["storageCostPerQuintal"], mandi["feePercent"]) == ("market", 0, 0)


def test_the_forecast_is_the_apps(demo_db) -> None:
    # The same numbers the app works out from the history (price_forecast.dart).
    assert _paddy(demo_db)["forecast"] == {"expected": 2098, "low": 2084, "high": 2112, "horizonDays": 7}


def test_forecast_rules_match_the_app() -> None:
    # The cases of the app's price_forecast_test.dart.
    assert forecast_from_history([2000, 2010, 2020]) is None
    assert forecast_from_history([2000] * 8) is not None
    flat = forecast_from_history([2000] * 31)
    assert (flat.low, flat.expected, flat.high) == (2000, 2000, 2000)
    assert forecast_from_history([2000 + 10 * i for i in range(31)]).expected == 2370
    assert forecast_from_history([2000 - 5 * i for i in range(31)]).expected == 1815
    calm = forecast_from_history([2000 + (2 if i % 2 == 0 else -2) for i in range(31)])
    jumpy = forecast_from_history([2000 + (40 if i % 2 == 0 else -40) for i in range(31)])
    for f in (calm, jumpy):
        assert f.low <= f.expected <= f.high
    assert jumpy.high - jumpy.low > calm.high - calm.low


def test_halves_round_up_as_in_the_app() -> None:
    assert [round_half_up(x) for x in (2.5, 3.5, 2011.5, -2.5, 2.4)] == [3, 4, 2012, -3, 2]


def test_take_home_counts_transport_storage_and_fees() -> None:
    near = MandiQuote(
        mandi=Mandi(id="near", names={}, distanceKm=10, transportCostPerKm=1.0,
                    storageCostPerQuintal=5, feePercent=1.5),
        price=2000,
    )
    assert near.net_price == 2000 - 10 - 5 - 30
    # Higher price, but the fees and storage leave less at home.
    dear = MandiQuote(
        mandi=Mandi(id="dear", names={}, distanceKm=10, transportCostPerKm=1.0,
                    storageCostPerQuintal=40, feePercent=3),
        price=2040,
    )
    assert [q.mandi.id for q in rank_by_net_price([dear, near])] == ["near", "dear"]
