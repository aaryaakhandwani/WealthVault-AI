"""Cross-engine integration & API contract tests across Finance, Portfolio, MF, and Liquidation."""

from fastapi.testclient import TestClient

from src.main import app

client = TestClient(app)


def test_cross_engine_api_pipeline_contracts() -> None:
    """Verify consistent health, financial, portfolio, mutual fund, and liquidation endpoints."""
    health = client.get("/api/v1/health")
    assert health.status_code == 200

    # 1. Fundamental health check for underlying equity holding
    fin_resp = client.post(
        "/api/v1/financial/analyze",
        json={
            "company_id": "QUALITY_EQ",
            "current_metadata": {
                "period_start": "2025-04-01",
                "period_end": "2026-03-31",
                "period_type": "ANNUAL",
                "statement_basis": "CONSOLIDATED",
                "currency": "INR",
                "unit_scale": "CRORES",
                "source_type": "ANNUAL_REPORT",
                "source_reference": "AR-FY26",
            },
            "income_statement": {
                "total_operating_revenue": 1000.0,
                "ebit": 220.0,
                "depreciation_amortisation": 30.0,
                "finance_costs": 10.0,
                "profit_before_tax": 210.0,
                "income_tax_expense": 52.5,
                "profit_after_tax": 157.5,
            },
            "balance_sheet": {
                "total_assets": 1200.0,
                "total_equity_and_liabilities": 1200.0,
                "current_assets": 500.0,
                "inventory": 100.0,
                "cash_and_cash_equivalents": 150.0,
                "current_liabilities": 200.0,
                "total_borrowings_reported": 100.0,
                "total_equity": 750.0,
            },
        },
    )
    assert fin_resp.status_code == 200
    assert fin_resp.json()["scope_status"] == "VALID"

    # 2. Portfolio multi-asset aggregation reusing shared AssetClass/AssetType/UnitScale
    port_resp = client.post(
        "/api/v1/portfolio/analyze",
        json={
            "portfolio_id": "UNIFIED_PORT",
            "valuation_date": "2026-04-15",
            "output_unit_scale": "RUPEES",
            "holdings": [
                {
                    "holding_id": "QUALITY_EQ",
                    "asset_type": "stock",
                    "asset_class": "equity",
                    "sector": "TECH",
                    "quantity": 100.0,
                    "current_price": 2500.0,
                    "cost_basis_price": 2000.0,
                    "score": 0.85,
                },
                {
                    "holding_id": "MF_CORE",
                    "asset_type": "MF",
                    "asset_class": "equity",
                    "sector": "CORE_MF",
                    "market_value": 150000.0,
                    "cost_basis_total": 120000.0,
                    "score": 0.78,
                },
                {
                    "holding_id": "LIQUID_DEBT",
                    "asset_type": "cash",
                    "asset_class": "cash",
                    "sector": "CASH",
                    "market_value": 100000.0,
                    "cost_basis_total": 100000.0,
                    "score": 0.45,
                },
            ],
            "correlation_matrix": [
                [1.0, 0.3, 0.0],
                [0.3, 1.0, 0.0],
                [0.0, 0.0, 1.0],
            ],
        },
    )
    assert port_resp.status_code == 200
    port_body = port_resp.json()
    assert port_body["overall_status"] == "VALID"
    assert port_body["total_market_value"] == 500000.0

    # 3. 12-Layer Mutual Fund evaluation for the fund holding
    mf_resp = client.post(
        "/api/v1/portfolio/mutual-funds/evaluate",
        json={
            "evaluation_date": "2026-04-15",
            "funds": [
                {
                    "fund_id": "MF_CORE",
                    "category": "Large Cap",
                    "expense_ratio": 0.005,
                    "primitives": {"sharpe_3y": 1.4, "alpha_mean": 0.03},
                },
                {
                    "fund_id": "MF_PEER",
                    "category": "Large Cap",
                    "expense_ratio": 0.015,
                    "primitives": {"sharpe_3y": 0.7, "alpha_mean": -0.01},
                },
            ],
        },
    )
    assert mf_resp.status_code == 200
    assert mf_resp.json()["fund_count"] == 2

    # 4. Smart Liquidation Phase 2 endpoint fed directly from Portfolio Valuation outputs
    diag = client.get(
        "/api/v1/liquidation/calibration-diagnostics",
        params={"market_state": "RISK_OFF", "urgency_days": 1},
    )
    assert diag.status_code == 200
    assert diag.json()["high_tier_reachable_from_base"] is True

    holdings_by_id = {h["holding_id"]: h for h in port_body["holdings"]}
    liq_resp = client.post(
        "/api/v1/liquidation/plan",
        json={
            "required_amount": 100000.0,
            "market_state": "RISK_OFF",
            "urgency_days": 1,
            "assets": [
                {
                    "asset_id": "QUALITY_EQ",
                    "asset_type": holdings_by_id["QUALITY_EQ"]["asset_type"],
                    "asset_class": holdings_by_id["QUALITY_EQ"]["asset_class"],
                    "timestamp": "2026-04-15T10:00:00Z",
                    "current_value": holdings_by_id["QUALITY_EQ"]["market_value"],
                    "purchase_value": holdings_by_id["QUALITY_EQ"]["cost_basis_total"],
                    "liquidity": 0.10,
                    "expected_return": 0.25,
                    "volatility": 0.10,
                    "max_drawdown": 0.05,
                    "loss_probability": 0.05,
                    "tax_rate": 0.30,
                    "lock_in": False,
                    "maturity": False,
                    "sell_allowed": True,
                },
                {
                    "asset_id": "MF_CORE",
                    "asset_type": holdings_by_id["MF_CORE"]["asset_type"],
                    "asset_class": holdings_by_id["MF_CORE"]["asset_class"],
                    "timestamp": "2026-04-15T10:00:00Z",
                    "current_value": holdings_by_id["MF_CORE"]["market_value"],
                    "purchase_value": holdings_by_id["MF_CORE"]["cost_basis_total"],
                    "liquidity": 1.0,
                    "expected_return": -0.05,
                    "volatility": 0.45,
                    "max_drawdown": 0.35,
                    "loss_probability": 0.80,
                    "tax_rate": 0.0,
                    "lock_in": False,
                    "maturity": False,
                    "sell_allowed": True,
                },
                {
                    "asset_id": "LIQUID_DEBT",
                    "asset_type": holdings_by_id["LIQUID_DEBT"]["asset_type"],
                    "asset_class": holdings_by_id["LIQUID_DEBT"]["asset_class"],
                    "timestamp": "2026-04-15T10:00:00Z",
                    "current_value": holdings_by_id["LIQUID_DEBT"]["market_value"],
                    "purchase_value": holdings_by_id["LIQUID_DEBT"]["cost_basis_total"],
                    "liquidity": 1.0,
                    "expected_return": 0.04,
                    "volatility": 0.02,
                    "max_drawdown": 0.01,
                    "loss_probability": 0.05,
                    "tax_rate": 0.0,
                    "lock_in": False,
                    "maturity": False,
                    "sell_allowed": True,
                },
            ],
        },
    )
    assert liq_resp.status_code == 200
    liq_body = liq_resp.json()
    assert liq_body["requested_amount"] == 100000.0
    assert {s["asset_id"] for s in liq_body["scores"]} == {"QUALITY_EQ", "MF_CORE", "LIQUID_DEBT"}


