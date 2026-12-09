"""In-memory, index-first repository.

The prototype deliberately avoids a database: the whole catalogue is a few
hundred kilobytes, it is read on every request and written on almost none, and
an external service is one more thing that can be down during a demo.

What it does *not* avoid is doing the work properly:

* every lookup the API performs has a prepared index, so request handling is
  dictionary access rather than a scan over price rows;
* indexes are built once at start-up from immutable seed data;
* the one mutable collection (orders) is guarded by a re-entrant lock, because
  FastAPI runs synchronous handlers on a worker thread pool.

Swapping this for PostgreSQL later means reimplementing one class against the
same method signatures; nothing above the repository knows how data is stored.
"""

from __future__ import annotations

import json
import threading
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from app.config import SEED_DIR
from app.data.agmarknet_csv import SNAPSHOT_FILENAME, load_agmarknet_snapshot
from app.data.snapshot import SeriesKey, generate_snapshot
from app.domain.models import (
    AgmarknetSnapshotPrice,
    Buyer,
    Commodity,
    CostRates,
    Market,
    Order,
    Pool,
    PoolMember,
    PoolStatus,
    PriceRecord,
)
from app.errors import NotFoundError
from app.logging_setup import get_logger

logger = get_logger(__name__)

__all__ = ["Repository", "load_repository"]


def _read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


