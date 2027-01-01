import time
from collections import defaultdict, deque

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

from app.errors import error_response

# Addresses kept before the idle ones are dropped, so memory cannot fill up.
_MAX_ADDRESSES = 10_000


class RateLimiter:
    """In-memory sliding window: at most [max_requests] per address."""

    def __init__(self, max_requests: int = 60, window_seconds: int = 60) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def reset(self) -> None:
        self._hits.clear()

    def check(self, key: str) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        if len(self._hits) >= _MAX_ADDRESSES and key not in self._hits:
            for idle in [k for k, hits in self._hits.items() if not hits or hits[-1] <= cutoff]:
                del self._hits[idle]
        bucket = self._hits[key]
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

        if len(bucket) >= self.max_requests:
            retry_after = max(1, int(self.window_seconds - (now - bucket[0])) + 1)
            return False, retry_after

        bucket.append(now)
        return True, 0


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Limits every route per IP. The routes in [ai_paths] also have a lower
    limit, each its own, because they spend the free AI quota.

    The routes in [webhook_paths] check a secret themselves. Telegram and Twilio
    call for many people from a few addresses, so a call they accept is not
    counted. A call they refuse is, so the limit holds for everyone else."""

    def __init__(
        self,
        app,
        limiter: RateLimiter,
        ai_limiter: RateLimiter,
        ai_paths: frozenset[str],
        webhook_paths: frozenset[str] = frozenset(),
    ) -> None:
        super().__init__(app)
        self.limiter = limiter
        self.ai_limiter = ai_limiter
        self.ai_paths = ai_paths
        self.webhook_paths = webhook_paths

    async def dispatch(self, request: Request, call_next) -> Response:
        path = request.url.path
        refused: Response | None = None
        if path in self.webhook_paths:
            response = await call_next(request)
            if response.status_code < 400:
                return response
            refused = response
        ip = _client_ip(request)
        allowed, retry_after = self.limiter.check(ip)
        if allowed and path in self.ai_paths:
            allowed, retry_after = self.ai_limiter.check(f"{ip} {path}")
        if not allowed:
            return error_response(
                429,
                f"Too many requests. Try again in {retry_after} seconds.",
                headers={"Retry-After": str(retry_after)},
            )
        return refused if refused is not None else await call_next(request)
