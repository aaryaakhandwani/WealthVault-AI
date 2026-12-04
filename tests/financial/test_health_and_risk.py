"""Tests for Finance Engine V1 Sections 10-16: Beta, Peer Benchmarks, Health Score, Risk Rules & TTM."""

from __future__ import annotations

from datetime import date, timedelta
import pytest
from fastapi.testclient import TestClient

from src.financial.enums import CompanySectorType, PeriodType, StatementBasis, ValidityStatus
from src.financial.health_and_risk import (
    aggregate_quarterly_ttm,
    compute_market_risk_beta,
    evaluate_peer_benchmarks,
)
from src.financial.health_schemas import (
    DatedPricePoint,
    FinancialHealthLabel,
    HealthConfidenceLevel,
    MarketBetaInput,
    MetricDirection,
    PeerConfidenceStatus,
    PeerGroupLevel,
    PeerMetricObservation,
    QuarterlyPeriodSnapshot,
    RiskEvaluationStatus,
    RiskRuleSeverity,
)
from src.main import app

client = TestClient(app)


def test_compute_market_risk_beta_date_aligned_and_zero_variance_guard() -> None:
    """Section 10.3: Date-aligned OLS Beta = cov/var, NOT_INTERPRETABLE on flat benchmark."""
    start = date(2026, 1, 1)
    bench = [DatedPricePoint(price_date=start + timedelta(days=i), adjusted_close=100.0 * (1.01 if i % 2 else 0.995) ** (1 + (i % 3))) for i in range(70)]
    # Construct company returns exact 1.5x benchmark returns? Check exact ratio via synthetic 2x price moves:
    b_prices = [100.0]
    c_prices = [100.0]
    for i in range(1, 65):
        r_b = 0.01 if i % 2 == 1 else -0.005
        b_prices.append(b_prices[-1] * (1.0 + r_b))
        c_prices.append(c_prices[-1] * (1.0 + 1.5 * r_b))

    beta_in = MarketBetaInput(
        benchmark_name="NIFTY50",
        company_prices=[
            DatedPricePoint(price_date=start + timedelta(days=i), adjusted_close=c_prices[i])
            for i in range(len(c_prices))
        ],
        benchmark_prices=[
            DatedPricePoint(price_date=start + timedelta(days=i), adjusted_close=b_prices[i])
            for i in range(len(b_prices))
        ],
        min_matched_returns=60,
    )
    res = compute_market_risk_beta(beta_in)
    assert res.validity_status == ValidityStatus.VALID
    assert res.matched_returns_count == 64
    assert res.beta == pytest.approx(1.5, abs=1e-4)

    flat_bench = MarketBetaInput(
        benchmark_name="FLAT",
        company_prices=beta_in.company_prices,
        benchmark_prices=[
            DatedPricePoint(price_date=start + timedelta(days=i), adjusted_close=100.0)
            for i in range(len(b_prices))
        ],
        min_matched_returns=60,
    )
    flat_res = compute_market_risk_beta(flat_bench)
    assert flat_res.validity_status == ValidityStatus.NOT_INTERPRETABLE
    assert flat_res.beta is None


def test_peer_benchmark_exclusion_and_sample_size_thresholds() -> None:
    """Section 11: Exclude banks/mismatched basis, guard <5 insufficient peers, compute percentiles >=5."""
    pe = date(2026, 3, 31)
    candidates = [
        # Excluded financial institution
        PeerMetricObservation(
            company_id="BANK1",
            sector_type=CompanySectorType.BANK,
            sector_code="IT",
            period_end=pe,
            statement_basis=StatementBasis.CONSOLIDATED,
            metric_name="ebit_margin_pct",
            metric_value=30.0,
        ),
        # Excluded basis mismatch
        PeerMetricObservation(
            company_id="STANDALONE_CO",
            sector_code="IT",
            period_end=pe,
            statement_basis=StatementBasis.STANDALONE,
            metric_name="ebit_margin_pct",
            metric_value=15.0,
        ),
    ]
    # Add 5 valid sector peers
    for idx, val in enumerate([10.0, 12.0, 14.0, 16.0, 20.0], start=1):
        candidates.append(
            PeerMetricObservation(
                company_id=f"PEER_{idx}",
                sector_code="IT",
                period_end=pe,
                statement_basis=StatementBasis.CONSOLIDATED,
                metric_name="ebit_margin_pct",
                metric_value=val,
            )
        )

    res = evaluate_peer_benchmarks(
        company_id="TCS",
        sector_code="IT",
        industry_code="IT_SERVICES",
        statement_basis=StatementBasis.CONSOLIDATED,
        accounting_standard="IND_AS",
        period_end=pe,
        metric_name="ebit_margin_pct",
        company_value=24.0,
        company_status=ValidityStatus.VALID,
        direction=MetricDirection.HIGHER_BETTER,
        candidates=candidates,
        min_standard_peers=10,
    )
    assert res.peer_group_level == PeerGroupLevel.SECTOR
    assert res.peer_confidence_status == PeerConfidenceStatus.PROVISIONAL  # 5 peers in [5, 9]
    assert res.peer_count == 5
    assert res.peer_median == pytest.approx(14.0)
    assert res.company_percentile_0_100 == pytest.approx(100.0)
    assert {ex.company_id for ex in res.exclusions} == {"BANK1", "STANDALONE_CO"}

    # With only 4 peers, must return INSUFFICIENT_PEERS and NO fabricated percentile
    small_res = evaluate_peer_benchmarks(
        company_id="TCS",
        sector_code="IT",
        industry_code=None,
        statement_basis=StatementBasis.CONSOLIDATED,
        accounting_standard="IND_AS",
        period_end=pe,
        metric_name="ebit_margin_pct",
        company_value=24.0,
        company_status=ValidityStatus.VALID,
        direction=MetricDirection.HIGHER_BETTER,
        candidates=candidates[:-1],
    )
    assert small_res.peer_confidence_status == PeerConfidenceStatus.INSUFFICIENT_PEERS
    assert small_res.company_percentile_0_100 is None


