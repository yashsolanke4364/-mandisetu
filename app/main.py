"""Application factory and wiring.

Start-up does the expensive work once — parse the seed files, synthesise the
price board, build every index, construct the services — and hangs the result
on ``app.state``.  Request handling after that is index lookups and arithmetic.

Middleware order matters and is deliberate (outermost first):

1. ``RequestContextMiddleware`` — assigns the request id everything else logs
   and reports, so even a rate-limit rejection carries one.
2. ``SecurityHeadersMiddleware`` — runs on the way out, so headers are present
   on error responses too, not only on happy paths.
3. ``RateLimitMiddleware`` — rejects before any handler or service is touched.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date

from fastapi import APIRouter, FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import APP_NAME, APP_VERSION, WEB_DIR, Settings, get_settings
from app.data.repository import load_repository
from app.errors import (
    AppError,
    app_error_handler,
    http_error_handler,
    unhandled_error_handler,
    validation_error_handler,
)
from app.logging_setup import configure_logging, get_logger
from app.security.headers import RequestContextMiddleware, SecurityHeadersMiddleware
from app.security.rate_limit import RateLimitMiddleware
from app.services.advisor_service import AdvisorService
from app.services.compare_service import CompareService
from app.services.order_service import OrderService
from app.services.pool_service import PoolService
from app.services.price_service import PriceService

logger = get_logger(__name__)

DESCRIPTION = """\
Transparent market intelligence and collective selling for Indian farmers.

**Reading the numbers.** Every figure this API returns carries a `provenance` tag:

* `verified` — a published market record, with market, commodity, grade, unit and date.
* `estimate` — computed by MandiSetu from its published rate card.
* `ai_suggestion` — written by a language model, grounded only in the two above.

Nothing here is a guaranteed price, profit or outcome, and the API will not
present it as one.
"""


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the ASGI application.

    Args:
        settings: Override for tests; production reads the environment.
    """
    resolved = settings or get_settings()
    configure_logging(resolved.log_level)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        started = time.monotonic()
        application.state.started_at = started
        application.state.settings = resolved

        repository = load_repository(as_of=date.today())
        price_service = PriceService(repository, resolved)

        application.state.repository = repository
        application.state.price_service = price_service
        application.state.compare_service = CompareService(repository, price_service)
        application.state.advisor_service = AdvisorService(resolved)
        application.state.pool_service = PoolService(repository, price_service)
        application.state.order_service = OrderService(repository)

        logger.info(
            "startup_complete",
            extra={
                "event": {
                    "environment": resolved.environment,
                    "live_feed": resolved.agmarknet_enabled,
                    "ai_generator": "gemini" if resolved.gemini_enabled else "rule_engine",
                    "boot_ms": round((time.monotonic() - started) * 1000, 1),
                }
            },
        )
        yield
        logger.info("shutdown", extra={"event": {"orders": repository.order_count()}})

    app = FastAPI(
        title=APP_NAME,
        version=APP_VERSION,
        description=DESCRIPTION,
        lifespan=lifespan,
        docs_url="/api/docs" if resolved.docs_enabled else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if resolved.docs_enabled else None,
    )

    # Outermost first.
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(SecurityHeadersMiddleware, is_production=resolved.is_production)
    app.add_middleware(
        RateLimitMiddleware,
        general_per_minute=resolved.rate_limit_per_minute,
        advisor_per_minute=resolved.advisor_rate_limit_per_minute,
    )

    app.add_exception_handler(AppError, app_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.add_exception_handler(StarletteHTTPException, http_error_handler)
    app.add_exception_handler(Exception, unhandled_error_handler)

    app.include_router(_api_router())

    if WEB_DIR.is_dir():
        # Mounted last so that /api/* always wins.
        app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
    else:  # pragma: no cover - only when the front end is absent
        logger.warning("web_dir_missing", extra={"event": {"path": str(WEB_DIR)}})

    return app


def _api_router() -> APIRouter:
    from app.api.routes import advisor, buyers, compare, meta, orders, pools, prices

    router = APIRouter(prefix="/api")
    router.include_router(meta.router)
    router.include_router(prices.router)
    router.include_router(compare.router)
    router.include_router(advisor.router)
    router.include_router(pools.router)
    router.include_router(buyers.router)
    router.include_router(orders.router)
    return router


app = create_app()
