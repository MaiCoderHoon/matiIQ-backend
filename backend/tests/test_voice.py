import asyncio
import json
import base64
import hashlib
import hmac
import time
from urllib.parse import urlencode
from xml.etree import ElementTree as ET

import pytest
from fastapi.testclient import TestClient

from app.db import get_optional_db
from app.main import WEBHOOK_PATHS, app, rate_limiter
from app.routers import voice
from app.services import agent
from app.services.llm import LLMResponse
from config import settings

TOKEN = "twilio-token"
HOST = "https://calls.example.com"


@pytest.fixture(autouse=True)
def auth_token(monkeypatch) -> None:
    monkeypatch.setattr(settings, "twilio_auth_token", TOKEN)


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


def _sign(url: str, form: dict[str, str], token: str = TOKEN) -> str:
    signed = url + "".join(k + form[k] for k in sorted(form))
    return base64.b64encode(hmac.new(token.encode(), signed.encode(), hashlib.sha1).digest()).decode()


def _post(client: TestClient, path: str, signature: str | None = "", **form: str):
    """Calls [path] the way Twilio does through Render: signed for https, and
    received over http. Pass another [signature], or None to send none."""
    form = {"CallSid": "CA1", "From": "+919876543210", **form}
    headers = {
        "Host": HOST.removeprefix("https://"),
        "X-Forwarded-Proto": "https",
        "Content-Type": "application/x-www-form-urlencoded",
    }
    if signature is not None:
        headers["X-Twilio-Signature"] = signature or _sign(HOST + path, form)
    return client.post(path, content=urlencode(form), headers=headers)


def _xml(resp) -> ET.Element:
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/xml")
    return ET.fromstring(resp.content)


def _said(root: ET.Element) -> list[str]:
    return [say.text for say in root.iter("Say")]


def _next(root: ET.Element) -> str:
    return root.find("Gather").attrib["action"]


# The signature -------------------------------------------------------------


def test_the_signature_matches_twilios_own_example(monkeypatch) -> None:
    # From Twilio's "Validating requests" page and the tests of its libraries.
    monkeypatch.setattr(settings, "twilio_auth_token", "12345")
    form = {
        "CallSid": "CA1234567890ABCDE",
        "Digits": "1234",
        "From": "+14158675309",
        "To": "+18005551212",
        "Caller": "+14158675309",
    }
    url = "https://mycompany.com/myapp.php?foo=1&bar=2"
    assert voice._signature_ok(url, list(form.items()), "RSOYDt4T1cUTdK1PDd93/VVr8B8=")


@pytest.mark.parametrize("path", sorted(WEBHOOK_PATHS - {"/telegram/webhook"}))
@pytest.mark.parametrize("signature", ["wrong", _sign(HOST, {}), None])
def test_a_bad_or_missing_signature_is_refused(client, asked, path, signature) -> None:
    assert _post(client, path, signature, SpeechResult="paddy price").status_code == 401
    assert asked == []


def test_a_changed_query_or_field_breaks_the_signature(client, asked) -> None:
    form = {"CallSid": "CA1", "From": "+919876543210"}
    signature = _sign(f"{HOST}/voice/answer?step=9", form)
    assert _post(client, "/voice/answer?step=1", signature).status_code == 401
    signature = _sign(f"{HOST}/voice/answer", form)
    assert _post(client, "/voice/answer", signature, SpeechResult="hi").status_code == 401


@pytest.mark.parametrize("unset", [None, ""])
def test_nothing_is_trusted_when_no_token_is_set(client, asked, monkeypatch, unset) -> None:
    monkeypatch.setattr(settings, "twilio_auth_token", unset)
    form = {"CallSid": "CA1", "From": "+919876543210"}
    signature = _sign(f"{HOST}/voice/answer", form, token="")
    assert _post(client, "/voice/answer", signature).status_code == 401


# A call --------------------------------------------------------------------


def test_a_call_starts_with_a_greeting_and_the_language(client) -> None:
    root = _xml(_post(client, "/voice/incoming"))
    gather = root.find("Gather")
    assert gather.attrib["input"] == "dtmf" and gather.attrib["numDigits"] == "1"
    assert [say.attrib["language"] for say in root.iter("Say")] == ["en-IN", "hi-IN"] * 2


@pytest.mark.parametrize("key, language, locale", [("1", "en", "en-IN"), ("2", "hi", "hi-IN")])
def test_the_key_sets_the_language_of_the_call(client, asked, key, language, locale) -> None:
    root = _xml(_post(client, "/voice/language?step=1", Digits=key))
    gather = root.find("Gather")
    assert gather.attrib["input"] == "speech" and gather.attrib["language"] == locale

    root = _xml(_post(client, _next(root), SpeechResult="धान का भाव"))
    assert asked == [("धान का भाव", language)]
    assert root[0].tag == "Say" and root[0].text == "Paddy is Rs 2090."
    assert {say.attrib["language"] for say in root.iter("Say")} == {locale}
    assert root.find("Gather").attrib["language"] == locale