def test_quarterly_ttm_aggregation_and_ytd_cumulative_conversion() -> None:
    """Section 14.5: Derive TTM flows across 4 quarters including YTD conversion, reject missing."""
    quarters = [
        QuarterlyPeriodSnapshot(
            period_label="Q1",
            period_start=date(2025, 4, 1),
            period_end=date(2025, 6, 30),
            statement_basis=StatementBasis.CONSOLIDATED,
            revenue=100.0,
            ebitda=20.0,
            profit_after_tax=12.0,
            operating_cash_flow=15.0,
            capex_outflow=3.0,
        ),
        QuarterlyPeriodSnapshot(
            period_label="H1_YTD",
            period_start=date(2025, 4, 1),
            period_end=date(2025, 9, 30),
            statement_basis=StatementBasis.CONSOLIDATED,
            is_cumulative_ytd=True,
            revenue=210.0,  # Q2 standalone = 110.0
            ebitda=45.0,  # Q2 standalone = 25.0
            profit_after_tax=27.0,
            operating_cash_flow=33.0,
            capex_outflow=7.0,
        ),
        QuarterlyPeriodSnapshot(
            period_label="Q3",
            period_start=date(2025, 10, 1),
            period_end=date(2025, 12, 31),
            statement_basis=StatementBasis.CONSOLIDATED,
            revenue=120.0,
            ebitda=30.0,
            profit_after_tax=18.0,
            operating_cash_flow=22.0,
            capex_outflow=4.0,
        ),
        QuarterlyPeriodSnapshot(
            period_label="Q4",
            period_start=date(2026, 1, 1),
            period_end=date(2026, 3, 31),
            statement_basis=StatementBasis.CONSOLIDATED,
            revenue=130.0,
            ebitda=32.0,
            profit_after_tax=20.0,
            operating_cash_flow=25.0,
            capex_outflow=5.0,
            total_assets=500.0,
            total_equity=300.0,
        ),
    ]
    ttm = aggregate_quarterly_ttm(quarters)
    assert ttm.validity_status == ValidityStatus.VALID
    assert ttm.ttm_revenue == pytest.approx(100.0 + 110.0 + 120.0 + 130.0)
    assert ttm.ttm_ebitda == pytest.approx(20.0 + 25.0 + 30.0 + 32.0)
    assert ttm.latest_total_assets == pytest.approx(500.0)

    # Missing quarter (<4) must not silently substitute 0
    partial = aggregate_quarterly_ttm(quarters[:3])
    assert partial.validity_status == ValidityStatus.MISSING_INPUT
    assert partial.ttm_revenue is None


