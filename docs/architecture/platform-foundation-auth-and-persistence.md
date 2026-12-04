# Platform Foundation: Provider-Neutral Auth Boundary & Persistence Architecture

This document accompanies [`src/core/security.py`](../../src/core/security.py) and [`src/core/persistence.py`](../../src/core/persistence.py), establishes provider-neutral integration contracts, and isolates the exact architectural decisions required from the product/infrastructure owner before binding an identity provider or relational database.

---

## 1. Reversible Defaults Implemented Now

1. **Auth Boundary & OIDC/JWKS Verifier ([`src/core/security.py`](../../src/core/security.py)):**
   - Defines `AuthPrincipal(subject, auth_mechanism, scopes, tenant_id, is_authenticated)`, `AuthVerifier` protocol, `OidcJwtAuthVerifier` (asymmetric `RS256`/`ES256` JWKS verification via `OIDC_ISSUER`/`OIDC_AUDIENCE`/`OIDC_JWKS_URL`), `get_current_principal`, and `require_scopes(...)`.
   - `AUTH_ENFORCEMENT_MODE` defaults to `"disabled"` in `development`/`staging` for backward compatibility, while `ENVIRONMENT="production"` fails closed unless `AUTH_ENFORCEMENT_MODE="required"`, HTTPS JWKS URL (if set), and valid asymmetric algorithms are supplied.
   - Top-level infrastructure probes (`GET /health`, `GET /ready`) remain accessible while `/api/v1/*` enforces the registered `AuthVerifier`.
2. **Tenant-Isolated PostgreSQL / SQLAlchemy 2.x / Alembic Persistence ([`src/core/persistence.py`](../../src/core/persistence.py), [`src/db/`](../../src/db/), [`alembic/`](../../alembic/)):**
   - Enforces non-empty `tenant_id` on every read and write across `input_snapshots`, `calculation_audit_runs` (with SHA-256 canonical input digest and `(tenant_id, engine_name, idempotency_key)` conflict detection), `churn_state_history`, and `portfolio_snapshots` (`SQLite` rejected when `ENVIRONMENT="production"`).
   - Provides transactional `SqlAlchemyUnitOfWork` (PostgreSQL 15/16 default; SQLite only for tests) and reversible migration `0001_initial_tenant_persistence` plus `docker-compose.yml`.

---

## 2. Authentication, Deployment & Tenant Options (Owner Decision Required)

No IdP, public-vs-private network posture, or tenant model is silently assumed. Choose one combination below before implementing concrete `AuthVerifier` adapters:

### 2.1 Authentication Mechanism Options

| Option | Fit | Pros | Consequences / Requirements |
|---|---|---|---|
| **A. Edge API Gateway + OIDC JWT (JWKS / RS256)** | Public SaaS / web + mobile clients via Next.js/BFF or API Gateway | Central IdP (Cognito/Auth0/Clerk/Keycloak); short-lived access tokens; easy scope mapping (`AuthPrincipal.scopes`) | Requires IdP tenant setup, JWKS URL, key-rotation caching, and audience/issuer validation. |
| **B. Private B2B Backend: Scoped HMAC / Service API Keys + mTLS** | WealthVault-AI deployed purely inside private VPC behind an existing advisor backend | Zero end-user token parsing in compute service; minimal latency | Upstream gateway owns end-user sessions and passes verified `subject`/`tenant_id`; lacks native end-user RBAC if exposed directly. |

### 2.2 Tenant & Deployment Model Options

| Decision | Option 1 | Option 2 | Impact on Schemas & Auth |
|---|---|---|---|
| **Deployment Boundary** | **Private VPC Compute Service** (caller service supplies payloads) | **Public Multi-User API** (end users call `/api/v1/*`) | Public exposure requires Option A auth + distributed rate limiting (Redis/API Gateway) + user-scoped ACLs. |
| **Tenant / Ownership Model** | **Single-Entity / System-Wide** (`subject_id` optional, no `tenant_id` partitioning) | **Multi-Tenant Advisor / Org** (`tenant_id` mandatory FK + Row-Level Security on all portfolio/churn tables) | Choosing multi-tenant later requires backfill or Composite Keys `(tenant_id, entity_id)` across churn & audit tables (`PRQ-02`). |

---

## 3. Evidence-Based Persistence & Audit Design (Grounded in Existing Engines)

Inspecting all implemented engines (`/financial/analyze`, `/financial/equity/score`, `/financial/health-score`, `/portfolio/analyze`, `/portfolio/mutual-funds/evaluate`, `/recommendations/gold`, `/liquidation/plan`) establishes **five core persistence domains**:

### 3.1 Target Relational Data Model (Draft — Pending `PRQ-02` Sign-Off)

