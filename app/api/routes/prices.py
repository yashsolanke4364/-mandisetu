"""Market price board and trend endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import PriceServiceDep, RepositoryDep
from app.api.schemas import (
    AgmarknetSnapshotResponse,
    PriceBoardResponse,
    PriceBoardRow,
    TrendResponse,
)
from app.domain.trends import analyse_trend
from app.errors import NotFoundError

router = APIRouter(prefix="/prices", tags=["prices"])

_GRADE_ORDER = ("Grade A", "FAQ", "Medium", "Local", "Small")


@router.get("", response_model=PriceBoardResponse, summary="Published prices across markets")
def board(
    repo: RepositoryDep,
    prices: PriceServiceDep,
    commodity_id: Annotated[str, Query(min_length=2, max_length=64, pattern=r"^[a-z0-9\-]+$")],
    grade: Annotated[str | None, Query(max_length=32)] = None,
    sort: Annotated[str, Query(pattern="^(price|market|arrivals)$")] = "price",
) -> PriceBoardResponse:
    """Latest price per market for one commodity.

    These rows are the only VERIFIED figures in the product: each carries its
    market, grade, unit, report date and source feed, exactly as published.
    """
    commodity = repo.commodity(commodity_id)
    if grade is not None and grade not in repo.grades_for(commodity_id):
        raise NotFoundError(
            f"No market currently quotes grade '{grade}' for {commodity.name_en}.",
            details={"available_grades": list(repo.grades_for(commodity_id))},
        )

    result = prices.board(commodity_id, grade)
    rows = []
    for record in result.records:
        try:
            market = repo.market(record.market_id)
        except NotFoundError:
            continue
        rows.append(
            PriceBoardRow(
                record=record,
                market_name=market.name,
                district=market.district,
                state=market.state,
            )
        )

    sort_keys = {
        "price": lambda row: -row.record.modal_price,
        "market": lambda row: row.market_name,
        "arrivals": lambda row: -row.record.arrival_quintals,
    }
    rows.sort(key=sort_keys[sort])

    notice = result.live_error
    if result.source.value == "snapshot_demo" and notice is None:
        notice = (
            "Showing MandiSetu's offline demo snapshot. Set LIVE_DATA_ENABLED and a "
            "data.gov.in key to read the live AGMARKNET feed."
        )

    return PriceBoardResponse(
        commodity_id=commodity_id,
        grade=grade,
        rows=tuple(rows),
        source=result.source.value,
        data_as_of=result.as_of.isoformat() if result.as_of else None,
        live_attempted=result.live_attempted,
        notice=notice,
    )


@router.get(
    "/dataset",
    response_model=AgmarknetSnapshotResponse,
    summary="Published prices from the bundled AGMARKNET CSV snapshot",
)
def dataset_board(
    repo: RepositoryDep,
    commodity_id: Annotated[str, Query(min_length=2, max_length=64, pattern=r"^[a-z0-9\-]+$")],
    sort: Annotated[str, Query(pattern="^(price|market|variety)$")] = "price",
) -> AgmarknetSnapshotResponse:
    """Return dated published records without implying missing market locations."""
    repo.commodity(commodity_id)
    records = repo.dataset_prices_for(commodity_id)
    grades = tuple(
        sorted(
            {record.grade for record in records},
            key=lambda grade: (
                _GRADE_ORDER.index(grade) if grade in _GRADE_ORDER else len(_GRADE_ORDER),
                grade.casefold(),
            ),
        )
    )
    sort_keys = {
        "price": lambda record: -record.modal_price,
        "market": lambda record: (record.market.casefold(), record.district.casefold()),
        "variety": lambda record: record.variety.casefold(),
    }
    return AgmarknetSnapshotResponse(
        commodity_id=commodity_id,
        rows=tuple(sorted(records, key=sort_keys[sort])),
        grades=grades,
        data_as_of=(
            repo.agmarknet_snapshot_as_of.isoformat()
            if repo.agmarknet_snapshot_as_of
            else None
        ),
    )


@router.get("/trend", response_model=TrendResponse, summary="Price history and timing signal")
def trend(
    repo: RepositoryDep,
    commodity_id: Annotated[str, Query(min_length=2, max_length=64, pattern=r"^[a-z0-9\-]+$")],
    market_id: Annotated[str, Query(min_length=2, max_length=64, pattern=r"^[a-z0-9\-]+$")],
    grade: Annotated[str, Query(min_length=1, max_length=32)],
    days: Annotated[int, Query(ge=7, le=120)] = 35,
) -> TrendResponse:
    """Recent published prices for one series, with an explicit timing signal.

    The signal is an ESTIMATE and says so in the payload; the projection band
    widens with observed volatility, and a series too short to read returns
    ``insufficient_data`` rather than a guess.
    """
    commodity = repo.commodity(commodity_id)
    market = repo.market(market_id)
    series = repo.history(market_id, commodity_id, grade, days=days)
    if not series:
        raise NotFoundError(
            f"No price history for {commodity.name_en} ({grade}) at {market.name}."
        )

    return TrendResponse(
        trend=analyse_trend(
            commodity=commodity, market_id=market_id, grade=grade, series=series
        ),
        market_name=market.name,
        commodity_name=commodity.name_en,
    )
