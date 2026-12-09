"""The selling advisor: grounded facts in, structured guidance out.

Pipeline
--------
::

    comparison + pool economics
            │  (already computed, already provenance-tagged)
            ▼
      build_fact_sheet          every number the generator may use
            │
            ├──► Gemini  ──► JSON ──► validate_answer ──► accept
            │                              │ reject
            └──► rule engine ◄─────────────┘

The rule engine is not a stub.  It runs whenever there is no API key, whenever
the model is slow or unreachable, and whenever the model's answer fails
validation — and it produces the same :class:`AdvisorAnswer` shape in all six
supported languages.  That means the product degrades in quality, never in
function, and the test suite can assert on advisor behaviour without a network.

Validation is the part that matters for safety: an instruction a model can
ignore is not a control, so generated text is checked for guarantee language
and for numbers that do not appear in the fact sheet before it is shown to
anyone.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass

import httpx

from app.cache import TTLCache
from app.config import Settings
from app.domain.models import (
    AdvisorAction,
    AdvisorAnswer,
    ComparisonResult,
    DataSource,
    PoolEconomics,
    PriceTrend,
    TimingSignal,
)
from app.formatting import indian_group
from app.logging_setup import get_logger
from app.services.advisor_templates import template
from app.services.prompts import (
    FORBIDDEN_PHRASES,
    RESPONSE_SCHEMA,
    SYSTEM_INSTRUCTION,
    FactSheet,
    build_user_prompt,
)

logger = get_logger(__name__)

__all__ = ["AdvisorService", "build_fact_sheet", "validate_answer", "ValidationOutcome"]

_NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")

#: Numbers below this are ordinary prose ("two or three days"), not figures the
#: model could have fabricated, so they are exempt from the grounding check.
_GROUNDING_MIN_VALUE = 100


@dataclass(frozen=True, slots=True)
class ValidationOutcome:
    ok: bool
    reason: str | None = None


def build_fact_sheet(
    *,
    question: str,
    comparison: ComparisonResult,
    pool: PoolEconomics | None = None,
    pool_name: str | None = None,
) -> FactSheet:
    """Turn computed results into the only facts the generator may use.

    Only the top three options are included.  A longer sheet does not make the
    advice better; it makes the model more likely to wander, and it costs
    tokens on every request.
    """
    commodity = comparison.commodity
    sheet = FactSheet(
        question=question,
        commodity=commodity.name_en,
        grade=comparison.grade,
        quantity_quintals=comparison.quantity_quintals,
    )

    for option in comparison.options[:3]:
        net = option.net
        sheet.verified.append(
            f"{option.market.name} ({option.market.district}, {option.market.state}): "
            f"modal price ₹{indian_group(net.modal_price_per_quintal, decimals=0)} per quintal "
            f"for {comparison.grade} {commodity.name_en}, reported {net.price_reported_on.isoformat()}, "
            f"source {net.price_source.value}."
        )
        sheet.estimated.append(
            f"{option.market.name}: about {net.distance_km:g} km away; take-home after all costs "
            f"≈ ₹{indian_group(net.net_per_quintal, decimals=0)} per quintal "
            f"(≈ ₹{indian_group(net.net_total, decimals=0)} for the whole lot); "
            f"costs take {100 - net.realization_pct:.0f}% of the board value."
        )
        if option.trend is not None and option.trend.signal is not TimingSignal.INSUFFICIENT_DATA:
            sheet.estimated.append(
                f"{option.market.name}: price-timing signal is '{option.trend.signal.value}' "
                f"with {option.trend.confidence.value} confidence. "
                + " ".join(option.trend.reasons[:2])
            )

    if pool is not None:
        sheet.estimated.append(
            f"Collective selling through {pool_name or 'the FPO pool'}: "
            f"{pool.member_count} members have pooled {indian_group(pool.total_quintals, decimals=0)} quintals; "
            f"estimated extra ₹{indian_group(pool.gain_per_quintal, decimals=0)} per quintal "
            f"(₹{indian_group(pool.total_gain, decimals=0)} across the pool) versus selling separately, "
            f"including an estimated {pool.bulk_premium_pct:g}% bulk premium."
        )
        if pool.next_milestone_quintals:
            sheet.estimated.append(
                f"Pool milestone: {indian_group(pool.next_milestone_quintals, decimals=0)} more quintals "
                f"would move the lot to a larger vehicle and save roughly "
                f"₹{indian_group(pool.next_milestone_extra_gain_per_quintal or 0, decimals=0)} "
                "more per quintal on transport."
            )

    sheet.context_notes.append(
        f"{commodity.name_en} is {commodity.perishability}-perishability with about "
        f"{commodity.typical_shelf_life_days} days of shelf life."
    )
    if comparison.stale_warning:
        sheet.context_notes.append(comparison.stale_warning)
    if DataSource.SNAPSHOT_DEMO in comparison.sources:
        sheet.context_notes.append(
            "These prices come from the prototype's demo snapshot, not a live published feed. "
            "Say so plainly if you refer to them."
        )
    return sheet


def validate_answer(answer: AdvisorAnswer, sheet: FactSheet) -> ValidationOutcome:
    """Check a generated answer against the grounding rules.

    Two checks, both cheap and both load-bearing:

    1. **No guarantee language** in any language we support.
    2. **No ungrounded figures** — every number of 100 or more that appears in
       the answer must also appear in the fact sheet. That catches the single
       most damaging failure mode, a hallucinated price.

    Returns:
        :class:`ValidationOutcome`; when ``ok`` is false the caller must fall
        back to the rule engine rather than display the answer.
    """
    rendered = " ".join(
        [
            answer.headline,
            answer.summary,
            *(f"{a.label} {a.detail}" for a in answer.actions),
            *answer.risks,
            *answer.questions_to_ask_buyer,
        ]
    )

    lowered = rendered.lower()
    for phrase in FORBIDDEN_PHRASES:
        if phrase.lower() in lowered:
            return ValidationOutcome(False, f"used forbidden phrase '{phrase}'")

    allowed = {
        _normalise_number(match) for match in _NUMBER_RE.findall(" ".join(
            [*sheet.verified, *sheet.estimated, *sheet.context_notes, sheet.question]
        ))
    }
    allowed.add(_normalise_number(f"{sheet.quantity_quintals:g}"))

    for match in _NUMBER_RE.findall(rendered):
        value = _normalise_number(match)
        if value is None or value < _GROUNDING_MIN_VALUE:
            continue
        if value not in allowed and not _within_rounding(value, allowed):
            return ValidationOutcome(False, f"stated an ungrounded figure '{match}'")

    if not answer.headline.strip() or not answer.summary.strip():
        return ValidationOutcome(False, "headline or summary was empty")

    return ValidationOutcome(True)


def _normalise_number(text: str) -> float | None:
    try:
        return float(text.replace(",", ""))
    except ValueError:  # pragma: no cover - regex guarantees digits
        return None


def _within_rounding(value: float, allowed: set[float | None]) -> bool:
    """Allow a model to round ₹24,873 to ₹24,900 but not to invent ₹31,000."""
    for candidate in allowed:
        if candidate is None or candidate == 0:
            continue
        if abs(value - candidate) / candidate <= 0.01:
            return True
    return False


class AdvisorService:
    """Generates selling guidance, preferring Gemini, always safe to display."""

    def __init__(self, settings: Settings, *, client: httpx.Client | None = None) -> None:
        self._settings = settings
        self._client = client
        self._cache: TTLCache[str, AdvisorAnswer] = TTLCache(
            ttl_seconds=settings.advisor_cache_ttl_s, max_entries=256
        )

    def advise(
        self,
        *,
        question: str,
        comparison: ComparisonResult,
        language: str,
        pool: PoolEconomics | None = None,
        pool_name: str | None = None,
    ) -> AdvisorAnswer:
        """Return guidance for this lot, grounded in the comparison just computed."""
        sheet = build_fact_sheet(
            question=question, comparison=comparison, pool=pool, pool_name=pool_name
        )
        cache_key = self._cache_key(sheet, language)
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        answer = self._generate(sheet, comparison, language, pool, pool_name)
        self._cache.set(cache_key, answer)
        return answer

    def cache_stats(self) -> dict[str, int]:
        return self._cache.stats()

    # ------------------------------------------------------------------

    def _generate(
        self,
        sheet: FactSheet,
        comparison: ComparisonResult,
        language: str,
        pool: PoolEconomics | None,
        pool_name: str | None,
    ) -> AdvisorAnswer:
        if self._settings.gemini_enabled:
            try:
                candidate = self._call_gemini(sheet, language)
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                logger.warning(
                    "advisor_generation_failed",
                    extra={"event": {"reason": type(exc).__name__, "language": language}},
                )
            else:
                outcome = validate_answer(candidate, sheet)
                if outcome.ok:
                    return candidate
                logger.warning(
                    "advisor_answer_rejected",
                    extra={"event": {"reason": outcome.reason, "language": language}},
                )

        return self._rule_engine(sheet, comparison, language, pool, pool_name)

    @staticmethod
    def _cache_key(sheet: FactSheet, language: str) -> str:
        material = "\x1f".join(
            [language, sheet.question, *sheet.verified, *sheet.estimated]
        )
        return f"{language}:{hash(material)}"

    # ------------------------------------------------------------------
    # Gemini
    # ------------------------------------------------------------------

    def _call_gemini(self, sheet: FactSheet, language: str) -> AdvisorAnswer:
        settings = self._settings
        url = f"{settings.gemini_endpoint}/{settings.gemini_model}:generateContent"
        body = {
            "systemInstruction": {"parts": [{"text": SYSTEM_INSTRUCTION}]},
            "contents": [{"role": "user", "parts": [{"text": build_user_prompt(sheet, language)}]}],
            "generationConfig": {
                "temperature": 0.2,
                "topP": 0.9,
                "maxOutputTokens": 1024,
                "responseMimeType": "application/json",
                "responseSchema": RESPONSE_SCHEMA,
            },
            "safetySettings": [],
        }

        client = self._client or httpx.Client(timeout=settings.gemini_timeout_s)
        try:
            # The key travels in a header, never in the URL, so it cannot leak
            # into access logs or proxy traces.
            response = client.post(
                url, json=body, headers={"x-goog-api-key": settings.gemini_api_key}
            )
            response.raise_for_status()
            payload = response.json()
        finally:
            if self._client is None:
                client.close()

        text = payload["candidates"][0]["content"]["parts"][0]["text"]
        parsed = json.loads(text)

        return AdvisorAnswer(
            headline=str(parsed["headline"]).strip()[:140],
            summary=str(parsed["summary"]).strip()[:900],
            actions=tuple(
                AdvisorAction(
                    label=str(item["label"]).strip()[:80],
                    detail=str(item["detail"]).strip()[:300],
                )
                for item in parsed.get("actions", [])[:5]
            ),
            risks=tuple(str(r).strip()[:300] for r in parsed.get("risks", [])[:5]),
            questions_to_ask_buyer=tuple(
                str(q).strip()[:200] for q in parsed.get("questions_to_ask_buyer", [])[:5]
            ),
            language=language,  # type: ignore[arg-type]
            generator="gemini",
            model=settings.gemini_model,
            grounded_on=sheet.grounding_ids(),
        )

    # ------------------------------------------------------------------
    # Deterministic engine
    # ------------------------------------------------------------------

    @staticmethod
    def _rule_engine(
        sheet: FactSheet,
        comparison: ComparisonResult,
        language: str,
        pool: PoolEconomics | None,
        pool_name: str | None,
    ) -> AdvisorAnswer:
        best = comparison.options[0]
        net = best.net
        commodity_name = comparison.commodity.names.get(language) or comparison.commodity.name_en
        is_nearest = best.market.id == comparison.nearest_market_id

        def t(key: str, **kwargs: object) -> str:
            return template(language, key).format(**kwargs)

        headline = (
            t("headline_nearest", market=best.market.name)
            if is_nearest
            else t(
                "headline",
                commodity=commodity_name,
                market=best.market.name,
                net_pq=indian_group(net.net_per_quintal),
            )
        )

        summary_parts = [
            t(
                "summary_price",
                market=best.market.name,
                grade=comparison.grade,
                commodity=commodity_name,
                price=indian_group(net.modal_price_per_quintal),
                price_date=net.price_reported_on.isoformat(),
            ),
            t(
                "summary_net",
                net_pq=indian_group(net.net_per_quintal),
                net_total=indian_group(net.net_total),
                qty=f"{comparison.quantity_quintals:g}",
            ),
        ]
        if is_nearest:
            summary_parts.append(t("summary_is_nearest"))
        else:
            nearest_option = next(
                (o for o in comparison.options if o.market.id == comparison.nearest_market_id),
                None,
            )
            if nearest_option is not None:
                gap = net.net_total - nearest_option.net.net_total
                summary_parts.append(
                    t(
                        "summary_vs_nearest",
                        nearest=nearest_option.market.name,
                        gap=indian_group(abs(gap)),
                    )
                )
        summary_parts.append(
            t("summary_costs", ded_pct=f"{100 - net.realization_pct:.0f}")
        )
        summary_parts.append(_trend_sentence(best.trend, t))

        actions = [
            AdvisorAction(
                label=t("action_confirm"),
                detail=t("action_confirm_detail", market=best.market.name),
            ),
            AdvisorAction(label=t("action_grade"), detail=t("action_grade_detail")),
        ]
        if pool is not None and pool.total_gain > 0:
            actions.append(
                AdvisorAction(
                    label=t("action_pool", fpo=pool_name or "FPO"),
                    detail=t(
                        "action_pool_detail",
                        members=pool.member_count,
                        pool_qty=indian_group(pool.total_quintals),
                        gain_pq=indian_group(pool.gain_per_quintal),
                    ),
                )
            )
        actions.append(AdvisorAction(label=t("action_slip"), detail=t("action_slip_detail")))

        risks = [t("risk_estimate"), t("risk_price_move")]
        if comparison.commodity.perishability == "high":
            risks.append(t("risk_perishable", commodity=commodity_name))
        if pool is not None:
            risks.append(t("risk_pool_members"))
        if DataSource.SNAPSHOT_DEMO in comparison.sources:
            risks.append(t("risk_demo"))

        return AdvisorAnswer(
            headline=headline,
            summary=" ".join(summary_parts),
            actions=tuple(actions[:4]),
            risks=tuple(risks[:4]),
            questions_to_ask_buyer=(
                t("q_rate"),
                t("q_deductions"),
                t("q_payment"),
                t("q_weighing"),
            ),
            language=language,  # type: ignore[arg-type]
            generator="rule_engine",
            model=None,
            grounded_on=sheet.grounding_ids(),
        )


def _trend_sentence(trend: PriceTrend | None, t: Callable[..., str]) -> str:
    """Pick the one trend sentence that matches the signal."""
    signal = trend.signal if trend is not None else None
    if signal is TimingSignal.SELL_NOW:
        return t("trend_sell_now")
    if signal is TimingSignal.CONSIDER_HOLDING:
        return t("trend_hold")
    if signal is TimingSignal.WATCH:
        return t("trend_watch")
    return t("trend_unknown")
