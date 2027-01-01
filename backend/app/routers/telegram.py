"""The Telegram bot: Telegram calls this webhook, the agent answers.

It takes text messages and voice notes. The route answers Telegram at once and
does the slow work after the response, so Telegram does not send it again.
"""

import hmac
import json
import logging
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request

from app.db import Database, get_optional_db
from app.districts import District, find_district
from app.rate_limit import RateLimiter
from app.routers.whatsapp import MAX_QUESTION_CHARS, SeenMessages
from app.services import agent, places, telegram
from app.services.llm import describe_error, gemini_speech, transcribe_audio
from app.uploads import MAX_UPLOAD_BYTES
from config import settings

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/telegram", tags=["telegram"])

seen_updates = SeenMessages()
# Telegram's calls are not limited by address, so each chat has its own limit.
chat_limiter = RateLimiter(max_requests=settings.ai_rate_limit_per_minute)

# The language each chat chose. Also kept in the database, when there is one,
# because a free server restarts often.
_languages: dict[int, str] = {}
# The district each chat last named, so "and wheat?" after "paddy in Cuttack" still means Cuttack.
_places: dict[int, District] = {}
_MAX_PLACES = 500
# "price" or "sell" when the chat last asked that, so "and wheat?" asks it about wheat.
_topics: dict[int, str] = {}
_GREETINGS = {
    "hi", "hii", "hello", "hey", "namaste", "namaskar", "thanks", "thank you", "thankyou",
    "dhanyavad", "shukriya", "ok", "okay", "नमस्ते", "नमस्कार", "धन्यवाद", "शुक्रिया",
    "ନମସ୍କାର", "ଧନ୍ୟବାଦ",
}
_SMALL_TALK = {
    "en": "Hello! Ask me about a crop price, the weather, soil or a government scheme, and name your district or town.",
    "hi": "नमस्ते! फसल का भाव, मौसम, मिट्टी या सरकारी योजना पूछिए, और अपना जिला या शहर बताइए।",
    "or": "ନମସ୍କାର! ଫସଲ ଦର, ପାଣିପାଗ, ମାଟି କିମ୍ବା ସରକାରୀ ଯୋଜନା ପଚାରନ୍ତୁ, ଆପଣଙ୍କ ଜିଲ୍ଲା କିମ୍ବା ସହର କୁହନ୍ତୁ।",
}
_MAX_LANGUAGES = 10_000

_WELCOME = {
    "en": (
        "Namaste! I am BhoomiIQ. Ask me about mandi prices, weather, soil or government "
        "schemes. Type your question or send a voice note."
    ),
    "hi": (
        "नमस्ते! मैं BhoomiIQ हूं। मुझसे मंडी भाव, मौसम, मिट्टी या सरकारी योजनाओं के बारे में पूछें। "
        "अपना सवाल लिखें या वॉइस नोट भेजें।"
    ),
    "or": (
        "ନମସ୍କାର! ମୁଁ BhoomiIQ। ମୋତେ ମଣ୍ଡି ଦର, ପାଣିପାଗ, ମାଟି କିମ୍ବା ସରକାରୀ ଯୋଜନା ବିଷୟରେ ପଚାରନ୍ତୁ। "
        "ପ୍ରଶ୍ନ ଲେଖନ୍ତୁ କିମ୍ବା ଭଏସ୍ ନୋଟ୍ ପଠାନ୍ତୁ।"
    ),
}
_CHOICES = "/language en - English\n/language hi - हिन्दी\n/language or - ଓଡ଼ିଆ"
_LANGUAGE_SET = {
    "en": "I will answer in English.",
    "hi": "मैं हिन्दी में जवाब दूंगा।",
    "or": "ମୁଁ ଓଡ଼ିଆରେ ଉତ୍ତର ଦେବି।",
}
_NOT_HEARD = {
    "en": "I could not understand the voice note. Please send it again, or type your question.",
    "hi": "वॉइस नोट समझ नहीं आया। कृपया फिर से भेजें, या अपना सवाल लिखें।",
    "or": "ଭଏସ୍ ନୋଟ୍ ବୁଝିପାରିଲି ନାହିଁ। ଦୟାକରି ପୁଣି ପଠାନ୍ତୁ, କିମ୍ବା ପ୍ରଶ୍ନ ଲେଖନ୍ତୁ।",
}
_TOO_MANY = {
    "en": "That is a lot of questions. Please ask again in a minute.",
    "hi": "बहुत सारे सवाल आ गए। कृपया एक मिनट बाद फिर पूछें।",
    "or": "ବହୁତ ପ୍ରଶ୍ନ ଆସିଲା। ଦୟାକରି ଏକ ମିନିଟ୍ ପରେ ପୁଣି ପଚାରନ୍ତୁ।",
}
_ASK_STATE = {
    "en": "More than one state has this place: {states}. Ask again and add the state name.",
    "hi": "यह जगह एक से ज़्यादा राज्यों में है: {states}। राज्य का नाम जोड़कर फिर पूछिए।",
    "or": "ଏହି ସ୍ଥାନ ଏକାଧିକ ରାଜ୍ୟରେ ଅଛି: {states}। ରାଜ୍ୟର ନାମ ଯୋଡ଼ି ପୁଣି ପଚାରନ୍ତୁ।",
}
_ASK_PLACE = {
    "en": "Tell me your district or town in the question, for example: paddy price in Cuttack.",
    "hi": "सवाल में अपना जिला या शहर बताइए, जैसे: कटक में धान का भाव।",
    "or": "ପ୍ରଶ୍ନରେ ଆପଣଙ୍କ ଜିଲ୍ଲା କିମ୍ବା ସହର କୁହନ୍ତୁ, ଯେପରି: କଟକରେ ଧାନ ଦର।",
}
_FAILED = {
    "en": "Sorry, I could not answer just now. Please try again.",
    "hi": "माफ कीजिए, अभी जवाब नहीं दे पाया। कृपया फिर से पूछें।",
    "or": "ଦୁଃଖିତ, ଏବେ ଉତ୍ତର ଦେଇପାରିଲି ନାହିଁ। ଦୟାକରି ପୁଣି ପଚାରନ୍ତୁ।",
}


