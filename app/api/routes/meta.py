"""Health, metadata, catalogue and demo session endpoints."""

from __future__ import annotations

import secrets
import time

from fastapi import APIRouter, Request

from app.api.deps import RepositoryDep, SettingsDep
from app.api.schemas import (
    CatalogResponse,
    CommodityCard,
    HealthResponse,
    MetaResponse,
    SessionRequest,
    SessionResponse,
)
from app.config import APP_NAME, APP_VERSION
from app.security.tokens import DEFAULT_TTL_SECONDS, issue
from app.services.advisor_templates import SUPPORTED_LANGUAGES

router = APIRouter(tags=["meta"])

_PROVENANCE_LEGEND = {
    "verified": (
        "A published market record. Market, commodity, grade, unit and date are shown with it."
    ),
    "estimate": (
        "Calculated by MandiSetu from a published rate card. Close, but not a promise — "
        "your actual charges can differ."
    ),
    "ai_suggestion": (
        "Written by an AI model from the records above. Guidance to think with, "
        "not a guaranteed outcome."
    ),
}

_DATA_DISCLAIMER = (
    "MandiSetu never presents an estimate or an AI suggestion as a guaranteed outcome. "
    "Every figure on screen carries a tag showing where it came from. "
    "Confirm the rate at the yard before you load."
)


@router.get("/health", response_model=HealthResponse, summary="Liveness probe")
def health(request: Request, settings: SettingsDep) -> HealthResponse:
    started: float = getattr(request.app.state, "started_at", time.monotonic())
    return HealthResponse(
        status="ok",
        version=APP_VERSION,
        environment=settings.environment,
        uptime_seconds=round(time.monotonic() - started, 1),
    )


@router.get("/meta", response_model=MetaResponse, summary="What this deployment is serving")
def meta(repo: RepositoryDep, settings: SettingsDep) -> MetaResponse:
    return MetaResponse(
        app=APP_NAME,
        version=APP_VERSION,
        data_as_of=repo.as_of.isoformat(),
        live_feed_enabled=settings.agmarknet_enabled,
        agmarknet_snapshot_as_of=(
            repo.agmarknet_snapshot_as_of.isoformat()
            if repo.agmarknet_snapshot_as_of
            else None
        ),
        ai_generator="gemini" if settings.gemini_enabled else "rule_engine",
        languages=SUPPORTED_LANGUAGES,  # type: ignore[arg-type]
        provenance_legend=_PROVENANCE_LEGEND,
        data_disclaimer=_DATA_DISCLAIMER,
    )


@router.get("/catalog", response_model=CatalogResponse, summary="Commodities and markets")
def catalog(repo: RepositoryDep) -> CatalogResponse:
    cards = tuple(
        CommodityCard(
            commodity=commodity,
            grades=repo.grades_for(commodity.id),
            market_count=len({row.market_id for row in repo.prices_for(commodity.id)}),
        )
        for commodity in repo.commodities()
    )
    return CatalogResponse(
        commodities=tuple(sorted(cards, key=lambda c: c.commodity.name_en)),
        markets=tuple(sorted(repo.markets(), key=lambda m: (m.state, m.name))),
        rate_card_note=repo.rates.source_note,
        rate_card_effective_from=repo.rates.effective_from.isoformat(),
    )


@router.post("/session", response_model=SessionResponse, summary="Start a demo session")
def start_session(body: SessionRequest, settings: SettingsDep) -> SessionResponse:
    """Issue a signed identity token for a demo persona.

    There are no passwords and no OTPs here by design: the prototype should not
    be collecting or storing anybody's credentials or phone number. The token
    itself is a real HMAC-signed, expiring token, so the authorisation path is
    the one a production build would keep.
    """
    subject = body.subject or f"f-demo-{secrets.token_hex(4)}"
    token = issue(subject=subject, role=body.role, secret=settings.session_secret)
    return SessionResponse(
        token=token,
        subject=subject,
        role=body.role,
        expires_in_seconds=DEFAULT_TTL_SECONDS,
        note=(
            "Demo session. No password, phone number or personal detail is collected or stored."
        ),
    )