def test_a_wrong_key_is_asked_again_and_then_the_call_ends(client) -> None:
    path = "/voice/language?step=1"
    for digits in ("7", ""):
        root = _xml(_post(client, path, Digits=digits))
        path = _next(root)
    root = _xml(_post(client, path))
    assert root.find("Gather") is None and root[-1].tag == "Hangup"


def test_silence_is_asked_again_once_and_then_the_call_ends(client, asked) -> None:
    root = _xml(_post(client, "/voice/answer?language=hi&step=2", SpeechResult="  "))
    assert _said(root) == [voice._NOT_HEARD["hi"]]
    again = _next(root)
    root = _xml(_post(client, again))
    assert _said(root) == [voice._GOODBYE["hi"]] and root[-1].tag == "Hangup"
    assert asked == []
    # A question in between starts the count again.
    root = _xml(_post(client, again, SpeechResult="मौसम"))
    assert "silent=0" in _next(root)


def test_the_call_ends_politely_before_twilio_cuts_it_off(client, asked) -> None:
    """The trial allows ten steps, and each Gather's action is one."""
    root = _xml(_post(client, "/voice/incoming"))
    steps = 1
    root = _xml(_post(client, _next(root), Digits="1"))
    while root.find("Gather") is not None:
        root = _xml(_post(client, _next(root), SpeechResult="paddy price"))
        steps += 1
    assert steps == 9 and len(asked) == 8
    assert _said(root) == ["Paddy is Rs 2090.", voice._GOODBYE["en"]]
    assert root[-1].tag == "Hangup"


# Answers -------------------------------------------------------------------


def test_the_answer_is_the_same_as_in_the_app(client, demo_db) -> None:
    app.dependency_overrides[get_optional_db] = lambda: demo_db
    root = _xml(_post(client, "/voice/answer?language=en&step=2", SpeechResult="paddy price"))
    expected = client.post("/chat/text", json={"text": "paddy price"}).json()["reply"]
    assert "Paddy" in expected and _said(root)[0] == expected


def test_text_is_escaped_for_twiml(client, monkeypatch) -> None:
    async def tricky(text, **kwargs):
        return agent.AgentReply("<Hangup/> A & B\x0b\x00 \ud800ok", "en", "groq")

    monkeypatch.setattr(agent, "answer", tricky)
    resp = _post(client, "/voice/answer", SpeechResult="<Dial>&")
    root = _xml(resp)
    assert root[0].text == "<Hangup/> A & B ok"
    assert root.find("Hangup") is None and b"&lt;Hangup/&gt;" in resp.content


def test_a_failing_agent_does_not_end_the_call(client, monkeypatch) -> None:
    async def broken(text, **kwargs):
        raise RuntimeError("down")

    monkeypatch.setattr(agent, "answer", broken)
    root = _xml(_post(client, "/voice/answer?language=hi&step=2", SpeechResult="धान"))
    assert _said(root)[0] == voice._FAILED["hi"]
    assert root.find("Gather") is not None


def test_a_slow_model_is_replaced_by_the_fixed_sentences(client, demo_db, monkeypatch) -> None:
    app.dependency_overrides[get_optional_db] = lambda: demo_db
    expected = client.post("/chat/text", json={"text": "paddy price"}).json()["reply"]

    async def slow(*args, **kwargs):
        await asyncio.sleep(30)

    monkeypatch.setattr(agent, "generate_reply", slow)
    monkeypatch.setattr(voice, "ANSWER_SECONDS", 0.4)
    start = time.monotonic()
    root = _xml(_post(client, "/voice/answer", SpeechResult="paddy price"))
    assert time.monotonic() - start < 3
    assert _said(root)[0] == expected


def test_slow_weather_leaves_time_for_the_model(monkeypatch, demo_db) -> None:
    async def slow(*args):
        await asyncio.sleep(30)

    async def model(question, system_prompt):
        facts = json.loads(system_prompt.split("FACTS (JSON):")[1])
        assert "weather" not in facts
        market = facts["markets"][0]
        price, mandi = market["price_rupees_per_quintal"], market["at_mandi"]["english"]
        return LLMResponse(f"Wheat is ₹{price} at {mandi}.", "groq")

    monkeypatch.setattr(agent, "fetch_open_meteo", slow)
    monkeypatch.setattr(agent, "generate_reply", model)
    reply = asyncio.run(
        agent.answer(
            "wheat price",
            language="en",
            district=voice.find_district(None),
            db=demo_db,
            seconds=0.4,
        )
    )
    assert reply.provider == "groq"


def test_an_answer_is_ready_before_twilio_gives_up() -> None:
    assert voice.ANSWER_SECONDS <= 4


# Limits --------------------------------------------------------------------


def test_calls_from_twilio_are_not_limited_but_others_are(client, asked) -> None:
    rate_limiter.max_requests = 2
    for _ in range(5):
        assert _post(client, "/voice/incoming").status_code == 200
    statuses = [_post(client, "/voice/incoming", "wrong").status_code for _ in range(3)]
    assert statuses == [401, 401, 429]
    assert _post(client, "/voice/incoming").status_code == 200


def test_webhook_paths_are_real_routes() -> None:
    assert WEBHOOK_PATHS <= set(app.openapi()["paths"])
