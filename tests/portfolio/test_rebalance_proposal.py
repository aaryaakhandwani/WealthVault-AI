"""Tests for deterministic PROPOSAL_ONLY portfolio reallocation engine and API."""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient

from src.core.persistence import IdempotencyConflictError, InMemoryUnitOfWork
from src.financial.enums import ValidityStatus
from src.liquidation.enums import AssetClass, AssetType
from src.main import app
from src.portfolio import (
    HoldingPositionInput,
    PortfolioConstructionConfig,
    PortfolioValuationRequest,
    RebalanceProposalRequest,
    execute_audited_rebalance_proposal,
    generate_rebalance_proposal,
)

client = TestClient(app)


def _sample_portfolio(*, with_construction: bool = False) -> PortfolioValuationRequest:
    return PortfolioValuationRequest(
        portfolio_id="PORT_REBAL",
        valuation_date=date(2026, 4, 20),
        holdings=[
            HoldingPositionInput(
                holding_id="EQ_A",
                asset_type=AssetType.STOCK,
                asset_class=AssetClass.EQUITY,
                sector="TECH",
                market_value=60_000.0,
                score=0.90,
            ),
            HoldingPositionInput(
                holding_id="BOND_B",
                asset_type=AssetType.BOND,
                asset_class=AssetClass.DEBT,
                sector="SOVEREIGN",
                market_value=30_000.0,
                score=0.60,
            ),
            HoldingPositionInput(
                holding_id="CASH_C",
                asset_type=AssetType.CASH,
                asset_class=AssetClass.CASH,
                market_value=10_000.0,
                score=0.20,
            ),
        ],
        construction_config=(
            PortfolioConstructionConfig(
                max_single_name_weight=0.50,
                transaction_cost_rate=0.001,
            )
            if with_construction
            else None
        ),
    )


def test_explicit_target_weights_proposal_only_and_new_holding() -> None:
    """Verify deterministic deltas, cash balance, new asset BUY, and PRQ-05 disclaimers."""
    req = RebalanceProposalRequest(
        portfolio=_sample_portfolio(),
        target_weights={
            "EQ_A": 0.40,
            "BOND_B": 0.30,
            "CASH_C": 0.15,
            "GOLD_NEW": 0.15,
        },
        transaction_cost_rate=0.002,
    )
    res = generate_rebalance_proposal(req)

    assert res.execution_mode == "PROPOSAL_ONLY"
    assert res.target_source == "EXPLICIT_TARGET_WEIGHTS"
    assert res.feasible is True
    assert res.proposal_status == ValidityStatus.VALID
    assert len(res.omitted_execution_rules) == 4
    assert any("FIFO/LIFO" in rule for rule in res.omitted_execution_rules)
    assert any("T+1" in rule for rule in res.omitted_execution_rules)

    by_id = {h.holding_id: h for h in res.holdings}
    assert by_id["EQ_A"].proposed_action == "SELL"
    assert by_id["EQ_A"].proposed_trade_value == pytest.approx(-20_000.0)
    assert by_id["BOND_B"].proposed_action == "HOLD"
    assert by_id["BOND_B"].proposed_trade_value == pytest.approx(0.0)
    assert by_id["CASH_C"].proposed_action == "BUY"
    assert by_id["CASH_C"].proposed_trade_value == pytest.approx(5_000.0)
    assert by_id["GOLD_NEW"].held_in_portfolio is False
    assert by_id["GOLD_NEW"].proposed_action == "BUY"
    assert by_id["GOLD_NEW"].proposed_trade_value == pytest.approx(15_000.0)

    assert res.total_buy_value == pytest.approx(20_000.0)
    assert res.total_sell_value == pytest.approx(20_000.0)
    assert res.gross_traded_value == pytest.approx(40_000.0)
    assert res.net_cash_used_by_trades == pytest.approx(0.0)
    assert res.turnover == pytest.approx(0.20)
    assert res.estimated_transaction_cost == pytest.approx(40_000.0 * 0.002)


def test_construction_targets_external_cash_and_deadband() -> None:
    """Verify construction_config targets, cash reserve scaling, external funding, and deadband."""
    req = RebalanceProposalRequest(
        portfolio=_sample_portfolio(with_construction=True),
        target_cash_reserve_weight=0.10,
        external_cash_contribution=20_000.0,  # post_total = 120_000
        min_trade_threshold_weight=0.03,
    )
    res = generate_rebalance_proposal(req)

    assert res.target_source == "CONSTRUCTION_CONFIG"
    assert res.feasible is True
    assert res.current_total_value == pytest.approx(100_000.0)
    assert res.post_rebalance_total_value == pytest.approx(120_000.0)
    assert res.proposed_cash_reserve_value is not None
    # Net cash used by trades + proposed unallocated cash reserve equals external contribution
    assert res.net_cash_used_by_trades + res.proposed_cash_reserve_value == pytest.approx(20_000.0)
    # Inherits transaction_cost_rate from portfolio.construction_config when omitted on request
    assert res.transaction_cost_rate == pytest.approx(0.001)
    assert res.estimated_transaction_cost == pytest.approx(res.gross_traded_value * 0.001)


