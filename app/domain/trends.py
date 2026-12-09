"""Price-trend analysis and sell-timing signals.

What this module does
---------------------
Fits an ordinary least-squares line through recent *published* modal prices,
measures how well that line actually explains the data (R²) and how noisy the
series is, and turns the result into one of four plain-language signals.

What this module deliberately does **not** do
---------------------------------------------
Forecast. There is no ARIMA, no LSTM, and no confident number-with-a-decimal
prediction of next week's price, because a seven-point regression on a mandi
series cannot support one and a farmer acting on a false precision loses real
money.  The projection returned here is an interval, its width grows with the
observed noise, it is tagged ``Provenance.ESTIMATE``, and when the data cannot
support a view at all the signal is :attr:`TimingSignal.INSUFFICIENT_DATA`
rather than a guess.

Perishability is a hard override: you cannot tell a tomato grower to hold for
three weeks, however convincing the slope looks.
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from datetime import date

from app.domain.models import (
    Commodity,
    Confidence,
    PriceTrend,
    TimingSignal,
    TrendPoint,
)

__all__ = ["analyse_trend", "MIN_POINTS_FOR_SIGNAL"]

MIN_POINTS_FOR_SIGNAL = 7
PROJECTION_HORIZON_DAYS = 7

# Perishable produce cannot wait for a better price, whatever the slope says.
_HOLD_BLOCKED_PERISHABILITY = {"high"}


def _sma(values: Sequence[float], window: int) -> float | None:
    if len(values) < window:
        return None
    return round(sum(values[-window:]) / window, 2)


def _linear_fit(values: Sequence[float]) -> tuple[float, float, float]:
    """Least-squares fit of ``values`` against index.

    Returns:
        ``(slope_per_step, intercept, r_squared)``. For a flat or single-point
        series the slope is 0 and R² is 0.
    """
    n = len(values)
    if n < 2:
        return 0.0, (values[0] if values else 0.0), 0.0

    xs = range(n)
    mean_x = (n - 1) / 2
    mean_y = sum(values) / n
    sxx = sum((x - mean_x) ** 2 for x in xs)
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, values, strict=True))
    if sxx == 0:
        return 0.0, mean_y, 0.0

    slope = sxy / sxx
    intercept = mean_y - slope * mean_x
    ss_tot = sum((y - mean_y) ** 2 for y in values)
    if ss_tot == 0:
        return slope, intercept, 1.0 if slope == 0 else 0.0
    ss_res = sum((y - (intercept + slope * x)) ** 2 for x, y in zip(xs, values, strict=True))
    return slope, intercept, max(0.0, min(1.0, 1 - ss_res / ss_tot))


def _daily_return_volatility_pct(values: Sequence[float]) -> float | None:
    returns = [
        (b - a) / a for a, b in zip(values, values[1:], strict=False) if a > 0
    ]
    if len(returns) < 2:
        return None
    return round(statistics.pstdev(returns) * 100, 2)


def _confidence(points: int, r_squared: float, volatility_pct: float | None) -> Confidence:
    if points < MIN_POINTS_FOR_SIGNAL:
        return Confidence.LOW
    noisy = volatility_pct is not None and volatility_pct > 6.0
    if r_squared >= 0.55 and points >= 14 and not noisy:
        return Confidence.HIGH
    if r_squared >= 0.25 and not noisy:
        return Confidence.MEDIUM
    return Confidence.LOW


def analyse_trend(
    *,
    commodity: Commodity,
    market_id: str,
    grade: str,
    series: Sequence[tuple[date, float]],
) -> PriceTrend:
    """Analyse a dated price series for one market/commodity/grade.

    Args:
        commodity: Used for the perishability override and the reason text.
        market_id: Carried through for audit.
        grade: Carried through for audit.
        series: ``(date, modal_price)`` pairs; order does not matter, they are
            sorted here. Duplicated dates keep the last value seen.

    Returns:
        A :class:`PriceTrend` whose ``signal`` is safe to display verbatim.
    """
    deduped: dict[date, float] = {}
    for on, price in series:
        if price > 0:
            deduped[on] = price
    ordered = sorted(deduped.items())
    points = tuple(TrendPoint(on=on, modal_price=round(price, 2)) for on, price in ordered)
    values = [price for _, price in ordered]

    if len(values) < 2:
        return PriceTrend(
            commodity_id=commodity.id,
            market_id=market_id,
            grade=grade,
            series=points,
            sma_7=None,
            sma_14=None,
            change_7d_pct=None,
            volatility_pct=None,
            slope_per_day=None,
            r_squared=None,
            signal=TimingSignal.INSUFFICIENT_DATA,
            confidence=Confidence.LOW,
            reasons=("Not enough published price history for this market and grade yet.",),
        )

    latest = values[-1]
    slope, _intercept, r_squared = _linear_fit(values)
    volatility = _daily_return_volatility_pct(values)
    change_7d = None
    if len(values) >= 8 and values[-8] > 0:
        change_7d = round(((latest - values[-8]) / values[-8]) * 100, 2)

    residual_sd = _residual_sd(values, slope, _intercept)
    projection_low = projection_high = None
    if len(values) >= MIN_POINTS_FOR_SIGNAL:
        centre = latest + slope * PROJECTION_HORIZON_DAYS
        half_width = 1.96 * max(residual_sd, latest * 0.01)
        projection_low = round(max(0.0, centre - half_width), 2)
        projection_high = round(centre + half_width, 2)

    signal, reasons = _derive_signal(
        commodity=commodity,
        points=len(values),
        latest=latest,
        slope=slope,
        r_squared=r_squared,
        change_7d=change_7d,
        volatility_pct=volatility,
    )

    return PriceTrend(
        commodity_id=commodity.id,
        market_id=market_id,
        grade=grade,
        series=points,
        sma_7=_sma(values, 7),
        sma_14=_sma(values, 14),
        change_7d_pct=change_7d,
        volatility_pct=volatility,
        slope_per_day=round(slope, 2),
        r_squared=round(r_squared, 3),
        signal=signal,
        confidence=_confidence(len(values), r_squared, volatility),
        projection_low=projection_low,
        projection_high=projection_high,
        projection_horizon_days=PROJECTION_HORIZON_DAYS,
        reasons=reasons,
    )


def _residual_sd(values: Sequence[float], slope: float, intercept: float) -> float:
    if len(values) < 3:
        return 0.0
    residuals = [y - (intercept + slope * x) for x, y in enumerate(values)]
    return statistics.pstdev(residuals)


def _derive_signal(
    *,
    commodity: Commodity,
    points: int,
    latest: float,
    slope: float,
    r_squared: float,
    change_7d: float | None,
    volatility_pct: float | None,
) -> tuple[TimingSignal, tuple[str, ...]]:
    reasons: list[str] = []

    if points < MIN_POINTS_FOR_SIGNAL:
        return (
            TimingSignal.INSUFFICIENT_DATA,
            (
                f"Only {points} published price day(s) available — too few to read a trend.",
                "Compare net realisation across markets instead of waiting on a trend.",
            ),
        )

    weekly_drift_pct = (slope * 7 / latest * 100) if latest > 0 else 0.0

    if commodity.perishability in _HOLD_BLOCKED_PERISHABILITY:
        reasons.append(
            f"{commodity.name_en} is highly perishable "
            f"(about {commodity.typical_shelf_life_days} days of shelf life), so holding stock carries "
            "real spoilage risk."
        )
        if weekly_drift_pct > 3 and r_squared >= 0.4:
            reasons.append(
                f"Prices are rising about {weekly_drift_pct:.1f}% a week, but only a short hold "
                "of a day or two would be sensible."
            )
            return TimingSignal.WATCH, tuple(reasons)
        reasons.append("Selling into the best net-realisation market now is usually the safer call.")
        return TimingSignal.SELL_NOW, tuple(reasons)

    if volatility_pct is not None and volatility_pct > 8:
        reasons.append(
            f"Day-to-day prices are swinging about {volatility_pct:.1f}%, so any trend here is weak."
        )
        return TimingSignal.WATCH, tuple(reasons)

    if r_squared < 0.2:
        reasons.append(
            "Prices have moved without a clear direction over this period "
            f"(trend explains only {r_squared * 100:.0f}% of the movement)."
        )
        return TimingSignal.WATCH, tuple(reasons)

    if weekly_drift_pct <= -2:
        reasons.append(f"Prices have been easing about {abs(weekly_drift_pct):.1f}% a week.")
        if change_7d is not None:
            reasons.append(f"Modal price is {change_7d:+.1f}% against seven days ago.")
        reasons.append("Waiting has, on this evidence, been costing money rather than earning it.")
        return TimingSignal.SELL_NOW, tuple(reasons)

    if weekly_drift_pct >= 2:
        reasons.append(f"Prices have been firming about {weekly_drift_pct:.1f}% a week.")
        if change_7d is not None:
            reasons.append(f"Modal price is {change_7d:+.1f}% against seven days ago.")
        reasons.append(
            f"{commodity.name_en} stores for roughly {commodity.typical_shelf_life_days} days, "
            "so a short hold is physically possible — weigh it against your cash needs."
        )
        return TimingSignal.CONSIDER_HOLDING, tuple(reasons)

    reasons.append("Prices have been broadly flat over this period.")
    reasons.append("Choose on net realisation and distance rather than on timing.")
    return TimingSignal.WATCH, tuple(reasons)
