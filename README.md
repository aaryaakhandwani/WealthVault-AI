# WealthVault-AI

AI-powered portfolio intelligence platform for quantitative financial analysis, equity scoring, risk analytics, smart liquidation, multi-asset portfolio construction & proposal-only rebalancing, and asset-level recommendations.

---

## Architecture & Project Structure

The project follows a modular Python package architecture separating core security/persistence/ingestion infrastructure, database models & migrations, FastAPI routing, and quantitative financial computation engines:

```text
WealthVault-AI/
├── alembic/                            # Alembic migration environment & baseline schema (0001)
├── docker-compose.yml                  # PostgreSQL 16 + migrate + FastAPI stack
├── src/
│   ├── api/
│   │   └── v1/
│   │       ├── endpoints/
│   │       │   ├── audit.py            # /audit/runs, /input-snapshots, /churn-states
│   │       │   ├── financial.py        # /financial/analyze, /equity/score, /health-score
│   │       │   ├── health.py           # /health & /ready (+ /api/v1/*)
│   │       │   ├── liquidation.py      # /liquidation/plan & /calibration-diagnostics
│   │       │   ├── portfolio.py        # /portfolio/analyze, /mutual-funds/evaluate, /rebalance-proposal, /snapshots
│   │       │   ├── recommendations.py  # /recommendations/gold
│   │       │   └── risk.py             # /risk/metrics, /risk/regime, /risk/stress
│   │       └── router.py               # API v1 endpoint aggregator
│   ├── core/
│   │   ├── config.py                   # Pydantic Settings & strict production fail-closed checks
│   │   ├── csv_ingestion.py            # Bounded zero-credential CSV/manual market & PIT filing providers
│   │   ├── ingestion_contracts.py      # DEC-J01 normalizers, corporate-action adjuster & PIT resolver
│   │   ├── persistence.py              # Tenant-isolated UoW, SHA-256 digests & idempotency contracts
│   │   └── security.py                 # OIDC/JWKS (RS256/ES256) verifier, AuthPrincipal & scopes
│   ├── db/                             # SQLAlchemy 2.x ORM models, engine health & UoW repositories
│   ├── financial/                      # Finance V1 ratios/ROIC/growth, Health Scoring, Equity Scoring
│   ├── liquidation/                    # 23-step Smart Liquidation Engine & PolicyRegistry (DEC-A01..J01)
│   ├── portfolio/                      # Valuation, Construction, 12-Layer MF & PROPOSAL_ONLY Rebalance
│   ├── recommendations/                # Gold Quantitative Decision Engine v1.0 (Blocks 1-5)
│   ├── risk/                           # Volatility, Sharpe/Sortino, Drawdown, VaR/CVaR, Regimes, Stress
│   └── main.py                         # FastAPI app, SecurityHeaders, TrustedHost, CORS, X-Request-ID
├── docs/                               # Architecture specs, threat models, compliance & policy logs
├── finance/                            # Quantitative mathematical specifications (Word/PDF)
├── notebooks/                          # Gold LSTM ML prototyping notebook (training exploration)
├── tests/                              # Automated unit, integration, DB/migration & API suite (Pytest)
├── Dockerfile                          # Production container image with non-root user & HEALTHCHECK
├── pyproject.toml                      # Project metadata and pytest configuration
├── requirements.txt                    # Production runtime dependencies
└── requirements-dev.txt                # Testing and development dependencies
```

---

## Implemented Engines & Endpoints

* **System, Auth & Persistence (`src/api/v1/endpoints/health.py`, `src/api/v1/endpoints/audit.py`, `src/core/`, `src/db/`, `src/main.py`):**
  * `GET /health`, `GET /ready` (non-blocking DB probe returning `200`/`503`), plus `/api/v1/*` aliases and sanitized `X-Request-ID` propagation.
  * Standards-based OIDC/JWKS (`RS256`/`ES256`) JWT verifier with tenant/scope enforcement and configurable clock-skew leeway (`AUTH_ENFORCEMENT_MODE="required"` enforced when `ENVIRONMENT="production"`).
  * Tenant-isolated SQLAlchemy 2.x + PostgreSQL/Alembic persistence (`input_snapshots`, `calculation_audit_runs`, `churn_state_history`, `portfolio_snapshots` via migrations `0001`–`0002`), wired across all `POST /api/v1/*` calculation endpoints (`X-Audit-ID`, `Idempotency-Key` `409 Conflict`) plus `/api/v1/audit/runs`, `/api/v1/audit/input-snapshots`, `/api/v1/audit/churn-states`, and `/api/v1/portfolio/snapshots`.
  * Bounded zero-credential CSV market-price, corporate-action, and point-in-time filing ingestion (`src/core/csv_ingestion.py`).
