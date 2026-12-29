import asyncio

import httpx
import pytest

from config import settings
from scripts import import_prices
from scripts.import_prices import to_price_rows


def _record(**changes):
    return {
        "state": "Odisha",
        "district": "Bargarh",
        "market": "Bargarh APMC",
        "commodity": "Paddy(Common)",
        "variety": "Common",
        "grade": "FAQ",
        "arrival_date": "12/12/2026",
        "min_price": 2300,
        "max_price": 2400,
        "modal_price": 2369,
        **changes,
    }


def test_a_record_becomes_a_price() -> None:
    assert to_price_rows([_record()]) == [
        {
            "crop": "paddy",
            "mandi": "Bargarh",
            "district": "bargarh",
            "date": "2026-12-12",
            "price_per_quintal": 2369,
        }
    ]


def test_varieties_of_one_crop_become_one_price() -> None:
    rows = to_price_rows([_record(modal_price=p) for p in (2300, 2369, "2500")])
    assert [r["price_per_quintal"] for r in rows] == [2369]


def test_a_mandi_filed_under_two_districts_gives_one_price() -> None:
    # The database refuses a batch with the same mandi and day twice.
    rows = to_price_rows(
        [
            _record(district="Sambalpur", modal_price=9000),
            _record(modal_price=2300),
            _record(modal_price=2400),
        ]
    )
    assert [(r["district"], r["price_per_quintal"]) for r in rows] == [("bargarh", 2350)]


@pytest.mark.parametrize(
    "changes",
    [
        {"state": "Punjab"},
        {"commodity": "Potato"},
        {"commodity": "Wheat Atta"},
        {"commodity": "Onion Green"},
        {"modal_price": 0},
        {"modal_price": "NA"},
        {"modal_price": None},
        {"arrival_date": "2026-12-12"},
    ],
)
def test_other_and_unreadable_records_are_skipped(changes) -> None:
    assert to_price_rows([_record(**changes)]) == []
    assert to_price_rows([{}]) == []


def test_it_does_nothing_without_keys(monkeypatch, capsys) -> None:
    monkeypatch.setattr(settings, "data_gov_api_key", None)
    assert asyncio.run(import_prices.main()) == 0
    assert "DATA_GOV_API_KEY" in capsys.readouterr().out


def test_it_reads_every_page_and_hides_the_key_on_failure(monkeypatch) -> None:
    pages = [
        httpx.Response(200, json={"total": 3, "records": [_record(), _record()]}),
        httpx.Response(200, json={"total": 3, "records": [_record()]}),
        httpx.Response(403),
    ]
    offsets = []

    async def handle(self, request, **kwargs):
        offsets.append(request.url.params["offset"])
        return pages.pop(0)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    assert len(asyncio.run(import_prices.fetch_records("secret"))) == 3
    assert offsets == ["0", "2"]
    with pytest.raises(RuntimeError) as caught:
        asyncio.run(import_prices.fetch_records("secret"))
    assert "secret" not in str(caught.value)


def test_a_slow_page_is_tried_again(monkeypatch) -> None:
    calls = []

    async def handle(self, request):
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(200, json={"total": 1, "records": [_record()]})

    async def no_wait(_seconds):
        return None

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    monkeypatch.setattr(import_prices.asyncio, "sleep", no_wait)
    assert len(asyncio.run(import_prices.fetch_records("key"))) == 1
    assert len(calls) == 2


def test_a_server_error_is_tried_again(monkeypatch) -> None:
    calls = []

    async def handle(self, request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(502, json={})
        return httpx.Response(200, json={"total": 1, "records": [_record()]})

    async def no_wait(_seconds):
        return None

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    monkeypatch.setattr(import_prices.asyncio, "sleep", no_wait)
    assert len(asyncio.run(import_prices.fetch_records("key"))) == 1
    assert len(calls) == 2


@pytest.mark.parametrize(("commodity", "crop"), [("Tomato", "tomato"), ("Onion", "onion")])
def test_vegetables_are_read(commodity, crop) -> None:
    assert to_price_rows([_record(commodity=commodity)])[0]["crop"] == crop
