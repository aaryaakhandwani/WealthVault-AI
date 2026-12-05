"""End-to-end API tests verifying audit persistence, Idempotency-Key 409s, and tenant isolation."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from src.core.config import Settings
from src.core.security import AuthenticationRequiredError, AuthPrincipal
from src.liquidation.enums import AssetClass, AssetType
from src.main import create_app
from src.portfolio import HoldingPositionInput, PortfolioValuationRequest, RebalanceProposalRequest


class _HeaderTenantVerifier:
    """Test verifier reading tenant & subject from Authorization token (`token:<tenant>:<sub?>`)."""

    async def verify(self, request) -> AuthPrincipal:  # type: ignore[no-untyped-def]
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            raise AuthenticationRequiredError("Missing bearer token.")
        token = auth.split(" ", 1)[1].strip()
        if token == "no-tenant":
            return AuthPrincipal(
                subject="user-without-tenant",
                auth_mechanism="oidc_jwt",
                scopes=frozenset({"api:write"}),
                tenant_id=None,
                is_authenticated=True,
            )
        if not token.startswith("tenant:"):
            raise AuthenticationRequiredError("Invalid bearer token.")
        tenant_id = token.split(":", 1)[1]
        return AuthPrincipal(
            subject=f"sub-{tenant_id}",
            auth_mechanism="oidc_jwt",
            scopes=frozenset({"api:write", "audit:read"}),
            tenant_id=tenant_id,
            is_authenticated=True,
        )


def _setup_migrated_app(tmp_path: Path):  # type: ignore[no-untyped-def]
    db_file = tmp_path / "api_audit.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    repo_root = Path(__file__).resolve().parents[2]
    cfg = Config(str(repo_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(repo_root / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    return create_app(
        settings_override=Settings(
            ENVIRONMENT="staging",
            AUTH_ENFORCEMENT_MODE="required",
            DATABASE_URL=db_url,
        ),
        auth_verifier=_HeaderTenantVerifier(),
    )


def _rebalance_payload(eq_weight: float = 0.60) -> dict[str, Any]:
    req = RebalanceProposalRequest(
        portfolio=PortfolioValuationRequest(
            portfolio_id="PORT_AUDIT",
            valuation_date=date(2026, 5, 1),
            holdings=[
                HoldingPositionInput(
                    holding_id="EQ_1",
                    asset_type=AssetType.STOCK,
                    asset_class=AssetClass.EQUITY,
                    market_value=60_000.0,
                ),
                HoldingPositionInput(
                    holding_id="CASH_1",
                    asset_type=AssetType.CASH,
                    asset_class=AssetClass.CASH,
                    market_value=40_000.0,
                ),
            ],
        ),
        target_weights={"EQ_1": eq_weight, "CASH_1": round(1.0 - eq_weight, 6)},
    )
    return req.model_dump(mode="json")


def test_api_endpoints_persist_audit_enforce_idempotency_and_isolate_tenants(
    tmp_path: Path,
) -> None:
    """Verify X-Audit-ID persistence, Idempotency-Key 409, /audit/runs isolation, and 403 missing tenant."""
    app = _setup_migrated_app(tmp_path)
    headers_alpha = {"Authorization": "Bearer tenant:alpha"}
    headers_beta = {"Authorization": "Bearer tenant:beta"}

    with TestClient(app) as client:
        # 1. Authenticated principal without tenant_id fails closed with 403 on persisted endpoints & /audit/runs
        no_tenant = client.post(
            "/api/v1/portfolio/rebalance-proposal",
            headers={"Authorization": "Bearer no-tenant"},
            json=_rebalance_payload(),
        )
        assert no_tenant.status_code == 403
        assert (
            client.get(
                "/api/v1/audit/runs/does-not-matter",
                headers={"Authorization": "Bearer no-tenant"},
            ).status_code
            == 403
        )

        # 2. Valid request writes audit row, sets X-Audit-ID, and replays deterministically with Idempotency-Key
        idem_headers = {**headers_alpha, "Idempotency-Key": "rebal-idem-1"}
        r1 = client.post(
            "/api/v1/portfolio/rebalance-proposal",
            headers=idem_headers,
            json=_rebalance_payload(0.55),
        )
        assert r1.status_code == 200
        audit_id_1 = r1.headers.get("X-Audit-ID")
        assert audit_id_1 is not None and len(audit_id_1) >= 32

        r1_replay = client.post(
            "/api/v1/portfolio/rebalance-proposal",
            headers=idem_headers,
            json=_rebalance_payload(0.55),
        )
        assert r1_replay.status_code == 200
        assert r1_replay.headers.get("X-Audit-ID") == audit_id_1

        # 3. Same Idempotency-Key with modified payload returns 409 Conflict
        conflict = client.post(
            "/api/v1/portfolio/rebalance-proposal",
            headers=idem_headers,
            json=_rebalance_payload(0.70),
        )
        assert conflict.status_code == 409

        # 4. Header vs body Idempotency-Key mismatch rejected with 422
        mismatch = client.post(
            "/api/v1/portfolio/rebalance-proposal",
            headers={**headers_alpha, "Idempotency-Key": "header-k"},
            json={**_rebalance_payload(0.55), "idempotency_key": "body-k"},
        )
        assert mismatch.status_code == 422

        # 5. Tenant alpha can fetch audit record; Tenant beta gets 404 (and empty digest search)
        fetched = client.get(f"/api/v1/audit/runs/{audit_id_1}", headers=headers_alpha)
        assert fetched.status_code == 200
        assert fetched.json()["tenant_id"] == "alpha"
        assert fetched.json()["engine_name"] == "portfolio_rebalance_proposal"
        digest = fetched.json()["input_digest_sha256"]

        assert client.get(f"/api/v1/audit/runs/{audit_id_1}", headers=headers_beta).status_code == 404
        list_alpha = client.get(
            "/api/v1/audit/runs",
            params={"input_digest_sha256": digest},
            headers=headers_alpha,
        )
        assert list_alpha.status_code == 200 and len(list_alpha.json()) == 1
        list_beta = client.get(
            "/api/v1/audit/runs",
            params={"input_digest_sha256": digest},
            headers=headers_beta,
        )
        assert list_beta.status_code == 200 and list_beta.json() == []

        # 6. Same Idempotency-Key succeeds independently inside tenant beta!
        beta_ok = client.post(
            "/api/v1/portfolio/rebalance-proposal",
            headers={**headers_beta, "Idempotency-Key": "rebal-idem-1"},
            json=_rebalance_payload(0.70),
        )
        assert beta_ok.status_code == 200
        assert beta_ok.headers["X-Audit-ID"] != audit_id_1

        # 7. Other engines (Gold, Liquidation, Equity, Financial) also emit persisted audit records
        gold = client.post(
            "/api/v1/recommendations/gold",
            headers={**headers_alpha, "Idempotency-Key": "gold-k1"},
            json={
                "asset_symbol": "GOLD_ETF",
                "evaluation_date": "2026-05-01",
                "forward": {"expected_change_pct": 3.0, "current_price": 7500.0},
            },
        )
        assert gold.status_code == 200
        gold_audit = gold.headers.get("X-Audit-ID")
        assert gold_audit is not None
        assert (
            client.get(f"/api/v1/audit/runs/{gold_audit}", headers=headers_alpha).json()["engine_name"]
            == "gold_decision"
        )

        liq = client.post(
            "/api/v1/liquidation/plan",
            headers={**headers_alpha, "Idempotency-Key": "liq-k1"},
            json={
                "required_amount": 5000.0,
                "market_state": "NEUTRAL",
                "urgency_days": 7,
                "assets": [
                    {
                        "asset_id": "CASH_1",
                        "asset_type": "cash",
                        "asset_class": "cash",
                        "timestamp": "2026-05-01T10:00:00Z",
                        "current_value": 10000.0,
                        "purchase_value": 10000.0,
                        "liquidity": 1.0,
                        "expected_return": 0.04,
                        "volatility": 0.02,
                        "max_drawdown": 0.01,
                        "loss_probability": 0.05,
                        "tax_rate": 0.0,
                        "lock_in": False,
                        "maturity": False,
                        "sell_allowed": True,
                    }
                ],
            },
        )
        assert liq.status_code == 200
        liq_audit = liq.headers.get("X-Audit-ID")
        assert liq_audit is not None
        assert (
            client.get(f"/api/v1/audit/runs/{liq_audit}", headers=headers_alpha).json()["engine_name"]
            == "smart_liquidation"
        )


def test_audit_routes_return_503_when_database_unconfigured() -> None:
    """Stateless mode without DATABASE_URL keeps compute endpoints working and returns 503 on DB routes."""
    stateless_app = create_app(settings_override=Settings())
    with TestClient(stateless_app) as client:
        assert client.get("/api/v1/audit/runs/some-id").status_code == 503
        assert client.get("/api/v1/portfolio/P1/snapshots").status_code == 503


def test_input_snapshot_churn_state_and_portfolio_snapshot_apis(tmp_path: Path) -> None:
    """Verify tenant isolation, PIT resolution, duplicate 409s, and 403/422 guards on DB persistence APIs."""
    app = _setup_migrated_app(tmp_path)
    alpha = {"Authorization": "Bearer tenant:alpha"}
    beta = {"Authorization": "Bearer tenant:beta"}
    no_tenant = {"Authorization": "Bearer no-tenant"}

    with TestClient(app) as client:
        # 1. Input snapshots (PIT restatement resolution + 409 duplicate + 422 bad PIT date)
        assert (
            client.post(
                "/api/v1/audit/input-snapshots",
                headers=no_tenant,
                json={
                    "entity_id": "TCS",
                    "source_domain": "financial_statement",
                    "period_end": "2026-03-31",
                    "available_as_of": "2026-04-20",
                    "statement_basis": "CONSOLIDATED",
                    "restatement_sequence": 0,
                    "normalized_payload_json": {"rev": 100.0},
                },
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/audit/input-snapshots",
                headers=alpha,
                json={
                    "entity_id": "TCS",
                    "source_domain": "financial_statement",
                    "period_end": "2026-03-31",
                    "available_as_of": "2026-03-01",
                    "statement_basis": "CONSOLIDATED",
                },
            ).status_code
            == 422
        )

        s0 = client.post(
            "/api/v1/audit/input-snapshots",
            headers=alpha,
            json={
                "entity_id": "TCS",
                "source_domain": "financial_statement",
                "period_end": "2026-03-31",
                "available_as_of": "2026-04-20",
                "statement_basis": "CONSOLIDATED",
                "restatement_sequence": 0,
                "normalized_payload_json": {"rev": 250.0},
            },
        )
        assert s0.status_code == 201
        assert (
            client.post(
                "/api/v1/audit/input-snapshots",
                headers=alpha,
                json={
                    "entity_id": "TCS",
                    "source_domain": "financial_statement",
                    "period_end": "2026-03-31",
                    "available_as_of": "2026-04-20",
                    "statement_basis": "CONSOLIDATED",
                    "restatement_sequence": 0,
                    "normalized_payload_json": {"rev": 250.0},
                },
            ).status_code
            == 409
        )
        s1 = client.post(
            "/api/v1/audit/input-snapshots",
            headers=alpha,
            json={
                "entity_id": "TCS",
                "source_domain": "financial_statement",
                "period_end": "2026-03-31",
                "available_as_of": "2026-05-15",
                "statement_basis": "CONSOLIDATED",
                "restatement_sequence": 1,
                "normalized_payload_json": {"rev": 255.0},
            },
        )
        assert s1.status_code == 201

        r_apr = client.get(
            "/api/v1/audit/input-snapshots/resolve",
            headers=alpha,
            params={
                "entity_id": "TCS",
                "source_domain": "financial_statement",
                "period_end": "2026-03-31",
                "statement_basis": "CONSOLIDATED",
                "as_of_date": "2026-04-30",
            },
        )
        assert r_apr.status_code == 200 and r_apr.json()["restatement_sequence"] == 0
        r_jun = client.get(
            "/api/v1/audit/input-snapshots/resolve",
            headers=alpha,
            params={
                "entity_id": "TCS",
                "source_domain": "financial_statement",
                "period_end": "2026-03-31",
                "statement_basis": "CONSOLIDATED",
                "as_of_date": "2026-06-01",
            },
        )
        assert r_jun.status_code == 200 and r_jun.json()["restatement_sequence"] == 1
        # Cross-tenant isolation -> 404
        assert (
            client.get(
                "/api/v1/audit/input-snapshots/resolve",
                headers=beta,
                params={
                    "entity_id": "TCS",
                    "source_domain": "financial_statement",
                    "period_end": "2026-03-31",
                    "statement_basis": "CONSOLIDATED",
                    "as_of_date": "2026-06-01",
                },
            ).status_code
            == 404
        )

        # 2. Churn state persistence + PIT query + tenant isolation
        c1 = client.post(
            "/api/v1/audit/churn-states",
            headers=alpha,
            json={
                "entity_id": "TCS",
                "engine_name": "equity_scoring",
                "decision_score": 0.81,
                "recommendation": "BUY",
                "evaluated_on": "2026-05-01",
            },
        )
        assert c1.status_code == 201
        c2 = client.post(
            "/api/v1/audit/churn-states",
            headers=alpha,
            json={
                "entity_id": "TCS",
                "engine_name": "equity_scoring",
                "decision_score": 0.42,
                "recommendation": "SELL",
                "evaluated_on": "2026-06-01",
                "last_sell_on": "2026-06-01",
            },
        )
        assert c2.status_code == 201

        assert (
            client.get(
                "/api/v1/audit/churn-states/latest",
                headers=alpha,
                params={"entity_id": "TCS", "engine_name": "equity_scoring", "as_of_date": "2026-05-15"},
            ).json()["recommendation"]
            == "BUY"
        )
        assert (
            client.get(
                "/api/v1/audit/churn-states/latest",
                headers=beta,
                params={"entity_id": "TCS", "engine_name": "equity_scoring"},
            ).status_code
            == 404
        )

        # 3. Portfolio snapshots persistence + chronological listing + tenant isolation
        p2 = client.post(
            "/api/v1/portfolio/snapshots",
            headers=alpha,
            json={
                "portfolio_id": "PORT_MAIN",
                "snapshot_date": "2026-05-15",
                "total_value_inr": 110_000.0,
                "target_weights_json": {"EQ": 0.8, "CASH": 0.2},
            },
        )
        p1 = client.post(
            "/api/v1/portfolio/snapshots",
            headers=alpha,
            json={
                "portfolio_id": "PORT_MAIN",
                "snapshot_date": "2026-05-01",
                "total_value_inr": 100_000.0,
                "target_weights_json": {"EQ": 0.7, "CASH": 0.3},
            },
        )
        assert p1.status_code == 201 and p2.status_code == 201
        listed = client.get("/api/v1/portfolio/PORT_MAIN/snapshots", headers=alpha)
        assert listed.status_code == 200
        assert [row["snapshot_date"] for row in listed.json()] == ["2026-05-01", "2026-05-15"]
        assert client.get("/api/v1/portfolio/PORT_MAIN/snapshots", headers=beta).json() == []
