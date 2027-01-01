import asyncio
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.districts import (
    all_districts,
    district_by_id,
    districts_near,
    find_district,
    find_state,
    match_district,
    road_km,
)
from app.memory_db import InMemoryDb
from app.routers import alerts as alerts_router
from app.routers import weather as weather_router
from app.services import market as market_service
from app.services.live_prices import load_live_prices, to_live_rows
from app.services.market import Crop, SupportPrice, load_market, support_price
from app.main import app
from scripts.import_prices import to_price_rows

REAL = {
    "paddy": SupportPrice(
        rate=3100, msp=2441, starts=date(2026, 11, 1), ends=date(2027, 3, 31)
    )
}
TODAY = date.today()


def _line(state, district, market, price=2000, commodity="Onion", day=TODAY):
    return {
        "state": state,
        "district": district,
        "market": market,
        "commodity": commodity,
        "variety": "Other",
        "arrival_date": day.strftime("%d/%m/%Y"),
        "min_price": price,
        "max_price": price,
        "modal_price": price,
    }


def test_every_state_has_its_districts_inside_india() -> None:
    places = all_districts()
    assert len({d.state for d in places}) == 36
    assert len({d.id for d in places}) == len(places) > 750
    assert all(6 < d.latitude < 37 and 68 < d.longitude < 98 for d in places)


@pytest.mark.parametrize(
    ("state", "district", "expected"),
    [
        ("Keralam", "Kozhikode(Calicut)", "Kozhikode"),
        ("Chattisgarh", "Raipur", "Raipur"),
        ("Bihar", "Kaimur/Bhabhua", "Kaimur"),
        ("Bihar", "Aurangabad", "Aurangabad"),
        ("Maharashtra", "Aurangabad", "Chhatrapati Sambhajinagar"),
        ("Haryana", "Gurgaon", "Gurugram"),
        ("Punjab", "Bhatinda", "Bathinda"),
        ("Tripura", "West District", "West Tripura"),
    ],
)
def test_the_price_source_spellings_are_understood(state, district, expected) -> None:
    assert match_district(district, find_state(state)).names["english"] == expected


def test_a_place_is_found_with_or_without_its_state() -> None:
    assert find_district("Pune", "Maharashtra").id == "pune, maharashtra"
    assert find_district("Pune").state == "Maharashtra"
    assert find_district("Bargarh").id == find_district(None).id == "bargarh"


def test_an_unknown_place_is_never_shown_as_bargarh() -> None:
    assert not find_district("Atlantis").located
    assert not find_district("Atlantis", "Kerala").located
    assert not find_district(None, "Kerala").located


def test_distances_are_about_right() -> None:
    pune, nashik = find_district("Pune"), find_district("Nashik")
    assert 180 < road_km(pune, nashik) < 260
    assert districts_near(pune)[0] is pune


def test_other_states_prices_carry_their_state() -> None:
    rows = to_price_rows(
        [
            _line("Odisha", "Bolangir", "Balangir APMC"),
            _line("Maharashtra", "Pune", "Pune APMC"),
            _line("Maharashtra", "Nowhere", "Nowhere"),
        ]
    )
    assert [(r["mandi"], r["district"]) for r in rows] == [
        ("Balangir", "balangir"),
        ("Pune, Maharashtra", "pune, maharashtra"),
    ]


def test_two_markets_with_one_name_stay_apart() -> None:
    rows = to_live_rows(
        [_line("Punjab", "Patiala", "Rampura"), _line("Odisha", "Bargarh", "Rampura")]
    )
    assert {r["market"] for r in rows} == {"Rampura, Punjab", "Rampura"}


def _stored() -> InMemoryDb:
    records = []
    for n in range(20):
        day = TODAY - timedelta(days=n)
        records += [
            _line("Maharashtra", "Pune", "Pune APMC", 2000 + n, day=day),
            _line("Maharashtra", "Satara", "Satara APMC", 2600, day=day),
            _line("Punjab", "Ludhiana", "Ludhiana", 9000, day=day),
            _line("Odisha", "Bargarh", "Bargarh", 3000, day=day),
        ]
    return InMemoryDb({"crop_prices": to_price_rows(records), "mandis": []})


def test_advice_uses_the_mandis_near_the_farmer() -> None:
    market = asyncio.run(load_market(_stored(), Crop.onion, find_district("Pune")))
    assert market.referenceMandi.names["english"] == "Pune"
    assert market.referenceMandi.distanceKm == 20
    assert len(market.history) == 20 and market.history[-1] == 2000
    assert [q.mandi.names["english"] for q in market.quotes] == ["Pune"]


