from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.db import data_source
from app.errors import add_error_handlers
from app.rate_limit import RateLimiter, RateLimitMiddleware
from app.routers import (
    alerts,
    calendar,
    chat,
    diagnose,
    mandis,
    pools,
    schemes,
    soil,
    telegram,
    villages,
    voice,
    weather,
    whatsapp,
)
from config import settings

router = APIRouter()


@router.get("/health")
def health() -> dict[str, str | bool]:
    """Liveness check. The app reads whatsapp_calling to show its call button."""
    return {"status": "ok", "whatsapp_calling": settings.whatsapp_calling}


@router.get("/status")
def status() -> dict[str, str | bool]:
    """What this server is set up with. The app labels "demo" data as sample."""
    return {
        "data": data_source(),
        "groq": bool(settings.groq_api_key),
        "gemini": bool(settings.gemini_api_key),
    }


rate_limiter = RateLimiter(max_requests=settings.rate_limit_per_minute)
ai_rate_limiter = RateLimiter(max_requests=settings.ai_rate_limit_per_minute)
AI_PATHS = frozenset({"/diagnose", "/chat/voice", "/chat/text", "/chat/speak"})
# These refuse any call without the right secret or signature.
WEBHOOK_PATHS = frozenset(
    {"/telegram/webhook", "/voice/incoming", "/voice/language", "/voice/answer"}
)

app = FastAPI(title="BhoomiIQ Backend")
app.add_middleware(
    RateLimitMiddleware,
    limiter=rate_limiter,
    ai_limiter=ai_rate_limiter,
    ai_paths=AI_PATHS,
    webhook_paths=WEBHOOK_PATHS,
)
# Added last, so it runs first and a "429" can still be read by a web page.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
    allow_origin_regex=r"http://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)
app.add_exception_handler(pools.PoolJoinError, pools.pool_join_error_handler)
add_error_handlers(app)
app.include_router(router)
for feature in (
    mandis, pools, diagnose, soil, calendar, chat, weather, schemes, alerts, whatsapp,
    telegram, voice, villages,
):
    app.include_router(feature.router)
