"""Domain models shared by the service layer and the HTTP API.

Two conventions run through this module and are enforced by the API contract:

1. **Money is always paise-free rupees rounded to 2 decimals**, and every money
   field carries its unit in the name (``_per_quintal`` / ``_total``).
2. **Every number the farmer sees is tagged with a** :class:`Provenance` **chip.**
   ``VERIFIED`` means it came from a published mandi record with a market name,
   commodity, grade, unit and date.  ``ESTIMATE`` means we computed it from a
   published rate card.  ``AI_SUGGESTION`` means a language model wrote it.
   The UI renders these three differently and never silently mixes them, which
   is the explicit requirement of the problem statement.
"""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

# ---------------------------------------------------------------------------
# Constrained primitives
# ---------------------------------------------------------------------------

Quintals = Annotated[float, Field(gt=0, le=100_000, description="Quantity in quintals (100 kg)")]
Rupees = Annotated[float, Field(ge=0, le=100_000_000)]
Km = Annotated[float, Field(ge=0, le=3_000)]
Percent = Annotated[float, Field(ge=0, le=100)]
Slug = Annotated[str, Field(min_length=2, max_length=64, pattern=r"^[a-z0-9][a-z0-9\-]*$")]
LangCode = Literal["en", "hi", "mr", "pa", "bn", "te"]


class Provenance(StrEnum):
    """Where a displayed number came from. Never guess — always one of these."""

    VERIFIED = "verified"
    ESTIMATE = "estimate"
    AI_SUGGESTION = "ai_suggestion"


class DataSource(StrEnum):
    AGMARKNET_LIVE = "agmarknet_live"
    AGMARKNET_DATASET = "agmarknet_csv_snapshot"
    SNAPSHOT_DEMO = "snapshot_demo"