def _secret_ok(header: str | None) -> bool:
    """With no secret set, nothing is trusted."""
    secret = settings.telegram_webhook_secret
    return bool(secret and header) and hmac.compare_digest(header.encode(), secret.encode())


async def _saved_language(chat_id: int, db: Database | None) -> str | None:
    if chat_id not in _languages and db is not None:
        try:
            rows = await db.select("telegram_chats", {"chat_id": f"eq.{chat_id}", "limit": "1"})
            if rows:
                _keep_language(chat_id, rows[0]["language"])
        except Exception as exc:
            logger.warning("telegram language not read: %s", describe_error(exc))
    return _languages.get(chat_id)


def _keep_language(chat_id: int, language: str) -> None:
    if len(_languages) >= _MAX_LANGUAGES:
        _languages.pop(next(iter(_languages)))
    _languages[chat_id] = language


async def _command(chat_id: int, text: str, db: Database | None) -> None:
    """/language sets the language. Any other command gets the welcome."""
    command, _, argument = text.partition(" ")
    # In a group Telegram writes "/language@name_of_the_bot".
    if command.partition("@")[0].lower() == "/language":
        language = argument.strip().lower()
        if language not in _LANGUAGE_SET:
            await telegram.send_text(chat_id, _CHOICES)
            return
        _keep_language(chat_id, language)
        if db is not None:
            try:
                await db.upsert(
                    "telegram_chats",
                    {"chat_id": chat_id, "language": language},
                    on_conflict="chat_id",
                )
            except Exception as exc:  # still kept in memory
                logger.warning("telegram language not stored: %s", describe_error(exc))
        await telegram.send_text(chat_id, _LANGUAGE_SET[language])
        return
    language = await _saved_language(chat_id, db)
    welcome = [_WELCOME[language]] if language else list(_WELCOME.values())
    await telegram.send_text(chat_id, "\n\n".join([*welcome, _CHOICES]))


async def _transcribe(voice: dict[str, Any], language: str | None) -> str:
    """The words in a voice note, or "" when there are none or it failed."""
    if (voice.get("file_size") or 0) > MAX_UPLOAD_BYTES:
        return ""
    try:
        audio = await telegram.download(voice["file_id"])
        # Telegram's voice notes are OGG/Opus. Their own ending, .oga, is not
        # one Groq accepts.
        return await transcribe_audio(
            audio, filename="voice.ogg", content_type="audio/ogg", language=language
        )
    except Exception as exc:
        logger.warning("telegram voice note not transcribed: %s", describe_error(exc))
        return ""


