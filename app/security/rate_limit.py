"""Per-client token-bucket rate limiting.

Two buckets, because the costs are different by an order of magnitude:

* a **general** bucket for catalogue and comparison calls, which are pure
  in-process arithmetic;
* a **tight** bucket for ``/api/advisor``, which can reach a paid model.

A token bucket is used rather than a fixed window because it allows the natural
burst of a farmer opening the app (catalogue + board + comparison in one go)
while still capping the sustained rate.

Client identity comes from the socket address, and from ``X-Forwarded-For``
*only* when the deployment declares a trusted proxy count — otherwise anyone
could spoof the header and bypass the limit entirely.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp

__all__ = ["RateLimitMiddleware", "TokenBucketLimiter"]


@dataclass(slots=True)
class _Bucket:
    tokens: float
    updated_at: float


class TokenBucketLimiter:
    """Thread-safe token bucket keyed by client identity."""

    def __init__(
        self,
        *,
        capacity: int,
        refill_per_second: float,
        max_keys: int = 20_000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if capacity < 1:
            raise ValueError("capacity must be at least 1")
        if refill_per_second <= 0:
            raise ValueError("refill_per_second must be positive")
        self._capacity = float(capacity)
        self._refill = refill_per_second
        self._max_keys = max_keys
        self._clock = clock
        self._buckets: dict[str, _Bucket] = {}
        self._lock = threading.Lock()

    def check(self, key: str, cost: float = 1.0) -> tuple[bool, float]:
        """Try to spend ``cost`` tokens for ``key``.

        Returns:
            ``(allowed, retry_after_seconds)``. ``retry_after_seconds`` is 0
            when allowed.
        """
        now = self._clock()
        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                if len(self._buckets) >= self._max_keys:
                    self._evict(now)
                bucket = _Bucket(tokens=self._capacity, updated_at=now)
                self._buckets[key] = bucket

            elapsed = max(0.0, now - bucket.updated_at)
            bucket.tokens = min(self._capacity, bucket.tokens + elapsed * self._refill)
            bucket.updated_at = now

            if bucket.tokens >= cost:
                bucket.tokens -= cost
                return True, 0.0

            deficit = cost - bucket.tokens
            return False, round(deficit / self._refill, 1)

    def _evict(self, now: float) -> None:
        """Drop buckets that have already refilled to full; they carry no state."""
        full_again = [
            key
            for key, bucket in self._buckets.items()
            if bucket.tokens + (now - bucket.updated_at) * self._refill >= self._capacity
        ]
        for key in full_again:
            del self._buckets[key]
        if not full_again:  # pragma: no cover - only under sustained attack
            self._buckets.clear()


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(
        self,
        app: ASGIApp,
        *,
        general_per_minute: int,
        advisor_per_minute: int,
        trusted_proxy_hops: int = 0,
    ) -> None:
        super().__init__(app)
        self._general = TokenBucketLimiter(
            capacity=general_per_minute, refill_per_second=general_per_minute / 60
        )
        self._advisor = TokenBucketLimiter(
            capacity=advisor_per_minute, refill_per_second=advisor_per_minute / 60
        )
        self._trusted_proxy_hops = trusted_proxy_hops

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        path = request.url.path
        if not path.startswith("/api/"):
            return await call_next(request)

        limiter = self._advisor if path.startswith("/api/advisor") else self._general
        allowed, retry_after = limiter.check(self._client_key(request))
        if not allowed:
            request_id = getattr(request.state, "request_id", "unknown")
            return JSONResponse(
                status_code=429,
                content={
                    "error": {
                        "code": "rate_limited",
                        "message": "Too many requests. Please wait a moment and try again.",
                        "request_id": request_id,
                        "details": {"retry_after_s": retry_after},
                    }
                },
                headers={"Retry-After": str(max(1, int(retry_after)))},
            )
        return await call_next(request)

    def _client_key(self, request: Request) -> str:
        if self._trusted_proxy_hops > 0:
            forwarded = request.headers.get("x-forwarded-for")
            if forwarded:
                hops = [part.strip() for part in forwarded.split(",") if part.strip()]
                index = len(hops) - self._trusted_proxy_hops
                if 0 <= index < len(hops):
                    return hops[index]
        client = request.client
        return client.host if client else "unknown"
