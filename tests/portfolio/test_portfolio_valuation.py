from datetime import date

import pytest
from pydantic import ValidationError

from src.financial.enums import UnitScale, ValidityStatus
from src.liquidation.enums import AssetClass, AssetType
from src.portfolio import (
    HoldingPositionInput,
    PortfolioSnapshotPoint,
    PortfolioValuationRequest,
    evaluate_portfolio,
)


def test_multi_asset_mixed_scale_and_fx_valuation() -> None:
    req = PortfolioValuationRequest(
        portfolio_id="PORT_MULTI",
        valuation_date=date(2026, 4, 15),
        output_unit_scale=UnitScale.LAKHS,
        holdings=[
            HoldingPositionInput(
                holding_id="TCS",
                asset_type=AssetType.STOCK,
                asset_class=AssetClass.EQUITY,
                sector="TECH",
                quantity=100.0,
                current_price=4_000.0,  # 4,00,000 INR = 4.0 Lakhs
                cost_basis_price=3_000.0,  # 3.0 Lakhs -> +1.0L
                currency="INR",
                as_of_date=date(2026, 4, 15),
            ),
            HoldingPositionInput(
                holding_id="SGB_GOLD",
                asset_type=AssetType.GOLD,
                asset_class=AssetClass.GOLD,
                market_value=2.0,
                cost_basis_total=1.5,
                unit_scale=UnitScale.LAKHS,
                currency="INR",
                as_of_date=date(2026, 4, 15),
            ),
            HoldingPositionInput(
                holding_id="US_ETF",
                asset_type=AssetType.MF,
                asset_class=AssetClass.EQUITY,
                sector="GLOBAL",
                quantity=50.0,
                current_price=100.0,  # 5,000 USD * 80 = 4,00,000 INR = 4.0 Lakhs
                cost_basis_total=3_750.0,  # 3,750 USD * 80 = 3.0 Lakhs
                unit_scale=UnitScale.RUPEES,
                currency="USD",
                fx_rate_to_inr=80.0,
                as_of_date=date(2026, 4, 15),
            ),
        ],
    )
    res = evaluate_portfolio(req)
    assert res.total_market_value == pytest.approx(10.0)
    assert res.total_cost_basis == pytest.approx(7.5)
    assert res.total_unrealized_pnl == pytest.approx(2.5)
    assert res.total_unrealized_return_pct == pytest.approx(2.5 / 7.5 * 100.0)
    assert res.valued_holding_count == 3

    assert res.allocation_by_asset_class["equity"] == pytest.approx(0.8)
    assert res.allocation_by_asset_class["gold"] == pytest.approx(0.2)
    assert res.allocation_by_asset_type["stock"] == pytest.approx(0.4)
    assert res.allocation_by_asset_type["MF"] == pytest.approx(0.4)
    assert res.allocation_by_asset_type["gold"] == pytest.approx(0.2)
    assert res.allocation_by_sector["TECH"] == pytest.approx(0.4)


def test_missing_price_cost_basis_and_fx_guards_never_invent_values() -> None:
    req = PortfolioValuationRequest(
        portfolio_id="PORT_GAPS",
        valuation_date=date(2026, 4, 15),
        holdings=[
            HoldingPositionInput(
                holding_id="INFY",
                asset_type=AssetType.STOCK,
                asset_class=AssetClass.EQUITY,
                quantity=10.0,
                current_price=1_500.0,
                cost_basis_total=None,  # Cost omitted -> must NOT inflate total P&L
            ),
            HoldingPositionInput(
                holding_id="HDFCBANK",
                asset_type=AssetType.STOCK,
                asset_class=AssetClass.EQUITY,
                market_value=10_000.0,
                cost_basis_total=8_000.0,
            ),
            HoldingPositionInput(
                holding_id="UNPRICED",
                asset_type=AssetType.BOND,
                asset_class=AssetClass.DEBT,
                quantity=10.0,  # Missing price & market_value
            ),
            HoldingPositionInput(
                holding_id="FOREIGN_NO_FX",
                asset_type=AssetType.STOCK,
                asset_class=AssetClass.EQUITY,
                market_value=1_000.0,
                currency="EUR",
                fx_rate_to_inr=None,
            ),
        ],
    )
    res = evaluate_portfolio(req)
    assert res.valued_holding_count == 2
    assert res.total_market_value == pytest.approx(25_000.0)
    # Only HDFCBANK has BOTH market_value and cost_basis -> P&L = 10,000 - 8,000 = 2,000
    assert res.total_cost_basis == pytest.approx(8_000.0)
    assert res.total_unrealized_pnl == pytest.approx(2_000.0)
    # Weights omitted because 2/4 holdings are unvalued
    assert res.allocation_by_asset_class == {}
    codes = {i.code for i in res.issues}
    assert "HOLDING_MISSING_PRICE_AND_VALUE" in codes
    assert "MISSING_FX_RATE_FOR_HOLDING" in codes
    assert "INCOMPLETE_PORTFOLIO_WEIGHTS" in codes
    assert "PARTIAL_COST_BASIS_COVERAGE" in codes


