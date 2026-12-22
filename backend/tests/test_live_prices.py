

def test_live_prices_unreachable_names_the_cause(monkeypatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out")

    _patch_transport(monkeypatch, handler)
    resp = TestClient(app).get("/mandis/live")
    assert resp.status_code == 502
    assert "ConnectTimeout" in resp.text
    assert "secret-key" not in resp.text
