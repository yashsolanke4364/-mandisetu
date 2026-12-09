"""Price access with a live feed in front of the offline snapshot.

Order of preference for every lookup:

1. **data.gov.in / AGMARKNET live resource** — when ``LIVE_DATA_ENABLED=true``
   and a key is configured. Records are normalised into
   :class:`~app.domain.models.PriceRecord` and tagged
   :attr:`DataSource.AGMARKNET_LIVE`.
2. **The bundled snapshot** — always available, tagged
   :attr:`DataSource.SNAPSHOT_DEMO`, which the UI renders as a standing banner.

The fallback is *silent to the request but loud in the response*: the caller
always learns which source it got, so a judge or a farmer can never mistake
demo figures for a published mandi record.  Upstream failures are logged and
degrade to the snapshot rather than failing the request, because a farmer
standing in a field with one bar of signal needs an answer more than they need
freshness.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

import httpx

from app.cache import TTLCache
from app.config import Settings
from app.data.repository import Repository
from app.domain.models import DataSource, PriceRecord
from app.logging_setup import get_logger

logger = get_logger(__name__)

__all__ = ["PriceService", "PriceBoard"]

_LIVE_FIELD_MAP = {
    "market": "market",
    "commodity": "commodity",
    "grade": "grade",
    "min_price": "min_price",
    "modal_price": "modal_price",
    "max_price": "max_price",
    "arrival_date": "arrival_date",
}


@dataclass(frozen=True, slots=True)
class PriceBoard:
    """A set of price rows plus everything needed to judge their trustworthiness."""

    records: tuple[PriceRecord, ...]
    source: DataSource
    as_of: date | None
    live_attempted: bool
    live_error: str | None = None

    @property
    def is_live(self) -> bool:
        return self.source is DataSource.AGMARKNET_LIVE


class PriceService:
    """Reads prices, preferring the live feed, always reporting provenance."""

    def __init__(
        self,
        repository: Repository,
        settings: Settings,
        *,
        client: httpx.Client | None = None,
    ) -> None:
        self._repo = repository
        self._settings = settings
        self._client = client
        self._cache: TTLCache[tuple[str, str | None], PriceBoard] = TTLCache(
            ttl_seconds=settings.price_cache_ttl_s, max_entries=256
        )

    # ------------------------------------------------------------------

    def board(self, commodity_id: str, grade: str | None = None) -> PriceBoard:
        """Latest prices for a commodity (optionally one grade) across markets."""
        cache_key = (commodity_id, grade)
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        board = self._fetch_board(commodity_id, grade)
        self._cache.set(cache_key, board)
        return board

    def snapshot_board(self, commodity_id: str, grade: str | None = None) -> PriceBoard:
        """The offline board only — used where a live call would be wasteful."""
        records = self._repo.prices_for(commodity_id, grade)
        return PriceBoard(
            records=records,
            source=DataSource.SNAPSHOT_DEMO,
            as_of=max((r.reported_on for r in records), default=None),
            live_attempted=False,
        )

    def cache_stats(self) -> dict[str, int]:
        return self._cache.stats()

    # ------------------------------------------------------------------

    def _fetch_board(self, commodity_id: str, grade: str | None) -> PriceBoard:
        if not self._settings.agmarknet_enabled:
            return self.snapshot_board(commodity_id, grade)

        try:
            records = self._fetch_live(commodity_id, grade)
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            logger.warning(
                "live_price_fetch_failed",
                extra={"event": {"commodity": commodity_id, "reason": type(exc).__name__}},
            )
            fallback = self.snapshot_board(commodity_id, grade)
            return PriceBoard(
                records=fallback.records,
                source=fallback.source,
                as_of=fallback.as_of,
                live_attempted=True,
                live_error="The live market feed did not respond; showing the offline snapshot.",
            )

        if not records:
            fallback = self.snapshot_board(commodity_id, grade)
            return PriceBoard(
                records=fallback.records,
                source=fallback.source,
                as_of=fallback.as_of,
                live_attempted=True,
                live_error="The live feed returned no rows for this commodity today.",
            )

        return PriceBoard(
            records=records,
            source=DataSource.AGMARKNET_LIVE,
            as_of=max(r.reported_on for r in records),
            live_attempted=True,
        )

    def _fetch_live(self, commodity_id: str, grade: str | None) -> tuple[PriceRecord, ...]:
        """Call the data.gov.in daily-price resource and normalise the rows.

        The upstream schema is loosely typed (every field arrives as a string,
        and ``NA`` is a common value), so each row is parsed defensively and a
        row that cannot be parsed is dropped rather than allowed to poison the
        board.
        """
        settings = self._settings
        commodity = self._repo.commodity(commodity_id)
        params = {
            "api-key": settings.data_gov_api_key,
            "format": "json",
            "limit": "500",
            "filters[commodity]": commodity.name_en,
        }
        url = f"{settings.agmarknet_endpoint}/{settings.agmarknet_resource_id}"

        client = self._client or httpx.Client(timeout=settings.agmarknet_timeout_s)
        try:
            response = client.get(url, params=params)
            response.raise_for_status()
            payload = response.json()
        finally:
            if self._client is None:
                client.close()

        known_markets = {m.name.lower(): m.id for m in self._repo.markets()}
        parsed: list[PriceRecord] = []
        for row in payload.get("records", []):
            record = self._parse_live_row(row, commodity_id, known_markets)
            if record is not None and (grade is None or record.grade == grade):
                parsed.append(record)
        return tuple(parsed)

    @staticmethod
    def _parse_live_row(
        row: dict[str, object], commodity_id: str, known_markets: dict[str, str]
    ) -> PriceRecord | None:
        try:
            market_name = str(row.get(_LIVE_FIELD_MAP["market"], "")).strip()
            market_id = known_markets.get(market_name.lower())
            if market_id is None:
                return None  # Outside the markets this prototype can cost.

            def _num(field: str) -> float:
                raw = str(row.get(field, "")).strip().replace(",", "")
                value = float(raw)
                if value < 0:
                    raise ValueError(f"negative price in field {field}")
                return value

            reported_raw = str(row.get(_LIVE_FIELD_MAP["arrival_date"], "")).strip()
            reported_on = datetime.strptime(reported_raw, "%d/%m/%Y").date()

            min_price = _num("min_price")
            modal_price = _num("modal_price")
            max_price = _num("max_price")
            if max_price < min_price or modal_price <= 0:
                return None

            return PriceRecord(
                market_id=market_id,
                commodity_id=commodity_id,
                grade=str(row.get(_LIVE_FIELD_MAP["grade"], "FAQ")).strip() or "FAQ",
                min_price=min_price,
                modal_price=modal_price,
                max_price=max_price,
                arrival_quintals=0.0,
                reported_on=reported_on,
                source=DataSource.AGMARKNET_LIVE,
            )
        except (ValueError, TypeError):
            return None
