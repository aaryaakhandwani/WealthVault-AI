# WealthVault-AI Backend V1 Completion Checklist & Reconciliation Notes

This document consolidates the verified **backend-only V1 completion baseline**, **24-endpoint RBAC decision matrix**, **Gold ONNX activation contract (`PRQ-04`)**, **branch/T3 workspace reconciliation notes**, and **reproducible verification commands**.

> For full owner sign-off fields and acceptance criteria per prerequisite (`PRQ-01`–`PRQ-07`), see [`owner-action-and-decision-packet.md`](./owner-action-and-decision-packet.md) and [`decision-and-prerequisite-register.md`](./decision-and-prerequisite-register.md).

---

## 1. Backend V1 Completion Status

| Area | Status | Evidence / Notes |
|---|---|---|
| FastAPI App, Security Headers, Body Limits, OTel Spans | **Complete** | `src/main.py`, `src/api/openapi.py`, 24 OpenAPI routes |
| Financial Statement, Equity Scoring & Health-Risk Engines | **Complete** | `src/financial/`, 3 endpoints, unit + API tests |
| Smart Liquidation Engine (Phase 1 & Phase 2 Foundations) | **Complete** | `src/liquidation/`, redundant `AUTO_RELAX_ALPHA` no-op removed |
| Portfolio Valuation, 12-Layer MF & `PROPOSAL_ONLY` Rebalance | **Complete** | `src/portfolio/`, `execution_mode="PROPOSAL_ONLY"` enforced |
| Risk Metrics, Regime (Explicit Thresholds) & Stress Engine | **Complete** | `src/risk/`, zero fabricated defaults |
| Gold Decision Engine (Caller-Supplied Blocks 1–5) | **Complete (Runtime Gated)** | `src/recommendations/gold.py` + `artifacts.py` (`PRQ-04`) |
| OIDC/JWKS Auth Verifier & Tenant Isolation Guards | **Complete (Scopes Pending)** | `src/core/security.py`, `require_scopes` hardened (`PRQ-01`) |
| PostgreSQL 16 + SQLAlchemy 2.x + Alembic (`0001`–`0002`) | **Complete (RLS Pending)** | Live Postgres 16 CI job (`PRQ-02`) |
| Provider-Neutral Ingestion Protocols, CSV & Retry Wrappers | **Complete (Vendor SDKs Pending)** | `src/core/ingestion_contracts.py`, `csv_ingestion.py`, `ingestion_adapters.py` (`PRQ-03`) |
| Document Vault Spec, STRIDE & Pure Contracts | **Gated (0 Upload Routes)** | `docs/architecture/document-vault-spec.md`, `src/core/vault_contracts.py` (`PRQ-06`) |
| OMS Execution Adapter | **Gated (`PROPOSAL_ONLY`)** | `src/portfolio/oms_policy.py` zero-default gate (`PRQ-05`) |
| Preflight CLI, Dockerfile, Docker Compose & Ops Runbook | **Complete** | `src/core/preflight.py`, `Dockerfile`, `docker-compose.yml` |
| CI Pipeline (`compileall`, `pip check`, Python 3.10/3.11, PG16) | **Complete** | `.github/workflows/ci.yml` |

---

## 2. 24-Endpoint RBAC Decision Matrix (`PRQ-01`)

> **Do not wire scope strings until the owner confirms the IdP token scope taxonomy.** All `/api/v1/*` routes currently inherit `get_current_principal` from `src/main.py`, and DB-persisted routes additionally enforce `require_tenant_principal`. `require_scopes(*scopes)` in `src/core/security.py` now rejects empty/whitespace/control-character scope names at factory time.

