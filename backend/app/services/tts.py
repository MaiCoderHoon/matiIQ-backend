import logging
from dataclasses import dataclass

import httpx

from config import settings

logger = logging.getLogger(__name__)

SARVAM_URL = "https://api.sarvam.ai/text-to-speech"

# Sarvam takes a language-region code. Languages it has no voice for are not
# listed, so the app reads those aloud with the phone's own voice.
LANGUAGE_CODES = {
    "en": "en-IN",
    "hi": "hi-IN",
    "or": "od-IN",
    "bn": "bn-IN",
    "te": "te-IN",
    "mr": "mr-IN",
}

# Sarvam rejects long text, so a long answer is cut at a sentence end.
MAX_CHARS = 500


class TTSUnavailableError(Exception):
    """Raised when speech cannot be made. The text answer still works."""


@dataclass(frozen=True)
class Speech:
    audio_base64: str
    mime: str = "audio/wav"


def _clip(text: str) -> str:
    text = text.strip()
    if len(text) <= MAX_CHARS:
        return text
    cut = text[:MAX_CHARS]
    end = max(cut.rfind(mark) for mark in (".", "?", "!", "।", "\n"))
    return cut[: end + 1] if end > MAX_CHARS // 2 else cut


async def synthesize(text: str, language: str) -> Speech:
    """Turn a reply into speech with Sarvam. Raises TTSUnavailableError on any failure."""
    code = LANGUAGE_CODES.get(language)
    if code is None:
        raise TTSUnavailableError(f"no voice for language {language}")
    api_key = settings.sarvam_api_key
    if not api_key:
        raise TTSUnavailableError("SARVAM_API_KEY is not set")
    payload = {
        "text": _clip(text),
        "target_language_code": code,
        "speaker": settings.sarvam_tts_speaker,
        "model": settings.sarvam_tts_model,
    }
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                SARVAM_URL,
                headers={"api-subscription-key": api_key},
                json=payload,
            )
            resp.raise_for_status()
        audios = resp.json().get("audios") or []
    except Exception as exc:
        # Log the type and status only: the error text can echo request details.
        status = getattr(getattr(exc, "response", None), "status_code", None)
        logger.warning("sarvam tts failed: %s status=%s", type(exc).__name__, status)
        raise TTSUnavailableError("Sarvam request failed") from exc
    if not audios or not audios[0]:
        raise TTSUnavailableError("Sarvam returned no audio")
    return Speech(audio_base64=audios[0])
