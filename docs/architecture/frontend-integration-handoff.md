# WealthVault-AI Backend — Frontend Integration Handoff

This repository is **strictly backend / REST API only**. The frontend is built separately and consumes WealthVault-AI over HTTP/JSON using the OpenAPI 3.x contract exposed at `GET /openapi.json` (in non-production or when `EXPOSE_API_DOCS_IN_PRODUCTION=true`).

---

## 1. Local Development Setup & TypeScript Schema Export

### Option A — Local Python API (Stateless Compute Mode)
```bash
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# Linux / macOS:      source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
uvicorn src.main:app --reload --host 0.0.0.0 --port 8000
```
* **Swagger UI:** `http://127.0.0.1:8000/docs`
* **ReDoc:** `http://127.0.0.1:8000/redoc`
* **OpenAPI Schema (for `openapi-typescript` / `orval`):** `http://127.0.0.1:8000/openapi.json`
* **Health / Readiness:** `GET http://127.0.0.1:8000/health` and `GET http://127.0.0.1:8000/ready`
  > **Note:** Without `DATABASE_URL`, calculation endpoints compute deterministically (`200 OK`) without emitting `X-Audit-ID`, while persistence endpoints (`/api/v1/audit/*`, `/api/v1/portfolio/snapshots`, `/api/v1/portfolio/{id}/snapshots`) fail closed with `503`.

### Option B — Full Stack with PostgreSQL 16 + Alembic Migrations
```bash
docker compose up --build
```
Starts `db` (`postgres:16-alpine` on `:5432`), runs `alembic upgrade head` via `migrate`, and exposes `api` on `:8000` with `DATABASE_URL` connected so audit logs, idempotency checks, PIT input snapshots, churn states, and portfolio snapshots persist.

---

## 2. Authentication, Tenant Isolation, CORS & Headers

| Concern | Exact Runtime Behavior (`src/main.py`, `src/core/security.py`, `src/core/audit_runtime.py`) |
|---|---|
| **Auth Enforcement (`AUTH_ENFORCEMENT_MODE`)** | `disabled` in local dev by default; **mandatory `required` in `ENVIRONMENT="production"`**. When `required`, send `Authorization: Bearer <OIDC_JWT>`. |
| **Token & Claims (`OidcJwtAuthVerifier`)** | Asymmetric JWKS verification (`RS256`–`EdDSA`). Requires `sub` claim, valid `iss`/`aud`/`exp`, and non-empty `tenant_id` (`OIDC_TENANT_CLAIM`, default `"tenant_id"`) for all DB-persisted/tenant-scoped endpoints (`403` if missing). |
| **Recommended Frontend Pattern** | **Next.js / BFF proxy** (or OIDC PKCE client) per [`platform-foundation-auth-and-persistence.md`](./platform-foundation-auth-and-persistence.md) so browser tokens stay tightly scoped and `tenant_id` comes strictly from verified JWT claims (never user-supplied body params). |
| **CORS (`ALLOWED_ORIGINS`)** | Defaults include `http://localhost:3000`, `http://localhost:8000`, `http://127.0.0.1:8000`. Allowed methods: `GET`, `POST`, `OPTIONS`. Allowed request headers: `Content-Type`, `Authorization`, `X-Request-ID`, `Idempotency-Key`. Exposed response headers: `X-Request-ID`, `X-Audit-ID`. |
| **Correlation (`X-Request-ID`)** | Optional `^[A-Za-z0-9._-]{1,64}$` request header; server generates a UUIDv4 if omitted/invalid and echoes `X-Request-ID` on every response (including `4xx`/`5xx`). |
| **Idempotency (`Idempotency-Key` -> `X-Audit-ID`)** | Optional `1..128` char header on audited `POST` calculations (when `DATABASE_URL` is configured). Scoped by `(tenant_id, engine_name)`. Identical replay returns `200` + matching `X-Audit-ID`; same key with altered body returns `409 Conflict`. On `/portfolio/rebalance-proposal`, header mismatches with body `idempotency_key` return `422`. |
| **Security & Payload Guards** | `MAX_REQUEST_BODY_BYTES` defaults to `10 MiB` (`413` on oversize). All `/api/v1/*` responses carry `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`. |

