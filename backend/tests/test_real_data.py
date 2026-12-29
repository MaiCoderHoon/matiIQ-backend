import asyncio
from datetime import date, timedelta

from app.demo_data import demo_tables
from app.memory_db import InMemoryDb
from app.services import market
from app.services.market import Crop, CropMarket, Mandi, SupportPrice, with_procurement
from scripts.use_real_data import use_real_data

TODAY = date.today()


def _buying(monkeypatch) -> None:
    support = SupportPrice(
        rate=3100, msp=2441, starts=TODAY - timedelta(days=1), ends=TODAY + timedelta(days=1)
    )
    monkeypatch.setattr(market, "_SUPPORT", {"paddy": support})


def _market(age: int) -> CropMarket:
    mandi = Mandi(id="m", names={"english": "M"}, distanceKm=1, transportCostPerKm=1)
    return CropMarket(
        crop=Crop.paddy, referenceMandi=mandi, history=[2000], quotes=[],
        asOf=TODAY - timedelta(days=age),
    )


def test_government_rate_joins_a_current_market(monkeypatch):
    _buying(monkeypatch)
    result = with_procurement(Crop.paddy, _market(0), TODAY)
    assert result.history == [2000]
    assert (result.procurement.price, result.procurement.mandi.kind) == (3100, "procurement")


def test_government_rate_alone_when_there_is_no_current_price(monkeypatch):
    _buying(monkeypatch)
    for old in (None, _market(200)):
        result = with_procurement(Crop.paddy, old, TODAY)
        assert result.history == [] and result.quotes == []
        assert result.procurement.price == 3100


def test_no_rate_for_other_crops(monkeypatch):
    _buying(monkeypatch)
    assert with_procurement(Crop.tomato, None, TODAY) is None


def test_sample_rows_go_and_others_stay():
    db = InMemoryDb(demo_tables())
    overwritten = db.tables["crop_prices"][0]
    overwritten["price_per_quintal"] = 1
    own_pool = {**db.tables["pools"][0], "id": "a-farmers-pool"}
    db.tables["pools"].append(own_pool)
    before = len(db.tables["crop_prices"])

    report = asyncio.run(use_real_data(db, apply=False, today=TODAY))
    assert len(db.tables["crop_prices"]) == before

    done = asyncio.run(use_real_data(db, apply=True, today=TODAY))
    assert done == report
    assert done["sample prices"] == before - 1
    km = {m["name"]: m["distance_km"] for m in db.tables["mandis"]}
    assert (km["Bargarh"], km["Jharsuguda"], km["Padampur"]) == (10, 98, 64)
    assert [p["id"] for p in db.tables["pools"]] == ["a-farmers-pool"]
    assert overwritten["id"] in {r.get("id") for r in db.tables["crop_prices"]}