* **Quantitative Risk & Regime (`src/risk/`, `src/api/v1/endpoints/risk.py`):** `POST /api/v1/risk/metrics`, `POST /api/v1/risk/regime`, `POST /api/v1/risk/stress` (daily returns, 252-day annualized volatility, Sharpe/Sortino ratios, non-negative/signed drawdown & `MaxDD`, recovery days, historical VaR/CVaR, volatility clustering, `DiversificationScore`, 4-state `EquityMarketRegime`, and crash/shock stress testing).
* **Finance Statement, Peer Benchmarking, Health & Equity Scoring (`src/financial/`):**
  * `POST /api/v1/financial/analyze`: Scope guard (`OUT_OF_SCOPE_V1`), INR Crore / FX normalization, balance-sheet reconciliation, profitability/ROIC, liquidity, leverage, cash-flow persistence warnings, CCC/efficiency, YoY & 3Y/5Y growth consistency, valuation multiples.
  * `POST /api/v1/financial/equity/score`: Multi-factor equity scoring (`FundamentalScore`, `QuarterlyScore`, `MomentumScore`/`MomentumScore*`, `RiskScore`, `ValueScore`, `USPScore`/`USPScore*`, `BaselineHealth`, IC/RankIC `OptimizedWeightedScore`, regime-aware `FinalScore^(r)`, churn control).
  * `POST /api/v1/financial/health-score`: Date-aligned Beta, reusable sector/industry peer benchmarking, 0–100 multi-dimension health scoring (with 60% coverage gate), risk-rule detection & cluster deduplication, quarterly-to-TTM aggregation, and point-in-time ML feature export.
* **Smart Liquidation (`src/liquidation/`):** `POST /api/v1/liquidation/plan` and `GET /api/v1/liquidation/calibration-diagnostics`.
* **Portfolio, 12-Layer Mutual Funds & Rebalance Proposal (`src/portfolio/`):**
  * `POST /api/v1/portfolio/analyze`
  * `POST /api/v1/portfolio/mutual-funds/evaluate`
  * `POST /api/v1/portfolio/rebalance-proposal` (`PROPOSAL_ONLY` deterministic reallocation deltas with explicit PRQ-05 omissions and canonical SHA-256 audit digests).
  * `POST /api/v1/portfolio/snapshots` & `GET /api/v1/portfolio/{portfolio_id}/snapshots` (chronological tenant-isolated valuation & target snapshots).
* **Gold Decision Engine v1.0 (`src/recommendations/`):** `POST /api/v1/recommendations/gold`.

---

## Getting Started

### Prerequisites

* **Python 3.10+** (Tested on Python 3.10 and 3.11 via CI)
* **Git**
* **Docker / Docker Compose** (optional, for PostgreSQL 16 + Alembic migration stack)

### 1. Environment Setup & Dependency Installation

```bash
python -m venv .venv
# Windows: .venv\Scripts\Activate.ps1
# Linux / macOS: source .venv/bin/activate

pip install -r requirements-dev.txt
```

### 2. Running Locally or via Docker Compose

```bash
uvicorn src.main:app --reload --host 0.0.0.0 --port 8000
```

```bash
docker compose up --build
```

### 3. Running Automated Tests

```bash
pytest -v
```

---

## Roadmap, Operations & Frontend Handoff

* **Frontend Team Handoff (API-Only Boundary, Endpoints, CORS, Headers, Auth, Sample Payloads):** [`docs/architecture/frontend-integration-handoff.md`](docs/architecture/frontend-integration-handoff.md)
* **Deployment Preflight & Operations Runbook:** [`docs/architecture/deployment-and-operations-runbook.md`](docs/architecture/deployment-and-operations-runbook.md)
* **Owner Prerequisite & Decision Register (`PRQ-01`–`PRQ-07`):** [`docs/architecture/decision-and-prerequisite-register.md`](docs/architecture/decision-and-prerequisite-register.md)

* **Completed Compute & Platform Foundations:** Risk/Regime, Finance Statement V1, Equity Scoring & Health Benchmarking, Smart Liquidation, Portfolio Construction + 12-Layer Mutual Funds + `PROPOSAL_ONLY` Rebalance, Gold Decision Engine v1.0, OIDC/JWKS auth verifier, Tenant-isolated PostgreSQL/SQLAlchemy/Alembic persistence, Deployment Preflight CLI, and Bounded CSV/PIT ingestion adapters.
* **Gated on Owner Infrastructure / Artifacts / Sign-Off:**
  * Production IdP & database provisioning (`PRQ-01`, `PRQ-02`)
  * Live market-data & filing vendor feeds/credentials (`PRQ-03`)
  * Exported Gold LSTM `.onnx` weights + fitted `MinMaxScaler` artifacts (`PRQ-04`)
  * OMS execution rules: tax-lot FIFO/LIFO, minimum lot rounding & `T+1` settlement (`PRQ-05`)
  * Secure Financial Document Vault KMS/storage/AV/OCR decisions (`PRQ-06` — design & STRIDE threat model in [`docs/architecture/document-vault-spec.md`](docs/architecture/document-vault-spec.md))
  * Quant empirical calibration sign-off (`PRQ-07`)
