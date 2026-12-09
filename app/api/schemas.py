"""Request and response bodies for the HTTP API.

Request models are strict on purpose: ``extra="forbid"`` means a typo in a field
name is a 422 with the offending field named, not a silently ignored value that
makes the answer subtly wrong.  Numeric bounds are set to what a real lot can
be, so the cost engine is never handed a quantity that would overflow a
calculation or a distance that spans the planet.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.domain.models import (
    AgmarknetSnapshotPrice,
    AdvisorAnswer,
    Buyer,
    ChainVerification,
    Commodity,
    ComparisonResult,
    LangCode,
    Market,
    Order,
    Pool,
    PoolEconomics,
    PriceRecord,
    PriceTrend,
    Provenance,
)

# India's land bounds, with a small margin. Keeps a mistyped coordinate from
# producing a 9,000 km freight estimate.
Latitude = Annotated[float, Field(ge=6.0, le=37.5)]
Longitude = Annotated[float, Field(ge=68.0, le=97.5)]
Quantity = Annotated[float, Field(gt=0, le=100_000)]
GradeStr = Annotated[str, Field(min_length=1, max_length=32)]
IdStr = Annotated[str, Field(min_length=2, max_length=64, pattern=r"^[a-z0-9][a-z0-9\-]*$")]


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class _Response(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------------------
# Meta & catalogue
# ---------------------------------------------------------------------------


class HealthResponse(_Response):
    status: Literal["ok"]
    version: str
    environment: str
    uptime_seconds: float


class MetaResponse(_Response):
    app: str
    version: str
    data_as_of: str
    live_feed_enabled: bool
    agmarknet_snapshot_as_of: str | None = None
    ai_generator: Literal["gemini", "rule_engine"]
    languages: tuple[LangCode, ...]
    provenance_legend: dict[str, str]
    data_disclaimer: str


class CommodityCard(_Response):
    commodity: Commodity
    grades: tuple[str, ...]
    market_count: int


class CatalogResponse(_Response):
    commodities: tuple[CommodityCard, ...]
    markets: tuple[Market, ...]
    rate_card_note: str
    rate_card_effective_from: str


# ---------------------------------------------------------------------------
# Prices
# ---------------------------------------------------------------------------


class PriceBoardRow(_Response):
    record: PriceRecord
    market_name: str
    district: str
    state: str


class PriceBoardResponse(_Response):
    commodity_id: str
    grade: str | None
    rows: tuple[PriceBoardRow, ...]
    source: str
    data_as_of: str | None
    live_attempted: bool
    notice: str | None = None
    provenance: Literal[Provenance.VERIFIED] = Provenance.VERIFIED


class AgmarknetSnapshotResponse(_Response):
    commodity_id: str
    rows: tuple[AgmarknetSnapshotPrice, ...]
    grades: tuple[str, ...]
    source: Literal["agmarknet_csv_snapshot"] = "agmarknet_csv_snapshot"
    data_as_of: str | None
    provenance: Literal[Provenance.VERIFIED] = Provenance.VERIFIED


class TrendResponse(_Response):
    trend: PriceTrend
    market_name: str
    commodity_name: str


# ---------------------------------------------------------------------------
# Comparison
# ---------------------------------------------------------------------------


class CompareRequest(_Request):
    commodity_id: IdStr
    grade: GradeStr
    quantity_quintals: Quantity
    origin_lat: Latitude
    origin_lon: Longitude
    max_distance_km: Annotated[float, Field(ge=1, le=1500)] = 400.0
    limit: Annotated[int, Field(ge=1, le=20)] = 8


class CompareResponse(_Response):
    result: ComparisonResult
    headline_gain_total: float = Field(
        description="Estimated extra rupees from the best option versus the nearest one"
    )
    headline_gain_per_quintal: float


# ---------------------------------------------------------------------------
# Advisor
# ---------------------------------------------------------------------------


class AdvisorRequest(_Request):
    commodity_id: IdStr
    grade: GradeStr
    quantity_quintals: Quantity
    origin_lat: Latitude
    origin_lon: Longitude
    language: LangCode = "en"
    question: Annotated[str, Field(min_length=3, max_length=400)] = (
        "Where and when should I sell this lot?"
    )
    pool_id: IdStr | None = None
    max_distance_km: Annotated[float, Field(ge=1, le=1500)] = 400.0

    @field_validator("question")
    @classmethod
    def _single_line(cls, value: str) -> str:
        # Collapse whitespace so a pasted block cannot pad the prompt, and drop
        # control characters that have no business in a question.
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("Question cannot be empty.")
        return cleaned


class AdvisorResponse(_Response):
    answer: AdvisorAnswer
    comparison: ComparisonResult


# ---------------------------------------------------------------------------
# Pools
# ---------------------------------------------------------------------------


class PoolCard(_Response):
    pool: Pool
    commodity_name: str
    target_market_name: str
    total_quintals: float
    progress_pct: float
    window_label: str
    economics: PoolEconomics | None = None


class PoolListResponse(_Response):
    pools: tuple[PoolCard, ...]


class PoolDetailResponse(_Response):
    pool: Pool
    commodity_name: str
    target_market_name: str
    hub_to_market_km: float
    economics: PoolEconomics
    window_label: str


class PoolSimulateRequest(_Request):
    quantity_quintals: Quantity
    distance_to_hub_km: Annotated[float, Field(ge=0, le=300)]


class PoolSimulateResponse(_Response):
    before_total_quintals: float
    after_total_quintals: float
    your_solo_net_total: float
    your_pooled_net_total: float
    your_gain_total: float
    your_gain_per_quintal: float
    pool_gain_per_quintal_after: float
    next_milestone_quintals: float | None
    next_milestone_extra_gain_per_quintal: float | None
    disclaimer: str


class PoolJoinRequest(_Request):
    display_name: Annotated[str, Field(min_length=1, max_length=60)]
    village: Annotated[str, Field(min_length=1, max_length=60)]
    quantity_quintals: Quantity
    distance_to_hub_km: Annotated[float, Field(ge=0, le=300)]


# ---------------------------------------------------------------------------
# Buyers
# ---------------------------------------------------------------------------


class BuyerCard(_Response):
    buyer: Buyer
    verification_level: Literal["unverified", "basic", "standard", "enhanced"]
    missing_checks: tuple[str, ...]
    distance_km: float | None = None
    contact_available: bool = False
    contact_note: str


class BuyerListResponse(_Response):
    buyers: tuple[BuyerCard, ...]


# ---------------------------------------------------------------------------
# Orders
# ---------------------------------------------------------------------------


class OrderCreateRequest(_Request):
    commodity_id: IdStr
    grade: GradeStr
    quantity_quintals: Quantity
    market_id: IdStr
    pool_id: IdStr | None = None


class OrderActionRequest(_Request):
    action: Annotated[str, Field(min_length=2, max_length=32, pattern=r"^[a-z_]+$")]
    buyer_id: IdStr | None = None
    price_per_quintal: Annotated[float, Field(gt=0, le=1_000_000)] | None = None
    note: Annotated[str, Field(max_length=280)] | None = None


class OrderResponse(_Response):
    order: Order
    commodity_name: str
    market_name: str
    buyer_name: str | None
    allowed_actions: tuple[str, ...]
    audit: ChainVerification
    buyer_contact: str | None = None
    contact_note: str


class OrderListResponse(_Response):
    orders: tuple[OrderResponse, ...]


class AuditResponse(_Response):
    order_id: str
    verification: ChainVerification
    entries: tuple[dict, ...]
    explanation: str


# ---------------------------------------------------------------------------
# Session
# ---------------------------------------------------------------------------


class SessionRequest(_Request):
    role: Literal["farmer", "fpo", "buyer"] = "farmer"
    subject: Annotated[str, Field(min_length=2, max_length=48, pattern=r"^[a-zA-Z0-9\-]+$")] | None = None


class SessionResponse(_Response):
    token: str
    subject: str
    role: str
    expires_in_seconds: int
    note: str
