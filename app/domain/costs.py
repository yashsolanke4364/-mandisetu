"""Net-realisation engine.

The headline price on a mandi board is *not* what a farmer takes home.  Between
the board and the bank account sit commission, market cess, hamali, weighing,
packing, grading, freight and weight lost in transit.  A mandi quoting ₹30/kg at
180 km can easily pay less than one quoting ₹27/kg at 20 km.

This module turns a published price plus a published rate card into the only
number that actually decides where to sell: **net rupees per quintal**.

Design rules
------------
* Pure functions only — no network, no clock, no globals.  Everything needed is
  passed in, so the engine is exhaustively unit-testable and reproducible.
* Every deduction is returned as an itemised :class:`CostLine` with a plain
  ``basis`` string, because a number a farmer cannot interrogate is a number a
  farmer will not trust.
* Freight is modelled per *vehicle trip*, not as a flat per-quintal rate.  That
  is what creates a real, computable advantage for collective selling: a 9-tonne
  truck shared by eleven farmers costs each of them a fraction of what a tempo
  costs one of them.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

from app.domain.models import (
    Commodity,
    CostLine,
    CostRates,
    DataSource,
    Market,
    NetRealization,
    VehicleClass,
)

__all__ = [
    "FreightPlan",
    "plan_freight",
    "next_vehicle_milestone",
    "compute_net_realization",
]


def _r2(value: float) -> float:
    """Round to 2 decimals, normalising ``-0.0`` to ``0.0``."""
    return round(value + 0.0, 2)


@dataclass(frozen=True, slots=True)
class FreightPlan:
    """The cheapest feasible way to move ``quantity_quintals`` over ``distance_km``."""

    vehicle: VehicleClass
    trips: int
    billable_km: float
    total_rupees: float

    def per_quintal_for(self, quantity_quintals: float) -> float:
        """Freight cost spread over ``quantity_quintals``; 0 for an empty load."""
        if quantity_quintals <= 0:
            return 0.0
        return _r2(self.total_rupees / quantity_quintals)


def plan_freight(
    rates: CostRates, quantity_quintals: float, distance_km: float
) -> FreightPlan:
    """Pick the cheapest vehicle class and trip count for a load.

    Cost of a vehicle class is ``trips * (base_hire + per_km * billable_km)``
    where ``billable_km`` respects the operator's minimum billable distance.
    Ties are broken towards fewer trips, then towards the larger vehicle, which
    matches how transport is actually booked.

    Raises:
        ValueError: if ``rates`` has no vehicle classes or inputs are negative.
    """
    if quantity_quintals < 0 or distance_km < 0:
        raise ValueError("quantity_quintals and distance_km must be non-negative")
    if not rates.vehicles:
        raise ValueError("Rate card contains no vehicle classes")

    if quantity_quintals == 0:
        cheapest = min(rates.vehicles, key=lambda v: v.capacity_quintals)
        return FreightPlan(vehicle=cheapest, trips=0, billable_km=0.0, total_rupees=0.0)

    best: FreightPlan | None = None
    for vehicle in rates.vehicles:
        trips = math.ceil(quantity_quintals / vehicle.capacity_quintals)
        billable_km = max(distance_km, vehicle.min_billable_km)
        total = trips * (vehicle.base_hire_rupees + vehicle.per_km_rupees * billable_km)
        candidate = FreightPlan(
            vehicle=vehicle,
            trips=trips,
            billable_km=round(billable_km, 1),
            total_rupees=_r2(total),
        )
        if best is None or _freight_sort_key(candidate) < _freight_sort_key(best):
            best = candidate

    assert best is not None  # guaranteed: rates.vehicles is non-empty
    return best


def _freight_sort_key(plan: FreightPlan) -> tuple[float, int, float]:
    return (plan.total_rupees, plan.trips, -plan.vehicle.capacity_quintals)


def next_vehicle_milestone(
    rates: CostRates, quantity_quintals: float, distance_km: float
) -> tuple[float, VehicleClass, float] | None:
    """How much more produce unlocks a cheaper freight rate?

    Returns ``(extra_quintals_needed, vehicle, saving_per_quintal)`` for the best
    reachable next step, or ``None`` when no larger vehicle would help.

    This powers the "add 14 more quintals and the whole pool saves ₹38/quintal"
    nudge, which converts an abstract benefit of collective selling into a
    concrete, checkable target.
    """
    if quantity_quintals <= 0:
        return None

    current = plan_freight(rates, quantity_quintals, distance_km)
    current_rate = current.total_rupees / quantity_quintals

    best: tuple[float, VehicleClass, float] | None = None
    for vehicle in rates.vehicles:
        if vehicle.capacity_quintals <= quantity_quintals:
            continue
        target_qty = vehicle.capacity_quintals
        plan = plan_freight(rates, target_qty, distance_km)
        rate_at_target = plan.total_rupees / target_qty
        saving = current_rate - rate_at_target
        if saving <= 0.01:
            continue
        extra = _r2(target_qty - quantity_quintals)
        candidate = (extra, vehicle, _r2(saving))
        # Prefer the biggest saving; break ties towards the smaller top-up.
        if best is None or (candidate[2], -candidate[0]) > (best[2], -best[0]):
            best = candidate
    return best


def compute_net_realization(
    *,
    commodity: Commodity,
    market: Market,
    rates: CostRates,
    grade: str,
    quantity_quintals: float,
    distance_km: float,
    modal_price_per_quintal: float,
    price_reported_on: date,
    price_source: DataSource,
    freight_override: FreightPlan | None = None,
    freight_share_rupees: float | None = None,
    bulk_premium_pct: float = 0.0,
) -> NetRealization:
    """Compute take-home value for selling ``quantity_quintals`` at ``market``.

    Args:
        commodity: Drives transit loss, which varies hugely between wheat and tomato.
        market: Supplies commission, cess and labour rates for that yard.
        rates: The published rate card (freight, packing, grading, broker).
        grade: Grade string the price was quoted for; carried through for audit.
        quantity_quintals: What leaves the farm gate, before transit loss.
        distance_km: Estimated road distance farm gate -> market.
        modal_price_per_quintal: The *verified* published modal price.
        price_reported_on: Date of that published price.
        price_source: Which feed the price came from.
        freight_override: Pre-computed shared freight (used by pooling).
        freight_share_rupees: This member's pro-rata share of shared freight.
        bulk_premium_pct: Estimated premium for a large, uniform lot. Only ever
            non-zero for pooled sales, and always labelled as an estimate.

    Returns:
        A fully itemised :class:`NetRealization`.

    Raises:
        ValueError: on non-positive quantity or negative price.
    """
    if quantity_quintals <= 0:
        raise ValueError("quantity_quintals must be greater than zero")
    if modal_price_per_quintal < 0:
        raise ValueError("modal_price_per_quintal must be non-negative")
    if not 0 <= bulk_premium_pct <= 25:
        raise ValueError("bulk_premium_pct must be between 0 and 25")

    effective_price = modal_price_per_quintal * (1 + bulk_premium_pct / 100)
    loss_quintals = quantity_quintals * (commodity.transit_loss_pct / 100)
    sellable = quantity_quintals - loss_quintals

    gross_total = quantity_quintals * effective_price
    graded_gross = sellable * effective_price

    freight = freight_override or plan_freight(rates, quantity_quintals, distance_km)
    freight_total = (
        freight_share_rupees if freight_share_rupees is not None else freight.total_rupees
    )
    entry_total = rates.mandi_entry_rupees_per_trip * max(freight.trips, 1)
    if freight_share_rupees is not None and freight.trips > 0:
        # Pooled trips are shared pro-rata just like the freight itself.
        entry_total = rates.mandi_entry_rupees_per_trip * freight.trips * (
            freight_share_rupees / freight.total_rupees if freight.total_rupees else 0
        )

    lines: list[tuple[str, str, float, str]] = [
        (
            "transit_loss",
            "Weight lost in transit & handling",
            loss_quintals * effective_price,
            f"{commodity.transit_loss_pct:g}% of load ({loss_quintals:.2f} qtl) at the sale price",
        ),
        (
            "commission",
            "Mandi commission",
            graded_gross * (market.commission_pct / 100),
            f"{market.commission_pct:g}% of the value actually sold",
        ),
        (
            "market_fee",
            "Market fee / cess",
            graded_gross * (market.market_fee_pct / 100),
            f"{market.market_fee_pct:g}% of the value actually sold",
        ),
        (
            "broker",
            "Broker / dalali",
            graded_gross * (rates.broker_pct / 100),
            f"{rates.broker_pct:g}% of the value actually sold",
        ),
        (
            "freight",
            "Transport",
            freight_total,
            (
                f"{freight.trips} trip(s) by {freight.vehicle.name} over "
                f"{freight.billable_km:g} km"
                + (" (your share of a shared vehicle)" if freight_share_rupees is not None else "")
            ),
        ),
        (
            "farm_loading",
            "Loading at farm",
            quantity_quintals * rates.loading_at_farm_rupees_per_quintal,
            f"₹{rates.loading_at_farm_rupees_per_quintal:g} per quintal loaded",
        ),
        (
            "hamali",
            "Hamali (unloading at mandi)",
            sellable * market.hamali_per_quintal,
            f"₹{market.hamali_per_quintal:g} per quintal unloaded",
        ),
        (
            "weighing",
            "Weighing / tolai",
            sellable * market.weighing_per_quintal,
            f"₹{market.weighing_per_quintal:g} per quintal weighed",
        ),
        (
            "packing",
            "Bags & packing",
            quantity_quintals * rates.packing_rupees_per_quintal,
            f"₹{rates.packing_rupees_per_quintal:g} per quintal packed",
        ),
        (
            "grading",
            "Cleaning & grading",
            quantity_quintals * rates.grading_rupees_per_quintal,
            f"₹{rates.grading_rupees_per_quintal:g} per quintal graded",
        ),
        (
            "mandi_entry",
            "Gate entry / parking",
            entry_total,
            f"₹{rates.mandi_entry_rupees_per_trip:g} per vehicle trip",
        ),
    ]

    deductions = tuple(
        CostLine(
            key=key,
            label_en=label,
            amount_total=_r2(max(amount, 0.0)),
            amount_per_quintal=_r2(max(amount, 0.0) / quantity_quintals),
            basis=basis,
        )
        for key, label, amount, basis in lines
        if amount > 0.004
    )

    deductions_total = _r2(sum(line.amount_total for line in deductions))
    net_total = _r2(gross_total - deductions_total)
    realization_pct = _r2((net_total / gross_total) * 100) if gross_total > 0 else 0.0

    return NetRealization(
        market_id=market.id,
        commodity_id=commodity.id,
        grade=grade,
        quantity_quintals=_r2(quantity_quintals),
        distance_km=round(distance_km, 1),
        modal_price_per_quintal=_r2(modal_price_per_quintal),
        price_reported_on=price_reported_on,
        price_source=price_source,
        sellable_quintals=_r2(sellable),
        gross_total=_r2(gross_total),
        deductions=deductions,
        deductions_total=deductions_total,
        net_total=net_total,
        net_per_quintal=_r2(net_total / quantity_quintals),
        realization_pct=realization_pct,
        vehicle_id=freight.vehicle.id,
        vehicle_trips=freight.trips,
    )
