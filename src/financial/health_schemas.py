"""Pydantic v2 contracts for Finance Engine V1 Sections 10-16.

Covers:
- Section 10.3: Date-aligned Market Beta & Risk Metrics
- Section 11: Reusable Sector/Industry Peer Benchmarking
- Section 12: Multi-Dimension 0-100 Financial Health Scoring
- Section 13: Rule-Based Risk Detection & Cluster Deduplication
- Section 14.5: Leakage-Safe Quarterly -> TTM Aggregation
- Section 15: Company-Level & Point-in-Time ML Feature Contracts
"""

from __future__ import annotations

from datetime import date, datetime
from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.financial.enums import (
    CompanySectorType,
    PeriodType,
    StatementBasis,
    ValidityStatus,
)
from src.financial.schemas import (
    FinancialAnalysisRequest,
    FinancialAnalysisResponse,
    FiniteFloat,
    OptionalFiniteFloat,
)


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PeerGroupLevel(str, Enum):
    """Benchmark grouping resolution (`FINANCE ENGINE V1` §11.1 & §17)."""

    INDUSTRY = "INDUSTRY"
    SECTOR = "SECTOR"
    UNAVAILABLE = "UNAVAILABLE"


class PeerConfidenceStatus(str, Enum):
    """Sample-size sufficiency status (§11.3)."""

    INSUFFICIENT_PEERS = "INSUFFICIENT_PEERS"
    PROVISIONAL = "PROVISIONAL"
    STANDARD = "STANDARD"


class MetricDirection(str, Enum):
    """Benchmark & scoring polarity configuration (§11.4)."""

    HIGHER_BETTER = "HIGHER_BETTER"
    LOWER_BETTER = "LOWER_BETTER"
    TARGET_RANGE = "TARGET_RANGE"
    CONTEXT_ONLY = "CONTEXT_ONLY"


class FinancialHealthLabel(str, Enum):
    """Provisional financial health screening labels (§12.6)."""

    STRONG = "STRONG"
    HEALTHY = "HEALTHY"
    MODERATE = "MODERATE"
    WEAK = "WEAK"
    VERY_WEAK = "VERY_WEAK"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"


class HealthConfidenceLevel(str, Enum):
    """Evidence-quality confidence levels (§16.1)."""

    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    UNAVAILABLE = "UNAVAILABLE"


