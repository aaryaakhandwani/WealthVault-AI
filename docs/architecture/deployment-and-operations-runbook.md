# WealthVault-AI Production Deployment & Operations Runbook

This runbook documents how to configure, validate, migrate, launch, monitor, and roll back **WealthVault-AI** using the built-in FastAPI, PostgreSQL/Alembic, and OIDC/JWKS controls.

---

## 1. Environment Configuration Matrix (`.env.example`)

| Variable | Development Default | Production Requirement | Notes |
|---|---|---|---|
| `ENVIRONMENT` | `development` | `production` | Activates fail-closed security validations in [`src/core/config.py`](../../src/core/config.py) |
| `DEBUG` | `false` | `false` (**enforced**) | Startup fails if `DEBUG=true` in production |
| `AUTH_ENFORCEMENT_MODE` | `disabled` | `required` (**enforced**) | Startup fails if omitted or `disabled` in production |
| `OIDC_ISSUER` / `OIDC_AUDIENCE` | unset | Required (`PRQ-01`) | Matched strictly against JWT `iss` and `aud` claims |
| `OIDC_JWKS_URL` | unset | HTTPS URL (**enforced**) | Plain `http://` rejected in production |
| `OIDC_ALGORITHMS` | `["RS256","ES256"]` | Asymmetric only | `HS256` / `none` rejected cleanly |
| `OIDC_CLOCK_SKEW_LEEWAY_SECONDS` | `30` | `0..300` | JWT `exp`/`nbf` skew tolerance in seconds |
| `ALLOWED_ORIGINS` | localhost URLs | Explicit origins (`no '*'`) | Wildcard `*` rejected in production |
| `TRUSTED_HOSTS` | `[]` | Explicit hostnames (`no '*'`) | Protects against Host header injection |
| `EXPOSE_API_DOCS_IN_PRODUCTION` | `false` | `false` (recommended) | Hides `/docs`, `/redoc`, `/openapi.json` |
| `DATABASE_URL` | unset (stateless) | `postgresql+psycopg://...` (`PRQ-02`) | `sqlite` URLs rejected in production |
| `DATABASE_POOL_SIZE` / `DATABASE_MAX_OVERFLOW` | `5` / `10` | Sized per worker replicas | Adjust so `workers * (pool_size + max_overflow) < pg max_connections` |
| `DATABASE_POOL_RECYCLE_SECONDS` / `DATABASE_POOL_TIMEOUT_SECONDS` | `1800` / `30` | `60..86400` / `1..300` | Recycles idle PG connections (`pool_pre_ping=True`) and bounds pool checkout wait |
| `DATABASE_CONNECT_TIMEOUT_SECONDS` / `DATABASE_STATEMENT_TIMEOUT_MS` | `10` / `30000` | `1..120` / `>0` recommended | Applied cleanly to `psycopg`/`psycopg2` (SQLite unaffected; `0` disables `statement_timeout`) |
| `LOG_FORMAT` / `LOG_LEVEL` | `text` / `INFO` | `json` (recommended for aggregators) / `INFO` | Allowlisted non-PII correlation metadata only (`request_id`, `tenant_id`, `audit_id`) |

---

## 2. Fail-Fast Preflight Validation (Pre-Deploy Gate)

Before starting or rolling out API workers, execute the read-only preflight check:

```bash
python -m src.core.preflight --json
```

What preflight checks verify without mutating state:
1. Settings schema validation (`ENVIRONMENT=production`, no `DEBUG=true`, no `*` CORS/TrustedHost, HTTPS JWKS URL, no SQLite).
2. OIDC completeness (`OIDC_ISSUER`, `OIDC_AUDIENCE`, `OIDC_JWKS_URL` all set when auth enforcement is enabled or partial OIDC config exists).
3. Database connectivity (`SELECT 1`) and **Alembic migration parity** (`alembic_version` matches `ScriptDirectory.get_heads()`).

Exit code `1` halts deployment immediately before traffic hits misconfigured containers.

---

## 3. Database Migration & Rollback Procedures (`Alembic`)

### Forward Upgrade (Pre-Deploy Migration Step)
```bash
alembic upgrade head
```
* Runs `0001_initial_tenant_persistence` (`input_snapshots`, `calculation_audit_runs`, `churn_state_history`, `portfolio_snapshots`) followed by `0002_domain_check_constraints` (`ck_input_snapshots_pit_order`, `ck_input_snapshots_restatement_nonneg`, `ck_portfolio_snapshots_total_nonneg`).
* Both migrations are designed to run identically on **PostgreSQL 15/16** and SQLite (tests).

### Safe Emergency Rollback
1. Verify application workers compatible with the target schema are stopped or drained.
2. Step back one revision (`0002 -> 0001`) without dropping data tables:
   ```bash
   alembic downgrade 0001_initial_tenant_persistence
   ```
3. Full schema teardown (staging/test reset only):
   ```bash
   alembic downgrade base
   ```

---

## 4. Health Probes, Observability & Audit Correlation

* **Liveness Probe:** `GET /health` (unauthenticated, returns `200 ok` immediately while process event loop responds).
* **Readiness Probe:** `GET /ready` (unauthenticated, checks registered routes and executes `SELECT 1` via AnyIO threadpool when `DATABASE_URL` is configured; returns `503 {"status": "degraded", "database": "unavailable"}` if DB is unreachable).
* **Request & Audit Tracing Headers:**
  * Every response propagates sanitized `X-Request-ID` (generated UUIDv4 if caller omits or fails regex `^[A-Za-z0-9._-]{1,64}$`).
  * Quantitative `POST /api/v1/*` endpoints return `X-Audit-ID` when persistence is active, queryable within the caller's tenant via `GET /api/v1/audit/runs/{audit_id}`.
  * Supplying `Idempotency-Key` guarantees deterministic replay (`200`) on identical payloads and `409 Conflict` if reused with a modified payload.

---

## 5. Docker Compose Local Stack

```bash
docker compose up --build
```
The stack (`docker-compose.yml`) starts `postgres:16-alpine` (`db`), runs `alembic upgrade head` via `migrate`, and boots `api` (`uvicorn src.main:app --host 0.0.0.0 --port 8000 --no-server-header`) once DB health and migrations succeed.
