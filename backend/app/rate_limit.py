import ipaddress
import time
from collections import defaultdict, deque

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

from app.errors import error_response
from config import settings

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


def _address_header() -> str:
    if settings.client_ip_header is not None:
        return settings.client_ip_header.strip()
    return "cf-connecting-ip" if settings.render else ""


def _client_ip(request: Request) -> str:
    """The caller's address, from the header the proxy sets or else from the
    connection. X-Forwarded-For is not read: a proxy adds to what the caller
    sent, so the caller can put anything in it."""
    header = _address_header()
    values = request.headers.getlist(header) if header else []
    if len(values) == 1:
        try:
            return str(ipaddress.ip_address(values[0].strip()))
        except ValueError:
            pass
    return request.client.host if request.client else "unknown"


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Limits every route per IP. The routes in [ai_paths] also have a lower
    limit, each its own, because they spend the free AI quota."""

    def __init__(
        self, app, limiter: RateLimiter, ai_limiter: RateLimiter, ai_paths: frozenset[str]
    ) -> None:
        super().__init__(app)
        self.limiter = limiter
        self.ai_limiter = ai_limiter
        self.ai_paths = ai_paths

    async def dispatch(self, request: Request, call_next) -> Response:
        ip = _client_ip(request)
        allowed, retry_after = self.limiter.check(ip)
        path = request.url.path
        if allowed and path in self.ai_paths:
            allowed, retry_after = self.ai_limiter.check(f"{ip} {path}")
        if not allowed:
            return error_response(
                429,
                f"Too many requests. Try again in {retry_after} seconds.",
                headers={"Retry-After": str(retry_after)},
            )
        return await call_next(request)
