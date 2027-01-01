"""The phone line: Twilio calls these routes and reads the answer out.

A caller picks English or Hindi on the keypad, then asks by voice. Odia is left
out because Twilio has no Odia voice.

Made for a Twilio trial account, which ends a call after ten steps or ten
minutes, and when an answer takes over five seconds. Every key press or spoken
question is a step, so each address carries the number of its step.
"""

import base64
import hashlib
import hmac
import logging
import re
from urllib.parse import parse_qsl
from xml.etree import ElementTree as ET

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from app.db import Database, get_optional_db
from app.districts import find_district
from app.routers.whatsapp import MAX_QUESTION_CHARS
from app.services import agent
from app.services.llm import describe_error
from config import settings

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/voice", tags=["voice"])

# Twilio hangs up by itself at the tenth step. The ninth says goodbye.
LAST_STEP = 9
# How many times the language is asked for.
LANGUAGE_TRIES = 3
# Twilio waits five seconds for the whole response.
ANSWER_SECONDS = 4.0
# Under what the voices below accept in one <Say>.
MAX_SPOKEN_CHARS = 3000

_KEYS = {"1": "en", "2": "hi"}
_LOCALES = {"en": "en-IN", "hi": "hi-IN"}
_VOICES = {"en": "Google.en-IN-Standard-A", "hi": "Google.hi-IN-Standard-A"}
# Words the speech recognition should expect.
_HINTS = {
    "en": "paddy, wheat, maize, tomato, onion, mandi, price, weather, rain, soil, scheme",
    "hi": "धान, गेहूं, मक्का, टमाटर, प्याज, मंडी, भाव, मौसम, बारिश, मिट्टी, योजना",
}

_GREETING = {"en": "Namaste! Welcome to Bhoomi I Q.", "hi": "भूमि आई क्यू में आपका स्वागत है।"}
_PICK = {"en": "For English, press 1.", "hi": "हिन्दी के लिए 2 दबाएं।"}
_ASK = {
    "en": "Ask about mandi prices, weather, soil or government schemes.",
    "hi": "मंडी भाव, मौसम, मिट्टी या सरकारी योजनाओं के बारे में पूछिए।",
}
_ASK_MORE = {
    "en": "Ask another question, or hang up.",
    "hi": "दूसरा सवाल पूछिए, या फोन रख दीजिए।",
}
_NOT_HEARD = {
    "en": "Sorry, I did not hear you. Please ask again.",
    "hi": "माफ कीजिए, आवाज़ नहीं आई। कृपया फिर से पूछिए।",
}
_FAILED = {
    "en": "Sorry, I could not answer that just now.",
    "hi": "माफ कीजिए, अभी इसका जवाब नहीं दे पाया।",
}
_GOODBYE = {
    "en": "Thank you for calling. Goodbye.",
    "hi": "फोन करने के लिए धन्यवाद। नमस्ते।",
}


def _signature_ok(url: str, form: list[tuple[str, str]], header: str | None) -> bool:
    """True when [header] is Twilio's signature: the HMAC-SHA1 of the URL it
    called and the sorted form fields. With no token set, nothing is trusted."""
    token = settings.twilio_auth_token
    if not token or not header:
        return False
    signed = url + "".join(name + value for name, value in sorted(set(form)))
    expected = base64.b64encode(hmac.new(token.encode(), signed.encode(), hashlib.sha1).digest())
    return hmac.compare_digest(expected, header.strip().encode())


def _public_url(request: Request) -> str:
    """The address Twilio called. Behind Render or ngrok this server itself is
    called over plain http, and X-Forwarded-Proto has the real scheme."""
    forwarded = request.headers.get("x-forwarded-proto", "").split(",")[0].strip()
    query = request.scope["query_string"].decode("latin-1")
    return (
        f"{forwarded or request.url.scheme}://{request.headers.get('host', '')}"
        f"{request.url.path}{'?' + query if query else ''}"
    )


