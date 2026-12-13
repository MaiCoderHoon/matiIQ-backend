import pytest
from fastapi.testclient import TestClient

from app import rate_limit
from app.main import AI_PATHS, ai_rate_limiter, app, rate_limiter
from app.rate_limit import RateLimiter
from config import Settings


def _from(ip: str) -> dict[str, dict[str, str]]:
    return {"headers": {"X-Forwarded-For": ip}}


def test_a_burst_from_one_address_is_stopped() -> None:
    rate_limiter.max_requests = 2
    client = TestClient(app)
    assert client.get("/health", **_from("1.2.3.4")).status_code == 200
    assert client.get("/pools", **_from("1.2.3.4")).status_code == 503

    blocked = client.get("/health", **_from("1.2.3.4"))
    assert blocked.status_code == 429
    assert blocked.json()["error"] == "rateLimited"
    assert 0 < int(blocked.headers["Retry-After"]) <= 61

    # A different address is not affected.
    assert client.get("/health", **_from("5.6.7.8")).status_code == 200


@pytest.mark.parametrize("path", sorted(AI_PATHS))
def test_ai_routes_have_their_own_lower_limit(path) -> None:
    ai_rate_limiter.max_requests = 2
    client = TestClient(app)
    for _ in range(2):
        assert client.post(path, **_from("1.2.3.4")).status_code == 422
    # A slash at the end is not a way around it.
    assert client.post(path, **_from("1.2.3.4")).status_code == 429
    assert client.post(path + "/", **_from("1.2.3.4")).status_code == 429
    # The rest of the app still works, and so do the other AI routes.
    assert client.get("/health", **_from("1.2.3.4")).status_code == 200
    other = next(p for p in sorted(AI_PATHS) if p != path)
    assert client.post(other, **_from("1.2.3.4")).status_code == 422


def test_ai_paths_are_real_routes_and_stricter_by_default() -> None:
    assert AI_PATHS <= set(app.openapi()["paths"])
    defaults = Settings(_env_file=None)
    assert defaults.ai_rate_limit_per_minute < defaults.rate_limit_per_minute


def test_idle_addresses_are_forgotten(monkeypatch) -> None:
    monkeypatch.setattr(rate_limit, "_MAX_ADDRESSES", 3)
    limiter = RateLimiter(max_requests=1, window_seconds=0)
    for number in range(50):
        limiter.check(str(number))
    assert len(limiter._hits) <= 3
