import hashlib
import hmac
import itertools
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.routers import whatsapp as whatsapp_router
from app.routers.whatsapp import SeenMessages
from app.services import agent
from config import settings

SECRET = "app-secret"
VERIFY = "verify-me"
SENDER = "919876543210"
_ids = itertools.count(1)
GRAPH_URL = "https://graph.facebook.com/v23.0/1055/messages"


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture(autouse=True)
def whatsapp_settings(monkeypatch) -> None:
    monkeypatch.setattr(settings, "whatsapp_verify_token", VERIFY)
    monkeypatch.setattr(settings, "whatsapp_app_secret", SECRET)
    monkeypatch.setattr(settings, "whatsapp_access_token", "graph-token")
    monkeypatch.setattr(settings, "whatsapp_phone_number_id", "1055")


class Clock:
    """A clock the test moves by hand."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture(autouse=True)
def fresh_seen_messages(monkeypatch, clock) -> SeenMessages:
    """Each test starts with no message seen, on a clock it controls."""
    seen = SeenMessages(clock=clock)
    monkeypatch.setattr(whatsapp_router, "seen_messages", seen)
    return seen


@pytest.fixture
def asked(monkeypatch) -> list[str]:
    """Fakes the agent. Holds the questions it was asked."""
    questions: list[str] = []

    async def fake_answer(text, **kwargs):
        questions.append(text)
        return agent.AgentReply(text="Paddy is Rs 2090.", language="en", provider="rules")

    monkeypatch.setattr(agent, "answer", fake_answer)
    return questions


@pytest.fixture
def graph(monkeypatch) -> list[httpx.Request]:
    """Fakes the WhatsApp Graph API. Holds the requests sent to it."""
    sent: list[httpx.Request] = []

    async def handle(self, request, **kwargs):
        sent.append(request)
        return httpx.Response(200, json={"messages": [{"id": "wamid.1"}]})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    return sent


def _message(kind: str = "text", **fields) -> dict:
    body = {"text": {"body": "paddy price?"}} if kind == "text" else {}
    return {"from": SENDER, "id": f"wamid.{next(_ids)}", "type": kind, **body, **fields}


def _webhook(*messages: dict) -> dict:
    value = {"messaging_product": "whatsapp", "messages": list(messages)}
    return {"object": "whatsapp_business_account", "entry": [{"changes": [{"value": value}]}]}


def _sign(raw: bytes, secret: str = SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()


def _post(client: TestClient, payload, signature: str | bytes | None = ""):
    """Posts [payload] signed with the right secret. Pass a different
    [signature], or None to send no header."""
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    headers = {"Content-Type": "application/json"}
    if signature is not None:
        headers["X-Hub-Signature-256"] = signature or _sign(raw)
    return client.post("/whatsapp/webhook", content=raw, headers=headers)


# Verification --------------------------------------------------------------


def test_verification_echoes_the_challenge_as_plain_text(client) -> None:
    resp = client.get(
        "/whatsapp/webhook",
        params={"hub.mode": "subscribe", "hub.verify_token": VERIFY, "hub.challenge": "1158201444"},
    )
    assert resp.status_code == 200
    assert resp.text == "1158201444"
    assert resp.headers["content-type"].startswith("text/plain")


@pytest.mark.parametrize(
    "params",
    [
        {"hub.verify_token": "wrong", "hub.challenge": "1"},
        {"hub.verify_token": VERIFY},
        {"hub.challenge": "1"},
        {},
    ],
)
def test_verification_fails_without_the_right_token(client, params) -> None:
    assert client.get("/whatsapp/webhook", params=params).status_code == 403


def test_verification_fails_when_no_token_is_set(client, monkeypatch) -> None:
    monkeypatch.setattr(settings, "whatsapp_verify_token", None)
    resp = client.get("/whatsapp/webhook", params={"hub.verify_token": "", "hub.challenge": "1"})
    assert resp.status_code == 403


# Signature -----------------------------------------------------------------


@pytest.mark.parametrize(
    "signature",
    [
        "sha256=" + "0" * 64,
        _sign(b"another body"),
        _sign(b"{}", secret="not-the-secret"),
        "sha256=",
        "md5=abc",
        "not a signature",
        b"sha256=\xe9",
        None,
    ],
)
def test_a_bad_or_missing_signature_returns_401(client, asked, graph, signature) -> None:
    resp = _post(client, _webhook(_message()), signature=signature)
    assert resp.status_code == 401
    assert asked == [] and graph == []


def test_nothing_is_trusted_when_no_app_secret_is_set(client, monkeypatch, asked, graph) -> None:
    monkeypatch.setattr(settings, "whatsapp_app_secret", None)
    raw = json.dumps(_webhook(_message())).encode()
    for signature in (_sign(raw), _sign(raw, secret="")):
        assert _post(client, raw, signature=signature).status_code == 401
    assert asked == [] and graph == []


def test_a_signature_in_capitals_is_accepted(client, asked, graph) -> None:
    raw = json.dumps(_webhook(_message())).encode()
    signature = "sha256=" + _sign(raw).removeprefix("sha256=").upper()
    assert _post(client, raw, signature=signature).status_code == 200
    assert len(asked) == 1


# Text messages -------------------------------------------------------------


def test_a_text_message_gets_one_reply_from_the_agent(client, asked, graph) -> None:
    resp = _post(client, _webhook(_message()))
    assert resp.status_code == 200
    assert asked == ["paddy price?"]
    assert len(graph) == 1
    request = graph[0]
    assert str(request.url) == GRAPH_URL
    assert request.headers["authorization"] == "Bearer graph-token"
    assert json.loads(request.content) == {
        "messaging_product": "whatsapp",
        "to": SENDER,
        "type": "text",
        "text": {"body": "Paddy is Rs 2090.", "preview_url": False},
    }


def test_the_reply_uses_the_configured_graph_version(client, asked, graph, monkeypatch) -> None:
    monkeypatch.setattr(settings, "whatsapp_graph_version", "24.0")
    _post(client, _webhook(_message()))
    assert str(graph[0].url) == "https://graph.facebook.com/v24.0/1055/messages"


def test_every_text_message_in_a_call_is_answered(client, asked, graph) -> None:
    second = _message(**{"from": "911111111111"}, text={"body": "weather?"})
    _post(client, _webhook(_message(), second))
    assert asked == ["paddy price?", "weather?"]
    assert [json.loads(r.content)["to"] for r in graph] == [SENDER, "911111111111"]


def test_a_long_question_is_cut_to_what_the_agent_accepts(client, asked, graph) -> None:
    _post(client, _webhook(_message(text={"body": "x" * 5000})))
    assert asked == ["x" * 1000]


def test_a_failed_send_still_returns_200(client, asked, monkeypatch) -> None:
    async def refuse(self, request, **kwargs):
        return httpx.Response(401, json={"error": {"message": "bad token"}})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", refuse)
    assert _post(client, _webhook(_message())).status_code == 200
    assert len(asked) == 1


def test_a_failing_agent_does_not_stop_the_next_message(client, graph, monkeypatch) -> None:
    calls = []

    async def flaky(text, **kwargs):
        calls.append(text)
        if len(calls) == 1:
            raise RuntimeError("down")
        return agent.AgentReply(text="ok", language="en", provider="rules")

    monkeypatch.setattr(agent, "answer", flaky)
    second = _message(text={"body": "weather?"})
    assert _post(client, _webhook(_message(), second)).status_code == 200
    assert len(calls) == 2 and len(graph) == 1


def test_no_reply_is_sent_without_graph_settings(client, asked, graph, monkeypatch) -> None:
    monkeypatch.setattr(settings, "whatsapp_access_token", None)
    assert _post(client, _webhook(_message())).status_code == 200
    assert graph == []


# Everything else -----------------------------------------------------------


@pytest.mark.parametrize("kind", ["audio", "image", "document", "location", "sticker", "reaction"])
def test_other_message_types_are_ignored(client, asked, graph, kind) -> None:
    assert _post(client, _webhook(_message(kind))).status_code == 200
    assert asked == [] and graph == []


def test_only_the_text_message_in_a_mixed_call_is_answered(client, asked, graph) -> None:
    _post(client, _webhook(_message("audio"), _message(), _message("image")))
    assert asked == ["paddy price?"] and len(graph) == 1


@pytest.mark.parametrize(
    "payload",
    [
        {"entry": [{"changes": [{"value": {"statuses": [{"id": "wamid.1", "status": "read"}]}}]}]},
        {"entry": [{"changes": [{"value": {"messages": [{"type": "text", "from": SENDER}]}}]}]},
        _webhook(_message(text={"body": "   "})),
        {"entry": "nope"},
        {"entry": [None, {"changes": 3}]},
        [],
        "text",
        {},
    ],
)
def test_calls_with_no_text_message_are_acknowledged_and_ignored(client, asked, graph, payload) -> None:
    assert _post(client, payload).status_code == 200
    assert asked == [] and graph == []


def test_a_signed_body_that_is_not_json_is_acknowledged(client, asked, graph) -> None:
    assert _post(client, b"not json").status_code == 200
    assert asked == [] and graph == []


# Retries from Meta ---------------------------------------------------------


def test_a_retried_message_is_answered_once(client, asked, graph) -> None:
    payload = _webhook(_message(id="wamid.retry"))
    assert _post(client, payload).status_code == 200
    resp = _post(client, payload)
    assert resp.status_code == 200
    assert len(asked) == 1 and len(graph) == 1


def test_the_same_id_twice_in_one_call_is_answered_once(client, asked, graph) -> None:
    _post(client, _webhook(_message(id="wamid.twin"), _message(id="wamid.twin")))
    assert len(asked) == 1 and len(graph) == 1


def test_different_ids_are_each_answered(client, asked, graph) -> None:
    _post(client, _webhook(_message(id="wamid.a")))
    _post(client, _webhook(_message(id="wamid.b")))
    assert len(asked) == 2 and len(graph) == 2


def test_a_retry_with_a_new_message_answers_only_the_new_one(client, asked, graph) -> None:
    _post(client, _webhook(_message(id="wamid.a")))
    new = _message(id="wamid.b", text={"body": "weather?"})
    _post(client, _webhook(_message(id="wamid.a"), new))
    assert asked == ["paddy price?", "weather?"] and len(graph) == 2


def test_a_message_without_an_id_is_never_taken_for_a_repeat(client, asked, graph) -> None:
    payload = _webhook({"from": SENDER, "type": "text", "text": {"body": "paddy price?"}})
    _post(client, payload)
    _post(client, payload)
    assert len(asked) == 2 and len(graph) == 2


def test_a_repeat_is_not_answered_when_the_first_send_failed(client, asked, monkeypatch) -> None:
    async def refuse(self, request, **kwargs):
        return httpx.Response(500)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", refuse)
    payload = _webhook(_message(id="wamid.once"))
    _post(client, payload)
    _post(client, payload)
    assert len(asked) == 1


def test_a_message_is_answered_again_after_its_id_expires(client, asked, graph, clock) -> None:
    payload = _webhook(_message(id="wamid.old"))
    _post(client, payload)
    clock.now += whatsapp_router.SEEN_TTL_SECONDS + 1
    _post(client, payload)
    assert len(asked) == 2 and len(graph) == 2


def test_the_real_limits_are_a_thousand_ids_for_an_hour() -> None:
    assert (whatsapp_router.SEEN_MAX_IDS, whatsapp_router.SEEN_TTL_SECONDS) == (1000, 3600)
    assert (whatsapp_router.seen_messages.max_ids, whatsapp_router.seen_messages.ttl_seconds) == (
        1000,
        3600,
    )


def test_seen_messages_tells_a_first_sight_from_a_repeat(clock) -> None:
    seen = SeenMessages(clock=clock)
    assert seen.add("a") is True
    assert seen.add("a") is False
    assert seen.add("b") is True


def test_seen_messages_forgets_an_id_after_the_ttl(clock) -> None:
    seen = SeenMessages(ttl_seconds=60, clock=clock)
    seen.add("a")
    clock.now += 59
    assert seen.add("a") is False
    clock.now += 2  # 61 seconds since the first sight: a repeat does not extend it
    assert seen.add("a") is True


def test_seen_messages_drops_the_oldest_id_at_the_cap(clock) -> None:
    seen = SeenMessages(max_ids=3, clock=clock)
    for index, message_id in enumerate(["a", "b", "c"]):
        clock.now += index
        seen.add(message_id)
    assert seen.add("d") is True  # "a" is dropped to make room
    assert len(seen._expires) == 3
    assert seen.add("b") is False and seen.add("c") is False and seen.add("d") is False
    assert seen.add("a") is True  # forgotten, so it counts as new again


def test_seen_messages_never_holds_more_than_the_cap(clock) -> None:
    seen = SeenMessages(max_ids=50, clock=clock)
    for index in range(500):
        seen.add(f"id{index}")
    assert len(seen._expires) == 50


def test_seen_messages_clears_expired_ids_before_applying_the_cap(clock) -> None:
    seen = SeenMessages(max_ids=2, ttl_seconds=10, clock=clock)
    seen.add("a")
    seen.add("b")
    clock.now += 11
    assert seen.add("c") is True
    assert list(seen._expires) == ["c"]  # "a" and "b" expired, so nothing was evicted early