def test_end_to_end_equity_health_gold_and_portfolio_rebalance_flow() -> None:
    """Exercise Equity Scoring + Health Score + Gold Recommendation -> Portfolio Rebalance -> Liquidation."""
    # 1. Score equity candidates
    eq_resp = client.post(
        "/api/v1/financial/equity/score",
        json={
            "as_of_date": "2026-06-30",
            "macro_flags": {"macro_hv": 0, "macro_ro": 1},
            "policy": {"sector_de_thresholds": {"IT": 0.5}},
            "stocks": [
                {
                    "ticker": "LEAD_EQ",
                    "sector": "IT",
                    "prices": {"current_price": 120.0, "ma50": 100.0, "ret_1m": 0.08, "ret_3m": 0.15, "ret_6m": 0.25, "annualized_volatility_1y": 0.15},
                    "fundamentals": {"roe": 0.28, "rev_growth_yoy": 0.20, "profit_margin": 0.24, "rnd_intensity": 0.05, "debt_to_equity": 0.10},
                    "quarterly": {"rev_yoy": 0.18, "eps_yoy": 0.22, "margin_level_q0": 0.24, "margin_change_yoy": 0.02},
                    "usp": {"profitable_years_last_3": 3},
                },
                {
                    "ticker": "LAG_EQ",
                    "sector": "IT",
                    "prices": {"current_price": 80.0, "ma50": 95.0, "ret_1m": -0.04, "ret_3m": -0.06, "ret_6m": -0.10, "annualized_volatility_1y": 0.30},
                    "fundamentals": {"roe": 0.04, "rev_growth_yoy": -0.05, "profit_margin": 0.05, "rnd_intensity": 0.01, "debt_to_equity": 0.90},
                    "quarterly": {"rev_yoy": -0.04, "eps_yoy": -0.10, "margin_level_q0": 0.05, "margin_change_yoy": -0.03},
                    "usp": {"profitable_years_last_3": 1},
                },
            ],
        },
    )
    assert eq_resp.status_code == 200
    eq_scores = {r["ticker"]: r["decision_score"] for r in eq_resp.json()["results"]}

    # 2. Evaluate company 0-100 health score & risk detection
    health_resp = client.post(
        "/api/v1/financial/health-score",
        json={
            "period_end": "2026-03-31",
            "available_as_of": "2026-05-15",
            "sector_code": "IT",
            "analysis_request": {
                "company_id": "LEAD_EQ",
                "sector_type": "NON_FINANCIAL",
                "current_metadata": {
                    "period_start": "2025-04-01",
                    "period_end": "2026-03-31",
                    "period_type": "ANNUAL",
                    "statement_basis": "CONSOLIDATED",
                    "currency": "INR",
                    "unit_scale": "CRORES",
                    "source_type": "ANNUAL_REPORT",
                    "source_reference": "AR-FY26",
                },
                "income_statement": {
                    "total_operating_revenue": 1000.0,
                    "ebit": 240.0,
                    "depreciation_amortisation": 30.0,
                    "finance_costs": 10.0,
                    "profit_before_tax": 230.0,
                    "income_tax_expense": 57.5,
                    "profit_after_tax": 172.5,
                },
                "balance_sheet": {
                    "total_assets": 1200.0,
                    "total_equity_and_liabilities": 1200.0,
                    "current_assets": 500.0,
                    "inventory": 80.0,
                    "cash_and_cash_equivalents": 180.0,
                    "current_liabilities": 200.0,
                    "total_borrowings_reported": 80.0,
                    "total_equity": 800.0,
                },
                "cash_flow": {"cash_flow_from_operations": 190.0, "capital_expenditure": 25.0},
            },
        },
    )
    assert health_resp.status_code == 200
    assert health_resp.json()["overall_score_status"] == "SCORED"

    # 3. Evaluate Gold recommendation
    gold_resp = client.post(
        "/api/v1/recommendations/gold",
        json={
            "asset_symbol": "GOLD_ETF",
            "evaluation_date": "2026-06-30",
            "forward": {"expected_change_pct": 4.0, "current_price": 7500.0},
            "risk": {
                "volatility_score": 0.25,
                "max_drawdown_1y": 0.08,
                "gold_daily_returns_3y": [0.001] * 252,
                "tail_corr_gold_equity": -0.25,
            },
            "technical": {
                "trend": "Uptrend",
                "rsi_signal": "Neutral",
                "macd_signal": "Bullish",
            },
            "macro": {
                "real_rate_regime": "NEGATIVE",
                "risk_regime": "RISK_OFF",
            },
            "model_quality": {
                "mape": 3.2,
                "error_series": [-0.3, 0.2, 0.4],
                "coverage_years": 8.0,
                "regime_match_score": 0.85,
            },
        },
    )
    assert gold_resp.status_code == 200
    gold_score = gold_resp.json()["decision_score"]
    assert gold_score is not None

    # 4. Feed Equity + Gold scores into Portfolio Construction & Smart Liquidation rebalance
    port_resp = client.post(
        "/api/v1/portfolio/analyze",
        json={
            "portfolio_id": "MULTI_ASSET_E2E",
            "valuation_date": "2026-06-30",
            "holdings": [
                {
                    "holding_id": "LEAD_EQ",
                    "asset_type": "stock",
                    "asset_class": "equity",
                    "sector": "IT",
                    "market_value": 500000.0,
                    "score": eq_scores["LEAD_EQ"],
                },
                {
                    "holding_id": "GOLD_ETF",
                    "asset_type": "gold",
                    "asset_class": "gold",
                    "sector": "COMMODITY",
                    "market_value": 500000.0,
                    "score": gold_score,
                },
            ],
            "construction_config": {"selection_percentile": 0.0},
        },
    )
    assert port_resp.status_code == 200
    targets = port_resp.json()["construction"]["target_weights"]
    assert abs(sum(targets.values()) - 1.0) < 1e-6

    # 5. Generate PROPOSAL_ONLY rebalance plan from construction_config
    rebal_resp = client.post(
        "/api/v1/portfolio/rebalance-proposal",
        json={
            "portfolio": {
                "portfolio_id": "MULTI_ASSET_E2E",
                "valuation_date": "2026-06-30",
                "holdings": [
                    {
                        "holding_id": "LEAD_EQ",
                        "asset_type": "stock",
                        "asset_class": "equity",
                        "sector": "IT",
                        "market_value": 500000.0,
                        "score": eq_scores["LEAD_EQ"],
                    },
                    {
                        "holding_id": "GOLD_ETF",
                        "asset_type": "gold",
                        "asset_class": "gold",
                        "sector": "COMMODITY",
                        "market_value": 500000.0,
                        "score": gold_score,
                    },
                ],
                "construction_config": {"selection_percentile": 0.0},
            },
            "idempotency_key": "e2e-rebalance-1",
        },
    )
    assert rebal_resp.status_code == 200
    rebal_body = rebal_resp.json()
    assert rebal_body["execution_mode"] == "PROPOSAL_ONLY"
    assert rebal_body["feasible"] is True
    assert len(rebal_body["proposal_digest_sha256"]) == 64