def test_valuation_discrepancy_and_future_snapshot_guards() -> None:
    req = PortfolioValuationRequest(
        portfolio_id="PORT_DISC",
        valuation_date=date(2026, 4, 15),
        holdings=[
            HoldingPositionInput(
                holding_id="A",
                asset_type=AssetType.STOCK,
                asset_class=AssetClass.EQUITY,
                quantity=10.0,
                current_price=100.0,
                market_value=1_200.0,  # 20% off from 10*100
                as_of_date=date(2026, 4, 15),
            ),
            HoldingPositionInput(
                holding_id="B_FUTURE",
                asset_type=AssetType.CASH,
                asset_class=AssetClass.CASH,
                market_value=500.0,
                as_of_date=date(2026, 4, 20),  # Future date
            ),
        ],
    )
    res = evaluate_portfolio(req)
    codes = {i.code for i in res.issues}
    assert "HOLDING_VALUATION_DISCREPANCY" in codes
    assert "FUTURE_DATED_HOLDING_SNAPSHOT" in codes
    assert res.holdings[0].valuation_status == ValidityStatus.OUTLIER_REVIEW
    assert res.holdings[1].valuation_status == ValidityStatus.PERIOD_MISMATCH


def test_historical_snapshots_twr_risk_and_edge_cases() -> None:
    req = PortfolioValuationRequest(
        portfolio_id="PORT_PERF",
        valuation_date=date(2026, 4, 15),
        holdings=[
            HoldingPositionInput(
                holding_id="NIFTY_BEES",
                asset_type=AssetType.MF,
                asset_class=AssetClass.EQUITY,
                market_value=165_000.0,
            ),
        ],
        historical_snapshots=[
            PortfolioSnapshotPoint(snapshot_date=date(2026, 1, 1), total_value=100_000.0),
            # +10% return plus +50,000 external deposit -> ending 160,000
            PortfolioSnapshotPoint(
                snapshot_date=date(2026, 2, 1),
                total_value=160_000.0,
                net_external_flow=50_000.0,
            ),
            # -5% return -> 152,000
            PortfolioSnapshotPoint(snapshot_date=date(2026, 3, 1), total_value=152_000.0),
            # +8.5526% return -> 165,000
            PortfolioSnapshotPoint(snapshot_date=date(2026, 4, 1), total_value=165_000.0),
        ],
    )
    res = evaluate_portfolio(req)
    assert res.performance is not None
    assert res.performance.used_external_flow_adjustment is True
    assert res.performance.status == ValidityStatus.VALID
    # TWR = (1.10 * 0.95 * (165/152) - 1) * 100 = 13.4375% (not inflated by the 50k deposit)
    expected_twr = ((1.10 * 0.95 * (165_000.0 / 152_000.0)) - 1.0) * 100.0
    assert res.performance.total_return_pct == pytest.approx(expected_twr)
    assert res.performance.max_drawdown == pytest.approx(0.05)
    assert res.performance.annualization_periods_per_year == 12
    assert res.performance.annualized_volatility is not None and res.performance.annualized_volatility > 0.0
    assert res.performance.cvar_95_loss == pytest.approx(0.05)
    assert res.performance.var_95_loss is not None and 0.0 < res.performance.var_95_loss < 0.05

    # Duplicate snapshot date -> PERIOD_MISMATCH
    dup_req = PortfolioValuationRequest(
        portfolio_id="PORT_DUP",
        valuation_date=date(2026, 4, 15),
        holdings=[
            HoldingPositionInput(
                holding_id="X",
                asset_type=AssetType.CASH,
                asset_class=AssetClass.CASH,
                market_value=100.0,
            )
        ],
        historical_snapshots=[
            PortfolioSnapshotPoint(snapshot_date=date(2026, 1, 1), total_value=100.0),
            PortfolioSnapshotPoint(snapshot_date=date(2026, 1, 1), total_value=105.0),
        ],
    )
    dup_res = evaluate_portfolio(dup_req)
    assert dup_res.performance is not None
    assert dup_res.performance.status == ValidityStatus.PERIOD_MISMATCH