async def _question(
    chat_id: int, text: str | None, voice: dict[str, Any] | None, db: Database | None
) -> None:
    chosen = await _saved_language(chat_id, db)
    language = chosen or agent.detect_language(text or "")
    allowed, _ = chat_limiter.check(str(chat_id))
    if not allowed:
        await telegram.send_text(chat_id, _TOO_MANY[language])
        return
    if voice:
        text = await _transcribe(voice, chosen)
        if not text:
            await telegram.send_text(chat_id, _NOT_HEARD[language])
            return
        language = chosen or agent.detect_language(text)
    question = text[:MAX_QUESTION_CHARS]
    # The bot has no location, so the place must come from the question itself.
    if question.strip().lower().rstrip("!.?") in _GREETINGS:
        await telegram.send_text(chat_id, _SMALL_TALK[language])
        return
    found = await places.locate(question)
    if found.states:
        await telegram.send_text(
            chat_id, _ASK_STATE[language].format(states=", ".join(found.states))
        )
        return
    # A place that was named but not found must not be answered with an older one.
    place = found.district if found.named else _places.get(chat_id)
    if place is None:
        await telegram.send_text(chat_id, _ASK_PLACE[language])
        return
    if len(_places) >= _MAX_PLACES and chat_id not in _places:
        _places.pop(next(iter(_places)))
    _places[chat_id] = place
    intent = agent.detect_intent(question)
    asked = question
    if intent is None and agent.detect_crops(question) and chat_id in _topics:
        asked = f"{question} {_topics[chat_id]}"
    if intent in ("price", "sell"):
        if len(_topics) >= _MAX_PLACES and chat_id not in _topics:
            _topics.pop(next(iter(_topics)))
        _topics[chat_id] = intent
    elif intent is not None:
        _topics.pop(chat_id, None)
    try:
        reply = (await agent.answer(asked, language=language, district=place, db=db)).text
    except Exception as exc:
        logger.warning("telegram message not answered: %s", describe_error(exc))
        await telegram.send_text(chat_id, _FAILED[language])
        return
    await telegram.send_text(chat_id, f"🎤 {question}\n\n{reply}" if voice else reply)
    if voice and settings.gemini_api_key:
        # The text is already sent, so a failure here loses nothing.
        try:
            await telegram.send_voice(chat_id, await gemini_speech(reply))
        except Exception as exc:
            logger.warning("telegram spoken reply not sent: %s", describe_error(exc))


async def _handle(message: dict[str, Any], db: Database | None) -> None:
    """Answer one message. Nobody waits for this, so a failure is only logged,
    and never with its traceback: that holds the URL with the token."""
    chat_id = message["chat"]["id"]
    text, voice = message.get("text"), message.get("voice")
    try:
        if text and text.startswith("/"):
            await _command(chat_id, text, db)
        else:
            await _question(chat_id, text, voice, db)
    except Exception as exc:
        logger.warning("telegram reply not sent: %s", describe_error(exc))


def _message(update: Any) -> dict[str, Any] | None:
    """The message in an update, if it is a text or a voice note."""
    message = update.get("message") if isinstance(update, dict) else None
    if not isinstance(message, dict):
        return None
    chat, text, voice = message.get("chat"), message.get("text"), message.get("voice")
    if not isinstance(chat, dict) or not isinstance(chat.get("id"), int):
        return None
    if isinstance(text, str) and text.strip():
        return {"chat": chat, "text": text.strip()}
    if isinstance(voice, dict) and isinstance(voice.get("file_id"), str):
        return {"chat": chat, "voice": voice}
    return None


@router.post("/webhook")
async def receive_webhook(
    request: Request,
    background: BackgroundTasks,
    db: Database | None = Depends(get_optional_db),
) -> dict[str, str]:
    """Answer one message, after replying 200 to Telegram."""
    if not _secret_ok(request.headers.get("x-telegram-bot-api-secret-token")):
        raise HTTPException(status_code=401, detail="Bad secret token")
    try:
        update = json.loads(await request.body())
    except ValueError:
        return {"status": "ignored"}  # a 200, so Telegram does not send it again
    message = _message(update)
    if message is None or not seen_updates.add(str(update.get("update_id"))):
        return {"status": "ignored"}
    if not settings.telegram_bot_token:
        logger.warning("telegram message not answered: TELEGRAM_BOT_TOKEN is not set")
        return {"status": "ignored"}
    background.add_task(_handle, message, db)
    return {"status": "ok"}
