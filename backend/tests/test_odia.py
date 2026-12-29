import asyncio
import base64
import re

import httpx
import pytest
from fastapi.testclient import TestClient

from app.db import get_optional_db
from app.main import app
from app.routers import chat as chat_router
from app.services import agent, llm, market
from app.services.llm import LLMResponse
from app.services.market import Crop
from config import settings

NOTHING = "ମୁଁ ଏହି ବିଷୟରେ ତଥ୍ୟ ନାହିଁ।"


@pytest.fixture
def client(demo_db, monkeypatch) -> TestClient:
    async def weather(lat, lon):
        return {"daily": {"temperature_2m_max": [28.0] * 3, "precipitation_sum": [0.0, 18.0, 6.0]}}

    monkeypatch.setattr(agent, "fetch_open_meteo", weather)
    app.dependency_overrides[get_optional_db] = lambda: demo_db
    return TestClient(app)


def _ask(client, text, **extra):
    resp = client.post("/chat/text", json={"text": text, **extra})
    assert resp.status_code == 200, resp.text
    return resp.json()


@pytest.mark.parametrize(
    ("question", "intent", "crops"),
    [
        ("ମୁଁ ମୋ ଧାନ ବିକିବି କି?", "sell", [Crop.paddy]),
        ("ଏବେ ପିଆଜ ବିକ୍ରି କରିବି କି?", "sell", [Crop.onion]),
        ("ଟମାଟୋ ଦାମ କେତେ?", "price", [Crop.tomato]),
        ("ଆଜି ପାଗ କେମିତି?", "weather", []),
        ("ପିଏମ କିଷାନ ଯୋଜନା କଣ?", "schemes", []),
        ("ମୋ ମାଟିରେ କେଉଁ ଫସଲ ଭଲ?", "soil", []),
        ("ପତ୍ରରେ ଦାଗ ହୋଇଛି", "disease", []),
    ],
)
def test_odia_questions_are_understood(client, question, intent, crops) -> None:
    assert (agent.detect_intent(question), agent.detect_crops(question)) == (intent, crops)
    # With no model, the answer is still in Odia and nothing but Odia.
    body = _ask(client, question)
    assert (body["language"], body["provider"]) == ("or", "rules")
    assert re.search(r"[\u0b00-\u0b7f]", body["reply"])
    assert not re.search(r"[\u0900-\u0963]", body["reply"])


def test_a_model_that_says_it_does_not_know_is_not_used(client, monkeypatch) -> None:
    async def model(*args, **kwargs):
        return LLMResponse(text=NOTHING, provider="groq")

    monkeypatch.setattr(agent, "generate_reply", model)
    assert "₹" in _ask(client, "ଗହମ ଦାମ କେତେ?", language="or")["reply"]
    monkeypatch.setattr(
        agent,
        "support_price",
        lambda crop, day, state: market.SupportPrice(rate=3100, msp=2441, starts=day, ends=day),
    )
    assert "₹3,100" in _ask(client, "ମୁଁ ମୋ ଧାନ ବିକିବି କି?", language="or")["reply"]


def _gemini_answers(monkeypatch, body) -> list[httpx.Request]:
    seen = []

    async def handle(self, request, **kwargs):
        await request.aread()
        seen.append(request)
        return httpx.Response(200, json=body)

    monkeypatch.setattr(settings, "gemini_api_key", "key")
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    return seen


@pytest.mark.parametrize(("said", "text"), [("ଧାନ ଦାମ", "ଧାନ ଦାମ"), ("NONE", "")])
def test_odia_speech_goes_to_gemini(monkeypatch, said, text) -> None:
    seen = _gemini_answers(
        monkeypatch, {"candidates": [{"content": {"parts": [{"text": said}]}}]}
    )
    heard = asyncio.run(llm.transcribe_audio(b"x", content_type="audio/wav", language="or"))
    assert heard == text
    assert [r.url.host for r in seen] == ["generativelanguage.googleapis.com"]


def test_odia_answers_are_read_aloud_once(client, monkeypatch) -> None:
    monkeypatch.setattr(chat_router, "_spoken", {})
    audio = {"type": "audio", "data": base64.b64encode(b"RIFFwav").decode()}
    seen = _gemini_answers(monkeypatch, {"steps": [{"type": "model_output", "content": [audio]}]})
    for _ in range(2):
        resp = client.post("/chat/speak", json={"text": "ଧାନ", "language": "or"})
        assert (resp.status_code, resp.content) == (200, b"RIFFwav")
        assert resp.headers["content-type"] == "audio/wav"
    assert len(seen) == 1


def test_the_phone_reads_when_there_is_no_server_voice(client, monkeypatch) -> None:
    monkeypatch.setattr(chat_router, "_spoken", {})
    assert client.post("/chat/speak", json={"text": "hi", "language": "hi"}).status_code == 501
    assert client.post("/chat/speak", json={"text": "ଧାନ", "language": "or"}).status_code == 503


def test_a_busy_model_hands_over_to_the_next(monkeypatch) -> None:
    asked = []

    async def handle(self, request, **kwargs):
        asked.append(request.url.path.rsplit("/", 1)[-1].split(":")[0])
        if len(asked) == 1:
            return httpx.Response(503)
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "ଧାନ"}]}}]})

    monkeypatch.setattr(settings, "gemini_api_key", "key")
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    assert asyncio.run(llm.transcribe_audio(b"x", language="or")) == "ଧାନ"
    assert asked == ["gemini-3.8-flash", "gemini-3.5-flash"]


def test_alerts_come_in_odia(client) -> None:
    alerts = client.get("/alerts").json()
    assert alerts
    for alert in alerts:
        for words in (alert["titles"], alert["bodies"]):
            assert re.search(r"[\u0b00-\u0b7f]", words["odia"])
            assert not re.search(r"[\u0900-\u0963]", words["odia"])
