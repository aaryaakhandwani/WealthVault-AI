"""Finance Engine V1 Sections 10-16 implementation.

Implements:
- Section 10.3: Date-aligned Market Beta vs benchmark (`compute_market_risk_beta`)
- Section 11: Reusable Sector/Industry Peer Benchmarking (`evaluate_peer_benchmarks`)
- Section 12: 0-100 Multi-Dimension Health Scoring (`evaluate_financial_health_score`)
- Section 13: Rule-Based Risk Detection + Cluster Deduplication (`evaluate_risk_detection_rules`)
- Section 14.5: Leakage-safe Quarterly -> TTM aggregation (`aggregate_quarterly_ttm`)
- Section 15.3: Point-in-time ML Feature Extraction (`build_ml_feature_records`)
- Orchestrator: `assess_company_financial_health`
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Iterable, Optional

from src.financial.engine import analyze_company_financials
from src.financial.enums import (
    CompanySectorType,
    PeriodType,
    StatementBasis,
    ValidityStatus,
)
from src.financial.health_schemas import (
    CompanyHealthAssessmentRequest,
    CompanyHealthAssessmentResponse,
    DimensionScoreOutput,
    FinancialHealthLabel,
    HealthConfidenceLevel,
    HealthScoringPolicyConfig,
    MarketBetaInput,
    MarketBetaResult,
    MetricDirection,
    MetricScoringRule,
    MlFeatureRecord,
    OfficialDisclosureFlags,
    PeerBenchmarkResult,
    PeerConfidenceStatus,
    PeerExclusionRecord,
    PeerGroupLevel,
    PeerMetricObservation,
    QuarterlyPeriodSnapshot,
    RiskClusterSummary,
    RiskEvaluationStatus,
    RiskFlagRecord,
    RiskRuleSeverity,
    TtmAggregationResult,
)
from src.financial.schemas import FinancialAnalysisResponse, FinancialMetricOutput

_OUT_OF_SCOPE_SECTORS = {
    CompanySectorType.BANK,
    CompanySectorType.NBFC,
    CompanySectorType.INSURANCE,
    CompanySectorType.OTHER_FINANCIAL,
}

_EXCLUDED_METRIC_STATUSES = {
    ValidityStatus.MISSING_INPUT,
    ValidityStatus.NOT_INTERPRETABLE,
    ValidityStatus.INVALID_INPUT,
    ValidityStatus.PERIOD_MISMATCH,
    ValidityStatus.BASIS_MISMATCH,
    ValidityStatus.UNIT_MISMATCH,
    ValidityStatus.NOT_APPLICABLE,
    ValidityStatus.OUT_OF_SCOPE_V1,
}

_SEVERITY_ORDER = {
    RiskRuleSeverity.LOW: 1,
    RiskRuleSeverity.MEDIUM: 2,
    RiskRuleSeverity.HIGH: 3,
    RiskRuleSeverity.CRITICAL: 4,
}

DIMENSION_WEIGHTS: dict[str, float] = {
    "profitability": 0.25,
    "liquidity": 0.15,
    "leverage": 0.20,
    "cash_flow": 0.20,
    "growth": 0.10,
    "efficiency": 0.10,
}

DEFAULT_SCORING_RULES: tuple[MetricScoringRule, ...] = (
    MetricScoringRule(
        metric_name="ebit_margin_pct",
        section="profitability",
        dimension="profitability",
        metric_direction=MetricDirection.HIGHER_BETTER,
        weight_within_dimension=1.0,
        band_low=0.0,
        band_high=25.0,
    ),
    MetricScoringRule(
        metric_name="net_profit_margin_pct",
        section="profitability",
        dimension="profitability",
        metric_direction=MetricDirection.HIGHER_BETTER,
        weight_within_dimension=1.0,
        band_low=0.0,
        band_high=20.0,
    ),
    MetricScoringRule(
        metric_name="roe_total_equity_pct",
        section="profitability",
        dimension="profitability",
        metric_direction=MetricDirection.HIGHER_BETTER,
        weight_within_dimension=1.0,
        band_low=0.0,
        band_high=25.0,
    ),
    MetricScoringRule(
        metric_name="roic_pct",
        section="profitability",
        dimension="profitability",
        metric_direction=MetricDirection.HIGHER_BETTER,
        weight_within_dimension=1.0,
        band_low=0.0,
        band_high=25.0,
    ),
    MetricScoringRule(
        metric_name="current_ratio",
        section="liquidity",
        dimension="liquidity",
        metric_direction=MetricDirection.TARGET_RANGE,
        weight_within_dimension=1.0,
        band_low=0.5,
        target_low=1.2,
        target_high=2.5,
        band_high=5.0,
    ),
    MetricScoringRule(
        metric_name="quick_ratio",
        section="liquidity",
        dimension="liquidity",
        metric_direction=MetricDirection.HIGHER_BETTER,
        weight_within_dimension=1.0,
        band_low=0.5,
        band_high=1.5,
    ),
    MetricScoringRule(
        metric_name="net_debt_to_ebitda",
        section="leverage",
        dimension="leverage",
        metric_direction=MetricDirection.LOWER_BETTER,
        weight_within_dimension=1.0,
        band_low=0.0,
        band_high=5.0,
    ),
    MetricScoringRule(
        metric_name="interest_coverage",
        section="leverage",
        dimension="leverage",
        metric_direction=MetricDirection.HIGHER_BETTER,
        weight_within_dimension=1.0,
        band_low=1.0,
        band_high=8.0,
    ),
    MetricScoringRule(
        metric_name="operating_cash_flow_to_pat",
        section="cash_flow",
        dimension="cash_flow",
        metric_direction=MetricDirection.HIGHER_BETTER,
        weight_within_dimension=1.0,
        band_low=0.0,
        band_high=1.2,
    ),
    MetricScoringRule(
        metric_name="free_cash_flow_margin_pct",
        section="cash_flow",
        dimension="cash_flow",
        metric_direction=MetricDirection.HIGHER_BETTER,
        weight_within_dimension=1.0,
        band_low=-5.0,
        band_high=15.0,
    ),
    MetricScoringRule(
        metric_name="revenue_growth_yoy_pct",
        section="growth",
        dimension="growth",
        metric_direction=MetricDirection.HIGHER_BETTER,
        weight_within_dimension=1.0,
        band_low=-10.0,
        band_high=25.0,
    ),
    MetricScoringRule(
        metric_name="net_profit_margin_change_pp",
        section="growth",
        dimension="growth",
        metric_direction=MetricDirection.HIGHER_BETTER,
        weight_within_dimension=1.0,
        band_low=-5.0,
        band_high=5.0,
    ),
    MetricScoringRule(
        metric_name="asset_turnover",
        section="efficiency",
        dimension="efficiency",
        metric_direction=MetricDirection.HIGHER_BETTER,
        weight_within_dimension=1.0,
        band_low=0.2,
        band_high=2.0,
    ),
    MetricScoringRule(
        metric_name="cash_conversion_cycle_days",
        section="efficiency",
        dimension="efficiency",
        metric_direction=MetricDirection.LOWER_BETTER,
        weight_within_dimension=1.0,
        band_low=0.0,
        band_high=180.0,
    ),
)


def _round4(value: float) -> float:
    res = round(float(value), 4)
    return 0.0 if res == 0.0 else res


def _quantile_linear(sorted_vals: list[float], q: float) -> float:
    n = len(sorted_vals)
    if n == 1:
        return sorted_vals[0]
    pos = (n - 1) * q
    lo = math.floor(pos)
    hi = math.ceil(pos)
    frac = pos - lo
    return sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo])


def _get_metric(
    resp: FinancialAnalysisResponse,
    section: str,
    metric_name: str,
) -> Optional[FinancialMetricOutput]:
    bucket: dict[str, FinancialMetricOutput] = getattr(resp, section, {})
    return bucket.get(metric_name)


def compute_market_risk_beta(beta_input: MarketBetaInput) -> MarketBetaResult:
    """Section 10.3: Date-aligned OLS Beta `cov(r_c, r_b) / var(r_b)`."""
    comp_map = {pt.price_date: pt.adjusted_close for pt in beta_input.company_prices}
    bench_map = {pt.price_date: pt.adjusted_close for pt in beta_input.benchmark_prices}
    common_dates = sorted(set(comp_map.keys()) & set(bench_map.keys()))

    if len(common_dates) < 2:
        return MarketBetaResult(
            benchmark_name=beta_input.benchmark_name,
            beta=None,
            matched_returns_count=0,
            validity_status=ValidityStatus.LOW_CONFIDENCE,
            note="Fewer than 2 overlapping trading dates between company and benchmark.",
        )

    c_rets: list[float] = []
    b_rets: list[float] = []
    for idx in range(1, len(common_dates)):
        d_prev, d_curr = common_dates[idx - 1], common_dates[idx]
        c_rets.append(comp_map[d_curr] / comp_map[d_prev] - 1.0)
        b_rets.append(bench_map[d_curr] / bench_map[d_prev] - 1.0)

    n = len(c_rets)
    obs_start = common_dates[1]
    obs_end = common_dates[-1]
    if n < beta_input.min_matched_returns:
        return MarketBetaResult(
            benchmark_name=beta_input.benchmark_name,
            beta=None,
            matched_returns_count=n,
            observation_start=obs_start,
            observation_end=obs_end,
            validity_status=ValidityStatus.LOW_CONFIDENCE,
            note=(
                f"Matched daily returns ({n}) below configured min_matched_returns "
                f"({beta_input.min_matched_returns})."
            ),
        )

    mean_c = sum(c_rets) / n
    mean_b = sum(b_rets) / n
    var_b = sum((b - mean_b) ** 2 for b in b_rets) / (n - 1)
    if var_b <= 0.0:
        return MarketBetaResult(
            benchmark_name=beta_input.benchmark_name,
            beta=None,
            matched_returns_count=n,
            observation_start=obs_start,
            observation_end=obs_end,
            validity_status=ValidityStatus.NOT_INTERPRETABLE,
            note="Benchmark return variance is zero; beta is NOT_INTERPRETABLE.",
        )

    cov_cb = sum((c - mean_c) * (b - mean_b) for c, b in zip(c_rets, b_rets)) / (n - 1)
    return MarketBetaResult(
        benchmark_name=beta_input.benchmark_name,
        beta=_round4(cov_cb / var_b),
        matched_returns_count=n,
        observation_start=obs_start,
        observation_end=obs_end,
        validity_status=ValidityStatus.VALID,
    )


def aggregate_quarterly_ttm(
    quarters: list[QuarterlyPeriodSnapshot],
) -> TtmAggregationResult:
    """Section 14.5: Consecutive 4-quarter TTM aggregation with YTD cumulative support."""
    if not quarters:
        return TtmAggregationResult(
            validity_status=ValidityStatus.MISSING_INPUT,
            notes=["No quarterly records supplied."],
        )

    ordered = sorted(quarters, key=lambda q: q.period_end)
    bases = {q.statement_basis for q in ordered}
    if len(bases) > 1:
        return TtmAggregationResult(
            validity_status=ValidityStatus.BASIS_MISMATCH,
            notes=["Mixed STANDALONE and CONSOLIDATED quarters cannot be combined into TTM."],
        )
    basis = next(iter(bases))

    # Check consecutive non-overlapping quarter progression on latest 4 quarters
    if len(ordered) < 4:
        return TtmAggregationResult(
            validity_status=ValidityStatus.MISSING_INPUT,
            statement_basis=basis,
            notes=[f"Need 4 quarters for TTM calculation; got {len(ordered)}."],
        )

    window = ordered[-4:]
    notes: list[str] = []
    # Convert cumulative YTD figures to standalone quarter flows if consecutive within same FY
    standalone_flows: list[dict[str, Optional[float]]] = []
    flow_fields = (
        "revenue",
        "ebitda",
        "profit_after_tax",
        "operating_cash_flow",
        "capex_outflow",
    )

    for idx, q in enumerate(window):
        if idx > 0 and not q.is_cumulative_ytd:
            gap_days = (q.period_start - window[idx - 1].period_end).days
            if gap_days > 10 or gap_days < 0:
                return TtmAggregationResult(
                    validity_status=ValidityStatus.PERIOD_MISMATCH,
                    statement_basis=basis,
                    notes=[
                        f"Non-consecutive quarters detected between "
                        f"{window[idx - 1].period_label} and {q.period_label}."
                    ],
                )

        if not q.is_cumulative_ytd:
            standalone_flows.append({f: getattr(q, f) for f in flow_fields})
            continue

        # Cumulative YTD conversion requires the immediate preceding quarter sharing period_start
        if idx == 0:
            return TtmAggregationResult(
                validity_status=ValidityStatus.PERIOD_MISMATCH,
                statement_basis=basis,
                notes=[
                    f"Cannot convert cumulative YTD quarter {q.period_label} without prior quarter."
                ],
            )
        prev_q = window[idx - 1]
        if q.period_start != prev_q.period_start or q.period_end <= prev_q.period_end:
            return TtmAggregationResult(
                validity_status=ValidityStatus.PERIOD_MISMATCH,
                statement_basis=basis,
                notes=[
                    f"Incompatible YTD cumulative boundary between {prev_q.period_label} and {q.period_label}."
                ],
            )
        converted: dict[str, Optional[float]] = {}
        for f in flow_fields:
            curr_v = getattr(q, f)
            prev_v = getattr(prev_q, f)
            converted[f] = (curr_v - prev_v) if (curr_v is not None and prev_v is not None) else None
        notes.append(f"Derived standalone flow for {q.period_label} from cumulative YTD.")
        standalone_flows.append(converted)

    def _sum_ttm(field: str) -> Optional[float]:
        vals = [row[field] for row in standalone_flows]
        if any(v is None for v in vals):
            notes.append(f"{field}: missing quarter; TTM omitted (no zero substitution).")
            return None
        return _round4(sum(v for v in vals if v is not None))

    latest_q = window[-1]
    return TtmAggregationResult(
        validity_status=ValidityStatus.VALID,
        statement_basis=basis,
        ttm_period_start=window[0].period_start,
        ttm_period_end=latest_q.period_end,
        ttm_revenue=_sum_ttm("revenue"),
        ttm_ebitda=_sum_ttm("ebitda"),
        ttm_profit_after_tax=_sum_ttm("profit_after_tax"),
        ttm_operating_cash_flow=_sum_ttm("operating_cash_flow"),
        ttm_capex_outflow=_sum_ttm("capex_outflow"),
        latest_total_assets=latest_q.total_assets,
        latest_total_equity=latest_q.total_equity,
        latest_gross_debt=latest_q.gross_debt,
        latest_cash_and_equivalents=latest_q.cash_and_equivalents,
        notes=notes,
    )


def evaluate_peer_benchmarks(
    *,
    company_id: str,
    sector_code: str,
    industry_code: Optional[str],
    statement_basis: StatementBasis,
    accounting_standard: str,
    period_end: date,
    metric_name: str,
    company_value: Optional[float],
    company_status: ValidityStatus,
    direction: MetricDirection,
    candidates: Iterable[PeerMetricObservation],
    min_standard_peers: int = 10,
) -> PeerBenchmarkResult:
    """Section 11: Reusable peer-group selection, exclusion log, and percentile stats."""
    metric_candidates = [c for c in candidates if c.metric_name == metric_name]
    exclusions: list[PeerExclusionRecord] = []
    eligible: list[PeerMetricObservation] = []

    for obs in metric_candidates:
        if obs.company_id == company_id:
            continue
        if obs.sector_type in _OUT_OF_SCOPE_SECTORS:
            exclusions.append(
                PeerExclusionRecord(
                    company_id=obs.company_id,
                    reason="EXCLUDED_FINANCIAL_INSTITUTION",
                )
            )
            continue
        if obs.statement_basis != statement_basis:
            exclusions.append(
                PeerExclusionRecord(
                    company_id=obs.company_id,
                    reason=f"BASIS_MISMATCH ({obs.statement_basis.value} != {statement_basis.value})",
                )
            )
            continue
        if obs.accounting_standard != accounting_standard:
            exclusions.append(
                PeerExclusionRecord(
                    company_id=obs.company_id,
                    reason=f"ACCOUNTING_STANDARD_MISMATCH ({obs.accounting_standard})",
                )
            )
            continue
        if abs((obs.period_end - period_end).days) > 366:
            exclusions.append(
                PeerExclusionRecord(
                    company_id=obs.company_id,
                    reason="PERIOD_INCOMPATIBLE",
                )
            )
            continue
        if obs.metric_value is None or obs.validity_status in _EXCLUDED_METRIC_STATUSES:
            exclusions.append(
                PeerExclusionRecord(
                    company_id=obs.company_id,
                    reason=f"UNAVAILABLE_METRIC ({obs.validity_status.value})",
                )
            )
            continue
        eligible.append(obs)

    industry_peers = (
        [o for o in eligible if o.industry_code == industry_code]
        if industry_code
        else []
    )
    sector_peers = [o for o in eligible if o.sector_code == sector_code]

    if industry_code and len(industry_peers) >= min_standard_peers:
        chosen = industry_peers
        level = PeerGroupLevel.INDUSTRY
    elif sector_peers:
        chosen = sector_peers
        level = PeerGroupLevel.SECTOR
    else:
        chosen = []
        level = PeerGroupLevel.UNAVAILABLE

    peer_count = len(chosen)
    total_considered = len(metric_candidates)
    completeness = (
        _round4((peer_count / total_considered) * 100.0) if total_considered > 0 else 0.0
    )

    if peer_count <= 4:
        conf_status = PeerConfidenceStatus.INSUFFICIENT_PEERS
    elif peer_count < min_standard_peers:
        conf_status = PeerConfidenceStatus.PROVISIONAL
    else:
        conf_status = PeerConfidenceStatus.STANDARD

    if peer_count == 0:
        return PeerBenchmarkResult(
            metric_name=metric_name,
            peer_group_level=level,
            peer_confidence_status=conf_status,
            peer_count=0,
            total_candidates_considered=total_considered,
            peer_data_completeness_pct=completeness,
            company_metric_value=company_value,
            exclusions=exclusions,
        )

    vals = sorted(float(o.metric_value) for o in chosen if o.metric_value is not None)
    mean_v = sum(vals) / peer_count
    std_v = (
        math.sqrt(sum((v - mean_v) ** 2 for v in vals) / (peer_count - 1))
        if peer_count >= 2
        else 0.0
    )

    pct_score: Optional[float] = None
    if (
        conf_status != PeerConfidenceStatus.INSUFFICIENT_PEERS
        and company_value is not None
        and company_status not in _EXCLUDED_METRIC_STATUSES
        and direction != MetricDirection.CONTEXT_ONLY
    ):
        # Average rank percentile among peers + target value
        if direction == MetricDirection.TARGET_RANGE:
            med = _quantile_linear(vals, 0.50)
            dist = abs(company_value - med)
            peer_dists = [abs(v - med) for v in vals]
            better_or_equal = sum(1 for d in peer_dists if d >= dist)
            pct_score = _round4((better_or_equal / peer_count) * 100.0)
        elif direction == MetricDirection.HIGHER_BETTER:
            below = sum(1 for v in vals if v < company_value)
            equal = sum(1 for v in vals if v == company_value)
            pct_score = _round4(((below + 0.5 * equal) / peer_count) * 100.0)
        else:  # LOWER_BETTER
            above = sum(1 for v in vals if v > company_value)
            equal = sum(1 for v in vals if v == company_value)
            pct_score = _round4(((above + 0.5 * equal) / peer_count) * 100.0)

    return PeerBenchmarkResult(
        metric_name=metric_name,
        peer_group_level=level,
        peer_confidence_status=conf_status,
        peer_count=peer_count,
        total_candidates_considered=total_considered,
        peer_mean=_round4(mean_v),
        peer_median=_round4(_quantile_linear(vals, 0.50)),
        peer_p10=_round4(_quantile_linear(vals, 0.10)),
        peer_p25=_round4(_quantile_linear(vals, 0.25)),
        peer_p75=_round4(_quantile_linear(vals, 0.75)),
        peer_p90=_round4(_quantile_linear(vals, 0.90)),
        peer_std_dev=_round4(std_v),
        peer_data_completeness_pct=completeness,
        company_metric_value=company_value,
        company_percentile_0_100=pct_score,
        exclusions=exclusions,
    )


def _score_metric_from_bands(
    value: float,
    rule: MetricScoringRule,
    *,
    is_net_cash: bool = False,
) -> Optional[float]:
    if rule.metric_direction == MetricDirection.CONTEXT_ONLY:
        return None
    if rule.metric_name == "net_debt_to_ebitda" and is_net_cash:
        return 100.0
    lo = rule.band_low
    hi = rule.band_high
    if lo is None or hi is None or hi <= lo:
        return None

    if rule.metric_direction == MetricDirection.HIGHER_BETTER:
        if value <= lo:
            return 0.0
        if value >= hi:
            return 100.0
        return _round4(((value - lo) / (hi - lo)) * 100.0)

    if rule.metric_direction == MetricDirection.LOWER_BETTER:
        if value <= lo:
            return 100.0
        if value >= hi:
            return 0.0
        return _round4(((hi - value) / (hi - lo)) * 100.0)

    # TARGET_RANGE (§11.4 Current Ratio etc.)
    t_lo = rule.target_low if rule.target_low is not None else lo
    t_hi = rule.target_high if rule.target_high is not None else hi
    if t_lo <= value <= t_hi:
        return 100.0
    if value < t_lo:
        if value <= lo or t_lo <= lo:
            return 0.0
        return _round4(((value - lo) / (t_lo - lo)) * 100.0)
    if value >= hi or hi <= t_hi:
        return 0.0
    return _round4(((hi - value) / (hi - t_hi)) * 100.0)


def _label_from_score(score: float) -> FinancialHealthLabel:
    if score >= 80.0:
        return FinancialHealthLabel.STRONG
    if score >= 65.0:
        return FinancialHealthLabel.HEALTHY
    if score >= 50.0:
        return FinancialHealthLabel.MODERATE
    if score >= 35.0:
        return FinancialHealthLabel.WEAK
    return FinancialHealthLabel.VERY_WEAK


def evaluate_risk_detection_rules(
    resp: FinancialAnalysisResponse,
    *,
    period_end: date,
    disclosures: OfficialDisclosureFlags,
    policy: HealthScoringPolicyConfig,
    dimension_scores: dict[str, DimensionScoreOutput],
    raw_equity: Optional[float] = None,
    raw_ebitda: Optional[float] = None,
    raw_ocf: Optional[float] = None,
) -> tuple[list[RiskFlagRecord], list[RiskClusterSummary]]:
    """Section 13: Single-metric, persistence, combined risk rules & deduplication."""
    cid = resp.company_id
    issue_codes = {iss.code for iss in resp.validation_issues}
    refs = disclosures.source_references or [f"FIN_ANALYSIS:{cid}"]

    def _mk_flag(
        flag_id: str,
        category: str,
        code: str,
        severity: RiskRuleSeverity,
        eval_status: RiskEvaluationStatus,
        *,
        observed: Optional[float] = None,
        threshold: Optional[float] = None,
        persistence: int = 1,
        evidence: list[str] | None = None,
        explanation: str = "",
        cluster: str,
        confidence: HealthConfidenceLevel = HealthConfidenceLevel.HIGH,
    ) -> RiskFlagRecord:
        triggered = eval_status == RiskEvaluationStatus.TRIGGERED
        return RiskFlagRecord(
            risk_flag_id=flag_id,
            company_id=cid,
            risk_category=category,
            risk_code=code,
            severity=severity,
            triggered=triggered,
            evaluation_status=eval_status,
            observed_value=observed,
            threshold_value=threshold,
            period_end=period_end,
            persistence_periods=persistence,
            evidence_metrics=evidence or [],
            explanation=explanation if triggered else (
                "Required inputs missing; combined rule NOT_EVALUABLE."
                if eval_status == RiskEvaluationStatus.NOT_EVALUABLE
                else "Condition not met."
            ),
            source_references=refs,
            rule_version=policy.rule_version,
            confidence=confidence,
            risk_cluster_id=cluster,
        )

    flags: list[RiskFlagRecord] = []

    # Solvency & Leverage rules
    eq_status = (
        RiskEvaluationStatus.TRIGGERED
        if (raw_equity is not None and raw_equity < 0.0)
        else (RiskEvaluationStatus.CLEAR if raw_equity is not None else RiskEvaluationStatus.NOT_EVALUABLE)
    )
    flags.append(
        _mk_flag(
            "R_NEG_EQUITY",
            "leverage",
            "NEGATIVE_EQUITY",
            RiskRuleSeverity.HIGH,
            eq_status,
            observed=raw_equity,
            threshold=0.0,
            evidence=["total_equity"],
            explanation="Total equity is negative, indicating accumulated losses exceed paid-in equity.",
            cluster="CLUSTER_SOLVENCY_DEFAULT",
        )
    )

    ebitda_metric = _get_metric(resp, "profitability", "ebitda")
    ebitda_val = raw_ebitda if raw_ebitda is not None else (ebitda_metric.value if ebitda_metric else None)
    ebitda_status = (
        RiskEvaluationStatus.TRIGGERED
        if (ebitda_val is not None and ebitda_val < 0.0)
        else (RiskEvaluationStatus.CLEAR if ebitda_val is not None else RiskEvaluationStatus.NOT_EVALUABLE)
    )
    flags.append(
        _mk_flag(
            "R_NEG_EBITDA",
            "profitability",
            "NEGATIVE_EBITDA",
            RiskRuleSeverity.MEDIUM,
            ebitda_status,
            observed=ebitda_val,
            threshold=0.0,
            evidence=["ebitda"],
            explanation="Operating cash proxy EBITDA is negative.",
            cluster="CLUSTER_GROWTH_PROFITABILITY",
        )
    )

    ic_metric = _get_metric(resp, "leverage", "interest_coverage")
    ic_val = ic_metric.value if (ic_metric and ic_metric.validity_status not in _EXCLUDED_METRIC_STATUSES) else None
    ic_status = (
        RiskEvaluationStatus.TRIGGERED
        if (ic_val is not None and ic_val < policy.interest_coverage_stress_threshold)
        else (RiskEvaluationStatus.CLEAR if ic_val is not None else RiskEvaluationStatus.NOT_EVALUABLE)
    )
    flags.append(
        _mk_flag(
            "R_INT_COV",
            "leverage",
            "INTEREST_COVERAGE_STRESS",
            RiskRuleSeverity.MEDIUM,
            ic_status,
            observed=ic_val,
            threshold=policy.interest_coverage_stress_threshold,
            evidence=["interest_coverage"],
            explanation=f"Interest coverage ({ic_val}) is below screening threshold {policy.interest_coverage_stress_threshold}x.",
            cluster="CLUSTER_LEVERAGE_COVERAGE",
        )
    )

    nd_ebitda = _get_metric(resp, "leverage", "net_debt_to_ebitda")
    nd_val = nd_ebitda.value if (nd_ebitda and nd_ebitda.validity_status not in _EXCLUDED_METRIC_STATUSES) else None
    hl_status = (
        RiskEvaluationStatus.TRIGGERED
        if (
            nd_val is not None
            and ebitda_val is not None
            and ebitda_val > 0.0
            and nd_val > policy.high_net_leverage_threshold
        )
        else (
            RiskEvaluationStatus.CLEAR
            if (nd_val is not None and ebitda_val is not None and ebitda_val > 0.0)
            else RiskEvaluationStatus.NOT_EVALUABLE
        )
    )
    flags.append(
        _mk_flag(
            "R_HIGH_NET_LEV",
            "leverage",
            "HIGH_NET_LEVERAGE",
            RiskRuleSeverity.HIGH,
            hl_status,
            observed=nd_val,
            threshold=policy.high_net_leverage_threshold,
            evidence=["net_debt_to_ebitda", "ebitda"],
            explanation="Net debt-to-EBITDA is above the configured high-leverage threshold with positive EBITDA.",
            cluster="CLUSTER_LEVERAGE_COVERAGE",
        )
    )

    # Cash Flow & Growth rules (reusing Phase 2 detection issue codes)
    neg_ocf_triggered = (raw_ocf is not None and raw_ocf < 0.0) or (
        "PERSISTENT_NEGATIVE_OPERATING_CASH_FLOW" in issue_codes
    )
    ocf_status = (
        RiskEvaluationStatus.TRIGGERED
        if neg_ocf_triggered
        else (RiskEvaluationStatus.CLEAR if raw_ocf is not None else RiskEvaluationStatus.NOT_EVALUABLE)
    )
    flags.append(
        _mk_flag(
            "R_NEG_OCF",
            "cash_flow",
            "NEGATIVE_OCF",
            RiskRuleSeverity.MEDIUM,
            ocf_status,
            observed=raw_ocf,
            threshold=0.0,
            evidence=["operating_cash_flow"],
            explanation="Operating cash flow is negative for the evaluated reporting period.",
            cluster="CLUSTER_CASH_FLOW_CONVERSION",
        )
    )

    flags.append(
        _mk_flag(
            "R_PERSIST_NEG_OCF",
            "cash_flow",
            "PERSISTENT_NEGATIVE_OCF",
            RiskRuleSeverity.HIGH,
            RiskEvaluationStatus.TRIGGERED
            if "PERSISTENT_NEGATIVE_OPERATING_CASH_FLOW" in issue_codes
            else RiskEvaluationStatus.CLEAR,
            persistence=2 if "PERSISTENT_NEGATIVE_OPERATING_CASH_FLOW" in issue_codes else 1,
            evidence=["operating_cash_flow"],
            explanation="Operating cash flow was negative across two consecutive comparable periods.",
            cluster="CLUSTER_CASH_FLOW_CONVERSION",
        )
    )

    flags.append(
        _mk_flag(
            "R_PAT_OCF_DIV",
            "cash_flow",
            "PROFIT_CASH_FLOW_DIVERGENCE",
            RiskRuleSeverity.HIGH,
            RiskEvaluationStatus.TRIGGERED
            if "EARNINGS_CASH_CONVERSION_STRESS" in issue_codes
            else RiskEvaluationStatus.CLEAR,
            persistence=2 if "EARNINGS_CASH_CONVERSION_STRESS" in issue_codes else 1,
            evidence=["profit_after_tax", "operating_cash_flow"],
            explanation="Reported earnings diverge from negative operating cash conversion.",
            cluster="CLUSTER_CASH_FLOW_CONVERSION",
        )
    )

    flags.append(
        _mk_flag(
            "R_REV_DECLINE_REPEAT",
            "growth",
            "REPEATED_REVENUE_DECLINE",
            RiskRuleSeverity.MEDIUM,
            RiskEvaluationStatus.TRIGGERED
            if "REVENUE_DECLINE_REPEAT" in issue_codes
            else RiskEvaluationStatus.CLEAR,
            persistence=2 if "REVENUE_DECLINE_REPEAT" in issue_codes else 1,
            evidence=["revenue_growth_yoy_pct"],
            explanation="Revenue declined across consecutive comparable periods.",
            cluster="CLUSTER_GROWTH_PROFITABILITY",
        )
    )

    flags.append(
        _mk_flag(
            "R_MARGIN_COMP",
            "profitability",
            "MARGIN_COMPRESSION",
            RiskRuleSeverity.MEDIUM,
            RiskEvaluationStatus.TRIGGERED
            if "MARGIN_COMPRESSION" in issue_codes
            else RiskEvaluationStatus.CLEAR,
            evidence=["net_profit_margin_change_pp"],
            explanation="Profit margin compressed beyond configured screening tolerance.",
            cluster="CLUSTER_GROWTH_PROFITABILITY",
        )
    )

    # Data quality & Official disclosure rules (§13.2-13.3 CRITICAL gate)
    flags.append(
        _mk_flag(
            "R_BS_MISMATCH",
            "data_quality",
            "BALANCE_SHEET_MISMATCH",
            RiskRuleSeverity.MEDIUM,
            RiskEvaluationStatus.TRIGGERED
            if "BALANCE_SHEET_RECONCILIATION_MISMATCH" in issue_codes
            else RiskEvaluationStatus.CLEAR,
            evidence=["total_assets", "total_equity_and_liabilities"],
            explanation="Balance-sheet reconciliation mismatch exceeded tolerance.",
            cluster="CLUSTER_DATA_QUALITY",
        )
    )

    flags.append(
        _mk_flag(
            "R_RESTATEMENT",
            "data_quality",
            "RESTATEMENT_REVIEW",
            RiskRuleSeverity.MEDIUM,
            RiskEvaluationStatus.TRIGGERED
            if disclosures.restatement_under_review
            else RiskEvaluationStatus.CLEAR,
            explanation="Material financial restatement is marked under review.",
            cluster="CLUSTER_DATA_QUALITY",
        )
    )

    flags.append(
        _mk_flag(
            "R_GOING_CONCERN",
            "solvency",
            "GOING_CONCERN_DISCLOSURE",
            RiskRuleSeverity.HIGH,
            RiskEvaluationStatus.TRIGGERED
            if disclosures.going_concern_disclosure
            else RiskEvaluationStatus.CLEAR,
            explanation="Official filing identifies going-concern uncertainty (analyst confirmation required).",
            cluster="CLUSTER_SOLVENCY_DEFAULT",
            confidence=HealthConfidenceLevel.HIGH,
        )
    )

    flags.append(
        _mk_flag(
            "R_DEFAULT_CONFIRMED",
            "solvency",
            "DEFAULT_CONFIRMED",
            RiskRuleSeverity.CRITICAL,
            RiskEvaluationStatus.TRIGGERED
            if disclosures.confirmed_default_disclosure
            else RiskEvaluationStatus.CLEAR,
            explanation="Reliable official disclosure confirms default or missed debt obligation.",
            cluster="CLUSTER_SOLVENCY_DEFAULT",
            confidence=HealthConfidenceLevel.HIGH,
        )
    )

    # Combined rules (§13.4): NOT_EVALUABLE unless all participating components were evaluable
    if hl_status == RiskEvaluationStatus.NOT_EVALUABLE or ic_status == RiskEvaluationStatus.NOT_EVALUABLE:
        comb_lev_cov = RiskEvaluationStatus.NOT_EVALUABLE
    elif hl_status == RiskEvaluationStatus.TRIGGERED and ic_status == RiskEvaluationStatus.TRIGGERED:
        comb_lev_cov = RiskEvaluationStatus.TRIGGERED
    else:
        comb_lev_cov = RiskEvaluationStatus.CLEAR
    flags.append(
        _mk_flag(
            "R_COMB_LEV_COV",
            "leverage",
            "HIGH_LEVERAGE_AND_WEAK_COVERAGE",
            RiskRuleSeverity.HIGH,
            comb_lev_cov,
            evidence=["net_debt_to_ebitda", "interest_coverage"],
            explanation="Elevated net leverage combined with weak interest coverage.",
            cluster="CLUSTER_LEVERAGE_COVERAGE",
        )
    )

    cr_metric = _get_metric(resp, "liquidity", "current_ratio")
    cr_val = cr_metric.value if (cr_metric and cr_metric.validity_status not in _EXCLUDED_METRIC_STATUSES) else None
    if cr_val is None or ocf_status == RiskEvaluationStatus.NOT_EVALUABLE:
        comb_liq_ocf = RiskEvaluationStatus.NOT_EVALUABLE
    elif cr_val < policy.weak_current_ratio_threshold and ocf_status == RiskEvaluationStatus.TRIGGERED:
        comb_liq_ocf = RiskEvaluationStatus.TRIGGERED
    else:
        comb_liq_ocf = RiskEvaluationStatus.CLEAR
    flags.append(
        _mk_flag(
            "R_COMB_LIQ_OCF",
            "liquidity",
            "LIQUIDITY_AND_CASH_FLOW_STRESS",
            RiskRuleSeverity.HIGH,
            comb_liq_ocf,
            evidence=["current_ratio", "operating_cash_flow"],
            explanation="Weak short-term current ratio coincides with negative operating cash flow.",
            cluster="CLUSTER_CASH_FLOW_CONVERSION",
        )
    )

    # Cluster summaries (§13.5)
    clusters: list[RiskClusterSummary] = []
    by_cluster: dict[str, list[RiskFlagRecord]] = {}
    for fl in flags:
        if fl.triggered:
            by_cluster.setdefault(fl.risk_cluster_id, []).append(fl)
    for cluster_id, c_flags in sorted(by_cluster.items()):
        top = max(c_flags, key=lambda f: _SEVERITY_ORDER[f.severity])
        clusters.append(
            RiskClusterSummary(
                risk_cluster_id=cluster_id,
                highest_severity=top.severity,
                triggered_codes=[f.risk_code for f in c_flags],
                summary_explanation=top.explanation,
            )
        )

    return flags, clusters


def evaluate_financial_health_score(
    resp: FinancialAnalysisResponse,
    *,
    peer_benchmarks: dict[str, PeerBenchmarkResult],
    policy: HealthScoringPolicyConfig,
    has_material_dq_flag: bool = False,
) -> tuple[
    Optional[float],
    str,
    FinancialHealthLabel,
    HealthConfidenceLevel,
    float,
    float,
    Optional[float],
    list[str],
    list[str],
    dict[str, DimensionScoreOutput],
]:
    """Section 12: Multi-dimension 0-100 scoring with strict 60% coverage guardrails."""
    rules = list(policy.custom_scoring_rules or DEFAULT_SCORING_RULES)
    net_cash_metric = _get_metric(resp, "leverage", "net_cash_position")
    is_net_cash = bool(net_cash_metric and net_cash_metric.value == 1.0)

    dimension_outputs: dict[str, DimensionScoreOutput] = {}
    for dim, dim_weight in DIMENSION_WEIGHTS.items():
        dim_rules = [r for r in rules if r.dimension == dim and r.enabled_for_scoring]
        expected_count = len(dim_rules)
        expected_weight = sum(r.weight_within_dimension for r in dim_rules)
        valid_weighted_sum = 0.0
        valid_weight_sum = 0.0
        valid_count = 0
        metric_scores: dict[str, Optional[float]] = {}
        excluded: list[str] = []
        exclusion_reasons: dict[str, str] = {}

        for rule in dim_rules:
            metric = _get_metric(resp, rule.section, rule.metric_name)
            if metric is None or metric.value is None or metric.validity_status in _EXCLUDED_METRIC_STATUSES:
                reason = metric.validity_status.value if metric else ValidityStatus.MISSING_INPUT.value
                excluded.append(rule.metric_name)
                exclusion_reasons[rule.metric_name] = reason
                metric_scores[rule.metric_name] = None
                continue

            peer_res = peer_benchmarks.get(rule.metric_name)
            if (
                peer_res is not None
                and peer_res.company_percentile_0_100 is not None
                and peer_res.peer_count >= rule.minimum_peer_count
            ):
                m_score = float(peer_res.company_percentile_0_100)
            else:
                m_score = _score_metric_from_bands(
                    float(metric.value),
                    rule,
                    is_net_cash=is_net_cash,
                )

            if m_score is None:
                excluded.append(rule.metric_name)
                exclusion_reasons[rule.metric_name] = "NO_SCORING_RULE_OR_CONTEXT_ONLY"
                metric_scores[rule.metric_name] = None
                continue

            metric_scores[rule.metric_name] = _round4(m_score)
            valid_weighted_sum += m_score * rule.weight_within_dimension
            valid_weight_sum += rule.weight_within_dimension
            valid_count += 1

        cov_pct = _round4((valid_count / expected_count) * 100.0) if expected_count > 0 else 0.0
        wt_cov_pct = _round4((valid_weight_sum / expected_weight) * 100.0) if expected_weight > 0.0 else 0.0

        if expected_count == 0 or wt_cov_pct < policy.min_metric_weight_coverage_pct or valid_weight_sum <= 0.0:
            dim_score = None
            dim_status = ValidityStatus.MISSING_INPUT
            dim_conf = HealthConfidenceLevel.UNAVAILABLE
        else:
            dim_score = _round4(valid_weighted_sum / valid_weight_sum)
            dim_status = ValidityStatus.VALID
            dim_conf = (
                HealthConfidenceLevel.HIGH
                if wt_cov_pct == 100.0 and not has_material_dq_flag
                else (HealthConfidenceLevel.LOW if has_material_dq_flag else HealthConfidenceLevel.MEDIUM)
            )

        dimension_outputs[dim] = DimensionScoreOutput(
            dimension=dim,
            dimension_weight=dim_weight,
            dimension_score=dim_score,
            status=dim_status,
            dimension_metrics_expected=expected_count,
            dimension_metrics_valid=valid_count,
            dimension_coverage_pct=cov_pct,
            dimension_weight_coverage_pct=wt_cov_pct,
            dimension_confidence=dim_conf,
            metric_scores=metric_scores,
            excluded_metrics=excluded,
            exclusion_reasons=exclusion_reasons,
        )

    dims_included = [d for d, out in dimension_outputs.items() if out.dimension_score is not None]
    dims_excluded = [d for d, out in dimension_outputs.items() if out.dimension_score is None]

    overall_cov_pct = _round4((len(dims_included) / len(DIMENSION_WEIGHTS)) * 100.0)
    valid_dim_wt_sum = sum(dimension_outputs[d].dimension_weight for d in dims_included)
    overall_wt_cov_pct = _round4(valid_dim_wt_sum * 100.0)

    if overall_wt_cov_pct < policy.min_dimension_weight_coverage_pct or valid_dim_wt_sum <= 0.0:
        return (
            None,
            "INSUFFICIENT_DATA",
            FinancialHealthLabel.INSUFFICIENT_DATA,
            HealthConfidenceLevel.UNAVAILABLE,
            overall_cov_pct,
            overall_wt_cov_pct,
            None,
            dims_included,
            dims_excluded,
            dimension_outputs,
        )

    overall_score = _round4(
        sum(
            (dimension_outputs[d].dimension_score or 0.0) * dimension_outputs[d].dimension_weight
            for d in dims_included
        )
        / valid_dim_wt_sum
    )
    label = _label_from_score(overall_score)

    missing_critical_dim = ("leverage" in dims_excluded) or ("cash_flow" in dims_excluded)
    if has_material_dq_flag or missing_critical_dim:
        overall_conf = HealthConfidenceLevel.LOW
    elif overall_wt_cov_pct == 100.0:
        overall_conf = HealthConfidenceLevel.HIGH
    else:
        overall_conf = HealthConfidenceLevel.MEDIUM

    score_change_yoy: Optional[float] = None
    if (
        policy.previous_overall_score is not None
        and policy.previous_score_version == policy.score_version
        and policy.previous_score_status == "SCORED"
    ):
        score_change_yoy = _round4(overall_score - policy.previous_overall_score)

    return (
        overall_score,
        "SCORED",
        label,
        overall_conf,
        overall_cov_pct,
        overall_wt_cov_pct,
        score_change_yoy,
        dims_included,
        dims_excluded,
        dimension_outputs,
    )


def build_ml_feature_records(
    resp: FinancialAnalysisResponse,
    *,
    period_end: date,
    available_as_of: date,
    feature_version: str,
) -> list[MlFeatureRecord]:
    """Section 15.3: Separate leakage-safe ML feature records across financial sections."""
    records: list[MlFeatureRecord] = []
    sections = ("profitability", "liquidity", "leverage", "cash_flow", "valuation", "efficiency", "growth")
    for sec in sections:
        bucket: dict[str, FinancialMetricOutput] = getattr(resp, sec, {})
        for metric_name, metric in sorted(bucket.items()):
            records.append(
                MlFeatureRecord(
                    feature_name=f"{sec}.{metric_name}",
                    feature_value=metric.value,
                    feature_period_end=period_end,
                    feature_period_type=resp.period_type,
                    feature_available_as_of=available_as_of,
                    feature_validity_status=metric.validity_status,
                    feature_transformation="RAW",
                    feature_version=feature_version,
                )
            )
    return records


def assess_company_financial_health(
    request: CompanyHealthAssessmentRequest,
) -> CompanyHealthAssessmentResponse:
    """Orchestrate Finance Engine V1 Sections 10-16 from raw or analyzed statements."""
    if request.analysis_response is not None:
        resp = request.analysis_response
        raw_eq = None
        raw_ocf = None
        accounting_std = resp.accounting_standard
    else:
        assert request.analysis_request is not None
        resp = analyze_company_financials(request.analysis_request)
        raw_eq = request.analysis_request.balance_sheet.total_equity
        raw_ocf = (
            request.analysis_request.cash_flow.cash_flow_from_operations
            if request.analysis_request.cash_flow is not None
            else None
        )
        accounting_std = request.analysis_request.accounting_standard

    if resp.scope_status == ValidityStatus.OUT_OF_SCOPE_V1:
        dim_empty = {
            dim: DimensionScoreOutput(
                dimension=dim,
                dimension_weight=wt,
                dimension_score=None,
                status=ValidityStatus.OUT_OF_SCOPE_V1,
                dimension_metrics_expected=0,
                dimension_metrics_valid=0,
                dimension_coverage_pct=0.0,
                dimension_weight_coverage_pct=0.0,
                dimension_confidence=HealthConfidenceLevel.UNAVAILABLE,
            )
            for dim, wt in DIMENSION_WEIGHTS.items()
        }
        return CompanyHealthAssessmentResponse(
            company_id=resp.company_id,
            statement_basis=resp.statement_basis,
            period_end=request.period_end,
            available_as_of=request.available_as_of,
            scope_status=ValidityStatus.OUT_OF_SCOPE_V1,
            overall_score=None,
            overall_score_status="OUT_OF_SCOPE_V1",
            overall_score_label=FinancialHealthLabel.INSUFFICIENT_DATA,
            overall_confidence=HealthConfidenceLevel.UNAVAILABLE,
            overall_coverage_pct=0.0,
            overall_weight_coverage_pct=0.0,
            dimensions_included=[],
            dimensions_excluded=list(DIMENSION_WEIGHTS.keys()),
            dimension_scores=dim_empty,
            score_version=request.health_policy.score_version,
            threshold_config_version=request.health_policy.threshold_config_version,
            rule_version=request.health_policy.rule_version,
            calculation_timestamp=datetime.now(timezone.utc),
        )

    rules = list(request.health_policy.custom_scoring_rules or DEFAULT_SCORING_RULES)
    peer_benchmarks: dict[str, PeerBenchmarkResult] = {}
    if request.peer_observations:
        for rule in rules:
            m = _get_metric(resp, rule.section, rule.metric_name)
            peer_benchmarks[rule.metric_name] = evaluate_peer_benchmarks(
                company_id=resp.company_id,
                sector_code=request.sector_code,
                industry_code=request.industry_code,
                statement_basis=resp.statement_basis,
                accounting_standard=accounting_std,
                period_end=request.period_end,
                metric_name=rule.metric_name,
                company_value=m.value if m else None,
                company_status=m.validity_status if m else ValidityStatus.MISSING_INPUT,
                direction=rule.metric_direction,
                candidates=request.peer_observations,
                min_standard_peers=max(rule.minimum_peer_count, 10),
            )

    has_dq_issue = (
        resp.scope_status == ValidityStatus.OUTLIER_REVIEW
        or request.disclosures.restatement_under_review
        or any(
            iss.code == "BALANCE_SHEET_RECONCILIATION_MISMATCH"
            for iss in resp.validation_issues
        )
    )

    (
        overall_score,
        score_status,
        label,
        overall_conf,
        cov_pct,
        wt_cov_pct,
        score_change,
        dims_in,
        dims_ex,
        dim_scores,
    ) = evaluate_financial_health_score(
        resp,
        peer_benchmarks=peer_benchmarks,
        policy=request.health_policy,
        has_material_dq_flag=has_dq_issue,
    )

    risk_flags, risk_clusters = evaluate_risk_detection_rules(
        resp,
        period_end=request.period_end,
        disclosures=request.disclosures,
        policy=request.health_policy,
        dimension_scores=dim_scores,
        raw_equity=raw_eq,
        raw_ocf=raw_ocf,
    )

    beta_res = (
        compute_market_risk_beta(request.beta_market_input)
        if request.beta_market_input is not None
        else None
    )
    ttm_res = (
        aggregate_quarterly_ttm(request.quarterly_history)
        if request.quarterly_history is not None
        else None
    )
    ml_feats = build_ml_feature_records(
        resp,
        period_end=request.period_end,
        available_as_of=request.available_as_of,
        feature_version=request.health_policy.feature_version,
    )

    return CompanyHealthAssessmentResponse(
        company_id=resp.company_id,
        statement_basis=resp.statement_basis,
        period_end=request.period_end,
        available_as_of=request.available_as_of,
        scope_status=resp.scope_status,
        overall_score=overall_score,
        overall_score_status=score_status,  # type: ignore[arg-type]
        overall_score_label=label,
        overall_confidence=overall_conf,
        overall_coverage_pct=cov_pct,
        overall_weight_coverage_pct=wt_cov_pct,
        score_change_yoy=score_change,
        dimensions_included=dims_in,
        dimensions_excluded=dims_ex,
        dimension_scores=dim_scores,
        peer_benchmarks=peer_benchmarks,
        risk_flags=risk_flags,
        risk_clusters=risk_clusters,
        market_beta=beta_res,
        ttm_summary=ttm_res,
        ml_features=ml_feats,
        score_version=request.health_policy.score_version,
        threshold_config_version=request.health_policy.threshold_config_version,
        rule_version=request.health_policy.rule_version,
        calculation_timestamp=datetime.now(timezone.utc),
    )