async def twilio_form(request: Request) -> dict[str, str]:
    """The fields Twilio sent, once its signature is checked."""
    body = (await request.body()).decode("utf-8", "replace")
    form = parse_qsl(body, keep_blank_values=True)
    if not _signature_ok(_public_url(request), form, request.headers.get("x-twilio-signature")):
        raise HTTPException(status_code=401, detail="Bad signature")
    return dict(form)


def _say(parent: ET.Element, text: str, language: str) -> None:
    say = ET.SubElement(parent, "Say", voice=_VOICES[language], language=_LOCALES[language])
    # ElementTree escapes the text, but keeps characters XML does not allow.
    say.text = re.sub(r"[^\t\n\r\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "", text)[
        :MAX_SPOKEN_CHARS
    ]


def _listen(response: ET.Element, prompt: str, language: str, step: int, silent: int = 0) -> None:
    """Ask for a spoken question. Silence comes back to /voice/answer too."""
    gather = ET.SubElement(
        response,
        "Gather",
        input="speech",
        language=_LOCALES[language],
        hints=_HINTS[language],
        speechTimeout="2",
        action=f"/voice/answer?language={language}&step={step}&silent={silent}",
        method="POST",
        actionOnEmptyResult="true",
    )
    _say(gather, prompt, language)


def _pick_language(response: ET.Element, step: int) -> None:
    gather = ET.SubElement(
        response,
        "Gather",
        input="dtmf",
        numDigits="1",
        action=f"/voice/language?step={step}",
        method="POST",
        actionOnEmptyResult="true",
    )
    for language, text in _PICK.items():
        _say(gather, text, language)


def _hang_up(response: ET.Element, *languages: str) -> None:
    for language in languages:
        _say(response, _GOODBYE[language], language)
    ET.SubElement(response, "Hangup")


def _twiml(response: ET.Element) -> Response:
    return Response(
        ET.tostring(response, encoding="utf-8", xml_declaration=True), media_type="application/xml"
    )


@router.post("/incoming", dependencies=[Depends(twilio_form)], response_class=Response)
async def incoming() -> Response:
    """A new call: greet, and ask for the language."""
    response = ET.Element("Response")
    for language, text in _GREETING.items():
        _say(response, text, language)
    _pick_language(response, step=1)
    return _twiml(response)


@router.post("/language", response_class=Response)
async def language_picked(step: int = 1, form: dict[str, str] = Depends(twilio_form)) -> Response:
    """The key that was pressed: ask for the question in that language."""
    response = ET.Element("Response")
    language = _KEYS.get(form.get("Digits", ""))
    if language:
        _listen(response, _ASK[language], language, step + 1)
    elif step < LANGUAGE_TRIES:
        _pick_language(response, step + 1)
    else:
        _hang_up(response, *_GOODBYE)
    return _twiml(response)


@router.post("/answer", response_class=Response)
async def answer(
    language: str = "en",
    step: int = 1,
    silent: int = 0,
    form: dict[str, str] = Depends(twilio_form),
    db: Database | None = Depends(get_optional_db),
) -> Response:
    """Answer a spoken question, then listen for the next one."""
    if language not in _LOCALES:
        language = "en"
    response = ET.Element("Response")
    question = form.get("SpeechResult", "").strip()
    if not question:
        # Nobody there twice in a row, or no steps left.
        if silent or step >= LAST_STEP:
            _hang_up(response, language)
        else:
            _listen(response, _NOT_HEARD[language], language, step + 1, silent=1)
        return _twiml(response)

    try:
        reply = await agent.answer(
            question[:MAX_QUESTION_CHARS],
            language=language,
            district=find_district(None),
            db=db,
            seconds=ANSWER_SECONDS,
        )
        _say(response, reply.text, language)
    except Exception as exc:  # an error page would end the call
        logger.warning("phone question not answered: %s", describe_error(exc))
        _say(response, _FAILED[language], language)
    if step >= LAST_STEP:
        _hang_up(response, language)
    else:
        _listen(response, _ASK_MORE[language], language, step + 1)
    return _twiml(response)
