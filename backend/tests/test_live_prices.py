import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import live_prices
from config import settings

BODY = {
    "total": 2,
    "records": [
        {
            "State": "Odisha", "District": "Bargarh", "Market": "Bargarh", "Commodity": "Paddy(Common)",
            "Variety": "Common", "Arrival_Date": "21/12/2026",
            "Min_Price": "2000", "Max_Price": "2200", "Modal_Price": "2100",
        },
        {"state": "Odisha", "commodity": "Maize", "modal_price": "NA"},
    ],
}


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    live_prices.clear_cache()
    monkeypatch.setattr(settings, "data_gov_api_key", "secret-key")


def _patch_transport(monkeypatch, handler):
    real = httpx.AsyncClient
    monkeypatch.setattr(
        live_prices.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw),
    )


def test_live_prices_are_read_filtered_and_cached(monkeypatch) -> None:
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.params)
        return httpx.Response(200, json=BODY)

    _patch_transport(monkeypatch, handler)
    client = TestClient(app)
    first = client.get("/mandis/live?state=Odisha&commodity=Paddy(Common)&limit=10")
    again = client.get("/mandis/live?state=odisha&commodity=paddy(common)&limit=10")
    assert first.status_code == 200 and again.json() == first.json()
    assert len(seen) == 1  # the second answer came from the cache
    assert seen[0]["filters[state]"] == "Odisha"
    assert seen[0]["limit"] == "10"
    paddy, maize = first.json()["prices"]
    assert (paddy["minPrice"], paddy["maxPrice"], paddy["modalPrice"]) == (2000, 2200, 2100)
    assert paddy["arrivalDate"] == "21/12/2026"
    assert maize["modalPrice"] is None


def test_live_prices_without_key_is_503(monkeypatch) -> None:
    monkeypatch.setattr(settings, "data_gov_api_key", None)
    assert TestClient(app).get("/mandis/live").status_code == 503


def test_live_prices_upstream_error_hides_the_key(monkeypatch) -> None:
    _patch_transport(monkeypatch, lambda request: httpx.Response(500))
    resp = TestClient(app).get("/mandis/live")
    assert resp.status_code == 502
    assert "secret-key" not in resp.text


def test_live_prices_unreachable_names_the_cause(monkeypatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out")

    _patch_transport(monkeypatch, handler)
    resp = TestClient(app).get("/mandis/live")
    assert resp.status_code == 502
    assert "ConnectTimeout" in resp.text
    assert "secret-key" not in resp.text