def test_csv_ingestion_to_rebalance_and_secured_db_lifespan(tmp_path) -> None:
    """Verify CSV PIT market/filing data + OpenAPI + OIDC auth + SQLAlchemy UoW + app lifespan."""
    from datetime import date
    from pathlib import Path
    from alembic import command
    from alembic.config import Config
    from src.core.config import Settings
    from src.core.csv_ingestion import CsvFundamentalFilingProvider, CsvMarketDataProvider
    from src.core.security import AuthenticationRequiredError, AuthPrincipal
    from src.db import Base, SqlAlchemyUnitOfWork, create_db_engine, create_session_factory
    from src.liquidation.enums import AssetClass, AssetType
    from src.main import create_app
    from src.portfolio import (
        HoldingPositionInput,
        PortfolioValuationRequest,
        RebalanceProposalRequest,
        execute_audited_rebalance_proposal,
    )
    from src.risk import compute_annualized_volatility, compute_simple_returns

    # 1. OpenAPI contract includes every v1 endpoint cleanly
    schema = app.openapi()
    paths = set(schema["paths"].keys())
    expected_paths = {
        "/health",
        "/ready",
        "/api/v1/health",
        "/api/v1/ready",
        "/api/v1/financial/analyze",
        "/api/v1/financial/equity/score",
        "/api/v1/financial/health-score",
        "/api/v1/liquidation/plan",
        "/api/v1/liquidation/calibration-diagnostics",
        "/api/v1/portfolio/analyze",
        "/api/v1/portfolio/mutual-funds/evaluate",
        "/api/v1/portfolio/rebalance-proposal",
        "/api/v1/portfolio/snapshots",
        "/api/v1/portfolio/{portfolio_id}/snapshots",
        "/api/v1/recommendations/gold",
        "/api/v1/risk/metrics",
        "/api/v1/risk/regime",
        "/api/v1/risk/stress",
        "/api/v1/audit/runs/{audit_id}",
        "/api/v1/audit/runs",
        "/api/v1/audit/input-snapshots",
        "/api/v1/audit/input-snapshots/resolve",
        "/api/v1/audit/churn-states",
        "/api/v1/audit/churn-states/latest",
    }
    assert expected_paths <= paths

    # 2. CSV market + split adjustment -> Risk engine volatility
    prices_csv = (
        "symbol,trade_date,raw_close\n"
        "ALPHA,2026-04-01,200.0\n"
        "ALPHA,2026-04-02,204.0\n"
        "ALPHA,2026-04-06,104.0\n"
    )
    actions_csv = (
        "symbol,ex_date,ratio_new_per_old,action_type,source_reference\n"
        "ALPHA,2026-04-05,2.0,SPLIT,EXCHANGE_CA\n"
    )
    mkt = CsvMarketDataProvider.from_csv_texts(prices_csv, actions_csv=actions_csv)
    adj = mkt.fetch_adjusted_price_history(
        "ALPHA", start_date=date(2026, 4, 1), end_date=date(2026, 4, 6)
    )
    rets = compute_simple_returns([o.adjusted_close for o in adj])
    vol = compute_annualized_volatility(rets)
    assert vol > 0.0

    # 3. PIT filing CSV resolution
    filings = CsvFundamentalFilingProvider.from_csv_text(
        "entity_id,period_end,statement_basis,available_as_of,restatement_sequence,revenue\n"
        "ALPHA,2026-03-31,STANDALONE,2026-04-03,0,500.0\n"
        "ALPHA,2026-03-31,STANDALONE,2026-04-10,1,510.0\n"
    )
    resolved = filings.fetch_filings("ALPHA", as_of_date=date(2026, 4, 6))
    assert resolved[0].payload["revenue"] == 500.0

    # 4. DB migrations + lifespan engine disposal + enforced auth boundary
    db_file = Path(tmp_path) / "e2e_audit.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    repo_root = Path(__file__).resolve().parents[2]
    alembic_cfg = Config(str(repo_root / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(repo_root / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(alembic_cfg, "head")

    class _StubVerifier:
        async def verify(self, request) -> AuthPrincipal:  # type: ignore[no-untyped-def]
            auth = request.headers.get("Authorization", "")
            if auth != "Bearer valid-token":
                raise AuthenticationRequiredError("Missing or invalid bearer token.")
            return AuthPrincipal(
                subject="advisor-1",
                auth_mechanism="oidc_jwt",
                scopes=frozenset({"portfolio:write"}),
                tenant_id="tenant_e2e",
                is_authenticated=True,
            )

    secured_app = create_app(
        settings_override=Settings(
            ENVIRONMENT="staging",
            AUTH_ENFORCEMENT_MODE="required",
            DATABASE_URL=db_url,
        ),
        auth_verifier=_StubVerifier(),
    )
    with TestClient(secured_app) as secured_client:
        ready = secured_client.get("/ready")
        assert ready.status_code == 200
        assert ready.json()["database"] == "ok"

        unauth = secured_client.post("/api/v1/portfolio/rebalance-proposal", json={})
        assert unauth.status_code == 401

        rebal_req = RebalanceProposalRequest(
            portfolio=PortfolioValuationRequest(
                portfolio_id="E2E_DB_PORT",
                valuation_date=date(2026, 4, 15),
                holdings=[
                    HoldingPositionInput(
                        holding_id="ALPHA",
                        asset_type=AssetType.STOCK,
                        asset_class=AssetClass.EQUITY,
                        quantity=100.0,
                        current_price=adj[-1].adjusted_close,
                    )
                ],
            ),
            target_weights={"ALPHA": 0.80, "CASH": 0.20},
            idempotency_key="db-e2e-1",
        )
        authed = secured_client.post(
            "/api/v1/portfolio/rebalance-proposal",
            headers={"Authorization": "Bearer valid-token"},
            json=rebal_req.model_dump(mode="json"),
        )
        assert authed.status_code == 200
        assert authed.json()["execution_mode"] == "PROPOSAL_ONLY"

        # Persist audited run through SqlAlchemyUnitOfWork and verify tenant isolation
        session_factory = secured_app.state.db_session_factory
        uow = SqlAlchemyUnitOfWork(session_factory)
        persisted = execute_audited_rebalance_proposal(
            rebal_req, unit_of_work=uow, tenant_id="tenant_e2e"
        )
        with SqlAlchemyUnitOfWork(session_factory) as check_uow:
            runs = check_uow.audit_ledger.list_runs_by_input_digest(
                tenant_id="tenant_e2e", digest=persisted.input_digest_sha256
            )
            assert len(runs) == 1
            assert runs[0].engine_name == "portfolio_rebalance_proposal"
