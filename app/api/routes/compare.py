"""Net-realisation comparison endpoint."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import CompareServiceDep
from app.api.schemas import CompareRequest, CompareResponse

router = APIRouter(tags=["compare"])


@router.post("/compare", response_model=CompareResponse, summary="Rank markets by take-home value")
def compare(body: CompareRequest, service: CompareServiceDep) -> CompareResponse:
    """Rank reachable markets by what the farmer would actually keep.

    The board price is VERIFIED; the deductions, distance and take-home figure
    are ESTIMATES computed from the published rate card, and each option
    returns its own itemised cost lines so the arithmetic can be checked line
    by line rather than taken on trust.
    """
    result = service.compare(
        commodity_id=body.commodity_id,
        grade=body.grade,
        quantity_quintals=body.quantity_quintals,
        origin_lat=body.origin_lat,
        origin_lon=body.origin_lon,
        max_distance_km=body.max_distance_km,
        limit=body.limit,
    )

    best = result.options[0]
    nearest = next(
        (o for o in result.options if o.market.id == result.nearest_market_id), best
    )
    gain_total = round(best.net.net_total - nearest.net.net_total, 2)

    return CompareResponse(
        result=result,
        headline_gain_total=gain_total,
        headline_gain_per_quintal=round(gain_total / body.quantity_quintals, 2),
    )
