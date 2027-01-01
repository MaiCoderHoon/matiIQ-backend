"""Tell Telegram where the bot runs. Once, and again when the address or the
secret changes.

Run from backend/:  python -m scripts.set_telegram_webhook https://your-server
Reads TELEGRAM_BOT_TOKEN and TELEGRAM_WEBHOOK_SECRET, and never prints them.
"""

import asyncio
import re
import sys

from app.services import telegram
from app.services.llm import describe_error
from config import settings


async def main(args: list[str]) -> int:
    if len(args) != 1 or not args[0].startswith("https://"):
        print("Usage: python -m scripts.set_telegram_webhook https://your-server")
        return 1
    if not settings.telegram_bot_token or not settings.telegram_webhook_secret:
        print("Set TELEGRAM_BOT_TOKEN and TELEGRAM_WEBHOOK_SECRET first")
        return 1
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", settings.telegram_webhook_secret):
        print("TELEGRAM_WEBHOOK_SECRET may only hold letters, digits, _ and - (256 at most)")
        return 1
    url = f"{args[0].rstrip('/')}/telegram/webhook"
    try:
        await telegram.call(
            "setWebhook",
            json={
                "url": url,
                "secret_token": settings.telegram_webhook_secret,
                "allowed_updates": ["message"],
            },
        )
    except Exception as exc:  # its message would hold the token
        print(f"Telegram refused: {describe_error(exc)}")
        return 1
    print(f"Telegram now sends messages to {url}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
