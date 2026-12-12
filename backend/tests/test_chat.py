from fastapi.testclient import TestClient

from app.main import app
from app.routers import chat as chat_router
from app.services import llm as llm_service


def test_voice_chat_empty_audio_returns_400() -> None:
    client = TestClient(app)
    resp = client.post("/chat/voice", files={"audio": ("voice.m4a", b"", "audio/m4a")})
    assert resp.status_code == 400


def test_voice_chat_uses_groq_first(monkeypatch) -> None:
    async def fake_transcribe(**kwargs):
        return "What is the paddy price today?"

    async def fake_groq(messages, model="llama-3.3-70b-versatile"):
        return "Bargarh mandi is Rs 2090 per quintal."

    async def fail_gemini(messages, model="gemini-2.0-flash"):
        raise AssertionError("Gemini should not be called when Groq succeeds")

    monkeypatch.setattr(chat_router, "transcribe_audio", fake_transcribe)
    monkeypatch.setattr(llm_service, "call_groq", fake_groq)
    monkeypatch.setattr(llm_service, "call_gemini", fail_gemini)

    client = TestClient(app)
    resp = client.post("/chat/voice", files={"audio": ("voice.m4a", b"audio-bytes", "audio/m4a")})
    assert resp.status_code == 200
    assert resp.json() == {
        "transcript": "What is the paddy price today?",
        "reply": "Bargarh mandi is Rs 2090 per quintal.",
        "provider": "groq",
    }


def test_voice_chat_falls_back_to_gemini(monkeypatch) -> None:
    async def fake_transcribe(**kwargs):
        return "Should I spray today?"

    async def fail_groq(messages, model="llama-3.3-70b-versatile"):
        raise RuntimeError("Groq unavailable")

    async def fake_gemini(messages, model="gemini-2.0-flash"):
        return "Avoid spraying if rain is expected."

    monkeypatch.setattr(chat_router, "transcribe_audio", fake_transcribe)
    monkeypatch.setattr(llm_service, "call_groq", fail_groq)
    monkeypatch.setattr(llm_service, "call_gemini", fake_gemini)

    client = TestClient(app)
    resp = client.post("/chat/voice", files={"audio": ("voice.m4a", b"audio-bytes", "audio/m4a")})
    assert resp.status_code == 200
    assert resp.json() == {
        "transcript": "Should I spray today?",
        "reply": "Avoid spraying if rain is expected.",
        "provider": "gemini",
    }
