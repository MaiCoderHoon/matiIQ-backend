"""Every error is {"error": <short code>, "message": <text>}."""

import pytest
from fastapi.testclient import TestClient

from app.db import get_db
from app.main import app
from app.routers import weather as weather_router
from app.uploads import MAX_UPLOAD_BYTES

POOL = "/pools/11111111-1111-4111-8111-111111111111/join"


@pytest.mark.parametrize(
    ("method", "path", "kwargs", "status", "error"),
    [
        ("get", "/nothing-here", {}, 404, "notFound"),
        ("delete", "/pools", {}, 405, "methodNotAllowed"),
        ("get", "/mandis/prices?crop=gold", {}, 422, "invalidRequest"),
        ("get", "/mandis/prices", {}, 422, "invalidRequest"),
        ("get", "/soil/advice?district=bargarh&season=monsoon", {}, 422, "invalidRequest"),
        ("get", "/weather?lat=20", {}, 422, "invalidRequest"),
        ("get", "/weather/alerts", {}, 503, "unavailable"),
        ("post", POOL, {"content": "{not json"}, 422, "invalidRequest"),
        ("post", "/diagnose", {"files": {"photo": b""}}, 400, "badRequest"),
        ("post", "/diagnose", {"files": {"photo": b"x" * (MAX_UPLOAD_BYTES + 1)}}, 413, "tooLarge"),
        ("post", "/diagnose", {"files": {"photo": b"x"}}, 503, "unavailable"),
        ("post", "/chat/voice", {"files": {"audio": b"x"}}, 503, "unavailable"),
    ],
)
def test_every_error_has_a_code_and_a_message(demo_db, method, path, kwargs, status, error) -> None:
    app.dependency_overrides[get_db] = lambda: demo_db
    resp = TestClient(app).request(method, path, **kwargs)
    assert resp.status_code == status
    body = resp.json()
    assert set(body) == {"error", "message"}
    assert body["error"] == error
    assert isinstance(body["message"], str) and body["message"]


def test_a_bad_request_names_the_field_but_not_the_value() -> None:
    resp = TestClient(app).post("/chat/text", json={"text": "hi", "language": "my-secret"})
    assert "language" in resp.json()["message"]
    assert "my-secret" not in resp.json()["message"]


def test_a_crash_says_nothing_about_the_inside(monkeypatch) -> None:
    def crash(_name):
        raise KeyError("inner detail")

    monkeypatch.setattr(weather_router, "find_district", crash)
    resp = TestClient(app, raise_server_exceptions=False).get("/weather")
    assert resp.status_code == 500
    assert resp.json()["error"] == "serverError"
    assert "inner detail" not in resp.text
