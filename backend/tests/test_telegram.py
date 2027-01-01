import asyncio
import io
import itertools
import json
import logging
import wave

import httpx
import pytest
from fastapi.testclient import TestClient

from app.db import get_optional_db
from app.main import app, rate_limiter
from app.memory_db import InMemoryDb
from app.routers import telegram as telegram_router
from app.services import agent
from config import settings
from scripts import set_telegram_webhook

TOKEN = "123456:secret-bot-token"
SECRET = "webhook-secret"
CHAT = 77
_ids = itertools.count(1)


def _wav() -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as recording:
        recording.setnchannels(1)
        recording.setsampwidth(2)
        recording.setframerate(24000)
        recording.writeframes(b"\0\1" * 12000)
    return out.getvalue()


class FakeTelegram:
    """Stands in for api.telegram.org. Holds the calls made to it."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, httpx.Request]] = []
        self.failing: set[str] = set()

    async def handle(self, request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.telegram.org"
        if request.url.path == f"/file/bot{TOKEN}/voice/file_1.oga":
            return httpx.Response(200, content=b"OggS", request=request)
        prefix, method = request.url.path.rsplit("/", 1)
        assert prefix == f"/bot{TOKEN}"
        await request.aread()
        self.calls.append((method, request))
        if method in self.failing:
            return httpx.Response(500, request=request)
        result = {"file_path": "voice/file_1.oga"} if method == "getFile" else True
        return httpx.Response(200, json={"ok": True, "result": result}, request=request)

    def sent(self, method: str) -> list[httpx.Request]:
        return [request for name, request in self.calls if name == method]

    @property
    def texts(self) -> list[str]:
        return [json.loads(r.content)["text"] for r in self.sent("sendMessage")]


@pytest.fixture(autouse=True)
def api(monkeypatch) -> FakeTelegram:
    fake = FakeTelegram()

    async def handle(self, request, **kwargs):
        return await fake.handle(request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    return fake


@pytest.fixture(autouse=True)
def fresh_bot(monkeypatch) -> None:
    monkeypatch.setattr(telegram_router, "_places", {})
    monkeypatch.setattr(telegram_router, "_topics", {})
    monkeypatch.setattr(settings, "telegram_bot_token", TOKEN)
    monkeypatch.setattr(settings, "telegram_webhook_secret", SECRET)
    monkeypatch.setattr(telegram_router.chat_limiter, "max_requests", 6)
    for state in (
        telegram_router.seen_updates,
        telegram_router.chat_limiter,
    ):
        state.reset()
    telegram_router._languages.clear()


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture
def asked(monkeypatch) -> list[tuple[str, str]]:
    """Fakes the agent. Holds the questions it was asked, with the language."""
    questions: list[tuple[str, str]] = []

    async def fake_answer(text, *, language, **kwargs):
        questions.append((text, language))
        return agent.AgentReply(text="Paddy is Rs 2090.", language=language, provider="rules")

    monkeypatch.setattr(agent, "answer", fake_answer)
    return questions


@pytest.fixture
def heard(monkeypatch) -> list[dict]:
    """Fakes the transcription. Holds what it was given."""
    given: list[dict] = []

    async def fake_transcribe(audio_bytes, **kwargs):
        given.append({"audio": audio_bytes, **kwargs})
        return "बरगढ़ में धान का भाव"

    monkeypatch.setattr(telegram_router, "transcribe_audio", fake_transcribe)
    return given


def _update(**message) -> dict:
    return {"update_id": next(_ids), "message": {"chat": {"id": CHAT}, **message}}


def _voice(**fields) -> dict:
    return _update(voice={"file_id": "f1", "mime_type": "audio/ogg", "file_size": 4, **fields})


def _post(client: TestClient, payload, secret: str | bytes | None = SECRET):
    content = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    headers = {} if secret is None else {"X-Telegram-Bot-Api-Secret-Token": secret}
    return client.post("/telegram/webhook", content=content, headers=headers)


# The secret ----------------------------------------------------------------


@pytest.mark.parametrize("secret", ["wrong", "", b"\xe9", None])
def test_a_wrong_or_missing_secret_is_refused(client, api, asked, secret) -> None:
    assert _post(client, _update(text="paddy price in Bargarh?"), secret).status_code == 401
    assert asked == [] and api.calls == []


@pytest.mark.parametrize("unset", [None, ""])
def test_nothing_is_trusted_when_no_secret_is_set(client, api, asked, monkeypatch, unset) -> None:
    monkeypatch.setattr(settings, "telegram_webhook_secret", unset)
    for secret in (SECRET, "", None):
        assert _post(client, _update(text="paddy price in Bargarh?"), secret).status_code == 401
    assert asked == [] and api.calls == []


# Text ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, language", [("paddy price in Bargarh?", "en"), ("बरगढ़ में धान का भाव", "hi"), ("ଧାନ ଦାମ Bargarh", "or")]
)
def test_a_text_message_is_answered_in_its_own_language(client, api, asked, text, language) -> None:
    assert _post(client, _update(text=text)).status_code == 200
    assert asked == [(text, language)]
    assert json.loads(api.sent("sendMessage")[0].content) == {
        "chat_id": CHAT,
        "text": "Paddy is Rs 2090.",
    }
    assert api.sent("sendVoice") == []


def test_the_answer_is_the_same_as_in_the_app(client, api, demo_db) -> None:
    app.dependency_overrides[get_optional_db] = lambda: demo_db
    _post(client, _update(text="paddy price in Bargarh?"))
    # No weather and no model here: both give the fixed sentences.
    assert api.texts == [client.post("/chat/text", json={"text": "paddy price in Bargarh?"}).json()["reply"]]


def test_a_repeated_update_is_answered_once(client, api, asked) -> None:
    update = _update(text="paddy price in Bargarh?")
    assert [_post(client, update).status_code for _ in range(3)] == [200] * 3
    assert len(asked) == 1 and len(api.texts) == 1


def test_a_long_question_and_answer_are_cut(client, api, monkeypatch) -> None:
    async def long_answer(text, **kwargs):
        return agent.AgentReply(text="x" * 9000, language="en", provider="rules")

    monkeypatch.setattr(agent, "answer", long_answer)
    _post(client, _update(text="paddy price in Bargarh " + "y" * 4000))
    assert len(api.texts[0]) == 4096


def test_a_failing_agent_gets_an_apology(client, api, monkeypatch) -> None:
    async def broken(text, **kwargs):
        raise RuntimeError("down")

    monkeypatch.setattr(agent, "answer", broken)
    assert _post(client, _update(text="paddy price in Bargarh?")).status_code == 200
    assert api.texts == [telegram_router._FAILED["en"]]


def test_nothing_is_asked_without_a_bot_token(client, api, asked, monkeypatch) -> None:
    monkeypatch.setattr(settings, "telegram_bot_token", None)
    assert _post(client, _update(text="paddy price in Bargarh?")).status_code == 200
    assert asked == [] and api.calls == []


@pytest.mark.parametrize(
    "payload",
    [
        b"not json",
        {},
        [],
        {"update_id": 1, "message": "nope"},
        {"update_id": 2, "message": {"text": "no chat"}},
        {"update_id": 3, "edited_message": {"chat": {"id": CHAT}, "text": "edited"}},
        {"update_id": 4, "message": {"chat": {"id": CHAT}, "text": "   "}},
        {"update_id": 5, "message": {"chat": {"id": CHAT}, "photo": [{}]}},
    ],
)
def test_anything_else_is_acknowledged_and_ignored(client, api, asked, payload) -> None:
    assert _post(client, payload).status_code == 200
    assert asked == [] and api.calls == []


def test_the_token_is_never_logged(client, api, asked, heard, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    _post(client, _update(text="paddy price in Bargarh?"))
    _post(client, _voice())
    api.failing = {"sendMessage", "getFile"}
    _post(client, _update(text="paddy price in Bargarh?"))
    _post(client, _voice())
    assert "telegram reply not sent: HTTP 500" in caplog.text
    assert TOKEN not in caplog.text


# Voice notes ---------------------------------------------------------------


def test_a_voice_note_gets_its_transcript_and_the_answer(client, api, asked, heard) -> None:
    assert _post(client, _voice()).status_code == 200
    assert heard == [
        {
            "audio": b"OggS",
            "filename": "voice.ogg",
            "content_type": "audio/ogg",
            "language": None,
        }
    ]
    assert asked == [("बरगढ़ में धान का भाव", "hi")]
    assert api.texts == ["🎤 बरगढ़ में धान का भाव\n\nPaddy is Rs 2090."]


def test_a_voice_note_is_also_answered_aloud(client, api, asked, heard, monkeypatch) -> None:
    async def speech(text):
        assert text == "Paddy is Rs 2090."
        return _wav()

    monkeypatch.setattr(settings, "gemini_api_key", "key")
    monkeypatch.setattr(telegram_router, "gemini_speech", speech)
    _post(client, _voice())
    assert [name for name, _ in api.calls] == ["getFile", "sendMessage", "sendVoice"]
    body = api.sent("sendVoice")[0].content
    assert b'filename="answer.mp3"' in body and str(CHAT).encode() in body


def test_the_text_goes_out_when_speech_fails(client, api, asked, heard, monkeypatch) -> None:
    async def no_speech(text):
        raise RuntimeError("quota")

    monkeypatch.setattr(settings, "gemini_api_key", "key")
    monkeypatch.setattr(telegram_router, "gemini_speech", no_speech)
    assert _post(client, _voice()).status_code == 200
    assert len(api.texts) == 1 and api.sent("sendVoice") == []


@pytest.mark.parametrize("problem", ["silence", "provider", "download", "too large"])
def test_a_voice_note_that_cannot_be_read_asks_again(
    client, api, asked, heard, monkeypatch, problem
) -> None:
    async def transcribe(audio_bytes, **kwargs):
        if problem == "provider":
            raise RuntimeError("down")
        return ""

    if problem in ("silence", "provider"):
        monkeypatch.setattr(telegram_router, "transcribe_audio", transcribe)
    if problem == "download":
        api.failing = {"getFile"}
    voice = _voice(file_size=9 * 1024 * 1024) if problem == "too large" else _voice()
    assert _post(client, voice).status_code == 200
    assert asked == [] and heard == []
    assert api.texts == [telegram_router._NOT_HEARD["en"]]


# Commands ------------------------------------------------------------------


def test_start_welcomes_in_every_language_until_one_is_chosen(client, api, asked) -> None:
    _post(client, _update(text="/start"))
    assert all(text in api.texts[0] for text in telegram_router._WELCOME.values())
    _post(client, _update(text="/language hi"))
    _post(client, _update(text="/start"))
    assert telegram_router._WELCOME["hi"] in api.texts[2]
    assert telegram_router._WELCOME["en"] not in api.texts[2]
    assert asked == []


def test_the_chosen_language_is_used_for_text_and_voice(client, api, asked, heard) -> None:
    _post(client, _update(text="/language@bhoomi_bot OR"))
    assert api.texts == [telegram_router._LANGUAGE_SET["or"]]
    _post(client, _update(text="paddy price in Bargarh?"))
    _post(client, _voice())
    assert [language for _, language in asked] == ["or", "or"]
    assert heard[0]["language"] == "or"


def test_the_choice_is_only_for_that_chat(client, api, asked) -> None:
    _post(client, _update(text="/language hi"))
    _post(client, _update(text="paddy price in Bargarh?", chat={"id": 88}))
    assert asked == [("paddy price in Bargarh?", "en")]


@pytest.mark.parametrize("text", ["/language", "/language fr"])
def test_language_without_a_known_one_lists_the_choices(client, api, asked, text) -> None:
    _post(client, _update(text=text))
    assert api.texts == [telegram_router._CHOICES]


def test_the_choice_survives_a_restart(client, api, asked) -> None:
    db = InMemoryDb()
    app.dependency_overrides[get_optional_db] = lambda: db
    _post(client, _update(text="/language or"))
    _post(client, _update(text="/language hi"))
    assert [(r["chat_id"], r["language"]) for r in db.tables["telegram_chats"]] == [(CHAT, "hi")]
    telegram_router._languages.clear()
    _post(client, _update(text="paddy price in Bargarh?"))
    assert asked == [("paddy price in Bargarh?", "hi")]


def test_the_choice_works_when_the_database_does_not(client, api, asked) -> None:
    class BrokenDb:
        async def select(self, *args, **kwargs):
            raise RuntimeError("no table")

        upsert = select

    app.dependency_overrides[get_optional_db] = BrokenDb
    _post(client, _update(text="weather in Bargarh?"))
    _post(client, _update(text="/language hi"))
    _post(client, _update(text="weather in Bargarh?"))
    assert asked == [("weather in Bargarh?", "en"), ("weather in Bargarh?", "hi")]


# Limits --------------------------------------------------------------------


def test_real_calls_are_not_limited_by_address_but_others_are(client, api, asked) -> None:
    rate_limiter.max_requests = 2
    for chat in range(5):
        assert _post(client, _update(text="hi", chat={"id": chat})).status_code == 200
    statuses = [_post(client, _update(text="hi"), "wrong").status_code for _ in range(3)]
    assert statuses == [401, 401, 429]
    # Someone else's bad calls never stop the real ones.
    assert _post(client, _update(text="hi")).status_code == 200
    assert client.get("/health").status_code == 429


def test_one_chat_cannot_use_up_the_ai_quota(client, api, asked, monkeypatch) -> None:
    monkeypatch.setattr(telegram_router.chat_limiter, "max_requests", 2)
    for _ in range(3):
        _post(client, _update(text="paddy price in Bargarh?"))
    assert len(asked) == 2
    assert api.texts[2] == telegram_router._TOO_MANY["en"]
    _post(client, _update(text="paddy price in Bargarh?", chat={"id": 88}))
    assert len(asked) == 3


# The setup script ----------------------------------------------------------


def test_the_script_registers_the_webhook_with_the_secret(api, capsys) -> None:
    assert asyncio.run(set_telegram_webhook.main(["https://example.com/"])) == 0
    assert json.loads(api.sent("setWebhook")[0].content) == {
        "url": "https://example.com/telegram/webhook",
        "secret_token": SECRET,
        "allowed_updates": ["message"],
    }
    api.failing = {"setWebhook"}
    assert asyncio.run(set_telegram_webhook.main(["https://example.com"])) == 1
    printed = capsys.readouterr().out
    assert TOKEN not in printed and SECRET not in printed


@pytest.mark.parametrize(
    "args, secret",
    [([], SECRET), (["http://example.com"], SECRET), (["https://a.b"], None), (["https://a.b"], "a b")],
)
def test_the_script_stops_on_bad_settings(api, monkeypatch, args, secret) -> None:
    monkeypatch.setattr(settings, "telegram_webhook_secret", secret)
    assert asyncio.run(set_telegram_webhook.main(args)) == 1
    assert api.calls == []


def test_a_chat_keeps_its_place_for_a_follow_up(client, api, monkeypatch) -> None:
    places, texts = [], []

    async def answer(text, *, district, **kwargs):
        texts.append(text)
        places.append(district.names["english"])
        return agent.AgentReply(text="ok", language="en", provider="rules")

    monkeypatch.setattr(agent, "answer", answer)
    _post(client, _update(text="paddy price in Cuttack"))
    _post(client, _update(text="and wheat?"))
    assert places == ["Cuttack", "Cuttack"]
    assert texts[1] == "and wheat? price"
    assert agent.detect_intent(texts[1]) == "price"


def test_a_greeting_gets_a_friendly_reply(client, api, asked) -> None:
    _post(client, _update(text="hello!"))
    assert asked == []
    assert api.texts == [telegram_router._SMALL_TALK["en"]]


@pytest.mark.parametrize(
    "text, language",
    [("or", "or"), ("Odia", "or"), ("ଓଡ଼ିଆ", "or"), ("/or", "or"), ("/hi", "hi"),
     ("hindi", "hi"), ("English", "en"), ("/language odia", "or")],
)
def test_a_language_can_be_picked_in_one_word(client, api, asked, text, language) -> None:
    _post(client, _update(text=text))
    assert api.texts == [telegram_router._LANGUAGE_SET[language]]
    assert asked == []


def test_hi_is_still_a_greeting(client, api) -> None:
    _post(client, _update(text="hi"))
    assert api.texts == [telegram_router._SMALL_TALK["en"]]
