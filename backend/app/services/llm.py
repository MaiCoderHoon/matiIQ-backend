from dataclasses import dataclass

import httpx

from config import settings

DEFAULT_SYSTEM_PROMPT = (
    "You are matiIQ, a concise, practical farming assistant for Indian farmers. "
    "Give clear, actionable advice on crops, mandi prices, soil, weather, and schemes."
)


class LLMUnavailableError(Exception):
    """Raised when all configured LLM providers fail."""


@dataclass(frozen=True)
class LLMResponse:
    text: str
    provider: str


async def call_groq(
    messages: list[dict[str, str]],
    model: str = "llama-3.3-70b-versatile",
) -> str:
    api_key = settings.require("GROQ_API_KEY")
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json={"model": model, "messages": messages},
        )
        resp.raise_for_status()
        data = resp.json()
    return data["choices"][0]["message"]["content"].strip()


async def call_gemini(
    messages: list[dict[str, str]],
    model: str = "gemini-2.0-flash",
) -> str:
    api_key = settings.require("GEMINI_API_KEY")
    prompt_text = "\n".join(f"{m['role']}: {m['content']}" for m in messages)
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            url,
            json={"contents": [{"parts": [{"text": prompt_text}]}]},
        )
        resp.raise_for_status()
        data = resp.json()
    return data["candidates"][0]["content"]["parts"][0]["text"].strip()


async def generate_reply(
    user_text: str,
    system_prompt: str = DEFAULT_SYSTEM_PROMPT,
) -> LLMResponse:
    """Try Groq (Llama) first, falling back to Gemini Flash."""
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_text},
    ]
    for name, caller in (("groq", call_groq), ("gemini", call_gemini)):
        try:
            text = await caller(messages)
            if text:
                return LLMResponse(text=text, provider=name)
        except Exception:
            continue
    raise LLMUnavailableError("All LLM providers failed")


async def transcribe_audio(
    audio_bytes: bytes,
    filename: str = "voice.m4a",
    content_type: str = "audio/m4a",
    language: str | None = None,
) -> str:
    """Transcribe voice audio using Groq Whisper."""
    api_key = settings.require("GROQ_API_KEY")
    data: dict[str, str] = {"model": "whisper-large-v3-turbo"}
    if language:
        data["language"] = language
    files = {"file": (filename, audio_bytes, content_type)}
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {api_key}"},
            data=data,
            files=files,
        )
        resp.raise_for_status()
        payload = resp.json()
    return str(payload.get("text", "")).strip()
