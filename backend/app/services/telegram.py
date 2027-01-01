"""Calls to the Telegram Bot API.

The bot token is part of every URL here, so neither a URL nor an httpx error
message may be logged. Log errors with describe_error only.
"""

import asyncio
import io
import logging
import wave
from typing import Any

import httpx
import lameenc

from config import settings

API_URL = "https://api.telegram.org"
# What Telegram allows in one text message.
MAX_TEXT_CHARS = 4096


def _has_no_token(record: logging.LogRecord) -> bool:
    return "/bot" not in record.getMessage()


# httpx logs the URL of every request at INFO.
logging.getLogger("httpx").addFilter(_has_no_token)


async def call(method: str, **request: Any) -> Any:
    """Call a Bot API method and return its "result"."""
    token = settings.require("TELEGRAM_BOT_TOKEN")
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(f"{API_URL}/bot{token}/{method}", **request)
        resp.raise_for_status()
    return resp.json()["result"]


async def send_text(chat_id: int, text: str) -> None:
    await call("sendMessage", json={"chat_id": chat_id, "text": text[:MAX_TEXT_CHARS]})


async def download(file_id: str) -> bytes:
    """A file someone sent to the bot."""
    path = (await call("getFile", json={"file_id": file_id}))["file_path"]
    token = settings.require("TELEGRAM_BOT_TOKEN")
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(f"{API_URL}/file/bot{token}/{path}")
        resp.raise_for_status()
    return resp.content


async def send_voice(chat_id: int, wav: bytes) -> None:
    """Send a WAV recording as a voice message."""
    mp3 = await asyncio.to_thread(_to_mp3, wav)
    await call(
        "sendVoice",
        data={"chat_id": str(chat_id)},
        files={"voice": ("answer.mp3", mp3, "audio/mpeg")},
    )


def _to_mp3(wav: bytes) -> bytes:
    """Telegram plays OGG, MP3 and M4A as a voice message, but not WAV."""
    with wave.open(io.BytesIO(wav)) as recording:
        encoder = lameenc.Encoder()
        encoder.set_bit_rate(64)
        encoder.set_in_sample_rate(recording.getframerate())
        encoder.set_channels(recording.getnchannels())
        encoder.silence()
        sound = recording.readframes(recording.getnframes())
    return bytes(encoder.encode(sound) + encoder.flush())
