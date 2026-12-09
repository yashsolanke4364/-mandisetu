"""Deterministic demo price snapshot in the AGMARKNET record shape.

Why this exists
---------------
A judge, a farmer or a reviewer must be able to clone this project and see a
working market board in under a minute, with no API key and no network.  At the
same time the problem statement is explicit that estimated and verified figures
must never be blurred together.

So this module synthesises a price series that is:

* **Shaped exactly like the real feed** — market, commodity, grade, unit,
  min/modal/max, arrivals and a report date, so swapping in the live
  ``data.gov.in`` resource changes the source tag and nothing else;
* **Deterministic** — seeded from a stable CRC of the series key, so the same
  day always produces the same numbers and tests never flake;
* **Anchored to today** — the board is never showing last year's dates;
* **Labelled** :attr:`DataSource.SNAPSHOT_DEMO` **everywhere it surfaces**, and
  the UI renders that tag as a standing "demo data" banner.

It respects each market's operating days, so series have realistic gaps, and it
uses a mean-reverting random walk rather than pure noise, so trend analysis has
something meaningful to read.
"""

from __future__ import annotations

import zlib
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, timedelta
from random import Random

from app.domain.models import Commodity, DataSource, Market, PriceRecord

__all__ = [
    "COVERAGE",
    "BASE_PRICE_PER_QUINTAL",
    "SeriesKey",
    "generate_snapshot",
]

#: ``market_id -> commodities actually traded there``.
COVERAGE: Mapping[str, tuple[str, ...]] = {
    "lasalgaon": ("onion",),
    "pimpalgaon": ("onion", "tomato", "green-chilli"),
    "nashik": ("onion", "tomato", "potato", "green-chilli", "banana"),
    "pune-gultekdi": ("onion", "potato", "tomato", "green-chilli", "banana"),
    "vashi": ("onion", "potato", "tomato", "banana", "green-chilli"),
    "solapur": ("onion", "tur", "chana", "maize"),
    "latur": ("soybean", "tur", "chana"),
    "kalamna": ("cotton", "soybean", "tur", "maize", "chana"),
    "jalgaon": ("banana", "cotton", "maize"),
    "kolhapur": ("soybean", "groundnut", "turmeric", "maize"),
    "indore": ("soybean", "wheat", "chana", "potato", "maize"),
    "ujjain": ("soybean", "wheat", "chana", "mustard"),
    "mandsaur": ("soybean", "wheat", "chana", "mustard", "groundnut"),
    "bhopal": ("wheat", "chana", "soybean", "maize"),
    "rajkot": ("cotton", "groundnut", "wheat", "chana"),
    "unjha": ("mustard", "turmeric", "chana", "wheat"),
    "agra": ("potato", "wheat", "mustard"),
    "kanpur": ("wheat", "potato", "mustard", "chana"),
    "khanna": ("wheat", "paddy", "maize"),
    "ludhiana": ("wheat", "paddy", "maize", "potato"),
    "yeshwanthpur": ("tomato", "onion", "potato", "green-chilli", "banana"),
    "hubballi": ("onion", "maize", "cotton", "groundnut", "chana"),
    "nizamabad": ("turmeric", "maize", "paddy", "soybean"),
    "enumamula": ("paddy", "maize", "cotton", "turmeric"),
    "burdwan": ("paddy", "potato"),
    "sealdah": ("potato", "onion", "tomato", "banana", "green-chilli"),
    "agrihub-niphad": ("onion", "tomato", "green-chilli"),
    "procurenet-indore": ("soybean", "wheat", "chana"),
}

#: Indicative all-India modal price in ₹ per quintal, before market and grade
#: adjustment. Chosen to sit in a plausible band for each crop.
BASE_PRICE_PER_QUINTAL: Mapping[str, float] = {
    "onion": 1850.0,
    "tomato": 1550.0,
    "potato": 1200.0,
    "green-chilli": 4200.0,
    "banana": 1650.0,
    "wheat": 2480.0,
    "paddy": 2260.0,
    "maize": 2150.0,
    "soybean": 4650.0,
    "mustard": 5700.0,
    "groundnut": 6350.0,
    "chana": 5550.0,
    "tur": 7450.0,
    "cotton": 7250.0,
    "turmeric": 13800.0,
}

#: Grade quality premium / discount against the commodity base price.
GRADE_MULTIPLIER: Mapping[str, float] = {
    "Grade A": 1.09,
    "FAQ": 1.0,
    "Medium": 0.95,
    "Local": 0.90,
    "Small": 0.84,
}

#: Daily volatility by perishability class (standard deviation of daily return).
_VOLATILITY = {"low": 0.011, "medium": 0.022, "high": 0.042}

#: How strongly a series is pulled back towards its anchor each day.
_MEAN_REVERSION = 0.08