def test_health_score_endpoint_full_pipeline_insufficient_coverage_and_risk_rules() -> None:
    """Test POST /api/v1/financial/health-score across healthy, distressed, and low-coverage cases."""
    base_meta = {
        "period_start": "2025-04-01",
        "period_end": "2026-03-31",
        "period_type": "ANNUAL",
        "statement_basis": "CONSOLIDATED",
        "currency": "INR",
        "unit_scale": "CRORES",
        "source_type": "ANNUAL_REPORT",
        "source_reference": "TCS-AR-2026",
    }
    prev_meta = {
        **base_meta,
        "period_start": "2024-04-01",
        "period_end": "2025-03-31",
        "source_reference": "TCS-AR-2025",
    }

    healthy_payload = {
        "period_end": "2026-03-31",
        "available_as_of": "2026-05-15",
        "sector_code": "IT",
        "health_policy": {
            "previous_overall_score": 82.0,
            "previous_score_version": "health-v1.0.0",
            "previous_score_status": "SCORED",
        },
        "analysis_request": {
            "company_id": "TCS",
            "sector_type": "NON_FINANCIAL",
            "current_metadata": base_meta,
            "income_statement": {
                "revenue_from_operations": 250000.0,
                "total_operating_revenue": 250000.0,
                "ebit": 60000.0,
                "depreciation_amortisation": 5000.0,
                "finance_costs": 800.0,
                "income_tax_expense": 15000.0,
                "profit_before_tax": 59200.0,
                "profit_after_tax": 45000.0,
                "profit_attributable_to_parent": 44800.0,
            },
            "balance_sheet": {
                "total_assets": 150000.0,
                "total_equity_and_liabilities": 150000.0,
                "current_assets": 110000.0,
                "inventory": 0.0,
                "trade_receivables": 35000.0,
                "cash_and_cash_equivalents": 40000.0,
                "current_liabilities": 45000.0,
                "trade_payables": 15000.0,
                "total_borrowings_reported": 8000.0,
                "total_equity": 95000.0,
                "equity_attributable_to_parent": 94500.0,
            },
            "cash_flow": {"cash_flow_from_operations": 50000.0, "capital_expenditure": 4000.0},
            "previous_metadata": prev_meta,
            "previous_income_statement": {
                "revenue_from_operations": 220000.0,
                "total_operating_revenue": 220000.0,
                "ebit": 50000.0,
                "depreciation_amortisation": 4500.0,
                "profit_after_tax": 39000.0,
            },
            "previous_balance_sheet": {
                "total_assets": 140000.0,
                "total_equity_and_liabilities": 140000.0,
                "current_assets": 100000.0,
                "inventory": 0.0,
                "trade_receivables": 32000.0,
                "cash_and_cash_equivalents": 35000.0,
                "current_liabilities": 42000.0,
                "trade_payables": 14000.0,
                "total_borrowings_reported": 8000.0,
                "total_equity": 88000.0,
            },
        },
    }
    resp = client.post("/api/v1/financial/health-score", json=healthy_payload)
    assert resp.status_code == 200
    body = resp.json()
    assert body["overall_score_status"] == "SCORED"
    assert body["overall_score"] >= 80.0
    assert body["overall_score_label"] == FinancialHealthLabel.STRONG.value
    assert body["score_change_yoy"] is not None
    assert len(body["ml_features"]) > 10
    assert all(f["feature_available_as_of"] == "2026-05-15" for f in body["ml_features"])

    # CRITICAL default risk rule must NOT fire unless confirmed_default_disclosure=True
    flags_by_code = {f["risk_code"]: f for f in body["risk_flags"]}
    assert flags_by_code["DEFAULT_CONFIRMED"]["triggered"] is False

    # Insufficient coverage (<60% dimension coverage) must emit INSUFFICIENT_DATA cleanly
    sparse_resp = client.post(
        "/api/v1/financial/health-score",
        json={
            "period_end": "2026-03-31",
            "available_as_of": "2026-05-15",
            "disclosures": {"confirmed_default_disclosure": True},
            "analysis_request": {
                "company_id": "SPARSE",
                "sector_type": "NON_FINANCIAL",
                "current_metadata": base_meta,
                "income_statement": {"revenue_from_operations": 100.0},
                "balance_sheet": {"total_equity": -50.0},
            },
        },
    )
    assert sparse_resp.status_code == 200
    sparse = sparse_resp.json()
    assert sparse["overall_score_status"] == "INSUFFICIENT_DATA"
    assert sparse["overall_score"] is None
    assert sparse["overall_score_label"] == FinancialHealthLabel.INSUFFICIENT_DATA.value
    sparse_flags = {f["risk_code"]: f for f in sparse["risk_flags"]}
    assert sparse_flags["NEGATIVE_EQUITY"]["triggered"] is True
    assert sparse_flags["DEFAULT_CONFIRMED"]["severity"] == RiskRuleSeverity.CRITICAL.value
    assert sparse_flags["DEFAULT_CONFIRMED"]["triggered"] is True
    assert sparse_flags["HIGH_LEVERAGE_AND_WEAK_COVERAGE"]["evaluation_status"] == RiskEvaluationStatus.NOT_EVALUABLE.value
    assert len(sparse["risk_clusters"]) >= 1

    # Out-of-scope financial institution
    bank_resp = client.post(
        "/api/v1/financial/health-score",
        json={
            "period_end": "2026-03-31",
            "available_as_of": "2026-05-15",
            "analysis_request": {
                "company_id": "HDFCBANK",
                "sector_type": "BANK",
                "current_metadata": base_meta,
            },
        },
    )
    assert bank_resp.status_code == 200
    assert bank_resp.json()["overall_score_status"] == "OUT_OF_SCOPE_V1"