### Standard Error Matrix
| Status | Payload Shape | Trigger |
|---|---|---|
| `400` | `{"detail": "...", "request_id": "..."}` or FastAPI `{"detail": "..."}` | Untrusted `Host` header (`TRUSTED_HOSTS`) or invalid `Content-Length`. |
| `401` | `{"detail": "..."}` + `WWW-Authenticate: Bearer` | Missing, expired, or invalid Bearer JWT when `AUTH_ENFORCEMENT_MODE="required"`. |
| `403` | `{"detail": "..."}` | Valid JWT missing required `tenant_id` or privilege scope. |
| `404` | `{"detail": "..."}` | Cross-tenant or nonexistent `audit_id` / snapshot lookup (or `/docs` in production). |
| `409` | `{"detail": "..."}` | `Idempotency-Key` reused with a different payload digest, or duplicate PIT restatement sequence. |
| `413` | `{"detail": "...", "request_id": "..."}` | Streaming/declared request body exceeds `MAX_REQUEST_BODY_BYTES`. |
| `422` | Standard FastAPI validation error (`detail`) or `{"detail": "..."}` | Unknown fields (`extra="forbid"`), booleans/NaN/Inf in numeric fields, or domain constraint failure. |
| `500` | `{"detail": "Internal server error.", "request_id": "..."}` | Unhandled server exception (details redacted from response). |
| `503` | `{"detail": "..."}` (or `ReadinessResponse` on `/ready`) | Configured PostgreSQL unreachable or missing/unreachable OIDC JWKS provider. |

---

## 3. Complete Endpoint Inventory (24 Routes)

> Top-level `/health` and `/ready` are always unauthenticated for infrastructure probes. All `/api/v1/*` routes depend on `get_current_principal` (and DB-persisted routes enforce `require_tenant_principal`).

