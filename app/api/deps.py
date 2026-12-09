"""Dependency wiring.

Services are built once during application start-up and stashed on
``app.state``; these providers hand them to route functions.  Constructing them
per request would rebuild caches on every call and throw away every hit.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Header, Request

from app.config import Settings, get_settings
from app.data.repository import Repository
from app.errors import AppError
from app.security.tokens import Identity, TokenError, verify
from app.services.advisor_service import AdvisorService
from app.services.compare_service import CompareService
from app.services.order_service import OrderService
from app.services.pool_service import PoolService
from app.services.price_service import PriceService

__all__ = [
    "SettingsDep",
    "RepositoryDep",
    "PriceServiceDep",
    "CompareServiceDep",
    "AdvisorServiceDep",
    "PoolServiceDep",
    "OrderServiceDep",
    "IdentityDep",
    "OptionalIdentityDep",
]


class UnauthorizedError(AppError):
    status_code = 401
    code = "unauthorized"


def _state(request: Request, name: str):
    value = getattr(request.app.state, name, None)
    if value is None:  # pragma: no cover - start-up guarantees these exist
        raise RuntimeError(f"Application state '{name}' was not initialised")
    return value


def get_repository(request: Request) -> Repository:
    return _state(request, "repository")


def get_price_service(request: Request) -> PriceService:
    return _state(request, "price_service")


def get_compare_service(request: Request) -> CompareService:
    return _state(request, "compare_service")


def get_advisor_service(request: Request) -> AdvisorService:
    return _state(request, "advisor_service")


def get_pool_service(request: Request) -> PoolService:
    return _state(request, "pool_service")


def get_order_service(request: Request) -> OrderService:
    return _state(request, "order_service")


def get_identity(
    settings: Annotated[Settings, Depends(get_settings)],
    authorization: Annotated[str | None, Header()] = None,
) -> Identity:
    """Require a valid session token.

    Raises:
        UnauthorizedError: when the header is missing, malformed, or the token
            fails signature or expiry checks. The message never says *which*,
            because telling a caller "signature wrong" rather than "expired" is
            free information for someone probing the endpoint.
    """
    if not authorization or not authorization.lower().startswith("bearer "):
        raise UnauthorizedError(
            "A session is required for this action. Open the app again to start one."
        )
    token = authorization[7:].strip()
    try:
        return verify(token, secret=settings.session_secret)
    except TokenError as exc:
        raise UnauthorizedError("Your session is not valid any more. Please reload the app.") from exc


def get_optional_identity(
    settings: Annotated[Settings, Depends(get_settings)],
    authorization: Annotated[str | None, Header()] = None,
) -> Identity | None:
    try:
        return get_identity(settings, authorization)
    except UnauthorizedError:
        return None


SettingsDep = Annotated[Settings, Depends(get_settings)]
RepositoryDep = Annotated[Repository, Depends(get_repository)]
PriceServiceDep = Annotated[PriceService, Depends(get_price_service)]
CompareServiceDep = Annotated[CompareService, Depends(get_compare_service)]
AdvisorServiceDep = Annotated[AdvisorService, Depends(get_advisor_service)]
PoolServiceDep = Annotated[PoolService, Depends(get_pool_service)]
OrderServiceDep = Annotated[OrderService, Depends(get_order_service)]
IdentityDep = Annotated[Identity, Depends(get_identity)]
OptionalIdentityDep = Annotated[Identity | None, Depends(get_optional_identity)]
