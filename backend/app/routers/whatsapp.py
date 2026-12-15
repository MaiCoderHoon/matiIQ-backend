"""The WhatsApp text bot: Meta calls this webhook, the agent answers.

Meta sends a message here, and the reply goes back through the Cloud API. Only
text messages are answered for now. The route answers Meta at once and does the
slow work (the agent, then the send) after the response, so Meta does not retry.
"""

import hashlib
import hmac
import json
import logging
from collections.abc import Iterator
from typing import Any

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse

from app.db import Database, get_optional_db
from app.routers.chat import ChatIn, text_chat
from app.services.llm import describe_error
from config import settings

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/whatsapp", tags=["whatsapp"])

GRAPH_URL = "https://graph.facebook.com"
# What /chat/text accepts, and what WhatsApp allows in one text message.
MAX_QUESTION_CHARS = 1000
MAX_REPLY_CHARS = 4096

Incoming = tuple[str, str]  # (sender's WhatsApp number, text)


def _signature_ok(raw_body: bytes, header: str | None) -> bool:
    """True when [header] is "sha256=" and the HMAC-SHA256 of the body made
    with the app secret. With no secret set, nothing is trusted."""
    secret = settings.whatsapp_app_secret
    prefix = "sha256="
    if not secret or not header or not header.startswith(prefix):
        return False
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode(), header[len(prefix) :].strip().lower().encode())


def _dicts(value: Any) -> Iterator[dict[str, Any]]:
    """The objects in a list, and nothing if it is not one."""
    if isinstance(value, list):
        yield from (item for item in value if isinstance(item, dict))


def _text_messages(payload: Any) -> list[Incoming]:
    """The text messages in a webhook call. Every other kind (voice notes,
    images, delivery receipts) is left out."""
    found: list[Incoming] = []
    for entry in _dicts(payload.get("entry") if isinstance(payload, dict) else None):
        for change in _dicts(entry.get("changes")):
            value = change.get("value")
            for message in _dicts(value.get("messages") if isinstance(value, dict) else None):
                text = message.get("text")
                body = text.get("body") if isinstance(text, dict) else None
                sender = message.get("from")
                if message.get("type") == "text" and isinstance(body, str) and body.strip() and sender:
                    found.append((str(sender), body.strip()))
    return found


async def _send_text(to: str, body: str) -> None:
    """Send one plain text message. A failure is logged and not raised, because
    nobody is waiting on this call."""
    token, phone_number_id = settings.whatsapp_access_token, settings.whatsapp_phone_number_id
    if not token or not phone_number_id:
        logger.warning("whatsapp reply not sent: WHATSAPP_ACCESS_TOKEN or PHONE_NUMBER_ID is not set")
        return
    version = settings.whatsapp_graph_version.strip().lstrip("vV")
    payload = {
        "messaging_product": "whatsapp",
        "to": to,
        "type": "text",
        "text": {"body": body[:MAX_REPLY_CHARS], "preview_url": False},
    }
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                f"{GRAPH_URL}/v{version}/{phone_number_id}/messages",
                headers={"Authorization": f"Bearer {token}"},
                json=payload,
            )
            resp.raise_for_status()
    except httpx.HTTPError as exc:
        logger.warning("whatsapp reply not sent: %s", describe_error(exc))


async def _answer_all(messages: list[Incoming], db: Database | None) -> None:
    for sender, text in messages:
        try:
            # The same path the app's text chat takes, so the answers match.
            answer = await text_chat(ChatIn(text=text[:MAX_QUESTION_CHARS]), db)
            await _send_text(sender, answer.reply)
        except Exception as exc:  # one bad message must not stop the rest
            logger.warning("whatsapp message not answered: %s", describe_error(exc))


@router.get("/webhook", response_class=PlainTextResponse)
def verify_webhook(
    token: str | None = Query(default=None, alias="hub.verify_token"),
    challenge: str | None = Query(default=None, alias="hub.challenge"),
) -> PlainTextResponse:
    """Meta's check when the webhook URL is registered: echo the challenge back
    if the token is the one set in WHATSAPP_VERIFY_TOKEN."""
    expected = settings.whatsapp_verify_token
    if expected and token and challenge is not None and hmac.compare_digest(
        token.encode(), expected.encode()
    ):
        return PlainTextResponse(challenge)
    raise HTTPException(status_code=403, detail="Verification failed")


@router.post("/webhook")
async def receive_webhook(
    request: Request,
    background: BackgroundTasks,
    db: Database | None = Depends(get_optional_db),
) -> dict[str, str]:
    """Answer each text message, after replying 200 to Meta."""
    signature = request.headers.get("x-hub-signature-256")
    if not signature:
        raise HTTPException(status_code=401, detail="Missing signature")
    raw_body = await request.body()
    if not _signature_ok(raw_body, signature):
        raise HTTPException(status_code=401, detail="Bad signature")

    try:
        payload = json.loads(raw_body)
    except ValueError:
        return {"status": "ignored"}  # a 200, so Meta does not send it again
    messages = _text_messages(payload)
    if messages:
        background.add_task(_answer_all, messages, db)
    return {"status": "ok"}