| Tag | Method & Path | Status | Key Schemas (Request -> Response) | Notes |
|---|---|---|---|---|
| **System** | `GET /health` | `200` | — -> `HealthResponse` | Unauthenticated process liveness (`status: "ok"`, `environment`, `version`). |
| **System** | `GET /api/v1/health` | `200`, `401`, `403`, `503` | — -> `HealthResponse` | Versioned health check subject to `get_current_principal`. |
| **System** | `GET /ready` | `200`, `503` | — -> `ReadinessResponse` | Unauthenticated DB readiness probe (`database: "ok" \| "not_configured" \| "unavailable"`). |
| **System** | `GET /api/v1/ready` | `200`, `401`, `403`, `503` | — -> `ReadinessResponse` | Versioned DB readiness check subject to `get_current_principal`. |
| **Audit** | `GET /api/v1/audit/runs/{audit_id}` | `200`, `401`, `403`, `404`, `503` | Path `audit_id` -> `AuditRunResponse` | Strictly filtered by caller `tenant_id`. Requires DB. |
| **Audit** | `GET /api/v1/audit/runs` | `200`, `401`, `403`, `422`, `503` | Query `input_digest_sha256` (64 hex), `limit` (`1..500`), `offset` (`0..100000`) -> `list[AuditRunResponse]` | Deterministic paginated lookup of prior runs by canonical input digest. Requires DB. |
| **Audit** | `POST /api/v1/audit/input-snapshots` | `201`, `401`, `403`, `409`, `422`, `503` | `InputSnapshotCreateRequest` -> `InputSnapshotResponse` | Immutable PIT restatement snapshot (`available_as_of >= period_end`). |
| **Audit** | `GET /api/v1/audit/input-snapshots/resolve` | `200`, `401`, `403`, `404`, `422`, `503` | Queries `entity_id`, `source_domain`, `period_end`, `statement_basis`, `as_of_date` -> `InputSnapshotResponse` | Resolves latest restatement with `available_as_of <= as_of_date`. |
| **Audit** | `POST /api/v1/audit/churn-states` | `201`, `401`, `403`, `422`, `503` | `ChurnStateCreateRequest` -> `ChurnStateResponse` | Persist evaluation churn state (`last_sell_on <= evaluated_on`). |
| **Audit** | `GET /api/v1/audit/churn-states/latest` | `200`, `401`, `403`, `404`, `422`, `503` | Queries `entity_id`, `engine_name`, optional `as_of_date` -> `ChurnStateResponse` | Latest PIT churn snapshot within tenant. |
| **Financial** | `POST /api/v1/financial/analyze` | `200`, `401`–`503` | `FinancialAnalysisRequest` -> `FinancialAnalysisResponse` | INR Crore normalization, ratios, bank/insurer `OUT_OF_SCOPE_V1` gating. Emits `X-Audit-ID`. |
| **Financial** | `POST /api/v1/financial/equity/score` | `200`, `401`–`503` | `EquityScoringRequest` -> `EquityScoringResponse` | PIT multi-factor equity ranking, macro weighting, churn control. Emits `X-Audit-ID`. |
| **Financial** | `POST /api/v1/financial/health-score` | `200`, `401`–`503` | `CompanyHealthAssessmentRequest` -> `CompanyHealthAssessmentResponse` | 0–100 health score, peer benchmarks, beta, risk rules, TTM, ML features. Emits `X-Audit-ID`. |
| **Smart Liquidation** | `POST /api/v1/liquidation/plan` | `200`, `401`–`503` | `LiquidationRequest` -> `LiquidationPlan` | Ranked liquidation plan (max 10,000 assets; requires `Z` UTC timestamps, non-negative `[0,1]` `max_drawdown`). Emits `X-Audit-ID`. |
| **Smart Liquidation** | `GET /api/v1/liquidation/calibration-diagnostics` | `200`, `401`, `403`, `422`, `503` | Queries `market_state`, `urgency_days` -> `CalibrationDiagnosticsResponse` | Inspect Phase 2 alpha-band reachability & warnings. |
| **Portfolio** | `POST /api/v1/portfolio/analyze` | `200`, `401`–`503` | `PortfolioValuationRequest` -> `PortfolioAnalysisResponse` | Holdings valuation, allocation breakdown, diversification, construction sizing. Emits `X-Audit-ID`. |
| **Portfolio** | `POST /api/v1/portfolio/mutual-funds/evaluate` | `200`, `401`–`503` | `MutualFundEvaluationRequest` -> `MutualFundEvaluationResponse` | 12-layer Mutual Fund engine (`DecisionScoreMF`), suitability, churn. Emits `X-Audit-ID`. |
| **Portfolio** | `POST /api/v1/portfolio/rebalance-proposal` | `200`, `401`–`503` | `RebalanceProposalRequest` -> `RebalanceProposalResponse` | **Strictly `execution_mode: "PROPOSAL_ONLY"`** (`PRQ-05`). Emits `X-Audit-ID`. |
| **Portfolio** | `POST /api/v1/portfolio/snapshots` | `201`, `401`, `403`, `409`, `422`, `503` | `PersistedPortfolioSnapshotCreate` -> `PersistedPortfolioSnapshotResponse` | Saves chronological valuation & target snapshot inside caller tenant. |
| **Portfolio** | `GET /api/v1/portfolio/{portfolio_id}/snapshots` | `200`, `401`, `403`, `422`, `503` | Path `portfolio_id`, query `limit` (`1..500`), `offset` (`0..100000`) -> `list[PersistedPortfolioSnapshotResponse]` | Lists paginated chronological snapshots inside caller tenant (`[]` if none). |
| **Recommendations** | `POST /api/v1/recommendations/gold` | `200`, `401`–`503` | `GoldDecisionRequest` -> `GoldDecisionResponse` | Scores caller-supplied Blocks 1–5 (`PRQ-04`: missing block sets `decision_score: null`). Emits `X-Audit-ID`. |
| **Risk** | `POST /api/v1/risk/metrics` | `200`, `401`–`503` | `RiskMetricsRequest` -> `RiskMetricsResponse` | Volatility, Sharpe/Sortino, drawdown, recovery, historical VaR/CVaR. Emits `X-Audit-ID`. |
| **Risk** | `POST /api/v1/risk/regime` | `200`, `401`–`503` | `RiskRegimeRequest` -> `RiskRegimeResponse` | 4-state equity regime (**requires explicit `thresholds`**; `PRQ-07`). Emits `X-Audit-ID`. |
| **Risk** | `POST /api/v1/risk/stress` | `200`, `401`–`503` | `RiskStressRequest` -> `RiskStressResponse` | Shock scenarios & historical crash window evaluation. Emits `X-Audit-ID`. |

