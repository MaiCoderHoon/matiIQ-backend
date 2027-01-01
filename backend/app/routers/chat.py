import logging
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field

from app.db import Database, get_optional_db
from app.districts import find_district
from app.services import agent, places
from app.services.llm import describe_error, gemini_speech, transcribe_audio
from app.services.market import Crop
from app.uploads import read_upload

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/chat", tags=["chat"])

# The app's languages. The last four are drafts there.
Language = Literal["en", "hi", "or", "bn", "te", "mr"]


class ChatIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=1000)
    language: Language | None = None
    district: str | None = None
    state: str | None = None


class ChatOut(BaseModel):
    reply: str
    # The language of the reply, so the app reads it aloud in the right voice.
    # English when there is no answer in the language asked for.
    language: Language
    # "groq" or "gemini", or "rules" when the answer uses no language model.
    provider: str
    # The crop whose price card belongs under the answer, if any.
    verdictCrop: Crop | None = None


class VoiceChatOut(ChatOut):
    transcript: str


async def _answer(
    text: str,
    language: str | None,
    district: str | None,
    state: str | None,
    db: Database | None,
) -> agent.AgentReply:
    """Answer for the place the question names, or else the farmer's own."""
    language = language or agent.detect_language(text)
    own = find_district(district, state)
    found = await places.locate(text)
    place = found.district if found.named else own
    if place is None:
        # Of two places with one name, the farmer means the one in their own state.
        place = next((d for d in found.options if d.state == own.state), None)
    if place is None:
        spoken = language if language in places.ASK_PLACE else "en"
        return agent.AgentReply(places.ask(found, spoken), spoken, "rules")
    return await agent.answer(text, language=language, district=place, db=db)


@router.post("/text", response_model=ChatOut)
async def text_chat(
    body: ChatIn, db: Database | None = Depends(get_optional_db)
) -> ChatOut:
    """Answer a typed question from live prices, weather, soil and schemes."""
    text = body.text.strip()
    if not text:
        raise HTTPException(status_code=422, detail="The question is empty")
    reply = await _answer(text, body.language, body.district, body.state, db)
    return ChatOut(
        reply=reply.text,
        language=reply.language,
        provider=reply.provider,
        verdictCrop=reply.verdict_crop,
    )


@router.post("/voice", response_model=VoiceChatOut)
async def voice_chat(
    audio: UploadFile = File(...),
    language: Language | None = Form(default=None),
    district: str | None = Form(default=None),
    state: str | None = Form(default=None),
    db: Database | None = Depends(get_optional_db),
) -> VoiceChatOut:
    """Transcribe a spoken question with Whisper, then answer it like /chat/text."""
    audio_bytes = await read_upload(audio, empty="Audio file is empty")
    try:
        transcript = await transcribe_audio(
            audio_bytes=audio_bytes,
            filename=audio.filename or "voice.m4a",
            content_type=audio.content_type or "audio/m4a",
            language=language,
        )
    except Exception as exc:
        logger.warning("transcription failed: %s", describe_error(exc))
        raise HTTPException(status_code=503, detail="Transcription service unavailable") from exc
    if not transcript:
        raise HTTPException(status_code=422, detail="Could not transcribe audio")

    reply = await _answer(transcript, language, district, state, db)
    return VoiceChatOut(
        transcript=transcript,
        reply=reply.text,
        language=reply.language,
        provider=reply.provider,
        verdictCrop=reply.verdict_crop,
    )


class SpeakIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=1000)
    language: Language


# Answers already read out, so hearing one again costs no quota.
_SPOKEN_MAX = 30
_spoken: dict[str, bytes] = {}


@router.post("/speak", response_class=Response)
async def speak(body: SpeakIn) -> Response:
    """An answer read aloud, as WAV. Only for Odia, which phones have no voice
    for. For any other language the app uses the phone's own voice."""
    if body.language != "or":
        raise HTTPException(status_code=501, detail="Use the phone's voice")
    audio = _spoken.get(body.text)
    if audio is None:
        try:
            audio = await gemini_speech(body.text)
        except Exception as exc:
            logger.warning("speech failed: %s", describe_error(exc))
            raise HTTPException(status_code=503, detail="Speech service unavailable") from exc
        if len(_spoken) >= _SPOKEN_MAX:
            _spoken.pop(next(iter(_spoken)))
        _spoken[body.text] = audio
    return Response(content=audio, media_type="audio/wav")