| Method & Path | Current Auth Dependency | Tenant-Scoped | DB Required | Owner Scope Decision |
|---|---|---|---|---|
| `GET /health` | None (infra probe) | No | No | Public probe |
| `GET /ready` | None (infra probe) | No | Optional (`SELECT 1`) | Public probe |
| `GET /api/v1/health` | `get_current_principal` | No | No | `OWNER_DECISION_REQUIRED` |
| `GET /api/v1/ready` | `get_current_principal` | No | Optional (`SELECT 1`) | `OWNER_DECISION_REQUIRED` |
| `GET /api/v1/audit/runs` | `require_tenant_principal` | Yes | Yes | `OWNER_DECISION_REQUIRED` (read audit) |
| `GET /api/v1/audit/runs/{audit_id}` | `require_tenant_principal` | Yes | Yes | `OWNER_DECISION_REQUIRED` (read audit) |
| `POST /api/v1/audit/input-snapshots` | `require_tenant_principal` | Yes | Yes | `OWNER_DECISION_REQUIRED` (write audit/PIT) |
| `GET /api/v1/audit/input-snapshots/resolve` | `require_tenant_principal` | Yes | Yes | `OWNER_DECISION_REQUIRED` (read audit/PIT) |
| `POST /api/v1/audit/churn-states` | `require_tenant_principal` | Yes | Yes | `OWNER_DECISION_REQUIRED` (write churn) |
| `GET /api/v1/audit/churn-states/latest` | `require_tenant_principal` | Yes | Yes | `OWNER_DECISION_REQUIRED` (read churn) |
| `POST /api/v1/financial/analyze` | `get_current_principal` | Optional (if DB active) | Optional | `OWNER_DECISION_REQUIRED` (compute) |
| `POST /api/v1/financial/equity/score` | `get_current_principal` | Optional (if DB active) | Optional | `OWNER_DECISION_REQUIRED` (compute) |
| `POST /api/v1/financial/health-score` | `get_current_principal` | Optional (if DB active) | Optional | `OWNER_DECISION_REQUIRED` (compute) |
| `POST /api/v1/liquidation/plan` | `get_current_principal` | Optional (if DB active) | Optional | `OWNER_DECISION_REQUIRED` (compute) |
| `GET /api/v1/liquidation/calibration-diagnostics` | `get_current_principal` | No | No | `OWNER_DECISION_REQUIRED` (read diagnostics) |
| `POST /api/v1/portfolio/analyze` | `get_current_principal` | Optional (if DB active) | Optional | `OWNER_DECISION_REQUIRED` (compute) |
| `POST /api/v1/portfolio/mutual-funds/evaluate` | `get_current_principal` | Optional (if DB active) | Optional | `OWNER_DECISION_REQUIRED` (compute) |
| `POST /api/v1/portfolio/rebalance-proposal` | `get_current_principal` | Optional (if DB active) | Optional | `OWNER_DECISION_REQUIRED` (proposal-only compute) |
| `POST /api/v1/portfolio/snapshots` | `require_tenant_principal` | Yes | Yes | `OWNER_DECISION_REQUIRED` (write portfolio) |
| `GET /api/v1/portfolio/{portfolio_id}/snapshots` | `require_tenant_principal` | Yes | Yes | `OWNER_DECISION_REQUIRED` (read portfolio) |
| `POST /api/v1/recommendations/gold` | `get_current_principal` | Optional (if DB active) | Optional | `OWNER_DECISION_REQUIRED` (compute) |
| `POST /api/v1/risk/metrics` | `get_current_principal` | Optional (if DB active) | Optional | `OWNER_DECISION_REQUIRED` (compute) |
| `POST /api/v1/risk/regime` | `get_current_principal` | Optional (if DB active) | Optional | `OWNER_DECISION_REQUIRED` (compute) |
| `POST /api/v1/risk/stress` | `get_current_principal` | Optional (if DB active) | Optional | `OWNER_DECISION_REQUIRED` (compute) |

---

## 3. Gold LSTM ONNX Activation Steps (`PRQ-04`)

Until real artifacts are supplied, `verify_gold_artifact_bundle` fails closed and `/api/v1/recommendations/gold` requires caller-supplied Block 1 & Block 5 inputs. To activate inference once approved:
1. Supply `Gold_data.csv` training provenance, exported `.onnx` model (`feature_count=19`, `sequence_length=60`, `forecast_horizon_days=30`), and its lowercase 64-hex SHA-256 digest (`onnx_sha256`).
2. Supply fitted `GoldScalerArtifact` parameters (`feature_names` length `19`, `data_min`, `data_max`, `scaler_sha256`).
3. Approve adding `onnxruntime` to `requirements.txt` and `pyproject.toml`.
4. Implement `GoldForwardInferenceProvider` (`src/recommendations/artifacts.py`) backed by `onnxruntime.InferenceSession` after passing `verify_gold_artifact_bundle(manifest, allowed_base_dir=..., require_onnxruntime=True)`.
5. Confirm `python -m src.core.preflight --json` reports `gold_onnx_runtime: PASS` and add parity tests against the notebook baseline.

---

## 4. Branch, Worktree & T3 Workspace Reconciliation Notes

- **Canonical remote baseline:** `origin/main` at `c6ee60ddb1c6aa883c15d69a52126be9150f5a2e` (CI run `49344396614` green on `pytest (3.10)`, `pytest (3.11)`, and `postgres-integration`).
- **Separate local checkout `C:\BUSINESS\WealthVault-AI`:** Checked out on `fix/phase-2-foundations-hardening` at `b6b7361b9e6134714189f05ea7ca6579737dcc81`. Verified via `git merge-base --is-ancestor fix/phase-2-foundations-hardening origin/main` (exit `0`) and `git log origin/main..fix/phase-2-foundations-hardening` (empty): **zero unique commits** exist on that branch. It was left untouched per guardrails; the owner can safely switch it to `main` and pull.
- **T3 Project / Worktree mapping:** No T3 project is registered directly for `C:\BUSINESS\WealthVault-AI` (threads were attached under `No project` at `C:\Users\onkyd\.t3\scratch`, where `.git` sits inside the nested `WealthVault-AI\` folder). Registering `C:\BUSINESS\WealthVault-AI` as a dedicated T3 project resolves this mismatch.
- **Open PR #19 (`revert-18-feature/mutual-fund-decision-engine` -> `feature/portfolio-engine-phase-1`):** Left untouched. It targets an already-merged branch (PR `#16`) and diverges from `main` by `103 files changed, +149 / -22,141 lines`. **Recommended owner action:** close without merging and delete the remote revert branch.

---

## 5. Reproducible Verification Commands

```powershell
# Dependency integrity & bytecode compilation
python -m pip check
python -m compileall -q src tests alembic

# Full unit & SQLite integration suite (485+ tests)
pytest -v --ignore=tests/integration/test_postgres_live.py

# Live PostgreSQL 16 integration suite (requires running Postgres 16)
$env:WEALTHVAULT_TEST_POSTGRES_URL="postgresql+psycopg://wealthvault:wealthvault_ci_password@127.0.0.1:5432/wealthvault_test"
pytest tests/integration/test_postgres_live.py -v

# Read-only preflight check (skip DB for local stateless verification)
python -m src.core.preflight --skip-db --json

# Alembic migration upgrade check (with DATABASE_URL set)
alembic upgrade head
```