---

## 4. Verified Sample Request & Response Payloads

> For every schema's complete typed TypeScript definitions, generate types directly from `GET /openapi.json` (`npx openapi-typescript http://127.0.0.1:8000/openapi.json -o src/types/api.d.ts`).

### A. Quantitative Risk Metrics (`POST /api/v1/risk/metrics`)
**Request:**
```json
{
  "subject_id": "NIFTY50",
  "prices": [100.0, 110.0, 99.0, 105.0, 112.0, 108.0, 115.0],
  "confidence_level": 0.95
}
```
**Key Response Fields (`200 OK` + `X-Request-ID`, plus `X-Audit-ID` when DB active):**
`observation_count`, `return_count`, `annualized_volatility`, `max_drawdown`, `average_recovery_days`, `sharpe_ratio` (may be `null` on zero-variance series), `sortino_ratio`, `historical_var.var_loss`, `volatility_clustering`, `notes`.

### B. Proposal-Only Rebalance (`POST /api/v1/portfolio/rebalance-proposal`)
**Request:**
```json
{
  "portfolio": {
    "portfolio_id": "PORT_AUDIT",
    "valuation_date": "2026-05-01",
    "holdings": [
      { "holding_id": "EQ_1", "asset_type": "stock", "asset_class": "equity", "market_value": 60000.0 },
      { "holding_id": "CASH_1", "asset_type": "cash", "asset_class": "cash", "market_value": 40000.0 }
    ]
  },
  "target_weights": { "EQ_1": 0.70, "CASH_1": 0.30 }
}
```
**Key Response Fields:** `execution_mode: "PROPOSAL_ONLY"`, `feasible`, `proposal_status`, `proposal_digest_sha256`, `turnover`, `holdings` (array of `HoldingRebalanceDelta` items with action/delta/notional details), and explicit `omitted_execution_rules` noting tax-lot/rounding/settlement exclusions.

### C. Gold Decision Engine (`POST /api/v1/recommendations/gold`)
**Request:**
```json
{
  "asset_symbol": "GLD",
  "evaluation_date": "2026-05-01",
  "forward": { "expected_change_pct": 8.0, "current_price": 220.0 },
  "risk": {
    "volatility_score": 0.20,
    "max_drawdown_1y": 0.08,
    "gold_daily_returns_3y": [0.001, 0.001, 0.001, 0.001, 0.001, 0.001, 0.001, 0.001, 0.001, 0.001, 0.001, 0.001, 0.001, 0.001, 0.001, 0.001, 0.001, 0.001, 0.001, 0.001],
    "tail_corr_gold_equity": -0.3
  },
  "technical": { "trend": "Uptrend", "rsi_signal": "Oversold", "macd_signal": "Bullish" },
  "macro": { "real_rate_regime": "NEGATIVE", "risk_regime": "RISK_OFF" },
  "model_quality": { "mape": 4.0, "error_series": [-0.5, 0.2, 0.3], "coverage_years": 9.0, "regime_match_score": 0.85 }
}
```
> **Important UI Rule (`PRQ-04`):** `risk.gold_daily_returns_3y` requires at least `20` observations (fewer yields `overall_status: "NOT_INTERPRETABLE"`, `20–251` yields `"LOW_CONFIDENCE"`, `>= 252` yields `"VALID"`), and omitting any required block (e.g., `macro` or `forward`) returns `200 OK` with `overall_status: "MISSING_INPUT"`, `decision_score: null`, and `recommendation: null` — UIs must render an explicit incomplete-input state rather than substituting `0`.

