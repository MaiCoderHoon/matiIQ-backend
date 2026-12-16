import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.routers import diagnose as diagnose_router

SPRAY = {"product": "isoprothiolane40Ec", "mlPerLitre": 1.5}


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


def test_a_slow_gemini_is_given_up_for_groq_quickly(monkeypatch) -> None:
    """At the network level, so the time limits themselves are checked."""
    import httpx

    from app.services import llm
    from config import settings

    limits = {}

    async def handle(self, request, **kwargs):
        if "googleapis" in request.url.host:
            limits["gemini"] = request.extensions["timeout"]["read"]
            raise httpx.ReadTimeout("too slow", request=request)
        limits["groq"] = request.extensions["timeout"]["read"]
        text = '{"disease": "healthy", "confidence": 0.9}'
        return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})

    monkeypatch.setattr(settings, "groq_api_key", "key")
    monkeypatch.setattr(settings, "gemini_api_key", "key")
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    resp = _post()
    assert resp.status_code == 200
    assert resp.json()["disease"] == "healthy"
    assert limits["gemini"] == llm.GEMINI_VISION_TIMEOUT < limits["groq"]
