from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel

from app.services.llm import LLMUnavailableError, generate_reply, transcribe_audio

router = APIRouter(prefix="/chat", tags=["chat"])


class VoiceChatOut(BaseModel):
    transcript: str
    reply: str
    provider: str


@router.post("/voice", response_model=VoiceChatOut)
async def voice_chat(
    audio: UploadFile = File(...),
    language: str | None = Form(default=None),
) -> VoiceChatOut:
    """Transcribe uploaded audio via Whisper and return an LLM reply."""
    audio_bytes = await audio.read()
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="Audio file is empty")

    try:
        transcript = await transcribe_audio(
            audio_bytes=audio_bytes,
            filename=audio.filename or "voice.m4a",
            content_type=audio.content_type or "audio/m4a",
            language=language,
        )
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Transcription service unavailable") from exc

    if not transcript:
        raise HTTPException(status_code=422, detail="Could not transcribe audio")

    try:
        llm_resp = await generate_reply(transcript)
    except LLMUnavailableError as exc:
        raise HTTPException(status_code=503, detail="LLM service unavailable") from exc

    return VoiceChatOut(
        transcript=transcript,
        reply=llm_resp.text,
        provider=llm_resp.provider,
    )
