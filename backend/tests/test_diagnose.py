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
    # Calibrated: the model's own 0.92 is toned down, not passed on.
    assert 0.6 <= body["confidence"] < 0.92
    assert body["treatment"] == SPRAY
    assert body["kvk"]["phone"] == "06682-235238"


def test_diagnose_falls_back_to_groq(monkeypatch) -> None:
    _fake(monkeypatch, groq={"disease": "riceBlast", "confidence": 0.88})
    resp = _post()
    assert resp.status_code == 200
    assert resp.json()["disease"] == "riceBlast"
    assert 0.6 <= resp.json()["confidence"] < 0.88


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
    # Ask a KVK dials this, so it comes with every answer.
    assert resp.json()["kvk"]["phone"] == "06682-235238"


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


# Calibrated confidence (new_backend-requirements.md) ------------------------


def _scores(quality: str = "good", **scores: float) -> dict:
    full = dict.fromkeys(["riceBlast", "brownSpot", "bacterialLeafBlight", "healthy", "unknown"], 0.0)
    return {"scores": {**full, **scores}, "photoQuality": quality}


def test_a_clear_photo_with_clear_signs_is_confident(monkeypatch) -> None:
    _fake(monkeypatch, gemini=_scores(riceBlast=0.97, brownSpot=0.03))
    body = _post().json()
    assert body["disease"] == "riceBlast"
    assert 0.8 <= body["confidence"] < 0.97
    assert body["treatment"] == SPRAY


def test_the_confidence_follows_the_evidence(monkeypatch) -> None:
    seen = []
    for top in (0.99, 0.9, 0.8):
        _fake(monkeypatch, gemini=_scores(healthy=top, brownSpot=1 - top))
        seen.append(_post().json()["confidence"])
    assert seen[0] > seen[1] > seen[2]


def test_signs_that_fit_two_diseases_are_not_sure(monkeypatch) -> None:
    _fake(monkeypatch, gemini=_scores(riceBlast=0.5, brownSpot=0.45, healthy=0.05))
    body = _post().json()
    assert body["disease"] == "unknown"
    assert body["confidence"] < 0.6
    assert body["treatment"] is None
    assert body["kvk"]["phone"] == "06682-235238"


def test_a_poor_photo_asks_for_another(monkeypatch) -> None:
    _fake(monkeypatch, gemini=_scores("poor", riceBlast=0.99, brownSpot=0.01))
    body = _post().json()
    assert body["disease"] == "unknown"
    assert body["confidence"] <= 0.55
    assert body["treatment"] is None
    assert body["kvk"]["phone"] == "06682-235238"


def test_something_that_is_not_a_leaf_is_unknown(monkeypatch) -> None:
    _fake(monkeypatch, gemini=_scores("notLeaf", healthy=0.9, unknown=0.1))
    body = _post().json()
    assert (body["disease"], body["confidence"], body["treatment"]) == ("unknown", 0.0, None)


def test_scores_out_of_100_are_read_as_shares(monkeypatch) -> None:
    _fake(monkeypatch, gemini=_scores(healthy=95, brownSpot=5))
    body = _post().json()
    assert body["disease"] == "healthy"
    assert body["confidence"] > 0.6


def test_each_model_has_its_own_temperature(monkeypatch) -> None:
    from config import settings

    answer = _scores(healthy=0.9, brownSpot=0.1)
    monkeypatch.setattr(settings, "diagnosis_temperature_groq", 1.0)
    _fake(monkeypatch, groq=answer)
    plain = _post().json()["confidence"]
    monkeypatch.setattr(settings, "diagnosis_temperature_groq", 2.0)
    softened = _post().json()["confidence"]
    assert plain == pytest.approx(0.95 * 0.9 + 0.01, abs=0.001)
    assert softened < plain
