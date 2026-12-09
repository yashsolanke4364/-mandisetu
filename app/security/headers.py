"""Security response headers and request identity.

The Content-Security-Policy here is strict and, importantly, *achievable*: the
front end ships no inline ``<script>``, no inline ``style=`` attribute and no
third-party origin, so the policy needs neither ``unsafe-inline`` nor a nonce
pipeline.  Dynamic styling is done through CSSOM custom properties, which CSP
does not restrict.

``frame-ancestors 'none'`` plus ``X-Frame-Options: DENY`` blocks clickjacking;
``form-action 'self'`` stops an injected form from posting a farmer's details
to someone else's server; ``connect-src 'self'`` means an injected script could
not exfiltrate anything even if one got in.
"""

from __future__ import annotations

import secrets
import time

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp

from app.logging_setup import get_logger

logger = get_logger(__name__)

__all__ = ["SecurityHeadersMiddleware", "RequestContextMiddleware", "build_csp"]


def build_csp(*, upgrade_insecure: bool) -> str:
    directives = [
        "default-src 'self'",
        "base-uri 'self'",
        "object-src 'none'",
        "frame-ancestors 'none'",
        "form-action 'self'",
        "script-src 'self'",
        "style-src 'self'",
        "img-src 'self' data:",
        "font-src 'self'",
        "connect-src 'self'",
        "manifest-src 'self'",
        "worker-src 'self'",
        "media-src 'none'",
    ]
    if upgrade_insecure:
        directives.append("upgrade-insecure-requests")
    return "; ".join(directives)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Applies a strict header set to every response, including errors."""

    def __init__(self, app: ASGIApp, *, is_production: bool) -> None:
        super().__init__(app)
        self._csp = build_csp(upgrade_insecure=is_production)
        self._is_production = is_production

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        response = await call_next(request)
        headers = response.headers

        headers.setdefault("Content-Security-Policy", self._csp)
        headers.setdefault("X-Content-Type-Options", "nosniff")
        headers.setdefault("X-Frame-Options", "DENY")
        headers.setdefault("Referrer-Policy", "no-referrer")
        headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
        headers.setdefault(
            "Permissions-Policy",
            # The app asks for none of these; denying them up front means a
            # compromised script cannot start asking on the farmer's behalf.
            "geolocation=(self), camera=(), microphone=(self), payment=(), usb=(), "
            "accelerometer=(), gyroscope=(), magnetometer=(), interest-cohort=()",
        )
        if self._is_production:
            headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        if request.url.path.startswith("/api/"):
            headers.setdefault("Cache-Control", "no-store")
        return response


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Tags each request with an id and logs a one-line access record.

    The id is echoed in every error body, so a farmer can read a support code
    off the screen and an operator can find the exact log line — without the
    log ever containing their query string or personal details.
    """

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        request_id = secrets.token_hex(8)
        request.state.request_id = request_id
        started = time.perf_counter()

        response = await call_next(request)

        duration_ms = round((time.perf_counter() - started) * 1000, 1)
        response.headers["X-Request-Id"] = request_id
        response.headers["Server-Timing"] = f"app;dur={duration_ms}"

        if request.url.path.startswith("/api/"):
            logger.info(
                "request",
                extra={
                    "event": {
                        "request_id": request_id,
                        "method": request.method,
                        "path": request.url.path,  # path only: never the query string
                        "status": response.status_code,
                        "duration_ms": duration_ms,
                    }
                },
            )
        return response