class Repository:
    """Holds the catalogue, the price board and the live order book."""

    def __init__(
        self,
        *,
        commodities: tuple[Commodity, ...],
        markets: tuple[Market, ...],
        buyers: tuple[Buyer, ...],
        pools: tuple[Pool, ...],
        rates: CostRates,
        prices: tuple[PriceRecord, ...],
        history: dict[SeriesKey, tuple[tuple[date, float], ...]],
        as_of: date,
        dataset_prices: tuple[AgmarknetSnapshotPrice, ...] = (),
    ) -> None:
        self.as_of = as_of
        self.rates = rates
        self.agmarknet_snapshot_as_of = max(
            (record.reported_on for record in dataset_prices), default=None
        )

        self._commodities: dict[str, Commodity] = {c.id: c for c in commodities}
        self._markets: dict[str, Market] = {m.id: m for m in markets}
        self._buyers: dict[str, Buyer] = {b.id: b for b in buyers}
        self._pools: dict[str, Pool] = {p.id: p for p in pools}
        self._history = history
        self._dataset_prices_by_commodity: dict[str, list[AgmarknetSnapshotPrice]] = defaultdict(list)
        for record in dataset_prices:
            self._dataset_prices_by_commodity[record.commodity_id].append(record)

        # --- Prepared indexes -------------------------------------------
        self._price_by_key: dict[SeriesKey, PriceRecord] = {
            (p.market_id, p.commodity_id, p.grade): p for p in prices
        }
        self._prices_by_commodity: dict[str, list[PriceRecord]] = defaultdict(list)
        self._prices_by_commodity_grade: dict[tuple[str, str], list[PriceRecord]] = defaultdict(list)
        self._grades_by_commodity: dict[str, set[str]] = defaultdict(set)
        self._markets_by_commodity: dict[str, set[str]] = defaultdict(set)
        for record in prices:
            self._prices_by_commodity[record.commodity_id].append(record)
            self._prices_by_commodity_grade[(record.commodity_id, record.grade)].append(record)
            self._grades_by_commodity[record.commodity_id].add(record.grade)
            self._markets_by_commodity[record.commodity_id].add(record.market_id)

        self._buyers_by_commodity: dict[str, list[Buyer]] = defaultdict(list)
        for buyer in buyers:
            for commodity_id in buyer.commodities:
                self._buyers_by_commodity[commodity_id].append(buyer)

        self._pools_by_commodity: dict[str, list[Pool]] = defaultdict(list)
        for pool in pools:
            self._pools_by_commodity[pool.commodity_id].append(pool)

        # --- Mutable state ----------------------------------------------
        self._orders: dict[str, Order] = {}
        self._orders_by_farmer: dict[str, list[str]] = defaultdict(list)
        self._lock = threading.RLock()

        logger.info(
            "repository_loaded",
            extra={
                "event": {
                    "commodities": len(self._commodities),
                    "markets": len(self._markets),
                    "buyers": len(self._buyers),
                    "pools": len(self._pools),
                    "price_rows": len(self._price_by_key),
                    "history_series": len(self._history),
                    "as_of": as_of.isoformat(),
                }
            },
        )

    # ------------------------------------------------------------------
    # Catalogue
    # ------------------------------------------------------------------

    def commodities(self) -> tuple[Commodity, ...]:
        return tuple(self._commodities.values())

    def commodity(self, commodity_id: str) -> Commodity:
        found = self._commodities.get(commodity_id)
        if found is None:
            raise NotFoundError(f"Unknown commodity '{commodity_id}'.")
        return found

    def markets(self) -> tuple[Market, ...]:
        return tuple(self._markets.values())

    def market(self, market_id: str) -> Market:
        found = self._markets.get(market_id)
        if found is None:
            raise NotFoundError(f"Unknown market '{market_id}'.")
        return found

    def grades_for(self, commodity_id: str) -> tuple[str, ...]:
        """Grades actually quoted for this commodity, in catalogue order."""
        quoted = self._grades_by_commodity.get(commodity_id, set())
        catalogued = self.commodity(commodity_id).grades
        ordered = [g for g in catalogued if g in quoted]
        return tuple(ordered or catalogued)

    # ------------------------------------------------------------------
    # Prices
    # ------------------------------------------------------------------

    def latest_price(self, market_id: str, commodity_id: str, grade: str) -> PriceRecord | None:
        return self._price_by_key.get((market_id, commodity_id, grade))

    def prices_for(self, commodity_id: str, grade: str | None = None) -> tuple[PriceRecord, ...]:
        if grade is None:
            return tuple(self._prices_by_commodity.get(commodity_id, ()))
        return tuple(self._prices_by_commodity_grade.get((commodity_id, grade), ()))

    def history(
        self, market_id: str, commodity_id: str, grade: str, *, days: int | None = None
    ) -> tuple[tuple[date, float], ...]:
        series = self._history.get((market_id, commodity_id, grade), ())
        if days is None or not series:
            return series
        cutoff = self.as_of - timedelta(days=days)
        return tuple(point for point in series if point[0] >= cutoff)

    def latest_report_date(self, commodity_id: str) -> date | None:
        rows = self._prices_by_commodity.get(commodity_id, ())
        return max((row.reported_on for row in rows), default=None)

    def dataset_prices_for(self, commodity_id: str) -> tuple[AgmarknetSnapshotPrice, ...]:
        return tuple(self._dataset_prices_by_commodity.get(commodity_id, ()))

    # ------------------------------------------------------------------
    # Buyers & pools
    # ------------------------------------------------------------------

    def buyers(self) -> tuple[Buyer, ...]:
        return tuple(self._buyers.values())

    def buyer(self, buyer_id: str) -> Buyer:
        found = self._buyers.get(buyer_id)
        if found is None:
            raise NotFoundError(f"Unknown buyer '{buyer_id}'.")
        return found

    def buyers_for(self, commodity_id: str) -> tuple[Buyer, ...]:
        return tuple(self._buyers_by_commodity.get(commodity_id, ()))

    def pools(self) -> tuple[Pool, ...]:
        return tuple(self._pools.values())

    def pool(self, pool_id: str) -> Pool:
        found = self._pools.get(pool_id)
        if found is None:
            raise NotFoundError(f"Unknown pool '{pool_id}'.")
        return found

    def pools_for(self, commodity_id: str) -> tuple[Pool, ...]:
        return tuple(self._pools_by_commodity.get(commodity_id, ()))

    def replace_pool(self, pool: Pool) -> Pool:
        """Persist a modified pool (e.g. after a farmer joins)."""
        with self._lock:
            self._pools[pool.id] = pool
            by_commodity = self._pools_by_commodity[pool.commodity_id]
            for index, existing in enumerate(by_commodity):
                if existing.id == pool.id:
                    by_commodity[index] = pool
                    break
            else:  # pragma: no cover - defensive
                by_commodity.append(pool)
        return pool

    # ------------------------------------------------------------------
    # Orders
    # ------------------------------------------------------------------

    def save_order(self, order: Order) -> Order:
        with self._lock:
            is_new = order.id not in self._orders
            self._orders[order.id] = order
            if is_new:
                self._orders_by_farmer[order.farmer_id].append(order.id)
        return order

    def order(self, order_id: str) -> Order:
        with self._lock:
            found = self._orders.get(order_id)
        if found is None:
            raise NotFoundError(f"Unknown order '{order_id}'.")
        return found

    def orders_for_farmer(self, farmer_id: str) -> tuple[Order, ...]:
        with self._lock:
            ids = tuple(self._orders_by_farmer.get(farmer_id, ()))
            return tuple(self._orders[oid] for oid in ids)

    def all_orders(self) -> tuple[Order, ...]:
        with self._lock:
            return tuple(self._orders.values())

    def order_count(self) -> int:
        with self._lock:
            return len(self._orders)


