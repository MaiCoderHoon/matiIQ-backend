import pytest
from fastapi.testclient import TestClient

from app import rate_limit
from app.main import AI_PATHS, ai_rate_limiter, app, rate_limiter
from app.rate_limit import RateLimiter
from config import Settings, settings


def _from(ip: str) -> dict[str, dict[str, str]]:
    return {"headers": {"CF-Connecting-IP": ip}}


@pytest.fixture(autouse=True)
def _as_on_render(monkeypatch) -> None:
    monkeypatch.setattr(settings, "render", True)
    monkeypatch.setattr(settings, "client_ip_header", None)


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


def _statuses(headers_for) -> list[int]:
    rate_limiter.max_requests = 2
    client = TestClient(app)
    return [client.get("/health", headers=headers_for(n)).status_code for n in range(4)]


def test_x_forwarded_for_does_not_choose_the_address() -> None:
    def headers(n: int) -> dict[str, str]:
        return {"CF-Connecting-IP": "1.2.3.4", "X-Forwarded-For": f"10.0.0.{n}, 1.2.3.4"}

    assert _statuses(headers) == [200, 200, 429, 429]


def test_without_a_proxy_no_header_is_trusted(monkeypatch) -> None:
    monkeypatch.setattr(settings, "render", False)

    def headers(n: int) -> dict[str, str]:
        return {"CF-Connecting-IP": f"10.0.0.{n}", "X-Forwarded-For": f"10.1.0.{n}"}

    assert _statuses(headers) == [200, 200, 429, 429]


def test_values_that_are_not_an_address_share_one_limit() -> None:
    assert _statuses(lambda n: {"CF-Connecting-IP": f"junk-{n}"}) == [200, 200, 429, 429]


def test_a_repeated_address_header_is_not_trusted() -> None:
    def headers(n: int) -> list[tuple[str, str]]:
        return [("CF-Connecting-IP", f"10.0.0.{n}"), ("CF-Connecting-IP", "1.2.3.4")]

    assert _statuses(headers) == [200, 200, 429, 429]


def test_the_address_header_can_be_chosen(monkeypatch) -> None:
    monkeypatch.setattr(settings, "client_ip_header", "X-Real-IP")
    assert _statuses(lambda n: {"X-Real-IP": f"10.0.0.{n}"}) == [200] * 4