SeriesKey = tuple[str, str, str]  # (market_id, commodity_id, grade)


def _stable_seed(*parts: str) -> int:
    """A seed that does not change between processes (unlike ``hash()``)."""
    return zlib.crc32("\x1f".join(parts).encode("utf-8"))


def _market_bias(market_id: str, commodity_id: str) -> float:
    """Deterministic ±9% local premium, standing in for demand and distance."""
    rng = Random(_stable_seed("bias", market_id, commodity_id))
    return 1.0 + rng.uniform(-0.09, 0.09)


def _trading_days(market: Market, as_of: date, days: int) -> list[date]:
    operating = set(market.operating_days)
    span = [as_of - timedelta(days=offset) for offset in range(days - 1, -1, -1)]
    return [day for day in span if day.isoweekday() in operating]


def generate_snapshot(
    markets: Iterable[Market],
    commodities: Mapping[str, Commodity],
    *,
    as_of: date,
    history_days: int = 35,
) -> tuple[tuple[PriceRecord, ...], dict[SeriesKey, tuple[tuple[date, float], ...]]]:
    """Build the latest board plus the price history behind it.

    Args:
        markets: Markets to generate for; those absent from :data:`COVERAGE`
            are skipped rather than invented.
        commodities: Catalog, keyed by commodity id.
        as_of: The date the board represents (normally today).
        history_days: Calendar days of history to synthesise, before operating
            days are filtered out.

    Returns:
        ``(latest_records, history)`` where ``latest_records`` holds one
        :class:`PriceRecord` per traded series for its most recent trading day,
        and ``history`` maps each series key to its ``(date, modal_price)``
        points in ascending date order.

    Returning the history as plain float tuples rather than as thousands of
    model instances keeps start-up under a few hundred milliseconds and memory
    flat; only the ~300 rows the board actually shows become models.
    """
    if history_days < 2:
        raise ValueError("history_days must be at least 2")

    latest: list[PriceRecord] = []
    history: dict[SeriesKey, tuple[tuple[date, float], ...]] = {}

    for market in markets:
        for commodity_id in COVERAGE.get(market.id, ()):
            commodity = commodities.get(commodity_id)
            if commodity is None:
                continue
            days = _trading_days(market, as_of, history_days)
            if not days:
                continue

            anchor_base = (
                BASE_PRICE_PER_QUINTAL.get(commodity_id, 2500.0)
                * _market_bias(market.id, commodity_id)
            )
            sigma = _VOLATILITY[commodity.perishability]

            for grade in commodity.grades:
                key: SeriesKey = (market.id, commodity_id, grade)
                anchor = anchor_base * GRADE_MULTIPLIER.get(grade, 1.0)
                rng = Random(_stable_seed(market.id, commodity_id, grade, as_of.isoformat()))

                # A slow seasonal drift gives the regression something real to find.
                drift = rng.uniform(-0.004, 0.004)
                price = anchor * rng.uniform(0.94, 1.06)
                points: list[tuple[date, float]] = []
                for day in days:
                    pull = (anchor - price) * _MEAN_REVERSION
                    shock = rng.gauss(0.0, sigma) * price
                    price = max(anchor * 0.55, price + pull + shock + price * drift)
                    points.append((day, round(price, 2)))

                history[key] = tuple(points)
                latest.append(
                    _record_for(
                        market=market,
                        commodity=commodity,
                        grade=grade,
                        on=points[-1][0],
                        modal=points[-1][1],
                        rng=rng,
                    )
                )

    return tuple(latest), history


def _record_for(
    *,
    market: Market,
    commodity: Commodity,
    grade: str,
    on: date,
    modal: float,
    rng: Random,
) -> PriceRecord:
    spread_low = rng.uniform(0.87, 0.95)
    spread_high = rng.uniform(1.05, 1.15)
    arrivals_base = {"low": 900.0, "medium": 500.0, "high": 260.0}[commodity.perishability]
    return PriceRecord(
        market_id=market.id,
        commodity_id=commodity.id,
        grade=grade,
        min_price=round(modal * spread_low, 2),
        modal_price=round(modal, 2),
        max_price=round(modal * spread_high, 2),
        arrival_quintals=round(arrivals_base * rng.uniform(0.4, 1.9), 1),
        reported_on=on,
        source=DataSource.SNAPSHOT_DEMO,
    )


def series_keys_for(commodity_id: str, markets: Sequence[Market]) -> list[SeriesKey]:
    """All series keys for ``commodity_id`` across ``markets`` (test helper)."""
    return [
        (market.id, commodity_id, grade)
        for market in markets
        if commodity_id in COVERAGE.get(market.id, ())
        for grade in ("Grade A", "FAQ", "Medium", "Local", "Small")
    ]
