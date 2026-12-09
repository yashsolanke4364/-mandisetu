"""Typed application errors and the handlers that render them.

Every error leaving the API has the same JSON shape::

    {"error": {"code": "...", "message": "...", "details": {...},
               "request_id": "..."}}

Internal failures never leak stack traces, SQL, file paths or secrets to the
client; they are logged server-side against the request id instead.
"""

from __future__ import annotations

from typing import Any

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.logging_setup import get_logger

logger = get_logger(__name__)


class AppError(Exception):
    """Base class for every expected, client-visible failure."""

    status_code: int = 400
    code: str = "bad_request"

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class NotFoundError(AppError):
    status_code = 404
    code = "not_found"


class ValidationError(AppError):
    status_code = 422
    code = "validation_error"


class ConflictError(AppError):
    """Raised when an action is impossible in the entity's current state."""

    status_code = 409
    code = "conflict"


class RateLimitError(AppError):
    status_code = 429
    code = "rate_limited"


class UpstreamError(AppError):
    """A third-party dependency failed; the caller may retry."""

    status_code = 503
    code = "upstream_unavailable"


def _payload(
    code: str, message: str, request_id: str, details: dict[str, Any] | None = None
) -> dict[str, Any]:
    body: dict[str, Any] = {"code": code, "message": message, "request_id": request_id}
    if details:
        body["details"] = details
    return {"error": body}


def _request_id(request: Request) -> str:
    return getattr(request.state, "request_id", "unknown")


async def app_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AppError)
    request_id = _request_id(request)
    logger.info(
        "handled_app_error",
        extra={"event": {"code": exc.code, "path": request.url.path, "request_id": request_id}},
    )
    headers = {"Retry-After": str(exc.details.get("retry_after_s", 30))} if isinstance(exc, RateLimitError) else None
    return JSONResponse(
        status_code=exc.status_code,
        content=_payload(exc.code, exc.message, request_id, exc.details),
        headers=headers,
    )


async def http_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    detail = exc.detail if isinstance(exc.detail, str) else "Request could not be completed."
    return JSONResponse(
        status_code=exc.status_code,
        content=_payload(f"http_{exc.status_code}", detail, _request_id(request)),
    )


async def validation_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """Turn FastAPI/Pydantic validation failures into a stable, safe shape."""
    assert isinstance(exc, RequestValidationError)
    fields: list[dict[str, str]] = []
    for err in exc.errors()[:20]:
        location = ".".join(str(part) for part in err.get("loc", ()) if part != "body")
        fields.append({"field": location or "body", "issue": str(err.get("msg", "invalid"))})
    return JSONResponse(
        status_code=422,
        content=_payload(
            "validation_error",
            "Some values in the request were not valid.",
            _request_id(request),
            {"fields": fields},
        ),
    )


async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    request_id = _request_id(request)
    logger.exception(
        "unhandled_error",
        extra={"event": {"path": request.url.path, "request_id": request_id}},
    )
    return JSONResponse(
        status_code=500,
        content=_payload(
            "internal_error",
            "Something went wrong on our side. Please try again.",
            request_id,
        ),
    )
