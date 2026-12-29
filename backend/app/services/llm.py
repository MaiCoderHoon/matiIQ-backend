import base64
import json
import logging
import re
from dataclasses import dataclass
from typing import Any

import httpx

from config import settings

logger = logging.getLogger(__name__)

GROQ_URL = "https://api.groq.com/openai/v1"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models"
GEMINI_SPEECH_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"

Messages = list[dict[str, Any]]

_BUSY = (429, 500, 503)


class LLMUnavailableError(Exception):
    """Raised when all configured LLM providers fail."""


@dataclass(frozen=True)
class LLMResponse:
    text: str
    provider: str


async def _groq_chat(payload: dict[str, Any], timeout: float) -> str:
    api_key = settings.require("GROQ_API_KEY")
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(
            f"{GROQ_URL}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json=payload,
        )
        resp.raise_for_status()
    return (resp.json()["choices"][0]["message"]["content"] or "").strip()


async def _gemini(payload: dict[str, Any], timeout: float) -> str:
    # The key goes in a header: in the URL it would end up in request logs.
    api_key = settings.require("GEMINI_API_KEY")
    models = [settings.gemini_model, *settings.gemini_backup_models.split(",")]
    async with httpx.AsyncClient(timeout=timeout) as client:
        for i, model in enumerate(models):
            resp = await client.post(
                f"{GEMINI_URL}/{model.strip()}:generateContent",
                headers={"x-goog-api-key": api_key},
                json=payload,
            )
            # A busy or used-up model says so at once, and another may answer.
            if resp.status_code not in _BUSY or i == len(models) - 1:
                break
            logger.warning("%s is busy (HTTP %s), trying the next", model, resp.status_code)
        resp.raise_for_status()
    parts = resp.json()["candidates"][0]["content"]["parts"]
    return "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()


async def call_groq(messages: Messages) -> str:
    payload: dict[str, Any] = {
        "model": settings.groq_chat_model,
        "messages": messages,
        "temperature": 0.2,
    }
    if "gpt-oss" in settings.groq_chat_model:
        # A short spoken answer does not need long reasoning, and the farmer is
        # waiting for it.
        payload["reasoning_effort"] = "low"
    return await _groq_chat(payload, timeout=20.0)


async def call_gemini(messages: Messages) -> str:
    system = "\n".join(m["content"] for m in messages if m["role"] == "system")
    user = "\n".join(m["content"] for m in messages if m["role"] != "system")
    return await _gemini(
        {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
        },
        timeout=20.0,
    )


async def generate_reply(user_text: str, system_prompt: str) -> LLMResponse:
    """Try Groq first, falling back to Gemini Flash."""
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_text},
    ]
    for name, caller in (("groq", call_groq), ("gemini", call_gemini)):
        try:
            text = await caller(messages)
        except Exception as exc:
            # Only the kind of error: the message can hold the request itself.
            logger.warning("%s chat failed: %s", name, describe_error(exc))
            continue
        if text:
            return LLMResponse(text=text, provider=name)
    raise LLMUnavailableError("All LLM providers failed")


async def groq_vision_json(prompt: str, image_b64: str, mime_type: str) -> dict[str, Any]:
    text = await _groq_chat(
        {
            "model": settings.groq_vision_model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{mime_type};base64,{image_b64}"},
                        },
                    ],
                }
            ],
            "temperature": 0,
            "response_format": {"type": "json_object"},
        },
        timeout=30.0,
    )
    return parse_json(text)


async def gemini_vision_json(prompt: str, image_b64: str, mime_type: str) -> dict[str, Any]:
    text = await _gemini(
        {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": prompt},
                        {"inline_data": {"mime_type": mime_type, "data": image_b64}},
                    ],
                }
            ],
            "generationConfig": {"responseMimeType": "application/json"},
        },
        timeout=30.0,
    )
    return parse_json(text)


def parse_json(text: str) -> dict[str, Any]:
    """The JSON object in a model's answer, with or without text around it."""
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise ValueError("No JSON object in model response")
    return json.loads(match.group(0))


async def transcribe_audio(
    audio_bytes: bytes,
    filename: str = "voice.m4a",
    content_type: str = "audio/m4a",
    language: str | None = None,
) -> str:
    """Transcribe voice audio using Groq Whisper, or Gemini for Odia."""
    if language == "or" and settings.gemini_api_key:
        try:
            return await _gemini_transcribe_odia(audio_bytes, content_type)
        except Exception as exc:
            logger.warning("gemini transcription failed: %s", describe_error(exc))
    api_key = settings.require("GROQ_API_KEY")
    data: dict[str, str] = {
        "model": settings.groq_speech_model,
        # Helps Whisper spell farm words and local places.
        "prompt": "धान, गेहूं, मक्का, टमाटर, प्याज, मंडी, क्विंटल, बरगढ़. Paddy, mandi, quintal, Bargarh, KVK."
        if language == "hi"
        else "Paddy, wheat, maize, tomato, onion, mandi, quintal, Bargarh, Sambalpur, KVK.",
    }
    # Whisper does not know Odia and would refuse the request. Without a language
    # it guesses one.
    if language and language != "or":
        data["language"] = language
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            f"{GROQ_URL}/audio/transcriptions",
            headers={"Authorization": f"Bearer {api_key}"},
            data=data,
            files={"file": (filename, audio_bytes, content_type)},
        )
        resp.raise_for_status()
    return str(resp.json().get("text", "")).strip()


async def _gemini_transcribe_odia(audio_bytes: bytes, content_type: str) -> str:
    """Whisper does not know Odia, and writes it down as another language."""
    text = await _gemini(
        {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {
                            "text": "An Odia-speaking farmer asks a question in this recording, likely about "
                            "crops, mandi prices or weather. Write down exactly what they say, in Odia "
                            "script. Reply with only their words, or NONE if nobody speaks."
                        },
                        {
                            "inline_data": {
                                "mime_type": content_type,
                                "data": base64.b64encode(audio_bytes).decode(),
                            }
                        },
                    ],
                }
            ],
            "generationConfig": {"temperature": 0},
        },
        timeout=30.0,
    )
    return "" if text.strip(" .").upper() == "NONE" else text


async def gemini_speech(text: str) -> bytes:
    """[text] read aloud, as a WAV file. The model hears the language itself."""
    api_key = settings.require("GEMINI_API_KEY")
    # The app gives up after 20 seconds.
    async with httpx.AsyncClient(timeout=18.0) as client:
        resp = await client.post(
            GEMINI_SPEECH_URL,
            headers={"x-goog-api-key": api_key},
            json={
                "model": settings.gemini_speech_model,
                "input": [{"type": "user_input", "content": [{"type": "text", "text": text}]}],
                "response_format": {"type": "audio"},
                "generation_config": {"speech_config": [{"voice": "Kore"}]},
            },
        )
        resp.raise_for_status()
    clips = [
        part["data"]
        for step in resp.json()["steps"]
        for part in step.get("content") or []
        if part.get("type") == "audio"
    ]
    return base64.b64decode(clips[-1])


def describe_error(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    return type(exc).__name__
