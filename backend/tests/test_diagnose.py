from fastapi.testclient import TestClient

from app.main import app
from app.routers import diagnose as diagnose_router


def test_diagnose_empty_photo_returns_400() -> None:
    client = TestClient(app)
    resp = client.post("/diagnose", files={"photo": ("leaf.jpg", b"", "image/jpeg")})
    assert resp.status_code == 400
    assert resp.json()["detail"] == "the photo is empty"


def test_diagnose_uses_gemini_first(monkeypatch) -> None:
    async def fake_gemini(image_bytes: bytes, mime_type: str):
        return {
            "disease": "riceBlast",
            "confidence": 0.92,
            "treatment": {"product": "isoprothiolane40Ec", "mlPerLitre": 1.5},
        }

    async def fail_groq(image_bytes: bytes, mime_type: str):
        raise AssertionError("Groq should not be called when Gemini succeeds")

    monkeypatch.setattr(diagnose_router, "diagnose_with_gemini", fake_gemini)
    monkeypatch.setattr(diagnose_router, "diagnose_with_groq", fail_groq)

    client = TestClient(app)
    resp = client.post("/diagnose", files={"photo": ("leaf.jpg", b"fake-jpeg", "image/jpeg")})
    assert resp.status_code == 200
    body = resp.json()
    assert body["disease"] == "riceBlast"
    assert body["confidence"] == 0.92
    assert body["treatment"] == {"product": "isoprothiolane40Ec", "mlPerLitre": 1.5}
    assert body["kvk"]["phone"] == "06682-235238"


def test_diagnose_falls_back_to_groq(monkeypatch) -> None:
    async def fail_gemini(image_bytes: bytes, mime_type: str):
        raise RuntimeError("Gemini quota exceeded")

    async def fake_groq(image_bytes: bytes, mime_type: str):
        return {
            "disease": "riceBlast",
            "confidence": 0.88,
            "treatment": {"product": "isoprothiolane40Ec", "mlPerLitre": 1.5},
        }

    monkeypatch.setattr(diagnose_router, "diagnose_with_gemini", fail_gemini)
    monkeypatch.setattr(diagnose_router, "diagnose_with_groq", fake_groq)

    client = TestClient(app)
    resp = client.post("/diagnose", files={"photo": ("leaf.jpg", b"fake-jpeg", "image/jpeg")})
    assert resp.status_code == 200
    assert resp.json()["confidence"] == 0.88