def test_schema_guards_duplicate_id_and_bool_rejected() -> None:
    with pytest.raises(ValidationError):
        PortfolioValuationRequest(
            portfolio_id="PORT_DUP",
            valuation_date=date(2026, 4, 15),
            holdings=[
                HoldingPositionInput(
                    holding_id="A",
                    asset_type=AssetType.STOCK,
                    asset_class=AssetClass.EQUITY,
                    market_value=100.0,
                ),
                HoldingPositionInput(
                    holding_id="A",
                    asset_type=AssetType.STOCK,
                    asset_class=AssetClass.EQUITY,
                    market_value=200.0,
                ),
            ],
        )
    with pytest.raises(ValidationError):
        HoldingPositionInput(
            holding_id="B",
            asset_type=AssetType.STOCK,
            asset_class=AssetClass.EQUITY,
            market_value=True,  # type: ignore[arg-type]
        )
    with pytest.raises(ValidationError):
        PortfolioValuationRequest(
            portfolio_id="PORT_BADRET",
            valuation_date=date(2026, 4, 15),
            holdings=[
                HoldingPositionInput(
                    holding_id="A",
                    asset_type=AssetType.STOCK,
                    asset_class=AssetClass.EQUITY,
                    market_value=100.0,
                )
            ],
            gross_expected_or_realized_return=-1.2,
        )


def test_crores_scale_invariant_discrepancy_and_cost_basis_mismatch() -> None:
    # Retail holding ₹50,000 (0.005 Cr) vs ₹100,000 (0.010 Cr): 100% off even in CRORES output scale
    req = PortfolioValuationRequest(
        portfolio_id="PORT_CRORES_SCALE",
        valuation_date=date(2026, 4, 15),
        output_unit_scale=UnitScale.CRORES,
        holdings=[
            HoldingPositionInput(
                holding_id="RETAIL_POS",
                asset_type=AssetType.STOCK,
                asset_class=AssetClass.EQUITY,
                quantity=50.0,
                current_price=1_000.0,  # 50,000 INR = 0.005 Cr
                market_value=0.010,     # 100,000 INR -> 100% mismatch
                cost_basis_price=800.0, # 40,000 INR = 0.004 Cr
                cost_basis_total=0.008, # 80,000 INR -> 100% mismatch
                unit_scale=UnitScale.CRORES,
            )
        ],
    )
    res = evaluate_portfolio(req)
    codes = {i.code for i in res.issues}
    assert "HOLDING_VALUATION_DISCREPANCY" in codes
    assert "COST_BASIS_DISCREPANCY" in codes
    assert res.holdings[0].pnl_status == ValidityStatus.OUTLIER_REVIEW


def test_sector_caps_duplicate_trimmed_keys_and_subnormal_snapshot_underflow() -> None:
    from src.portfolio.schemas import PortfolioConstructionConfig

    with pytest.raises(ValidationError, match="Duplicate"):
        PortfolioConstructionConfig(sector_caps={"Tech": 0.4, " Tech ": 0.3})

    req = PortfolioValuationRequest(
        portfolio_id="subnormal-underflow",
        valuation_date=date(2025, 1, 2),
        output_unit_scale=UnitScale.CRORES,
        holdings=[
            HoldingPositionInput(
                holding_id="TCS",
                asset_type=AssetType.STOCK,
                asset_class=AssetClass.EQUITY,
                quantity=1.0,
                current_price=100.0,
                cost_basis_price=100.0,
            )
        ],
        historical_snapshots=[
            PortfolioSnapshotPoint(
                snapshot_date=date(2025, 1, 1),
                total_value=1e-317,
                unit_scale=UnitScale.RUPEES,
            ),
            PortfolioSnapshotPoint(
                snapshot_date=date(2025, 1, 2),
                total_value=100.0,
                unit_scale=UnitScale.RUPEES,
            ),
        ],
    )
    res = evaluate_portfolio(req)
    assert res.performance is not None
    assert res.performance.status == ValidityStatus.INVALID_INPUT
    assert any(i.code == "NON_POSITIVE_SNAPSHOT_VALUE" for i in res.issues)
