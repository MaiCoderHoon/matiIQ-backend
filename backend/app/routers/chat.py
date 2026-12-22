import logging
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from app.db import Database, get_optional_db
from app.districts import find_district
from app.services import agent
from app.services.tts import TTSUnavailableError, synthesize
from app.services.llm import describe_error, transcribe_audio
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


class ChatOut(BaseModel):
    reply: str
    # The language of the reply, so the app reads it aloud in the right voice.
    # English when there is no answer in the language asked for.
    language: Language
    # "groq" or "gemini", or "rules" when the answer uses no language model.
    provider: str
    # The crop whose price card belongs under the answer, if any.
    verdictCrop: Crop | None = None


class SpeakIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000)
    language: Language = "en"


class SpeakOut(BaseModel):
    # Base64 of the audio file. Decode it and play it.
    audioBase64: str
    mime: str


class VoiceChatOut(ChatOut):
    transcript: str


async def _answer(
    text: str, language: str | None, district: str | None, db: Database | None
) -> agent.AgentReply:
    return await agent.answer(
        text,
        language=language or agent.detect_language(text),
        district=find_district(district),
        db=db,
    )


@router.post("/text", response_model=ChatOut)
async def text_chat(
    body: ChatIn, db: Database | None = Depends(get_optional_db)
) -> ChatOut:
    """Answer a typed question from live prices, weather, soil and schemes."""
    text = body.text.strip()
    if not text:
        raise HTTPException(status_code=422, detail="The question is empty")
    reply = await _answer(text, body.language, body.district, db)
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

    reply = await _answer(transcript, language, district, db)
    return VoiceChatOut(
        transcript=transcript,
        reply=reply.text,
        language=reply.language,
        provider=reply.provider,
        verdictCrop=reply.verdict_crop,
    )


@router.post("/speak", response_model=SpeakOut)
async def speak(body: SpeakIn) -> SpeakOut:
    """Read a reply aloud with Sarvam. On 503 the app keeps showing the text."""
    text = body.text.strip()
    if not text:
        raise HTTPException(status_code=422, detail="The text is empty")
    try:
        speech = await synthesize(text, body.language)
    except TTSUnavailableError as exc:
        raise HTTPException(status_code=503, detail="Speech service unavailable") from exc
    return SpeakOut(audioBase64=speech.audio_base64, mime=speech.mime)