class Confidence(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class TimingSignal(StrEnum):
    """Advice about *when* to sell. Deliberately not phrased as a promise."""

    SELL_NOW = "sell_now"
    WATCH = "watch"
    CONSIDER_HOLDING = "consider_holding"
    INSUFFICIENT_DATA = "insufficient_data"


class OrderStatus(StrEnum):
    DRAFT = "draft"
    LISTED = "listed"
    OFFER_RECEIVED = "offer_received"
    ACCEPTED = "accepted"
    DISPATCHED = "dispatched"
    DELIVERED = "delivered"
    QUALITY_CHECKED = "quality_checked"
    PAYMENT_PENDING = "payment_pending"
    PAID = "paid"
    CLOSED = "closed"
    CANCELLED = "cancelled"
    DISPUTED = "disputed"


class Actor(StrEnum):
    FARMER = "farmer"
    FPO = "fpo"
    BUYER = "buyer"
    SYSTEM = "system"


class PoolStatus(StrEnum):
    OPEN = "open"
    LOCKED = "locked"
    DISPATCHED = "dispatched"
    SETTLED = "settled"


# ---------------------------------------------------------------------------
# Catalog
# ---------------------------------------------------------------------------


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Commodity(_Base):
    id: Slug
    name_en: str
    names: dict[str, str] = Field(default_factory=dict, description="Localised names by language code")
    group: str
    unit: Literal["quintal"] = "quintal"
    grades: tuple[str, ...]
    perishability: Literal["low", "medium", "high"]
    typical_shelf_life_days: int = Field(ge=1, le=720)
    transit_loss_pct: Percent = Field(description="Typical weight loss between farm gate and sale")


class Market(_Base):
    """A regulated APMC mandi or a private procurement centre."""

    id: Slug
    name: str
    district: str
    state: str
    lat: float = Field(ge=6.0, le=37.5)
    lon: float = Field(ge=68.0, le=97.5)
    kind: Literal["apmc", "private", "fpo_centre"]
    commission_pct: Percent
    market_fee_pct: Percent
    hamali_per_quintal: Rupees = Field(description="Loading / unloading labour")
    weighing_per_quintal: Rupees
    operating_days: tuple[int, ...] = Field(description="ISO weekday numbers, 1=Monday")


class PriceRecord(_Base):
    """One published price observation.

    Mirrors the AGMARKNET / data.gov.in daily-price schema so that live records
    and snapshot records are structurally identical and can be mixed safely.
    """

    market_id: Slug
    commodity_id: Slug
    grade: str = Field(min_length=1, max_length=32)
    unit: Literal["quintal"] = "quintal"
    min_price: Rupees
    modal_price: Rupees
    max_price: Rupees
    arrival_quintals: float = Field(ge=0)
    reported_on: date
    source: DataSource
    provenance: Literal[Provenance.VERIFIED] = Provenance.VERIFIED

    @field_validator("max_price")
    @classmethod
    def _check_band(cls, v: float, info) -> float:
        min_price = info.data.get("min_price")
        if min_price is not None and v < min_price:
            raise ValueError("max_price must be >= min_price")
        return v


class AgmarknetSnapshotPrice(_Base):
    """Published AGMARKNET price row from the bundled dated CSV snapshot."""

    state: str = Field(min_length=1, max_length=80)
    district: str = Field(min_length=1, max_length=120)
    market: str = Field(min_length=1, max_length=160)
    commodity_id: Slug
    variety: str = Field(min_length=1, max_length=120)
    grade: str = Field(min_length=1, max_length=64)
    unit: Literal["quintal"] = "quintal"
    min_price: Rupees
    modal_price: Rupees
    max_price: Rupees
    reported_on: date
    source: Literal[DataSource.AGMARKNET_DATASET] = DataSource.AGMARKNET_DATASET
    provenance: Literal[Provenance.VERIFIED] = Provenance.VERIFIED

    @field_validator("max_price")
    @classmethod
    def _check_price_band(cls, value: float, info) -> float:
        min_price = info.data.get("min_price")
        modal_price = info.data.get("modal_price")
        if min_price is not None and value < min_price:
            raise ValueError("max_price must be >= min_price")
        if modal_price is not None and not min_price <= modal_price <= value:
            raise ValueError("modal_price must be between min_price and max_price")
        return value


class Buyer(_Base):
    id: Slug
    name: str
    kind: Literal["trader", "processor", "exporter", "retail_chain", "fpo"]
    district: str
    state: str
    lat: float
    lon: float
    commodities: tuple[Slug, ...]
    min_lot_quintals: float = Field(ge=0)
    verification: "BuyerVerification"
    rating: float = Field(ge=0, le=5)
    completed_deals: int = Field(ge=0)
    avg_payment_days: int = Field(ge=0, le=180)
    contact_phone: str = Field(min_length=10, max_length=16, exclude=True)
    accepts_fpo_lots: bool


class BuyerVerification(_Base):
    """What we actually checked, and when. No blanket 'verified' badge."""

    gstin_verified: bool
    apmc_licence_verified: bool
    bank_account_verified: bool
    fssai_licence: str | None = None
    verified_on: date | None = None

    @property
    def level(self) -> Literal["unverified", "basic", "standard", "enhanced"]:
        checks = sum(
            (self.gstin_verified, self.apmc_licence_verified, self.bank_account_verified)
        )
        return ("unverified", "basic", "standard", "enhanced")[checks]


Buyer.model_rebuild()


class VehicleClass(_Base):
    id: Slug
    name: str
    capacity_quintals: float = Field(gt=0)
    base_hire_rupees: Rupees
    per_km_rupees: Rupees
    min_billable_km: Km


class CostRates(_Base):
    """Published, auditable rate card used by the net-realisation engine."""

    vehicles: tuple[VehicleClass, ...]
    packing_rupees_per_quintal: Rupees
    grading_rupees_per_quintal: Rupees
    loading_at_farm_rupees_per_quintal: Rupees
    mandi_entry_rupees_per_trip: Rupees
    broker_pct: Percent
    collection_rupees_per_quintal_km: Rupees = Field(
        description="Cost of moving one quintal one km from a member's village to the FPO hub"
    )
    bulk_premium_tiers: tuple[tuple[float, float], ...] = Field(
        description=(
            "Ascending (min_quintals, premium_pct) pairs. An ESTIMATE of the premium "
            "buyers pay for a single large uniform lot; never presented as assured."
        )
    )
    source_note: str
    effective_from: date

    def bulk_premium_for(self, quantity_quintals: float) -> float:
        """Estimated bulk premium percentage for a lot of this size."""
        premium = 0.0
        for min_qty, pct in self.bulk_premium_tiers:
            if quantity_quintals >= min_qty:
                premium = pct
        return premium


# ---------------------------------------------------------------------------
# Computed results
# ---------------------------------------------------------------------------


class CostLine(_Base):
    key: str
    label_en: str
    amount_total: Rupees
    amount_per_quintal: Rupees
    basis: str = Field(description="Human-readable formula, e.g. '2.5% of gross'")


class NetRealization(_Base):
    """What the farmer actually takes home — the number that matters."""

    market_id: Slug
    commodity_id: Slug
    grade: str
    quantity_quintals: float
    distance_km: float

    modal_price_per_quintal: Rupees
    price_provenance: Literal[Provenance.VERIFIED] = Provenance.VERIFIED
    price_reported_on: date
    price_source: DataSource

    sellable_quintals: float
    gross_total: Rupees
    deductions: tuple[CostLine, ...]
    deductions_total: Rupees
    net_total: Rupees
    net_per_quintal: Rupees
    realization_pct: float = Field(description="net_total / gross_total * 100")

    vehicle_id: Slug
    vehicle_trips: int
    cost_provenance: Literal[Provenance.ESTIMATE] = Provenance.ESTIMATE


class TrendPoint(_Base):
    on: date
    modal_price: Rupees


class PriceTrend(_Base):
    commodity_id: Slug
    market_id: Slug
    grade: str
    series: tuple[TrendPoint, ...]
    sma_7: float | None
    sma_14: float | None
    change_7d_pct: float | None
    volatility_pct: float | None
    slope_per_day: float | None
    r_squared: float | None
    signal: TimingSignal
    confidence: Confidence
    projection_low: float | None = None
    projection_high: float | None = None
    projection_horizon_days: int = 7
    reasons: tuple[str, ...] = ()
    provenance: Literal[Provenance.ESTIMATE] = Provenance.ESTIMATE
    disclaimer: str = (
        "Projection is a statistical estimate from past published prices. "
        "It is not a guarantee and actual prices may differ."
    )


class ComparisonOption(_Base):
    rank: int
    market: Market
    net: NetRealization
    trend: PriceTrend | None
    delta_vs_best_total: float
    delta_vs_nearest_total: float
    notes: tuple[str, ...] = ()


class ComparisonResult(_Base):
    commodity: Commodity
    grade: str
    quantity_quintals: float
    origin_lat: float
    origin_lon: float
    generated_at: datetime
    options: tuple[ComparisonOption, ...]
    best_option_market_id: Slug | None
    nearest_market_id: Slug | None
    data_as_of: date | None
    sources: tuple[DataSource, ...]
    stale_warning: str | None = None


# ---------------------------------------------------------------------------
# Collective selling
# ---------------------------------------------------------------------------


class PoolMember(_Base):
    farmer_id: Slug
    display_name: str
    village: str
    quantity_quintals: Quintals
    distance_to_hub_km: Km
    joined_on: date


class Pool(_Base):
    id: Slug
    fpo_id: Slug
    fpo_name: str
    commodity_id: Slug
    grade: str
    hub_market_id: Slug
    hub_village: str
    hub_lat: float
    hub_lon: float
    target_market_id: Slug
    closes_on: date
    status: PoolStatus
    members: tuple[PoolMember, ...]
    min_lot_quintals: float = Field(ge=0)


class MemberSettlement(_Base):
    farmer_id: Slug
    display_name: str
    quantity_quintals: float
    solo_net_total: Rupees
    pooled_net_total: Rupees
    gain_total: float
    gain_per_quintal: float


class PoolEconomics(_Base):
    pool_id: Slug
    total_quintals: float
    member_count: int
    solo_net_total: Rupees
    pooled_net_total: Rupees
    total_gain: float
    gain_per_quintal: float
    gain_pct: float
    vehicle_id: Slug
    vehicle_trips: int
    bulk_premium_pct: Percent
    members: tuple[MemberSettlement, ...]
    next_milestone_quintals: float | None
    next_milestone_extra_gain_per_quintal: float | None
    next_milestone_vehicle_id: Slug | None
    provenance: Literal[Provenance.ESTIMATE] = Provenance.ESTIMATE
    disclaimer: str = (
        "Pooling gains are estimated from the published rate card and the current "
        "pooled quantity. Final settlement depends on actual weight, grade and buyer terms."
    )


# ---------------------------------------------------------------------------
# Orders & audit
# ---------------------------------------------------------------------------


class LedgerEntry(_Base):
    seq: int
    recorded_at: datetime
    actor: Actor
    actor_id: str
    action: str
    summary: str
    payload_hash: str
    prev_hash: str
    entry_hash: str


class ChainVerification(_Base):
    valid: bool
    entries: int
    broken_at_seq: int | None = None
    head_hash: str | None = None


class Order(_Base):
    id: Slug
    farmer_id: Slug
    buyer_id: Slug | None
    pool_id: Slug | None
    commodity_id: Slug
    grade: str
    quantity_quintals: float
    agreed_price_per_quintal: Rupees | None
    market_id: Slug
    status: OrderStatus
    created_at: datetime
    updated_at: datetime
    ledger: tuple[LedgerEntry, ...]


# ---------------------------------------------------------------------------
# Advisor
# ---------------------------------------------------------------------------


class AdvisorAction(_Base):
    label: str
    detail: str


class AdvisorAnswer(_Base):
    """Structured output from the advisor. Shape is identical whether the text
    came from Gemini or from the deterministic rule engine, so the UI and the
    tests never need to branch on the generator."""

    headline: str
    summary: str
    actions: tuple[AdvisorAction, ...]
    risks: tuple[str, ...]
    questions_to_ask_buyer: tuple[str, ...] = ()
    language: LangCode
    generator: Literal["gemini", "rule_engine"]
    model: str | None = None
    grounded_on: tuple[str, ...] = Field(
        default=(), description="Identifiers of the verified records given to the generator"
    )
    provenance: Literal[Provenance.AI_SUGGESTION] = Provenance.AI_SUGGESTION
    disclaimer: str = (
        "This is AI-generated guidance based on the market records shown above. "
        "It is not a guaranteed outcome, a price promise, or financial advice."
    )
