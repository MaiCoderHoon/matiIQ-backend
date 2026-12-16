"""How the app is put together: settings, errors, web access and the seed file."""

import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient

from app import db as db_module
from app.errors import DatabaseError
from app.main import app, rate_limiter
from config import settings
from scripts.make_seed import SEED_FILE, seed_sql


def test_status_says_where_the_data_comes_from(monkeypatch) -> None:
    client = TestClient(app)
    assert client.get("/status").json() == {"data": "missing", "groq": False, "gemini": False}
    monkeypatch.setattr(settings, "supabase_url", "https://x.supabase.co")
    monkeypatch.setattr(settings, "supabase_key", "key")
    assert client.get("/status").json()["data"] == "supabase"
    monkeypatch.setattr(settings, "demo_data", True)
    assert client.get("/status").json()["data"] == "demo"


def test_no_database_is_a_clean_503_not_sample_data() -> None:
    resp = TestClient(app).get("/pools")
    assert resp.status_code == 503
    assert resp.json() == {"error": "unavailable", "message": "Database unavailable"}


def test_demo_mode_serves_every_screen(monkeypatch) -> None:
    monkeypatch.setattr(settings, "demo_data", True)
    client = TestClient(app)
    for path in ("/pools", "/schemes", "/soil/profile?district=koraput", "/mandis/prices?crop=maize"):
        assert client.get(path).status_code == 200, path


@pytest.mark.parametrize("origin", ["http://localhost:53211", "http://127.0.0.1:8090"])
def test_a_local_web_page_may_call_the_api(origin) -> None:
    resp = TestClient(app).options(
        "/pools",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "x-user-id,content-type",
        },
    )
    assert resp.status_code == 200
    assert resp.headers["access-control-allow-origin"] == origin


def test_other_web_pages_may_not() -> None:
    resp = TestClient(app).get("/health", headers={"Origin": "http://localhost.evil.example"})
    assert "access-control-allow-origin" not in resp.headers


def test_a_web_page_can_read_the_rate_limit_error() -> None:
    rate_limiter.max_requests = 1
    client = TestClient(app)
    headers = {"Origin": "http://localhost:1"}
    client.get("/health", headers=headers)
    blocked = client.get("/health", headers=headers)
    assert blocked.status_code == 429
    assert blocked.headers["access-control-allow-origin"] == "http://localhost:1"


def _answer_with(monkeypatch, response: httpx.Response) -> list[httpx.Request]:
    seen = []

    async def handle(self, request, **kwargs):
        seen.append(request)
        return response

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    return seen


def test_supabase_errors_keep_their_postgres_code(monkeypatch) -> None:
    _answer_with(monkeypatch, httpx.Response(409, json={"code": "23505", "message": "duplicate"}))
    client = db_module.SupabaseClient("https://x.supabase.co/", "key")
    with pytest.raises(DatabaseError) as caught:
        asyncio.run(client.insert("pool_members", {"a": 1}))
    assert caught.value.code == "23505"


def test_supabase_upsert_request(monkeypatch) -> None:
    seen = _answer_with(monkeypatch, httpx.Response(201))
    client = db_module.SupabaseClient("https://x.supabase.co/", "key")
    asyncio.run(client.upsert("users", {"id": "1"}, on_conflict="id", ignore_existing=True))
    assert str(seen[0].url) == "https://x.supabase.co/rest/v1/users?on_conflict=id"
    assert seen[0].headers["prefer"] == "resolution=ignore-duplicates,return=minimal"


def test_the_gemini_key_is_not_in_the_url(monkeypatch) -> None:
    from app.services import llm

    monkeypatch.setattr(settings, "gemini_api_key", "secret-key")
    answer = {"candidates": [{"content": {"parts": [{"text": "hi"}]}}]}
    seen = _answer_with(monkeypatch, httpx.Response(200, json=answer))
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
    assert asyncio.run(llm.call_gemini(messages)) == "hi"
    assert "secret-key" not in str(seen[0].url)
    assert settings.gemini_model in str(seen[0].url)


def test_the_seed_file_is_up_to_date() -> None:
    assert SEED_FILE.read_text(encoding="utf-8") == seed_sql(), "run: python -m scripts.make_seed"


def _gemini_answers(monkeypatch, statuses: list[int]) -> list:
    from app.services import llm

    monkeypatch.setattr(settings, "gemini_api_key", "key")
    seen = []

    async def handle(self, request, **kwargs):
        seen.append(str(request.url))
        status = statuses[len(seen) - 1]
        answer = {"candidates": [{"content": {"parts": [{"text": "hi"}]}}]}
        return httpx.Response(status, json=answer if status == 200 else {}, request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    messages = [{"role": "user", "content": "u"}]
    return seen, lambda: asyncio.run(llm.call_gemini(messages))


def test_a_busy_gemini_model_is_retried_on_the_fallback_model(monkeypatch) -> None:
    monkeypatch.setattr(settings, "gemini_model", "main-model")
    monkeypatch.setattr(settings, "gemini_fallback_model", "spare-model")
    seen, call = _gemini_answers(monkeypatch, [503, 200])
    assert call() == "hi"
    assert "main-model" in seen[0] and "spare-model" in seen[1]


def test_other_gemini_errors_are_not_retried(monkeypatch) -> None:
    monkeypatch.setattr(settings, "gemini_fallback_model", "spare-model")
    seen, call = _gemini_answers(monkeypatch, [400])
    with pytest.raises(httpx.HTTPStatusError):
        call()
    assert len(seen) == 1


def test_the_gemini_fallback_can_be_turned_off(monkeypatch) -> None:
    monkeypatch.setattr(settings, "gemini_fallback_model", "")
    seen, call = _gemini_answers(monkeypatch, [503])
    with pytest.raises(httpx.HTTPStatusError):
        call()
    assert len(seen) == 1
