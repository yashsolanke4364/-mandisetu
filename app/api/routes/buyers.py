"""Verified-buyer discovery."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import RepositoryDep
from app.api.schemas import BuyerCard, BuyerListResponse
from app.domain.geo import road_distance_km
from app.domain.models import Buyer

router = APIRouter(prefix="/buyers", tags=["buyers"])

_CHECK_LABELS = {
    "gstin_verified": "GST registration",
    "apmc_licence_verified": "APMC trading licence",
    "bank_account_verified": "Bank account",
}

_CONTACT_NOTE = (
    "Contact details are shared once a deal is accepted. Until then you can see "
    "exactly which checks this buyer has passed, and which are still missing."
)


def _missing_checks(buyer: Buyer) -> tuple[str, ...]:
    verification = buyer.verification
    return tuple(
        label
        for field, label in _CHECK_LABELS.items()
        if not getattr(verification, field)
    )


@router.get("", response_model=BuyerListResponse, summary="Find buyers for a commodity")
def list_buyers(
    repo: RepositoryDep,
    commodity_id: Annotated[str | None, Query(max_length=64, pattern=r"^[a-z0-9\-]+$")] = None,
    quantity_quintals: Annotated[float | None, Query(gt=0, le=100_000)] = None,
    origin_lat: Annotated[float | None, Query(ge=6.0, le=37.5)] = None,
    origin_lon: Annotated[float | None, Query(ge=68.0, le=97.5)] = None,
    accepts_fpo_lots: Annotated[bool | None, Query()] = None,
) -> BuyerListResponse:
    """Buyers who deal in this commodity, strongest verification first.

    Two deliberate choices here:

    * **No "trusted" badge.** The response lists the checks that passed *and*
      the checks that are missing. A single green tick would be doing the
      farmer's judging for them on evidence that does not support it.
    * **No phone numbers.** Contact details are withheld until a deal is
      accepted, so browsing the market never hands out anyone's number.
    """
    pool = repo.buyers_for(commodity_id) if commodity_id else repo.buyers()

    cards: list[BuyerCard] = []
    for buyer in pool:
        if quantity_quintals is not None and quantity_quintals < buyer.min_lot_quintals:
            continue
        if accepts_fpo_lots is not None and buyer.accepts_fpo_lots != accepts_fpo_lots:
            continue
        distance = (
            road_distance_km(origin_lat, origin_lon, buyer.lat, buyer.lon)
            if origin_lat is not None and origin_lon is not None
            else None
        )
        cards.append(
            BuyerCard(
                buyer=buyer,
                verification_level=buyer.verification.level,
                missing_checks=_missing_checks(buyer),
                distance_km=distance,
                contact_available=False,
                contact_note=_CONTACT_NOTE,
            )
        )

    cards.sort(
        key=lambda card: (
            -len(_CHECK_LABELS) + len(card.missing_checks),
            -card.buyer.rating,
            card.buyer.avg_payment_days,
        )
    )
    return BuyerListResponse(buyers=tuple(cards))
