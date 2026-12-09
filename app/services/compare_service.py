"""Ranks selling options by what the farmer actually takes home.

The comparison runs in two passes, which matters for both correctness and cost:

1. **Cost every reachable market.** Cheap arithmetic, so no market is excluded
   before its net realisation is known — the whole point is that the highest
   board price frequently loses to a nearer one.
2. **Analyse the trend only for the options that survive ranking.** Regression
   over a 35-day series is the expensive part, so it runs for the handful of
   markets the farmer will actually see, not for all of them.

Every option carries plain-language ``notes`` explaining *why* it is placed
where it is, because a ranking a farmer cannot interrogate is a ranking they
will not act on.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.data.repository import Repository
from app.domain.costs import compute_net_realization
from app.domain.geo import road_distance_km
from app.domain.models import (
    ComparisonOption,
    ComparisonResult,
    DataSource,
    Market,
    NetRealization,
    PriceRecord,
    PriceTrend,
)
from app.domain.trends import analyse_trend
from app.errors import NotFoundError
from app.services.price_service import PriceService

__all__ = ["CompareService", "STALE_AFTER_DAYS"]

#: Prices older than this are flagged on screen rather than quietly shown.
STALE_AFTER_DAYS = 3

#: Trend analysis is only worth its cost for the options actually displayed.
_TREND_FOR_TOP_N = 6


class CompareService:
    def __init__(self, repository: Repository, prices: PriceService) -> None:
        self._repo = repository
        self._prices = prices

    def compare(
        self,
        *,
        commodity_id: str,
        grade: str,
        quantity_quintals: float,
        origin_lat: float,
        origin_lon: float,
        max_distance_km: float = 400.0,
        limit: int = 8,
    ) -> ComparisonResult:
        """Rank markets for one lot by net realisation.

        Args:
            commodity_id: Catalogue id of the produce.
            grade: Grade being sold; must be quoted for the commodity.
            quantity_quintals: Lot size leaving the farm gate.
            origin_lat: Farm latitude.
            origin_lon: Farm longitude.
            max_distance_km: Markets further than this are not offered.
            limit: Maximum options returned.

        Returns:
            A :class:`ComparisonResult` ordered best-net-first.

        Raises:
            NotFoundError: if the commodity is unknown, or no market quotes that
                grade within ``max_distance_km``.
        """
        commodity = self._repo.commodity(commodity_id)
        if grade not in self._repo.grades_for(commodity_id):
            raise NotFoundError(
                f"No market currently quotes grade '{grade}' for {commodity.name_en}."
            )

        board = self._prices.board(commodity_id, grade)
        scored: list[tuple[NetRealization, Market, PriceRecord, float]] = []

        for record in board.records:
            try:
                market = self._repo.market(record.market_id)
            except NotFoundError:
                continue  # A live row for a market we cannot cost; skip it.

            distance = road_distance_km(origin_lat, origin_lon, market.lat, market.lon)
            if distance > max_distance_km:
                continue

            net = compute_net_realization(
                commodity=commodity,
                market=market,
                rates=self._repo.rates,
                grade=grade,
                quantity_quintals=quantity_quintals,
                distance_km=distance,
                modal_price_per_quintal=record.modal_price,
                price_reported_on=record.reported_on,
                price_source=record.source,
            )
            scored.append((net, market, record, distance))

        if not scored:
            raise NotFoundError(
                f"No market within {max_distance_km:g} km currently quotes "
                f"{commodity.name_en} ({grade})."
            )

        scored.sort(key=lambda item: item[0].net_total, reverse=True)
        nearest = min(scored, key=lambda item: item[3])
        best_net = scored[0][0].net_total
        nearest_net = nearest[0].net_total

        options: list[ComparisonOption] = []
        for rank, (net, market, record, distance) in enumerate(scored[:limit], start=1):
            trend = (
                self._trend_for(commodity_id, market.id, grade)
                if rank <= _TREND_FOR_TOP_N
                else None
            )
            options.append(
                ComparisonOption(
                    rank=rank,
                    market=market,
                    net=net,
                    trend=trend,
                    delta_vs_best_total=round(net.net_total - best_net, 2),
                    delta_vs_nearest_total=round(net.net_total - nearest_net, 2),
                    notes=self._notes(
                        net=net,
                        market=market,
                        record=record,
                        distance=distance,
                        is_nearest=market.id == nearest[1].id,
                        is_best=rank == 1,
                        best_net=best_net,
                        nearest_net=nearest_net,
                        nearest_market=nearest[1],
                    ),
                )
            )

        as_of = board.as_of
        stale_warning = None
        if as_of is not None and (self._repo.as_of - as_of).days > STALE_AFTER_DAYS:
            stale_warning = (
                f"The newest price for {commodity.name_en} is from {as_of.isoformat()}. "
                "Confirm at the yard before you load."
            )
        if board.live_error:
            stale_warning = (
                f"{board.live_error} {stale_warning}" if stale_warning else board.live_error
            )

        return ComparisonResult(
            commodity=commodity,
            grade=grade,
            quantity_quintals=round(quantity_quintals, 2),
            origin_lat=origin_lat,
            origin_lon=origin_lon,
            generated_at=datetime.now(timezone.utc),
            options=tuple(options),
            best_option_market_id=options[0].market.id if options else None,
            nearest_market_id=nearest[1].id,
            data_as_of=as_of,
            sources=tuple(sorted({r.source for r in board.records}, key=lambda s: s.value)),
            stale_warning=stale_warning,
        )

    # ------------------------------------------------------------------

    def _trend_for(self, commodity_id: str, market_id: str, grade: str) -> PriceTrend | None:
        series = self._repo.history(market_id, commodity_id, grade)
        if not series:
            return None
        return analyse_trend(
            commodity=self._repo.commodity(commodity_id),
            market_id=market_id,
            grade=grade,
            series=series,
        )

    @staticmethod
    def _notes(
        *,
        net: NetRealization,
        market: Market,
        record: PriceRecord,
        distance: float,
        is_nearest: bool,
        is_best: bool,
        best_net: float,
        nearest_net: float,
        nearest_market: Market,
    ) -> tuple[str, ...]:
        notes: list[str] = []

        if is_best and not is_nearest:
            extra = round(best_net - nearest_net, 2)
            if extra > 0:
                notes.append(
                    f"Best take-home: ₹{extra:,.0f} more than your nearest market "
                    f"({nearest_market.name}), for {distance:g} km of travel."
                )
        if is_nearest:
            notes.append(f"Your nearest option at about {distance:g} km.")
            if not is_best:
                shortfall = round(best_net - net.net_total, 2)
                notes.append(
                    f"Going further would add about ₹{shortfall:,.0f} to this load — "
                    "weigh that against the extra time and risk."
                )

        if market.kind == "private":
            notes.append("Direct procurement centre: no commission or market fee, but no auction either.")
        elif market.kind == "fpo_centre":
            notes.append("FPO-run yard with lower deductions than a full APMC.")

        freight = next((d for d in net.deductions if d.key == "freight"), None)
        if freight and net.gross_total > 0:
            share = freight.amount_total / net.gross_total * 100
            if share > 12:
                notes.append(
                    f"Transport alone eats {share:.0f}% of the sale value here — "
                    "pooling with other farmers would cut this sharply."
                )

        if net.realization_pct < 75:
            notes.append(
                f"You keep only {net.realization_pct:.0f}% of the board price at this market."
            )

        if record.source is DataSource.SNAPSHOT_DEMO:
            notes.append("Demo snapshot price — not a live published rate.")

        return tuple(notes)
