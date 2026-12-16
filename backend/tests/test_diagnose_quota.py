"""The photo check skips Gemini for a while after Gemini says its quota is used up."""

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.routers import diagnose as diagnose_router


@pytest.fixture(autouse=True)
def _gemini_not_paused(monkeypatch) -> None:
    monkeypatch.setattr(diagnose_router, "_gemini_paused_until", 0.0)


def _post():
    return TestClient(app).post(
        "/diagnose", files={"photo": ("leaf.jpg", b"fake-jpeg", "image/jpeg")}
    )


def _gemini_error(status: int):
    request = httpx.Request("POST", "https://generativelanguage.googleapis.com/")
    response = httpx.Response(status, request=request)
    return httpx.HTTPStatusError("gemini error", request=request, response=response)


def test_gemini_over_quota_is_skipped_for_a_while(monkeypatch) -> None:
    calls = []

    async def gemini(image_bytes: bytes, mime_type: str):
        calls.append("gemini")
        raise _gemini_error(429)

    async def groq(image_bytes: bytes, mime_type: str):
        calls.append("groq")
        return {"disease": "healthy", "confidence": 0.9}

    monkeypatch.setattr(diagnose_router, "diagnose_with_gemini", gemini)
    monkeypatch.setattr(diagnose_router, "diagnose_with_groq", groq)
    now = [1000.0]
    monkeypatch.setattr(diagnose_router.time, "monotonic", lambda: now[0])

    assert _post().json()["disease"] == "healthy"
    assert _post().json()["disease"] == "healthy"
    assert calls == ["gemini", "groq", "groq"]

    now[0] += diagnose_router.GEMINI_QUOTA_PAUSE_SECONDS + 1
    _post()
    assert calls[-2:] == ["gemini", "groq"]


def test_a_busy_gemini_is_not_skipped(monkeypatch) -> None:
    calls = []

    async def gemini(image_bytes: bytes, mime_type: str):
        calls.append("gemini")
        raise _gemini_error(503)

    async def groq(image_bytes: bytes, mime_type: str):
        return {"disease": "healthy", "confidence": 0.9}

    monkeypatch.setattr(diagnose_router, "diagnose_with_gemini", gemini)
    monkeypatch.setattr(diagnose_router, "diagnose_with_groq", groq)
    _post()
    _post()
    assert calls == ["gemini", "gemini"]
