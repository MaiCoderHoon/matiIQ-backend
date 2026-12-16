import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.routers import diagnose as diagnose_router

SPRAY = {"product": "isoprothiolane40Ec", "mlPerLitre": 1.5}


@pytest.fixture(autouse=True)
def _gemini_not_paused(monkeypatch) -> None:
    monkeypatch.setattr(diagnose_router, "_gemini_paused_until", 0.0)


def _fake(monkeypatch, *, gemini=None, groq=None) -> None:
    """Fakes both models. An answer of None means that model is down."""

    def provider(answer):
        async def call(image_bytes: bytes, mime_type: str):
            if answer is None:
                raise RuntimeError("quota exceeded")
            return answer

        return call

    monkeypatch.setattr(diagnose_router, "diagnose_with_gemini", provider(gemini))
    monkeypatch.setattr(diagnose_router, "diagnose_with_groq", provider(groq))


def _post(photo: bytes = b"fake-jpeg"):
    return TestClient(app).post("/diagnose", files={"photo": ("leaf.jpg", photo, "image/jpeg")})


def test_diagnose_empty_photo_returns_400() -> None:
    resp = _post(b"")
    assert resp.status_code == 400
    assert resp.json()["message"] == "the photo is empty"


def test_diagnose_uses_gemini_first(monkeypatch) -> None:
    _fake(
        monkeypatch,
        gemini={"disease": "riceBlast", "confidence": 0.92},
        groq={"disease": "brownSpot", "confidence": 0.99},
    )
    resp = _post()
    assert resp.status_code == 200
    body = resp.json()
    assert body["disease"] == "riceBlast"
    assert body["confidence"] == 0.92
    assert body["treatment"] == SPRAY
    assert body["kvk"]["phone"] == "06682-235238"


def test_diagnose_falls_back_to_groq(monkeypatch) -> None:
    _fake(monkeypatch, groq={"disease": "riceBlast", "confidence": 0.88})
    resp = _post()
    assert resp.status_code == 200
    assert resp.json()["confidence"] == 0.88


def test_diagnose_with_no_model_returns_503(monkeypatch) -> None:
    _fake(monkeypatch)
    assert _post().status_code == 503


@pytest.mark.parametrize(
    "answer",
    [
        {},
        {"confidence": 0.99},
        {"disease": None, "confidence": 0.99},
        {"disease": "coffeeRust", "confidence": 0.99},
        {"disease": ["riceBlast"], "confidence": 0.99},
        {"disease": "unknown", "confidence": 0.99},
        {"disease": "riceBlast"},
        {"disease": "riceBlast", "confidence": "very"},
        {"disease": "riceBlast", "confidence": float("nan")},
        {"disease": "riceBlast", "confidence": 92},
        {"disease": "riceBlast", "confidence": 0.59},
    ],
)
def test_an_unclear_answer_never_becomes_a_disease_or_a_spray(monkeypatch, answer) -> None:
    _fake(monkeypatch, gemini=answer)
    resp = _post()
    assert resp.status_code == 200
    assert resp.json()["disease"] == "unknown"
    assert resp.json()["treatment"] is None


@pytest.mark.parametrize("disease", ["brownSpot", "bacterialLeafBlight", "healthy"])
def test_no_spray_is_named_without_a_reviewed_one(monkeypatch, disease) -> None:
    _fake(monkeypatch, gemini={"disease": disease, "confidence": 0.9})
    body = _post().json()
    assert body["disease"] == disease
    assert body["treatment"] is None


def test_the_models_own_spray_and_phone_number_are_ignored(monkeypatch) -> None:
    _fake(
        monkeypatch,
        gemini={
            "disease": "riceBlast",
            "confidence": 0.9,
            "treatment": {"product": "madeUp", "mlPerLitre": 50},
            "kvk": {"names": {"english": "Fake"}, "phone": "999", "distanceKm": 1},
        },
    )
    body = _post().json()
    assert body["treatment"] == SPRAY
    assert body["kvk"]["phone"] == "06682-235238"


def _gemini_error(status: int):
    import httpx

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
