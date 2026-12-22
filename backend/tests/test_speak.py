import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import tts
from config import settings

client = TestClient(app)


class FakeResponse:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self._body = body if body is not None else {"audios": ["QUJD"]}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                "bad", request=httpx.Request("POST", tts.SARVAM_URL), response=self
            )

    def json(self):
        return self._body


def fake_client(response, sent):
    class FakeClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, json=None):
            sent.update(url=url, headers=headers, json=json)
            return response

    return FakeClient


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setattr(settings, "sarvam_api_key", "test-key")


def test_speak_returns_audio(key, monkeypatch):
    sent = {}
    monkeypatch.setattr(tts.httpx, "AsyncClient", fake_client(FakeResponse(), sent))
    resp = client.post("/chat/speak", json={"text": "Namaste", "language": "or"})
    assert resp.status_code == 200
    assert resp.json() == {"audioBase64": "QUJD", "mime": "audio/wav"}
    assert sent["headers"] == {"api-subscription-key": "test-key"}
    assert sent["json"]["target_language_code"] == "od-IN"


def test_speak_without_key_is_503():
    resp = client.post("/chat/speak", json={"text": "Hello"})
    assert resp.status_code == 503


def test_speak_when_sarvam_fails_is_503(key, monkeypatch):
    monkeypatch.setattr(tts.httpx, "AsyncClient", fake_client(FakeResponse(500), {}))
    resp = client.post("/chat/speak", json={"text": "Hello"})
    assert resp.status_code == 503
    assert "test-key" not in resp.text


def test_speak_with_no_audio_is_503(key, monkeypatch):
    monkeypatch.setattr(tts.httpx, "AsyncClient", fake_client(FakeResponse(body={"audios": []}), {}))
    assert client.post("/chat/speak", json={"text": "Hello"}).status_code == 503


def test_long_text_is_cut_at_a_sentence():
    text = "Price is good. " * 100
    clipped = tts._clip(text)
    assert len(clipped) <= tts.MAX_CHARS and clipped.endswith(".")


def test_text_chat_still_works_without_sarvam():
    resp = client.post("/chat/text", json={"text": "hello"})
    assert resp.status_code in (200, 503)
