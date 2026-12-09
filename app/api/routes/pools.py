"""Collective-selling (FPO pool) endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, Query

from app.api.deps import IdentityDep, PoolServiceDep, RepositoryDep
from app.api.schemas import (
    PoolCard,
    PoolDetailResponse,
    PoolJoinRequest,
    PoolListResponse,
    PoolSimulateRequest,
    PoolSimulateResponse,
)
from app.domain.geo import road_distance_km
from app.services.pool_service import window_label

router = APIRouter(prefix="/pools", tags=["pools"])

_PoolId = Annotated[str, Path(min_length=2, max_length=64, pattern=r"^[a-z0-9\-]+$")]


@router.get("", response_model=PoolListResponse, summary="Open collective-selling pools")
def list_pools(
    repo: RepositoryDep,
    service: PoolServiceDep,
    commodity_id: Annotated[str | None, Query(max_length=64, pattern=r"^[a-z0-9\-]+$")] = None,
    with_economics: Annotated[bool, Query()] = False,
) -> PoolListResponse:
    """List pools a farmer could join.

    ``with_economics`` is opt-in because costing a pool runs the full
    net-realisation engine once per member; the list view does not need it, and
    making it the default would turn a cheap screen into an expensive one.
    """
    cards = []
    for pool in service.open_pools(commodity_id):
        total = sum(m.quantity_quintals for m in pool.members)
        cards.append(
            PoolCard(
                pool=pool,
                commodity_name=repo.commodity(pool.commodity_id).name_en,
                target_market_name=repo.market(pool.target_market_id).name,
                total_quintals=round(total, 2),
                progress_pct=round(
                    min(100.0, total / pool.min_lot_quintals * 100) if pool.min_lot_quintals else 100.0,
                    1,
                ),
                window_label=window_label(pool.closes_on, repo.as_of),
                economics=service.economics(pool.id) if with_economics else None,
            )
        )
    cards.sort(key=lambda c: (c.pool.closes_on, -c.total_quintals))
    return PoolListResponse(pools=tuple(cards))


@router.get("/{pool_id}", response_model=PoolDetailResponse, summary="Pool detail and settlement")
def pool_detail(
    pool_id: _PoolId, repo: RepositoryDep, service: PoolServiceDep
) -> PoolDetailResponse:
    """Full solo-vs-pooled settlement table for every member.

    Costs are shared strictly pro-rata by quantity, so a member bringing four
    quintals pays four quintals' worth of the truck — never an equal share.
    """
    pool = repo.pool(pool_id)
    market = repo.market(pool.target_market_id)
    return PoolDetailResponse(
        pool=pool,
        commodity_name=repo.commodity(pool.commodity_id).name_en,
        target_market_name=market.name,
        hub_to_market_km=road_distance_km(pool.hub_lat, pool.hub_lon, market.lat, market.lon),
        economics=service.economics(pool_id),
        window_label=window_label(pool.closes_on, repo.as_of),
    )


@router.post(
    "/{pool_id}/simulate",
    response_model=PoolSimulateResponse,
    summary="What would joining this pool be worth to me?",
)
def simulate(
    pool_id: _PoolId, body: PoolSimulateRequest, service: PoolServiceDep
) -> PoolSimulateResponse:
    """Model joining without committing anything.

    Nothing is written: the pool is costed with and without the prospective
    member, and the difference is returned. A farmer sees the number before
    they decide, which is the whole point.
    """
    sim = service.simulate_join(
        pool_id,
        quantity_quintals=body.quantity_quintals,
        distance_to_hub_km=body.distance_to_hub_km,
    )
    return PoolSimulateResponse(
        before_total_quintals=sim.before.total_quintals,
        after_total_quintals=sim.after.total_quintals,
        your_solo_net_total=sim.member.solo_net_total,
        your_pooled_net_total=sim.member.pooled_net_total,
        your_gain_total=sim.personal_gain_total,
        your_gain_per_quintal=sim.personal_gain_per_quintal,
        pool_gain_per_quintal_after=sim.after.gain_per_quintal,
        next_milestone_quintals=sim.after.next_milestone_quintals,
        next_milestone_extra_gain_per_quintal=sim.after.next_milestone_extra_gain_per_quintal,
        disclaimer=sim.after.disclaimer,
    )


@router.post("/{pool_id}/join", response_model=PoolDetailResponse, summary="Join a pool")
def join(
    pool_id: _PoolId,
    body: PoolJoinRequest,
    identity: IdentityDep,
    repo: RepositoryDep,
    service: PoolServiceDep,
) -> PoolDetailResponse:
    """Add the signed-in farmer to an open pool.

    The farmer id comes from the session token, never from the request body, so
    a caller cannot enrol somebody else.
    """
    pool, economics = service.join(
        pool_id,
        farmer_id=identity.subject,
        display_name=body.display_name,
        village=body.village,
        quantity_quintals=body.quantity_quintals,
        distance_to_hub_km=body.distance_to_hub_km,
    )
    market = repo.market(pool.target_market_id)
    return PoolDetailResponse(
        pool=pool,
        commodity_name=repo.commodity(pool.commodity_id).name_en,
        target_market_name=market.name,
        hub_to_market_km=road_distance_km(pool.hub_lat, pool.hub_lon, market.lat, market.lon),
        economics=economics,
        window_label=window_label(pool.closes_on, repo.as_of),
    )