### D. Financial Statement Analysis (`POST /api/v1/financial/analyze`)
**Request:**
```json
{
  "company_id": "TCS",
  "sector_type": "NON_FINANCIAL",
  "current_metadata": {
    "period_start": "2025-04-01",
    "period_end": "2026-03-31",
    "period_type": "ANNUAL",
    "statement_basis": "CONSOLIDATED",
    "currency": "INR",
    "unit_scale": "CRORES",
    "source_type": "ANNUAL_REPORT",
    "source_reference": "TCS-AR-2026"
  },
  "income_statement": {
    "revenue_from_operations": 250000.0,
    "total_operating_revenue": 250000.0,
    "ebit": 60000.0,
    "depreciation_amortisation": 5000.0,
    "finance_costs": 800.0,
    "profit_after_tax": 45000.0,
    "profit_attributable_to_parent": 44800.0
  },
  "balance_sheet": {
    "total_assets": 150000.0,
    "total_equity_and_liabilities": 150000.0,
    "current_assets": 110000.0,
    "inventory": 0.0,
    "cash_and_cash_equivalents": 40000.0,
    "current_liabilities": 45000.0,
    "total_borrowings_reported": 8000.0,
    "total_equity": 95000.0,
    "equity_attributable_to_parent": 94500.0
  }
}
```
> Banks/NBFCs (`"sector_type": "BANK"`, etc.) intentionally return `200 OK` with `scope_status: "OUT_OF_SCOPE_V1"`.

---

## 5. Known Unavailable / Owner-Blocked Capabilities (`PRQ-01` – `PRQ-07`)

Frontend teams **must not build screens assuming these exist in the current backend**:

1. **Auth / User Accounts (`PRQ-01`):** No `/auth/login`, `/auth/refresh`, or user signup routes exist. Production auth expects external OIDC IdP Bearer tokens.
2. **Live Market / MF Price Feeds (`PRQ-03`):** There is no ticker search, live quote, NAV lookup, or FX feed endpoint. Callers pass statement/price/holding inputs (or batch CSVs via backend adapters) into calculation routes.
3. **Gold ML Inference (`PRQ-04`):** Trained `.onnx` weights, fitted `MinMaxScaler` params, and `onnxruntime` are absent; `src/recommendations/artifacts.py` fails closed. Clients must supply Block 1 (`forward`) and Block 5 (`model_quality`) inputs explicitly.
4. **Order Execution / Broker Integration (`PRQ-05`):** Rebalance outputs are **strictly `PROPOSAL_ONLY`**. There are no buy/sell order placement endpoints or tax-lot/settlement rules (`src/portfolio/oms_policy.py` is zero-default gated).
5. **Document Upload / Vault / OCR (`PRQ-06`):** **Zero document upload, S3 pre-signed URL, or OCR routes exist** (`src/core/vault_contracts.py` is purely a gated contract awaiting KMS/storage/threat-model sign-off).
6. **Empirical Calibration (`PRQ-07`):** `POST /api/v1/risk/regime` rejects requests lacking explicit `thresholds` (`422`), and responses surface calibration notices/warnings directly (`calibration_notice` / `calibration_warnings`) that the frontend should display verbatim.
