"""Collective-selling economics for Farmer Producer Organisations.

"Pooling is better" is easy to assert and hard to believe.  This module proves
it arithmetically, per farmer, in rupees, by running the *same* net-realisation
engine twice:

* **Solo** — each member hires their own vehicle from their village to the mandi.
* **Pooled** — members bring produce to the FPO hub, one large vehicle runs the
  hub→mandi leg, and its cost is split pro-rata by quantity.

Two effects drive the gain, and both are shown separately so nothing is magic:

1. *Freight economies of scale.*  A tempo carrying 12 quintals costs far more
   per quintal than a 9-tonne truck carrying 90.  This part is arithmetic on a
   published rate card and is labelled an ESTIMATE only because distance is
   estimated.
2. *Bulk premium.*  Buyers pay a little more for one large, uniform, graded lot
   than for eleven small mixed ones.  This is genuinely uncertain, is drawn from
   a conservative published tier table, and is surfaced as a separate, clearly
   flagged line so a farmer can mentally delete it and still see a gain.

Allocation is strictly pro-rata by quantity.  A member bringing 4 quintals pays
4/120ths of the truck, never 1/11th — small farmers are not cross-subsidising
large ones.
"""

from __future__ import annotations

from datetime import date

from app.domain.costs import compute_net_realization, next_vehicle_milestone, plan_freight
from app.domain.models import (
    Commodity,
    CostRates,
    DataSource,
    Market,
    MemberSettlement,
    NetRealization,
    Pool,
    PoolEconomics,
    PoolMember,
)

__all__ = ["compute_pool_economics", "solo_baseline", "PoolInputs"]


def _r2(value: float) -> float:
    return round(value + 0.0, 2)


def solo_baseline(
    *,
    member: PoolMember,
    commodity: Commodity,
    market: Market,
    rates: CostRates,
    grade: str,
    hub_to_market_km: float,
    modal_price_per_quintal: float,
    price_reported_on: date,
    price_source: DataSource,
) -> NetRealization:
    """What this member earns selling alone.

    The solo route is modelled as village -> mandi, approximated by the member's
    distance to the hub plus the hub-to-mandi leg.  Members are spread around
    the hub on the mandi side, so this is a conservative (slightly favourable to
    solo) approximation, which keeps the pooling gain honest.
    """
    solo_distance = member.distance_to_hub_km + hub_to_market_km
    return compute_net_realization(
        commodity=commodity,
        market=market,
        rates=rates,
        grade=grade,
        quantity_quintals=member.quantity_quintals,
        distance_km=solo_distance,
        modal_price_per_quintal=modal_price_per_quintal,
        price_reported_on=price_reported_on,
        price_source=price_source,
    )


class PoolInputs:
    """Validated bundle of everything :func:`compute_pool_economics` needs."""

    __slots__ = (
        "pool",
        "commodity",
        "market",
        "rates",
        "hub_to_market_km",
        "modal_price_per_quintal",
        "price_reported_on",
        "price_source",
    )

    def __init__(
        self,
        *,
        pool: Pool,
        commodity: Commodity,
        market: Market,
        rates: CostRates,
        hub_to_market_km: float,
        modal_price_per_quintal: float,
        price_reported_on: date,
        price_source: DataSource,
    ) -> None:
        if hub_to_market_km < 0:
            raise ValueError("hub_to_market_km must be non-negative")
        if modal_price_per_quintal < 0:
            raise ValueError("modal_price_per_quintal must be non-negative")
        if not pool.members:
            raise ValueError("A pool needs at least one member to be costed")
        self.pool = pool
        self.commodity = commodity
        self.market = market
        self.rates = rates
        self.hub_to_market_km = hub_to_market_km
        self.modal_price_per_quintal = modal_price_per_quintal
        self.price_reported_on = price_reported_on
        self.price_source = price_source


def compute_pool_economics(inputs: PoolInputs) -> PoolEconomics:
    """Compare solo vs pooled selling for every member of ``inputs.pool``.

    Returns:
        A :class:`PoolEconomics` with a per-member settlement table, the pooled
        total, and the next freight milestone worth chasing.

    Raises:
        ValueError: if the pool is empty or any input is out of range.
    """
    pool = inputs.pool
    rates = inputs.rates
    members = pool.members
    total_q = sum(m.quantity_quintals for m in members)
    if total_q <= 0:
        raise ValueError("Pooled quantity must be greater than zero")

    pooled_freight = plan_freight(rates, total_q, inputs.hub_to_market_km)
    bulk_premium_pct = rates.bulk_premium_for(total_q)

    settlements: list[MemberSettlement] = []
    pooled_net_total = 0.0
    solo_net_total = 0.0

    for member in members:
        share = member.quantity_quintals / total_q

        solo = solo_baseline(
            member=member,
            commodity=inputs.commodity,
            market=inputs.market,
            rates=rates,
            grade=pool.grade,
            hub_to_market_km=inputs.hub_to_market_km,
            modal_price_per_quintal=inputs.modal_price_per_quintal,
            price_reported_on=inputs.price_reported_on,
            price_source=inputs.price_source,
        )

        # Shared trunk leg, pro-rata by quantity, plus this member's own
        # first-mile cost of reaching the hub.
        trunk_share = pooled_freight.total_rupees * share
        collection_cost = (
            member.quantity_quintals
            * member.distance_to_hub_km
            * rates.collection_rupees_per_quintal_km
        )

        pooled = compute_net_realization(
            commodity=inputs.commodity,
            market=inputs.market,
            rates=rates,
            grade=pool.grade,
            quantity_quintals=member.quantity_quintals,
            distance_km=inputs.hub_to_market_km,
            modal_price_per_quintal=inputs.modal_price_per_quintal,
            price_reported_on=inputs.price_reported_on,
            price_source=inputs.price_source,
            freight_override=pooled_freight,
            freight_share_rupees=_r2(trunk_share + collection_cost),
            bulk_premium_pct=bulk_premium_pct,
        )

        solo_net_total += solo.net_total
        pooled_net_total += pooled.net_total
        gain = pooled.net_total - solo.net_total
        settlements.append(
            MemberSettlement(
                farmer_id=member.farmer_id,
                display_name=member.display_name,
                quantity_quintals=member.quantity_quintals,
                solo_net_total=_r2(solo.net_total),
                pooled_net_total=_r2(pooled.net_total),
                gain_total=_r2(gain),
                gain_per_quintal=_r2(gain / member.quantity_quintals),
            )
        )

    total_gain = _r2(pooled_net_total - solo_net_total)
    milestone = next_vehicle_milestone(rates, total_q, inputs.hub_to_market_km)

    return PoolEconomics(
        pool_id=pool.id,
        total_quintals=_r2(total_q),
        member_count=len(members),
        solo_net_total=_r2(solo_net_total),
        pooled_net_total=_r2(pooled_net_total),
        total_gain=total_gain,
        gain_per_quintal=_r2(total_gain / total_q),
        gain_pct=_r2((total_gain / solo_net_total) * 100) if solo_net_total > 0 else 0.0,
        vehicle_id=pooled_freight.vehicle.id,
        vehicle_trips=pooled_freight.trips,
        bulk_premium_pct=bulk_premium_pct,
        members=tuple(settlements),
        next_milestone_quintals=milestone[0] if milestone else None,
        next_milestone_vehicle_id=milestone[1].id if milestone else None,
        next_milestone_extra_gain_per_quintal=milestone[2] if milestone else None,
    )
