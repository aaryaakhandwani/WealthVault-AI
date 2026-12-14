"""Pydantic v2 contracts for WealthVault-AI Portfolio Engine Phase 1."""

from __future__ import annotations

import math
from datetime import date
from typing import Annotated, Any, Optional

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from src.financial.enums import UnitScale, ValidityStatus
from src.liquidation.enums import AssetClass, AssetType


def _validate_optional_finite_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"Expected a finite numeric value or None, got {type(value).__name__}.")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError(f"Numeric value must be finite, got {value!r}.")
    return 0.0 if numeric == 0.0 else numeric


def _validate_required_finite_float(value: Any) -> float:
    checked = _validate_optional_finite_float(value)
    if checked is None:
        raise ValueError("Numeric value cannot be None.")
    return checked


OptionalFiniteFloat = Annotated[
    Optional[float],
    BeforeValidator(_validate_optional_finite_float),
]
FiniteFloat = Annotated[
    float,
    BeforeValidator(_validate_required_finite_float),
]


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HoldingPositionInput(_StrictModel):
    """Single multi-asset holding snapshot without fabricated price defaults."""

    holding_id: str = Field(..., min_length=1, max_length=64)
    asset_name: Optional[str] = Field(default=None, max_length=120)
    asset_type: AssetType
    asset_class: AssetClass
    sector: Optional[str] = Field(default=None, max_length=64)
    quantity: OptionalFiniteFloat = Field(default=None, gt=0.0)
    current_price: OptionalFiniteFloat = Field(
        default=None,
        gt=0.0,
        description="Per-unit current market price in holding currency.",
    )
    market_value: OptionalFiniteFloat = Field(
        default=None,
        ge=0.0,
        description="Caller-supplied position market value in holding unit_scale & currency.",
    )
    cost_basis_price: OptionalFiniteFloat = Field(
        default=None,
        gt=0.0,
        description="Per-unit average acquisition cost in holding currency.",
    )
    cost_basis_total: OptionalFiniteFloat = Field(
        default=None,
        ge=0.0,
        description="Total position cost basis in holding unit_scale & currency.",
    )
    currency: str = Field(default="INR", min_length=3, max_length=10)
    fx_rate_to_inr: OptionalFiniteFloat = Field(default=None, gt=0.0)
    unit_scale: UnitScale = UnitScale.RUPEES
    as_of_date: Optional[date] = None
    score: OptionalFiniteFloat = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="Optional DecisionScore/FinalScore in [0, 1] for target construction.",
    )
    benchmark_weight: OptionalFiniteFloat = Field(default=None, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def validate_strings(self) -> "HoldingPositionInput":
        self.holding_id = self.holding_id.strip()
        if not self.holding_id:
            raise ValueError("holding_id must be non-empty.")
        self.currency = self.currency.strip().upper()
        if not self.currency:
            raise ValueError("currency must be non-empty.")
        if self.sector is not None:
            stripped = self.sector.strip()
            self.sector = stripped if stripped else None
        return self


class PortfolioSnapshotPoint(_StrictModel):
    """Historical portfolio market-value snapshot for return and risk computation."""

    snapshot_date: date
    total_value: FiniteFloat = Field(..., gt=0.0)
    unit_scale: UnitScale = UnitScale.RUPEES
    currency: str = Field(default="INR", min_length=3, max_length=10)
    fx_rate_to_inr: OptionalFiniteFloat = Field(default=None, gt=0.0)
    net_external_flow: OptionalFiniteFloat = Field(
        default=None,
        description="Net cash inflow (+) or withdrawal (-) assumed at end of subperiod.",
    )

    @model_validator(mode="after")
    def normalize_currency(self) -> "PortfolioSnapshotPoint":
        self.currency = self.currency.strip().upper()
        if not self.currency:
            raise ValueError("currency must be non-empty.")
        return self


class PortfolioConstructionConfig(_StrictModel):
    """Section 7 portfolio selection, capping, and transaction-cost configuration."""

    selection_percentile: FiniteFloat = Field(default=0.0, ge=0.0, lt=1.0)
    max_single_name_weight: OptionalFiniteFloat = Field(default=None, gt=0.0, le=1.0)
    sector_caps: dict[str, FiniteFloat] = Field(default_factory=dict)
    asset_class_caps: dict[AssetClass, FiniteFloat] = Field(default_factory=dict)
    transaction_cost_rate: OptionalFiniteFloat = Field(default=None, ge=0.0, le=0.10)

    @model_validator(mode="after")
    def validate_caps(self) -> "PortfolioConstructionConfig":
        normalized_sectors: dict[str, float] = {}
        for sec, cap in self.sector_caps.items():
            clean_sec = sec.strip()
            if not clean_sec:
                raise ValueError("sector_caps keys must be non-empty.")
            if clean_sec in normalized_sectors:
                raise ValueError(f"Duplicate sector_caps key after trimming: {clean_sec!r}.")
            if cap <= 0.0 or cap > 1.0:
                raise ValueError(f"sector_caps[{clean_sec!r}] must lie in (0, 1], got {cap}.")
            normalized_sectors[clean_sec] = float(cap)
        self.sector_caps = normalized_sectors

        for asset_cls, cap in self.asset_class_caps.items():
            if cap <= 0.0 or cap > 1.0:
                raise ValueError(f"asset_class_caps[{asset_cls.value}] must lie in (0, 1], got {cap}.")
        return self


class PortfolioValuationRequest(_StrictModel):
    """Top-level payload for multi-asset valuation, attribution, risk, and sizing."""

    portfolio_id: str = Field(..., min_length=1, max_length=64)
    valuation_date: date
    output_unit_scale: UnitScale = UnitScale.RUPEES
    holdings: list[HoldingPositionInput] = Field(..., min_length=1, max_length=2000)
    historical_snapshots: Optional[list[PortfolioSnapshotPoint]] = Field(
        default=None, max_length=5000
    )
    correlation_assets: Optional[list[str]] = Field(default=None, max_length=500)
    correlation_matrix: Optional[list[list[FiniteFloat]]] = Field(
        default=None, max_length=500
    )
    benchmark_weights: Optional[dict[str, FiniteFloat]] = Field(
        default=None, max_length=2000
    )
    construction_config: Optional[PortfolioConstructionConfig] = None
    gross_expected_or_realized_return: OptionalFiniteFloat = Field(default=None, ge=-1.0)

    @model_validator(mode="after")
    def validate_request(self) -> "PortfolioValuationRequest":
        self.portfolio_id = self.portfolio_id.strip()
        if not self.portfolio_id:
            raise ValueError("portfolio_id must be non-empty.")
        seen_ids: set[str] = set()
        for holding in self.holdings:
            if holding.holding_id in seen_ids:
                raise ValueError(f"Duplicate holding_id {holding.holding_id!r} in portfolio.")
            seen_ids.add(holding.holding_id)
        return self


class PortfolioDataIssue(_StrictModel):
    """Explicit data-quality, missing-price, currency, or period-alignment warning."""

    code: str
    status: ValidityStatus
    message: str
    holding_ids: list[str] = Field(default_factory=list)


class HoldingValuationOutput(_StrictModel):
    """Normalized valuation, cost basis, unrealized P&L, and weight for one holding."""

    holding_id: str
    asset_type: AssetType
    asset_class: AssetClass
    sector: Optional[str] = None
    market_value: OptionalFiniteFloat = None
    cost_basis_total: OptionalFiniteFloat = None
    unrealized_pnl: OptionalFiniteFloat = None
    unrealized_return_pct: OptionalFiniteFloat = None
    weight: OptionalFiniteFloat = None
    valuation_status: ValidityStatus
    pnl_status: ValidityStatus
    notes: list[str] = Field(default_factory=list)


class PerformanceSummary(_StrictModel):
    """Time-series portfolio return and risk summary integrated with `src.risk`."""

    total_return_pct: OptionalFiniteFloat = None
    annualized_volatility: OptionalFiniteFloat = None
    max_drawdown: OptionalFiniteFloat = None
    sharpe_ratio: OptionalFiniteFloat = None
    var_95_loss: OptionalFiniteFloat = None
    cvar_95_loss: OptionalFiniteFloat = None
    period_days: Optional[int] = None
    snapshot_count: int = 0
    annualization_periods_per_year: Optional[int] = None
    used_external_flow_adjustment: bool = False
    status: ValidityStatus
    notes: list[str] = Field(default_factory=list)


class ConstructionResult(_StrictModel):
    """Section 7 score-based selection, cap enforcement, turnover, and net return."""

    selection_threshold: OptionalFiniteFloat = None
    selected_holding_ids: list[str] = Field(default_factory=list)
    raw_proportional_weights: dict[str, FiniteFloat] = Field(default_factory=dict)
    target_weights: dict[str, FiniteFloat] = Field(default_factory=dict)
    turnover: OptionalFiniteFloat = None
    net_return: OptionalFiniteFloat = None
    caps_applied: bool = False
    feasible: bool = True
    status: ValidityStatus
    notes: list[str] = Field(default_factory=list)


class PortfolioAnalysisResponse(_StrictModel):
    """Structured multi-asset portfolio valuation, risk, and construction output."""

    portfolio_id: str
    valuation_date: date
    currency: str = "INR"
    unit_scale: UnitScale
    overall_status: ValidityStatus
    total_market_value: OptionalFiniteFloat = None
    total_cost_basis: OptionalFiniteFloat = None
    total_unrealized_pnl: OptionalFiniteFloat = None
    total_unrealized_return_pct: OptionalFiniteFloat = None
    valued_holding_count: int
    total_holding_count: int
    holdings: list[HoldingValuationOutput] = Field(default_factory=list)
    allocation_by_asset_class: dict[str, FiniteFloat] = Field(default_factory=dict)
    allocation_by_asset_type: dict[str, FiniteFloat] = Field(default_factory=dict)
    allocation_by_sector: dict[str, FiniteFloat] = Field(default_factory=dict)
    diversification_score: OptionalFiniteFloat = None
    diversification_status: ValidityStatus
    active_share: OptionalFiniteFloat = None
    active_share_status: ValidityStatus
    performance: Optional[PerformanceSummary] = None
    construction: Optional[ConstructionResult] = None
    issues: list[PortfolioDataIssue] = Field(default_factory=list)