def test_constraints_turnover_dampening_cash_buffer_and_single_name_cap() -> None:
    """Verify turnover cap flag vs dampen, min cash buffer check, and single-name cap."""
    # Turnover is 0.30 (EQ_A 0.60 -> 0.30, CASH_C 0.10 -> 0.40); cap at 0.15
    strict_req = RebalanceProposalRequest(
        portfolio=_sample_portfolio(),
        target_weights={"EQ_A": 0.30, "BOND_B": 0.30, "CASH_C": 0.40},
        max_turnover=0.15,
        dampen_to_max_turnover=False,
    )
    strict_res = generate_rebalance_proposal(strict_req)
    assert strict_res.feasible is False
    assert strict_res.proposal_status == ValidityStatus.OUTLIER_REVIEW
    assert any(i.code == "MAX_TURNOVER_EXCEEDED" for i in strict_res.issues)

    dampened_req = RebalanceProposalRequest(
        portfolio=_sample_portfolio(),
        target_weights={"EQ_A": 0.30, "BOND_B": 0.30, "CASH_C": 0.40},
        max_turnover=0.15,
        dampen_to_max_turnover=True,
    )
    dampened_res = generate_rebalance_proposal(dampened_req)
    assert dampened_res.feasible is True
    assert dampened_res.turnover == pytest.approx(0.15)
    by_id = {h.holding_id: h for h in dampened_res.holdings}
    assert by_id["EQ_A"].proposed_weight == pytest.approx(0.45)

    # Cash buffer breach & single-name cap breach
    breach_req = RebalanceProposalRequest(
        portfolio=_sample_portfolio(),
        target_weights={"EQ_A": 0.65, "BOND_B": 0.30, "CASH_C": 0.05},
        min_cash_buffer_weight=0.10,
        max_single_name_weight=0.55,
    )
    breach_res = generate_rebalance_proposal(breach_req)
    assert breach_res.feasible is False
    codes = {i.code for i in breach_res.issues}
    assert {"CASH_BUFFER_BREACH", "SINGLE_NAME_CAP_BREACH"} <= codes


def test_incomplete_valuation_blocks_proposal_cleanly() -> None:
    """Missing holding valuation prevents weight distortion and marks proposal non-executable."""
    port = PortfolioValuationRequest(
        portfolio_id="PORT_MISSING",
        valuation_date=date(2026, 4, 20),
        holdings=[
            HoldingPositionInput(
                holding_id="EQ_A",
                asset_type=AssetType.STOCK,
                asset_class=AssetClass.EQUITY,
                market_value=50_000.0,
            ),
            HoldingPositionInput(
                holding_id="EQ_NO_PRICE",
                asset_type=AssetType.STOCK,
                asset_class=AssetClass.EQUITY,
                quantity=100.0,
            ),
        ],
    )
    res = generate_rebalance_proposal(
        RebalanceProposalRequest(
            portfolio=port,
            target_weights={"EQ_A": 0.5, "EQ_NO_PRICE": 0.5},
        )
    )
    assert res.feasible is False
    assert res.holdings == []
    assert any(i.code == "REBALANCE_BLOCKED_INCOMPLETE_VALUATION" for i in res.issues)


def test_idempotency_audit_persistence_and_api_endpoint() -> None:
    """Verify deterministic hashes, tenant-isolated audit ledger idempotency, and HTTP 200/422."""
    req = RebalanceProposalRequest(
        portfolio=_sample_portfolio(),
        target_weights={"EQ_A": 0.50, "BOND_B": 0.30, "CASH_C": 0.20},
        idempotency_key="rebal-2026-04-20-v1",
    )
    uow = InMemoryUnitOfWork()
    r1 = execute_audited_rebalance_proposal(req, unit_of_work=uow, tenant_id="tenant_a")
    r2 = execute_audited_rebalance_proposal(req, unit_of_work=uow, tenant_id="tenant_a")
    assert r1.input_digest_sha256 == r2.input_digest_sha256
    assert r1.proposal_digest_sha256 == r2.proposal_digest_sha256

    runs = uow.audit_ledger.list_runs_by_input_digest(
        tenant_id="tenant_a", digest=r1.input_digest_sha256
    )
    assert len(runs) == 1
    assert runs[0].outputs_json["execution_mode"] == "PROPOSAL_ONLY"
    assert uow.audit_ledger.list_runs_by_input_digest(
        tenant_id="tenant_b", digest=r1.input_digest_sha256
    ) == []

    # Same idempotency_key with changed payload in same tenant raises conflict
    changed_req = RebalanceProposalRequest(
        portfolio=_sample_portfolio(),
        target_weights={"EQ_A": 0.45, "BOND_B": 0.35, "CASH_C": 0.20},
        idempotency_key="rebal-2026-04-20-v1",
    )
    with pytest.raises(IdempotencyConflictError):
        execute_audited_rebalance_proposal(changed_req, unit_of_work=uow, tenant_id="tenant_a")

    # FastAPI endpoint smoke & validation check
    http_resp = client.post(
        "/api/v1/portfolio/rebalance-proposal",
        json=req.model_dump(mode="json"),
    )
    assert http_resp.status_code == 200
    body = http_resp.json()
    assert body["execution_mode"] == "PROPOSAL_ONLY"
    assert body["proposal_digest_sha256"] == r1.proposal_digest_sha256

    bad_http = client.post(
        "/api/v1/portfolio/rebalance-proposal",
        json={
            "portfolio": _sample_portfolio().model_dump(mode="json"),
            "target_weights": {"EQ_A": 0.50},  # does not sum to 1.0
        },
    )
    assert bad_http.status_code == 422
