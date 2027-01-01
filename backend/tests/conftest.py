import pytest

from app.demo_data import demo_tables
from app.main import ai_rate_limiter, app, rate_limiter
from app.memory_db import InMemoryDb
from app.services import market
from app.services import weather as weather_service
from config import settings


class FakeSupabaseClient(InMemoryDb):
    """In-memory PostgREST stand-in for route tests."""


@pytest.fixture
def demo_db() -> FakeSupabaseClient:
    return FakeSupabaseClient(demo_tables())


def _reset_limits() -> None:
    rate_limiter.max_requests = 60
    ai_rate_limiter.max_requests = 100  # its own test sets the real one
    for limiter in (rate_limiter, ai_rate_limiter):
        limiter.window_seconds = 60
        limiter.reset()


@pytest.fixture(autouse=True)
def _reset_app_state(monkeypatch):
    # A developer's own .env must not send the tests to real services.
    for name in ("supabase_url", "supabase_key", "groq_api_key", "gemini_api_key"):
        monkeypatch.setattr(settings, name, None)
    monkeypatch.setattr(settings, "demo_data", False)
    monkeypatch.setattr(settings, "whatsapp_calling_enabled", "")
    # The government only buys paddy for part of the year, and a test must not
    # depend on the day it runs. test_paddy_support.py turns this on.
    monkeypatch.setattr(market, "_SUPPORT", {})
    for name in (
        "whatsapp_verify_token",
        "whatsapp_app_secret",
        "whatsapp_access_token",
        "whatsapp_phone_number_id",
        "telegram_bot_token",
        "telegram_webhook_secret",
        "twilio_auth_token",
    ):
        monkeypatch.setattr(settings, name, None)
    weather_service._cache.clear()

    _reset_limits()
    yield
    app.dependency_overrides.clear()
    _reset_limits()


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """Any test that forgets to fake a service fails at once, not slowly."""
    import httpx

    async def refuse(self, request, **kwargs):
        raise httpx.ConnectError("tests must not use the network", request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", refuse)