1. **`input_snapshots` (Immutable Payload & Filing Provenance — `FINANCE ENGINE V1` §20.1–20.2)**
   - Columns: `snapshot_id (UUID PK)`, `tenant_id (nullable until tenant model confirmed)`, `entity_id`, `source_domain` (`financial_statement` | `equity` | `mf` | `gold` | `portfolio`), `period_end`, `available_as_of (DATE NOT NULL)`, `statement_basis`, `restatement_version`, `payload_digest_sha256 (CHAR(64) NOT NULL)`, `normalized_payload_json (JSONB)`, `created_at_utc`.
   - Constraint: Unique `(tenant_id, entity_id, source_domain, period_end, statement_basis, restatement_version)` + point-in-time index `(entity_id, available_as_of)`.
2. **`calculation_audit_runs` (`wealth_vault_app_modified` §8.1 Step 11 & `FINANCE ENGINE V1` §15)**
   - Columns: `audit_id (UUID PK)`, `request_id`, `subject_id`, `tenant_id`, `engine_name`, `engine_version`, `config_version`, `input_digest_sha256 (CHAR(64))`, `as_of_date`, `status` (`SUCCEEDED` | `REJECTED` | `OUT_OF_SCOPE` | `PARTIAL`), `outputs_json (JSONB)`, `recorded_at_utc`.
   - Append-only invariant: historical calculation runs are never overwritten so past scores can be reproduced exactly.
3. **`churn_state_history` (Equity §7.2 `14d/0.10`, MF §16.5 `30d/0.10`, Liquidation §18 `14d/7d`)**
   - Columns: `state_id (UUID PK)`, `tenant_id`, `entity_id`, `engine_name`, `decision_score (NUMERIC(8,6))`, `recommendation`, `evaluated_on (DATE NOT NULL)`, `last_sell_on (DATE NULL)`, `audit_id (FK -> calculation_audit_runs)`.
   - Index: `(tenant_id, entity_id, engine_name, evaluated_on DESC)` supporting `ChurnStateRepository.get_latest_state(..., as_of_date=T)` without future lookahead.
4. **`calibration_config_versions` (`FINANCE ENGINE V1` §17, `RegimeThresholds`, `AlphaBandPolicy`)**
   - Columns: `config_version (PK)`, `domain`, `sector_code`, `effective_from`, `effective_to`, `status` (`PROVISIONAL` | `APPROVED` | `DEPRECATED`), `parameters_json (JSONB)`, `approved_by`, `approved_at_utc`.
5. **`portfolio_snapshots` (`PortfolioValuationRequest.historical_snapshots` & Construction Rebalance)**
   - Columns: `portfolio_snapshot_id (UUID PK)`, `tenant_id`, `portfolio_id`, `snapshot_date`, `total_value_inr`, `net_external_flow_inr`, `target_weights_json (JSONB)`, `turnover`, `audit_id`.

### 3.2 Transaction Boundaries (`UnitOfWork`)
- One HTTP evaluation request (`analyze` / `score` / `plan`) executes inside a single `UnitOfWork`:
  1. Validate & compute deterministic result in pure domain functions (`src/` remains DB-free).
  2. Atomically record `input_snapshots` + `calculation_audit_runs` + updated `churn_state_history` (if run succeeded cleanly and caller requested state commit) and `commit()`.
  3. On any domain `422` or unexpected error, rollback cleanly (`InMemoryUnitOfWork` / SQLAlchemy `AsyncSession`).

### 3.3 Zero-Downtime Alembic Migration Strategy (Ready Once Postgres Is Provisioned)
1. **Bootstrap:** Add `sqlalchemy[asyncio]>=2.0`, `asyncpg` (or `psycopg[binary]`), and `alembic` under an optional/explicit dependency group after DB choice is confirmed.
2. **Baseline Revision (`0001_initial_audit_and_churn`):** Create append-only tables (`input_snapshots`, `calculation_audit_runs`, `churn_state_history`, `calibration_config_versions`, `portfolio_snapshots`).
3. **Expand-Contract Rule for Schema Evolution:**
   - *Expand:* Add nullable columns / dual-write JSON fields in revision `N`; deploy app reading old or new columns safely.
   - *Backfill:* Run idempotent batched backfill by `(entity_id, as_of_date)`.
   - *Contract:* Enforce `NOT NULL` / drop legacy columns only in revision `N+1` after 100% reader cutover.
4. **Migration Verification Gate:** Every future Alembic PR must test `alembic upgrade head`, `alembic downgrade -1`, `alembic upgrade head` against an ephemeral PostgreSQL instance in CI.

---

## 4. Concise Decision Checklist Required From Owner

To proceed from provider-neutral interfaces (`src/core/security.py`, `src/core/persistence.py`) to live Auth & PostgreSQL wiring without rework, please confirm:
1. **Auth Boundary (`PRQ-01`):** Edge Gateway / OIDC JWT (which provider/JWKS?) **OR** Private VPC internal API-key/HMAC caller?
2. **Tenant Scope (`PRQ-01`/`02`):** Single-organization compute service **OR** multi-tenant (`tenant_id` + PostgreSQL RLS)?
3. **Database Infrastructure (`PRQ-02`):** PostgreSQL 15/16 instance (`DATABASE_URL`) provisioned **OR** keep WealthVault-AI stateless with audit/state stored by upstream service?
