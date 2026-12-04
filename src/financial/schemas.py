"""Pydantic v2 request and response contracts for Finance Engine V1."""

from __future__ import annotations

import math
from datetime import date
from typing import Annotated, Any, Optional

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from src.financial.enums import (
    CompanySectorType,
    IssueSeverity,
    PeriodType,
    StatementBasis,
    UnitScale,
    ValidityStatus,
)


def _validate_optional_finite_float(value: Any) -> Optional[float]:
    """Reject booleans, strings, NaN, and infinity while preserving None."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"Expected a finite numeric value or None, got {type(value).__name__}.")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError(f"Numeric value must be finite, got {value!r}.")
    return 0.0 if numeric == 0.0 else numeric


def _validate_required_finite_float(value: Any) -> float:
    """Reject None, booleans, strings, NaN, and infinity."""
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


class StatementPeriodMetadata(_StrictModel):
    """Traceable period, basis, currency, scale, and source metadata (Section 00.4)."""

    period_start: Optional[date] = None
    period_end: date
    period_type: PeriodType
    statement_basis: StatementBasis
    currency: str = Field(default="INR", min_length=3, max_length=10)
    unit_scale: UnitScale = UnitScale.CRORES
    fx_rate_to_inr: OptionalFiniteFloat = Field(
        default=None,
        description="Explicit period exchange rate to INR when currency != INR.",
    )
    source_type: str = Field(..., min_length=1, max_length=100)
    source_reference: str = Field(..., min_length=1, max_length=300)
    restatement_version: Optional[str] = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def validate_dates_and_currency(self) -> "StatementPeriodMetadata":
        self.currency = self.currency.strip().upper()
        self.source_type = self.source_type.strip()
        self.source_reference = self.source_reference.strip()
        if not self.currency:
            raise ValueError("currency must be a non-empty code.")
        if not self.source_type or not self.source_reference:
            raise ValueError("source_type and source_reference must be non-empty.")
        if self.period_type != PeriodType.POINT_IN_TIME and self.period_start is not None:
            if self.period_start > self.period_end:
                raise ValueError("period_start cannot be after period_end.")
        if self.fx_rate_to_inr is not None and self.fx_rate_to_inr <= 0.0:
            raise ValueError("fx_rate_to_inr must be > 0 when provided.")
        return self


class IncomeStatementInputs(_StrictModel):
    """Canonical income statement variables (Section 01.1)."""

    revenue_from_operations: OptionalFiniteFloat = None
    other_operating_income: OptionalFiniteFloat = None
    total_operating_revenue: OptionalFiniteFloat = None
    cost_of_goods_sold: OptionalFiniteFloat = None
    credit_sales: OptionalFiniteFloat = None
    credit_purchases: OptionalFiniteFloat = None
    employee_benefit_expense: OptionalFiniteFloat = None
    other_operating_expenses: OptionalFiniteFloat = None
    depreciation_amortisation: OptionalFiniteFloat = None
    ebit: OptionalFiniteFloat = None
    reported_ebitda: OptionalFiniteFloat = None
    finance_costs: OptionalFiniteFloat = None
    profit_before_tax: OptionalFiniteFloat = None
    income_tax_expense: OptionalFiniteFloat = None
    profit_after_tax: OptionalFiniteFloat = None
    profit_attributable_to_parent: OptionalFiniteFloat = None
    profit_attributable_to_nci: OptionalFiniteFloat = None


class BalanceSheetInputs(_StrictModel):
    """Canonical balance-sheet variables (Section 01.2)."""

    total_assets: OptionalFiniteFloat = None
    total_equity_and_liabilities: OptionalFiniteFloat = None
    current_assets: OptionalFiniteFloat = None
    inventory: OptionalFiniteFloat = None
    trade_receivables: OptionalFiniteFloat = None
    cash_and_cash_equivalents: OptionalFiniteFloat = None
    bank_balances_other_than_cash: OptionalFiniteFloat = None
    restricted_cash_or_margin_money: OptionalFiniteFloat = None
    current_liabilities: OptionalFiniteFloat = None
    trade_payables: OptionalFiniteFloat = None
    short_term_borrowings: OptionalFiniteFloat = None
    current_maturities_of_long_term_debt: OptionalFiniteFloat = None
    long_term_borrowings: OptionalFiniteFloat = None
    lease_liabilities_current: OptionalFiniteFloat = None
    lease_liabilities_non_current: OptionalFiniteFloat = None
    total_borrowings_reported: OptionalFiniteFloat = None
    total_liabilities_reported: OptionalFiniteFloat = None
    total_equity: OptionalFiniteFloat = None
    equity_attributable_to_parent: OptionalFiniteFloat = None
    non_controlling_interest: OptionalFiniteFloat = None


class CashFlowInputs(_StrictModel):
    """Canonical cash-flow statement variables (Section 01.3)."""

    cash_flow_from_operations: OptionalFiniteFloat = None
    capital_expenditure: OptionalFiniteFloat = Field(
        default=None,
        description="Cash capex normalized as a positive spend amount.",
    )
    cash_flow_from_investing: OptionalFiniteFloat = None
    cash_flow_from_financing: OptionalFiniteFloat = None
    dividends_paid: OptionalFiniteFloat = Field(
        default=None,
        description="Cash dividends paid normalized as a positive amount.",
    )
    interest_paid: OptionalFiniteFloat = None


class MarketDataInputs(_StrictModel):
    """Canonical market-data inputs for valuation metrics (Section 01.4)."""

    market_price: OptionalFiniteFloat = None
    market_data_date: Optional[date] = None
    shares_outstanding_basic: OptionalFiniteFloat = None
    share_count_date: Optional[date] = None
    dividend_per_share_ttm: OptionalFiniteFloat = None
    market_cap_reported: OptionalFiniteFloat = None
    market_cap_unit_scale: UnitScale = UnitScale.CRORES
    price_adjustment_method: Optional[str] = Field(default=None, max_length=64)


class FinancialPolicyConfig(_StrictModel):
    """Configurable tolerances and provisional screening bands (Sections 02.3, 03.8, 04.5, 05.8, 08.5)."""

    balance_sheet_rel_tolerance: FiniteFloat = Field(default=0.005, ge=0.0, le=0.2)
    balance_sheet_abs_tolerance_cr: FiniteFloat = Field(default=0.5, ge=0.0)
    ebitda_disagreement_rel_tolerance: FiniteFloat = Field(default=0.02, ge=0.0, le=0.5)
    plausible_tax_rate_min: FiniteFloat = Field(default=0.0, ge=0.0, le=0.5)
    plausible_tax_rate_max: FiniteFloat = Field(default=0.50, ge=0.1, le=0.9)
    normalized_tax_rate: OptionalFiniteFloat = Field(default=None, ge=0.0, le=0.6)
    current_ratio_low: FiniteFloat = Field(default=1.0, gt=0.0)
    current_ratio_review: FiniteFloat = Field(default=1.5, gt=0.0)
    quick_ratio_low: FiniteFloat = Field(default=0.75, gt=0.0)
    cash_ratio_low: FiniteFloat = Field(default=0.20, gt=0.0)
    net_debt_to_ebitda_elevated: FiniteFloat = Field(default=3.0, gt=0.0)
    net_debt_to_ebitda_high: FiniteFloat = Field(default=4.0, gt=0.0)
    interest_coverage_low: FiniteFloat = Field(default=2.0, gt=0.0)
    debt_to_equity_elevated: FiniteFloat = Field(default=1.0, gt=0.0)
    debt_to_assets_pct_elevated: FiniteFloat = Field(default=50.0, gt=0.0)
    margin_compression_pp_threshold: FiniteFloat = Field(default=2.0, gt=0.0)
    receivables_days_deterioration_threshold: FiniteFloat = Field(default=10.0, gt=0.0)
    debt_growth_excess_pct_threshold: FiniteFloat = Field(default=15.0, gt=0.0)


class AnnualRevenuePoint(_StrictModel):
    """Annual revenue observation for multi-year CAGR and consistency analysis (Section 08.2, 08.4)."""

    fiscal_year_end: date
    revenue: OptionalFiniteFloat = None
    comparability_discontinuity: bool = False


class RevenueConsistencySummary(_StrictModel):
    """Multi-year revenue growth consistency and completeness output (Section 08.4)."""

    revenue_growth_yoy_series: list[OptionalFiniteFloat] = Field(default_factory=list)
    revenue_cagr_3y_pct: OptionalFiniteFloat = None
    revenue_cagr_5y_pct: OptionalFiniteFloat = None
    revenue_positive_growth_years: int = 0
    revenue_negative_growth_years: int = 0
    revenue_growth_volatility: OptionalFiniteFloat = None
    revenue_series_completeness_pct: OptionalFiniteFloat = None
    comparability_flag: bool = False
    validity_status: ValidityStatus = ValidityStatus.VALID


class ValidationIssue(_StrictModel):
    """Explicit data-quality or policy screening issue (Section 00.3)."""

    code: str
    status: ValidityStatus
    severity: IssueSeverity
    message: str
    field_names: list[str] = Field(default_factory=list)
    observed_value: OptionalFiniteFloat = None
    threshold: OptionalFiniteFloat = None


class MonetaryNormalizationRecord(_StrictModel):
    """Audit record preserving raw and INR-Crore normalized values (Section 02.1)."""

    statement_section: str
    metric_name: str
    raw_value: OptionalFiniteFloat
    raw_unit_scale: UnitScale
    raw_currency: str
    normalized_value_inr_crore: OptionalFiniteFloat
    normalization_method: str
    validity_status: ValidityStatus


class FinancialMetricOutput(_StrictModel):
    """Standard metric output bundle preserving traceability (Section 00.3, 03)."""

    metric_name: str
    value: OptionalFiniteFloat = None
    unit: str
    validity_status: ValidityStatus
    confidence_note: Optional[str] = None
    label: Optional[str] = None
    input_references: list[str] = Field(default_factory=list)
    validation_issues: list[ValidationIssue] = Field(default_factory=list)


class FinancialAnalysisRequest(_StrictModel):
    """Top-level payload for Finance Engine V1 normalization and ratio evaluation."""

    company_id: str = Field(..., min_length=1, max_length=64)
    sector_type: CompanySectorType = CompanySectorType.NON_FINANCIAL
    accounting_standard: str = Field(default="IND_AS", min_length=1, max_length=32)
    current_metadata: StatementPeriodMetadata
    income_statement: IncomeStatementInputs = Field(default_factory=IncomeStatementInputs)
    balance_sheet: BalanceSheetInputs = Field(default_factory=BalanceSheetInputs)
    cash_flow: Optional[CashFlowInputs] = None
    previous_metadata: Optional[StatementPeriodMetadata] = None
    previous_balance_sheet: Optional[BalanceSheetInputs] = None
    previous_income_statement: Optional[IncomeStatementInputs] = None
    previous_cash_flow: Optional[CashFlowInputs] = None
    historical_annual_revenues: Optional[list[AnnualRevenuePoint]] = Field(
        default=None, max_length=50
    )
    market_data: Optional[MarketDataInputs] = None
    include_lease_liabilities_in_debt: bool = True
    policy: FinancialPolicyConfig = Field(default_factory=FinancialPolicyConfig)

    @model_validator(mode="after")
    def validate_identifiers(self) -> "FinancialAnalysisRequest":
        self.company_id = self.company_id.strip()
        self.accounting_standard = self.accounting_standard.strip()
        if not self.company_id:
            raise ValueError("company_id must be non-empty.")
        if not self.accounting_standard:
            raise ValueError("accounting_standard must be non-empty.")
        return self


class FinancialAnalysisResponse(_StrictModel):
    """Structured Finance Engine V1 evaluation result."""

    company_id: str
    sector_type: CompanySectorType
    accounting_standard: str
    scope_status: ValidityStatus
    statement_basis: StatementBasis
    period_type: PeriodType
    normalized_currency: str = "INR"
    normalized_unit_scale: UnitScale = UnitScale.CRORES
    debt_definition: str
    normalization_records: list[MonetaryNormalizationRecord] = Field(default_factory=list)
    validation_issues: list[ValidationIssue] = Field(default_factory=list)
    profitability: dict[str, FinancialMetricOutput] = Field(default_factory=dict)
    liquidity: dict[str, FinancialMetricOutput] = Field(default_factory=dict)
    leverage: dict[str, FinancialMetricOutput] = Field(default_factory=dict)
    cash_flow: dict[str, FinancialMetricOutput] = Field(default_factory=dict)
    valuation: dict[str, FinancialMetricOutput] = Field(default_factory=dict)
    efficiency: dict[str, FinancialMetricOutput] = Field(default_factory=dict)
    growth: dict[str, FinancialMetricOutput] = Field(default_factory=dict)
    revenue_consistency: Optional[RevenueConsistencySummary] = None
