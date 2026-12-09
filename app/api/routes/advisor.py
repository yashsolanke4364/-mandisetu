"""AI selling-advice endpoint."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import AdvisorServiceDep, CompareServiceDep, PoolServiceDep, RepositoryDep
from app.api.schemas import AdvisorRequest, AdvisorResponse

router = APIRouter(tags=["advisor"])


@router.post("/advisor", response_model=AdvisorResponse, summary="Grounded selling guidance")
def advise(
    body: AdvisorRequest,
    compare_service: CompareServiceDep,
    advisor: AdvisorServiceDep,
    pools: PoolServiceDep,
    repo: RepositoryDep,
) -> AdvisorResponse:
    """Explain the best selling option in the farmer's own language.

    The comparison is computed first and the advisor is given *only* those
    results as a fact sheet, so the language model is turning arithmetic into
    plain speech rather than inventing numbers. The comparison it was grounded
    on is returned alongside the answer, so the reader can check every figure
    the advice refers to.

    This route carries its own, much tighter rate limit, because it is the only
    one that can reach a paid model.
    """
    comparison = compare_service.compare(
        commodity_id=body.commodity_id,
        grade=body.grade,
        quantity_quintals=body.quantity_quintals,
        origin_lat=body.origin_lat,
        origin_lon=body.origin_lon,
        max_distance_km=body.max_distance_km,
        limit=5,
    )

    economics = None
    pool_name = None
    if body.pool_id is not None:
        pool = repo.pool(body.pool_id)
        economics = pools.economics(body.pool_id)
        pool_name = pool.fpo_name

    answer = advisor.advise(
        question=body.question,
        comparison=comparison,
        language=body.language,
        pool=economics,
        pool_name=pool_name,
    )
    return AdvisorResponse(answer=answer, comparison=comparison)
