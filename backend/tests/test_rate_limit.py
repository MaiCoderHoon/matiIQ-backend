from fastapi.testclient import TestClient

from app.main import app, rate_limiter


def test_per_ip_rate_limiting() -> None:
    rate_limiter.max_requests = 2
    rate_limiter.window_seconds = 60
    rate_limiter.reset()

    client = TestClient(app)
    assert client.get("/health", headers={"X-Forwarded-For": "1.2.3.4"}).status_code == 200
    assert client.get("/health", headers={"X-Forwarded-For": "1.2.3.4"}).status_code == 200

    blocked = client.get("/health", headers={"X-Forwarded-For": "1.2.3.4"})
    assert blocked.status_code == 429
    assert "Retry-After" in blocked.headers

    # A different IP is not affected.
    other = client.get("/health", headers={"X-Forwarded-For": "5.6.7.8"})
    assert other.status_code == 200