def test_bargarh_does_not_see_other_states() -> None:
    market = asyncio.run(load_market(_stored(), Crop.onion))
    assert set(market.history) == {3000}


def test_a_price_far_above_the_others_is_not_the_best_mandi() -> None:
    db = InMemoryDb(
        {
            "crop_prices": to_price_rows(
                [_line("Maharashtra", "Pune", f"M{n}", 2000 + n) for n in range(4)]
                + [_line("Maharashtra", "Pune", "Slip", 9000)]
            )
        }
    )
    market = asyncio.run(load_market(db, Crop.onion, find_district("Pune")))
    assert market.quotes[0].price == 2003


def test_no_prices_near_a_farmer_is_nothing_not_another_place() -> None:
    db = _stored()
    assert asyncio.run(load_market(db, Crop.onion, find_district("Leh"))) is None
    assert asyncio.run(load_market(db, Crop.onion, find_district("Atlantis"))) is None


def test_the_odisha_paddy_rate_is_only_for_odisha(monkeypatch) -> None:
    monkeypatch.setattr(market_service, "_SUPPORT", REAL)
    day = date(2026, 12, 29)
    assert support_price(Crop.paddy, day) is not None
    assert support_price(Crop.paddy, day, "Punjab") is None


def test_live_prices_list_the_farmers_district_first() -> None:
    db = InMemoryDb(
        {
            "live_prices": to_live_rows(
                [_line("Maharashtra", "Nashik", f"M{n}") for n in range(5)]
                + [_line("Maharashtra", "Pune", "Pune")]
            )
        }
    )
    found = asyncio.run(load_live_prices(db, state="Maharashtra", near="Pune", limit=3))
    assert [p.market for p in found.prices] == ["Pune", "M0", "M1"]


def test_weather_and_alerts_use_the_state(monkeypatch) -> None:
    client = TestClient(app)
    asked = []

    async def forecast(latitude, longitude, *args, **kwargs):
        asked.append((latitude, longitude))
        return {"current": {}, "daily": {}}

    monkeypatch.setattr(weather_router, "fetch_open_meteo", forecast)
    monkeypatch.setattr(alerts_router, "fetch_open_meteo", forecast)
    place = {"district": "Aurangabad", "state": "Bihar"}
    client.get("/weather/alerts", params=place)
    assert client.get("/alerts", params=place).status_code == 200
    home = district_by_id("aurangabad, bihar")
    assert set(asked) == {(home.latitude, home.longitude)}
    assert client.get("/weather", params={"district": "Atlantis"}).status_code == 404


def _market(lines, crop, *place):
    records = [
        _line(*line, day=TODAY - timedelta(days=n), commodity=crop.value.title())
        for line in lines
        for n in range(5)
    ]
    db = InMemoryDb({"crop_prices": to_price_rows(records)})
    return asyncio.run(load_market(db, crop, find_district(*place)))


@pytest.mark.parametrize(
    "state, district, other, main",
    [
        ("Uttar Pradesh", "Bareilly", "Anwala APMC", "Bareilly APMC"),
        ("Maharashtra", "Nashik", "Abhona", "APMC Nasik"),
    ],
)
def test_the_districts_main_mandi_is_shown_first(state, district, other, main) -> None:
    lines = [(state, district, other, 3550), (state, district, main, 2365)]
    market = _market(lines, Crop.paddy, district, state)
    assert market.history[-1] == 2365


def test_mandis_too_far_for_a_small_farmer_are_left_out() -> None:
    near, far = ("Maharashtra", "Nashik", "Nashik", 550), ("Maharashtra", "Mumbai", "Mumbai", 900)
    market = _market([near, far], Crop.tomato, "Nashik", "Maharashtra")
    assert [q.price for q in market.quotes] == [550]
    # With nothing nearer, the far one is still better than no price.
    market = _market([far], Crop.tomato, "Nashik", "Maharashtra")
    assert [q.price for q in market.quotes] == [900]


def test_a_mandi_in_the_next_district_can_be_the_best() -> None:
    lines = [("Bihar", "Patna", "Patna", 2000), ("Bihar", "Nalanda", "Nalanda", 2600)]
    market = _market(lines, Crop.onion, "Patna", "Bihar")
    assert [q.mandi.names["english"] for q in market.quotes] == ["Nalanda", "Patna"]