class RiskRuleSeverity(str, Enum):
    """Section 13.2 rule severities."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class RiskEvaluationStatus(str, Enum):
    """Rule evaluation state (`NOT_EVALUABLE` avoids false negatives on missing inputs)."""

    TRIGGERED = "TRIGGERED"
    CLEAR = "CLEAR"
    NOT_EVALUABLE = "NOT_EVALUABLE"


class DatedPricePoint(_StrictModel):
    """Single adjusted price observation for date-aligned Beta (§10.3)."""

    price_date: date
    adjusted_close: FiniteFloat = Field(..., gt=0.0)


class MarketBetaInput(_StrictModel):
    """Company vs benchmark adjusted price series for Beta calculation."""

    benchmark_name: str = Field(..., min_length=1, max_length=64)
    company_prices: list[DatedPricePoint] = Field(..., min_length=2, max_length=5000)
    benchmark_prices: list[DatedPricePoint] = Field(..., min_length=2, max_length=5000)
    min_matched_returns: int = Field(default=60, ge=5, le=2000)


class MarketBetaResult(_StrictModel):
    """Section 10.3 Beta output stored separately from accounting health."""

    benchmark_name: str
    beta: OptionalFiniteFloat = None
    matched_returns_count: int
    observation_start: Optional[date] = None
    observation_end: Optional[date] = None
    validity_status: ValidityStatus
    note: Optional[str] = None


class QuarterlyPeriodSnapshot(_StrictModel):
    """Single quarter financial slice for TTM & YTD->standalone conversion (§14.5)."""

    period_label: str = Field(..., min_length=1, max_length=32)
    period_start: date
    period_end: date
    statement_basis: StatementBasis
    is_cumulative_ytd: bool = False
    revenue: OptionalFiniteFloat = None
    ebitda: OptionalFiniteFloat = None
    profit_after_tax: OptionalFiniteFloat = None
    operating_cash_flow: OptionalFiniteFloat = None
    capex_outflow: OptionalFiniteFloat = None
    # Point-in-time quarter-end balances
    total_assets: OptionalFiniteFloat = None
    total_equity: OptionalFiniteFloat = None
    gross_debt: OptionalFiniteFloat = None
    cash_and_equivalents: OptionalFiniteFloat = None

    @model_validator(mode="after")
    def validate_dates(self) -> "QuarterlyPeriodSnapshot":
        if self.period_start > self.period_end:
            raise ValueError("Quarterly period_start cannot be after period_end.")
        return self


class TtmAggregationResult(_StrictModel):
    """Leakage-safe TTM flows & latest quarter-end balances (§14.5)."""

    validity_status: ValidityStatus
    statement_basis: Optional[StatementBasis] = None
    ttm_period_start: Optional[date] = None
    ttm_period_end: Optional[date] = None
    ttm_revenue: OptionalFiniteFloat = None
    ttm_ebitda: OptionalFiniteFloat = None
    ttm_profit_after_tax: OptionalFiniteFloat = None
    ttm_operating_cash_flow: OptionalFiniteFloat = None
    ttm_capex_outflow: OptionalFiniteFloat = None
    latest_total_assets: OptionalFiniteFloat = None
    latest_total_equity: OptionalFiniteFloat = None
    latest_gross_debt: OptionalFiniteFloat = None
    latest_cash_and_equivalents: OptionalFiniteFloat = None
    notes: list[str] = Field(default_factory=list)


class PeerMetricObservation(_StrictModel):
    """Section 11.1 peer record for reusable sector/industry benchmarking."""

    company_id: str = Field(..., min_length=1, max_length=64)
    sector_type: CompanySectorType = CompanySectorType.NON_FINANCIAL
    sector_code: str = Field(..., min_length=1, max_length=64)
    industry_code: Optional[str] = Field(default=None, max_length=64)
    period_end: date
    statement_basis: StatementBasis
    accounting_standard: str = Field(default="IND_AS", min_length=1, max_length=32)
    market_cap_bucket: Optional[str] = Field(default=None, max_length=32)
    metric_name: str = Field(..., min_length=1, max_length=64)
    metric_value: OptionalFiniteFloat = None
    validity_status: ValidityStatus = ValidityStatus.VALID
    source_reference: str = Field(default="CALLER_PEER", min_length=1, max_length=200)


class PeerExclusionRecord(_StrictModel):
    """Explicit exclusion audit trail per §11.1."""

    company_id: str
    reason: str


class PeerBenchmarkResult(_StrictModel):
    """Section 11.2-11.3 reusable peer benchmark distribution output."""

    metric_name: str
    peer_group_level: PeerGroupLevel
    peer_confidence_status: PeerConfidenceStatus
    peer_count: int
    total_candidates_considered: int
    peer_mean: OptionalFiniteFloat = None
    peer_median: OptionalFiniteFloat = None
    peer_p10: OptionalFiniteFloat = None
    peer_p25: OptionalFiniteFloat = None
    peer_p75: OptionalFiniteFloat = None
    peer_p90: OptionalFiniteFloat = None
    peer_std_dev: OptionalFiniteFloat = None
    peer_data_completeness_pct: float
    company_metric_value: OptionalFiniteFloat = None
    company_percentile_0_100: OptionalFiniteFloat = None
    exclusions: list[PeerExclusionRecord] = Field(default_factory=list)


class MetricScoringRule(_StrictModel):
    """Section 12.3 metric-to-score rule record."""

    metric_name: str = Field(..., min_length=1, max_length=64)
    section: Literal["profitability", "liquidity", "leverage", "cash_flow", "efficiency", "growth"]
    dimension: Literal[
        "profitability",
        "liquidity",
        "leverage",
        "cash_flow",
        "growth",
        "efficiency",
    ]
    metric_direction: MetricDirection
    weight_within_dimension: FiniteFloat = Field(default=1.0, gt=0.0)
    enabled_for_scoring: bool = True
    minimum_peer_count: int = Field(default=5, ge=1, le=1000)
    # Threshold band boundaries for fallback/rule scoring when peer groups are omitted
    band_low: OptionalFiniteFloat = None
    band_high: OptionalFiniteFloat = None
    target_low: OptionalFiniteFloat = None
    target_high: OptionalFiniteFloat = None


class DimensionScoreOutput(_StrictModel):
    """Section 12.4 health-score dimension output with coverage metadata."""

    dimension: str
    dimension_weight: float
    dimension_score: OptionalFiniteFloat = None
    status: ValidityStatus
    dimension_metrics_expected: int
    dimension_metrics_valid: int
    dimension_coverage_pct: float
    dimension_weight_coverage_pct: float
    dimension_confidence: HealthConfidenceLevel
    metric_scores: dict[str, OptionalFiniteFloat] = Field(default_factory=dict)
    excluded_metrics: list[str] = Field(default_factory=list)
    exclusion_reasons: dict[str, str] = Field(default_factory=dict)


class OfficialDisclosureFlags(_StrictModel):
    """Explicit external/official risk disclosures (§13.3 CRITICAL gating)."""

    restatement_under_review: bool = False
    going_concern_disclosure: bool = False
    confirmed_default_disclosure: bool = False
    source_references: list[str] = Field(default_factory=list)


class RiskFlagRecord(_StrictModel):
    """Section 13.1 & 16.2 structured risk flag with evidence & cluster assignment."""

    risk_flag_id: str
    company_id: str
    risk_category: str
    risk_code: str
    severity: RiskRuleSeverity
    triggered: bool
    evaluation_status: RiskEvaluationStatus
    observed_value: OptionalFiniteFloat = None
    threshold_value: OptionalFiniteFloat = None
    period_end: date
    persistence_periods: int
    evidence_metrics: list[str] = Field(default_factory=list)
    explanation: str
    source_references: list[str] = Field(default_factory=list)
    rule_version: str
    confidence: HealthConfidenceLevel
    risk_cluster_id: str


class RiskClusterSummary(_StrictModel):
    """Section 13.5 deduplicated cluster summary preserving individual flags."""

    risk_cluster_id: str
    highest_severity: RiskRuleSeverity
    triggered_codes: list[str]
    summary_explanation: str


class MlFeatureRecord(_StrictModel):
    """Section 15.3 leakage-safe ML feature record."""

    feature_name: str
    feature_value: OptionalFiniteFloat = None
    feature_period_end: date
    feature_period_type: PeriodType
    feature_available_as_of: date
    feature_validity_status: ValidityStatus
    feature_transformation: str = "RAW"
    feature_version: str


class HealthScoringPolicyConfig(_StrictModel):
    """Configurable Section 12-13 thresholds and version identifiers."""

    score_version: str = "health-v1.0.0"
    threshold_config_version: str = "thresholds-v1.0.0"
    rule_version: str = "risk-rules-v1.0.0"
    feature_version: str = "ml-features-v1.0.0"
    min_metric_weight_coverage_pct: FiniteFloat = Field(default=60.0, ge=0.0, le=100.0)
    min_dimension_weight_coverage_pct: FiniteFloat = Field(default=60.0, ge=0.0, le=100.0)
    interest_coverage_stress_threshold: FiniteFloat = Field(default=2.0, gt=0.0)
    high_net_leverage_threshold: FiniteFloat = Field(default=4.0, gt=0.0)
    weak_current_ratio_threshold: FiniteFloat = Field(default=1.0, gt=0.0)
    previous_overall_score: OptionalFiniteFloat = Field(default=None, ge=0.0, le=100.0)
    previous_score_version: Optional[str] = None
    previous_score_status: Optional[str] = None
    custom_scoring_rules: Optional[list[MetricScoringRule]] = None


class CompanyHealthAssessmentRequest(_StrictModel):
    """Request payload for Sections 10-16 health scoring, peer benchmarking & risk rules."""

    analysis_request: Optional[FinancialAnalysisRequest] = None
    analysis_response: Optional[FinancialAnalysisResponse] = None
    period_end: date
    available_as_of: date
    sector_code: str = Field(default="NON_FINANCIAL_GENERAL", min_length=1, max_length=64)
    industry_code: Optional[str] = Field(default=None, max_length=64)
    peer_observations: list[PeerMetricObservation] = Field(
        default_factory=list, max_length=2000
    )
    beta_market_input: Optional[MarketBetaInput] = None
    quarterly_history: Optional[list[QuarterlyPeriodSnapshot]] = Field(
        default=None, max_length=40
    )
    disclosures: OfficialDisclosureFlags = Field(default_factory=OfficialDisclosureFlags)
    health_policy: HealthScoringPolicyConfig = Field(default_factory=HealthScoringPolicyConfig)

    @model_validator(mode="after")
    def check_analysis_input_present(self) -> "CompanyHealthAssessmentRequest":
        if self.analysis_request is None and self.analysis_response is None:
            raise ValueError(
                "Either analysis_request or precomputed analysis_response must be supplied."
            )
        if self.available_as_of < self.period_end:
            raise ValueError(
                "available_as_of cannot predate period_end (statement cannot be published before period end)."
            )
        return self


class CompanyHealthAssessmentResponse(_StrictModel):
    """Section 12-16 integrated financial health, risk, beta, peer, and ML output."""

    company_id: str
    statement_basis: StatementBasis
    period_end: date
    available_as_of: date
    scope_status: ValidityStatus
    overall_score: OptionalFiniteFloat = None
    overall_score_status: Literal["SCORED", "INSUFFICIENT_DATA", "OUT_OF_SCOPE_V1"]
    overall_score_label: FinancialHealthLabel
    overall_confidence: HealthConfidenceLevel
    overall_coverage_pct: float
    overall_weight_coverage_pct: float
    score_change_yoy: OptionalFiniteFloat = None
    dimensions_included: list[str]
    dimensions_excluded: list[str]
    dimension_scores: dict[str, DimensionScoreOutput]
    peer_benchmarks: dict[str, PeerBenchmarkResult] = Field(default_factory=dict)
    risk_flags: list[RiskFlagRecord] = Field(default_factory=list)
    risk_clusters: list[RiskClusterSummary] = Field(default_factory=list)
    market_beta: Optional[MarketBetaResult] = None
    ttm_summary: Optional[TtmAggregationResult] = None
    ml_features: list[MlFeatureRecord] = Field(default_factory=list)
    score_version: str
    threshold_config_version: str
    rule_version: str
    calculation_timestamp: datetime