def _build_pool(raw: dict[str, Any], as_of: date) -> Pool:
    """Translate relative seed dates into absolute ones.

    Pools are seeded with ``closes_in_days`` / ``joined_days_ago`` rather than
    fixed dates so the demo never shows a window that closed months ago.
    """
    members = tuple(
        PoolMember(
            farmer_id=member["farmer_id"],
            display_name=member["display_name"],
            village=member["village"],
            quantity_quintals=member["quantity_quintals"],
            distance_to_hub_km=member["distance_to_hub_km"],
            joined_on=as_of - timedelta(days=int(member["joined_days_ago"])),
        )
        for member in raw["members"]
    )
    return Pool(
        id=raw["id"],
        fpo_id=raw["fpo_id"],
        fpo_name=raw["fpo_name"],
        commodity_id=raw["commodity_id"],
        grade=raw["grade"],
        hub_market_id=raw["hub_market_id"],
        hub_village=raw["hub_village"],
        hub_lat=raw["hub_lat"],
        hub_lon=raw["hub_lon"],
        target_market_id=raw["target_market_id"],
        closes_on=as_of + timedelta(days=int(raw["closes_in_days"])),
        status=PoolStatus(raw["status"]),
        members=members,
        min_lot_quintals=raw["min_lot_quintals"],
    )


def load_repository(*, as_of: date, seed_dir: Path | None = None) -> Repository:
    """Load seed files, synthesise the price board and build every index.

    Args:
        as_of: The date the board should represent. Injected rather than read
            from the clock so tests and the API agree on "today".
        seed_dir: Override for the seed directory (tests use fixtures).

    Raises:
        pydantic.ValidationError: if any seed file violates the domain schema,
            which fails start-up loudly instead of serving malformed data.
    """
    directory = seed_dir or SEED_DIR
    commodities = tuple(
        Commodity.model_validate(row) for row in _read_json(directory / "commodities.json")
    )
    markets = tuple(Market.model_validate(row) for row in _read_json(directory / "markets.json"))
    buyers = tuple(Buyer.model_validate(row) for row in _read_json(directory / "buyers.json"))
    rates = CostRates.model_validate(_read_json(directory / "cost_rates.json"))
    pools = tuple(_build_pool(row, as_of) for row in _read_json(directory / "pools.json"))

    by_id = {c.id: c for c in commodities}
    prices, history = generate_snapshot(markets, by_id, as_of=as_of)
    dataset_path = directory / SNAPSHOT_FILENAME
    if dataset_path.is_file():
        dataset_prices = load_agmarknet_snapshot(dataset_path, commodities)
    elif seed_dir is None:
        raise FileNotFoundError(f"Required AGMARKNET dataset is missing: {dataset_path}")
    else:
        dataset_prices = ()

    return Repository(
        commodities=commodities,
        markets=markets,
        buyers=buyers,
        pools=pools,
        rates=rates,
        prices=prices,
        history=history,
        as_of=as_of,
        dataset_prices=dataset_prices,
    )
