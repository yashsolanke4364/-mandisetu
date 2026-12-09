"""Collective-selling workflows on top of :mod:`app.domain.pooling`.

Everything a farmer can do here answers one question: *what does joining this
pool do to my money?*  So both :meth:`PoolService.economics` and
:meth:`PoolService.simulate_join` return the full settlement table, and
``simulate_join`` runs the calculation twice — with and without the prospective
member — so the UI can show the effect of joining *before* anyone commits.
"""

from __future__ import annotations

from datetime import date, timedelta

from app.data.repository import Repository
from app.domain.geo import road_distance_km
from app.domain.models import (
    MemberSettlement,
    Pool,
    PoolEconomics,
    PoolMember,
    PoolStatus,
)
from app.domain.pooling import PoolInputs, compute_pool_economics
from app.errors import ConflictError, NotFoundError, ValidationError
from app.services.price_service import PriceService

__all__ = ["PoolService", "JoinSimulation"]


class JoinSimulation:
    """Before-and-after view of a prospective member joining a pool."""

    __slots__ = ("before", "after", "member", "personal_gain_total", "personal_gain_per_quintal")

    def __init__(
        self,
        *,
        before: PoolEconomics,
        after: PoolEconomics,
        member: MemberSettlement,
    ) -> None:
        self.before = before
        self.after = after
        self.member = member
        self.personal_gain_total = member.gain_total
        self.personal_gain_per_quintal = member.gain_per_quintal


class PoolService:
    def __init__(self, repository: Repository, prices: PriceService) -> None:
        self._repo = repository
        self._prices = prices

    # ------------------------------------------------------------------

    def open_pools(self, commodity_id: str | None = None) -> tuple[Pool, ...]:
        pools = (
            self._repo.pools_for(commodity_id) if commodity_id else self._repo.pools()
        )
        return tuple(p for p in pools if p.status is PoolStatus.OPEN)

    def economics(self, pool_id: str) -> PoolEconomics:
        """Current solo-vs-pooled settlement for every member of ``pool_id``."""
        return compute_pool_economics(self._inputs_for(self._repo.pool(pool_id)))

    def simulate_join(
        self, pool_id: str, *, quantity_quintals: float, distance_to_hub_km: float
    ) -> JoinSimulation:
        """Model the effect of one more member without changing anything.

        Raises:
            ValidationError: if the quantity or distance is out of range.
            ConflictError: if the pool is no longer open.
        """
        pool = self._repo.pool(pool_id)
        self._require_open(pool)
        if quantity_quintals <= 0:
            raise ValidationError("Quantity must be greater than zero.")
        if distance_to_hub_km < 0:
            raise ValidationError("Distance to the hub cannot be negative.")

        before = compute_pool_economics(self._inputs_for(pool))
        candidate = PoolMember(
            farmer_id="f-prospective",
            display_name="You",
            village="Your village",
            quantity_quintals=quantity_quintals,
            distance_to_hub_km=distance_to_hub_km,
            joined_on=self._repo.as_of,
        )
        widened = pool.model_copy(update={"members": (*pool.members, candidate)})
        after = compute_pool_economics(self._inputs_for(widened))
        mine = next(m for m in after.members if m.farmer_id == "f-prospective")
        return JoinSimulation(before=before, after=after, member=mine)

    def join(
        self,
        pool_id: str,
        *,
        farmer_id: str,
        display_name: str,
        village: str,
        quantity_quintals: float,
        distance_to_hub_km: float,
    ) -> tuple[Pool, PoolEconomics]:
        """Add a member to an open pool and return the new economics.

        Raises:
            ConflictError: if the pool is closed, past its window, or the farmer
                has already joined.
            ValidationError: on an out-of-range quantity or distance.
        """
        pool = self._repo.pool(pool_id)
        self._require_open(pool)
        if any(m.farmer_id == farmer_id for m in pool.members):
            raise ConflictError("You have already joined this pool.")
        if quantity_quintals <= 0:
            raise ValidationError("Quantity must be greater than zero.")
        if distance_to_hub_km < 0 or distance_to_hub_km > 300:
            raise ValidationError("Distance to the hub must be between 0 and 300 km.")

        member = PoolMember(
            farmer_id=farmer_id,
            display_name=display_name,
            village=village,
            quantity_quintals=quantity_quintals,
            distance_to_hub_km=distance_to_hub_km,
            joined_on=self._repo.as_of,
        )
        updated = self._repo.replace_pool(
            pool.model_copy(update={"members": (*pool.members, member)})
        )
        return updated, compute_pool_economics(self._inputs_for(updated))

    def closes_in_days(self, pool: Pool) -> int:
        return max(0, (pool.closes_on - self._repo.as_of).days)

    # ------------------------------------------------------------------

    def _require_open(self, pool: Pool) -> None:
        if pool.status is not PoolStatus.OPEN:
            raise ConflictError(f"This pool is {pool.status.value} and is no longer accepting produce.")
        if pool.closes_on < self._repo.as_of:
            raise ConflictError("The window for this pool has closed.")

    def _inputs_for(self, pool: Pool) -> PoolInputs:
        commodity = self._repo.commodity(pool.commodity_id)
        market = self._repo.market(pool.target_market_id)
        record = self._repo.latest_price(market.id, pool.commodity_id, pool.grade)
        if record is None:
            raise NotFoundError(
                f"No published price for {commodity.name_en} ({pool.grade}) at {market.name}, "
                "so this pool cannot be costed yet."
            )
        distance = road_distance_km(pool.hub_lat, pool.hub_lon, market.lat, market.lon)
        return PoolInputs(
            pool=pool,
            commodity=commodity,
            market=market,
            rates=self._repo.rates,
            hub_to_market_km=distance,
            modal_price_per_quintal=record.modal_price,
            price_reported_on=record.reported_on,
            price_source=record.source,
        )


def window_label(closes_on: date, today: date) -> str:
    """Human phrasing for how long a pool stays open (used by the API layer)."""
    delta = (closes_on - today).days
    if delta < 0:
        return "closed"
    if delta == 0:
        return "closes today"
    if delta == 1:
        return "closes tomorrow"
    return f"closes in {delta} days"


def default_window(today: date) -> date:
    """The window a newly created pool gets if none is supplied."""
    return today + timedelta(days=5)
