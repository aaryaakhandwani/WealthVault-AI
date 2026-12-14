# WealthVault-AI Owner Action & Decision Packet (`PRQ-01` – `PRQ-07`)

This packet isolates the exact **owner policy decisions**, **external provisioning/artifact dependencies**, **security implications**, and **acceptance evidence** required to take WealthVault-AI from its verified, fail-closed compute baseline to full production operation — without inventing credentials, financial datasets, weights, or legal/compliance policy.

---

## Summary Status Matrix

| ID | Domain | (a) Completed In-Repo | (b) Owner Decisions Required | (c) External Provisioning / Artifacts Needed |
|---|---|---|---|---|
| **PRQ-01** | Auth & RBAC Boundaries | `OidcJwtAuthVerifier` (`RS256`/`ES256`/`PS*`/`ES*`/`EdDSA`), `AuthPrincipal`, `require_tenant_principal`, `require_scopes`, fail-closed `Settings` & `create_app`, `preflight` checks | IdP choice (Option A Cognito/Auth0/Keycloak/Clerk vs Option B VPC gateway + short-lived JWTs), RBAC scope mapping, admin vs viewer scope names | Production IdP tenant, `OIDC_ISSUER`, `OIDC_AUDIENCE`, HTTPS `OIDC_JWKS_URL`, issued test JWTs |
| **PRQ-02** | PostgreSQL & Tenant RLS | SQLAlchemy 2.x ORM (`models.py`), `SqlAlchemyUnitOfWork`, Alembic `0001`–`0002`, connection/statement timeouts, live Postgres 16 CI + schema parity tests | PostgreSQL RLS policy confirmation (multi-tenant `current_setting('app.tenant_id', true)` policies vs gateway-partitioned service), backup/PITR retention SLA | Managed PostgreSQL 15/16 instance (`DATABASE_URL`), rotated DB credentials, network/TLS certs |
| **PRQ-03** | Market, Macro & Filing Feeds | `MarketDataProvider` & `FundamentalFilingProvider` protocols (`ingestion_contracts.py`), bounded `CsvMarketDataProvider` & `CsvFundamentalFilingProvider` (`csv_ingestion.py`), `persist_filing_batch` atomic replay | Approved data vendors vs batch audited CSV operating model, corporate-action & restatement SLA, symbol canonicalization conventions | Exchange/vendor licenses (NSE/BSE/AMFI/macro), API keys, scheduled ingestion workers |
| **PRQ-04** | Gold LSTM ONNX Inference | `GoldDecisionEngine` (`gold.py`), `GoldScalerArtifact` & `GoldModelArtifactManifest` (`artifacts.py` enforcing 19 features / 60 seq / 30d horizon, path-jail, SHA-256 checksum, `onnxruntime` gate), `preflight` runtime check | Inference architecture (in-process `onnxruntime` vs dedicated ML service), retraining & drift governance SLA | `Gold_data.csv`, exported `.onnx` model binary + SHA-256 digest, fitted `MinMaxScaler` JSON/NPZ (`data_min`, `data_max`), `onnxruntime` package |
| **PRQ-05** | OMS Execution Orders | `PROPOSAL_ONLY` rebalance engine (`rebalance.py`), `OmsExecutionPolicyConfig` zero-default Pydantic contract (`oms_policy.py`) | Sign off explicit values for every field of `OmsExecutionPolicyConfig` (`owner_policy_ref`), or delegate order execution strictly downstream | Broker OMS API integration & settlement reconciliation feeds (if OMS generation stays in-service) |
| **PRQ-06** | Secure Document Vault | Spec & STRIDE threat model (`document-vault-spec.md`), `VaultSignOffConfig` zero-default gate, terminal lifecycle machine (`legal_hold`), AEAD AAD builder, RFC 5987 header hygiene (`vault_contracts.py`) | Security sign-off (`threat_model_signed_off=True`, `threat_model_signoff_ref`), storage backend, KMS provider, AV scanner, retention & DPDP erasure SLAs, OCR scope | Cloud object bucket (SSE-KMS, public access blocked), KMS CMK/IAM policies, isolated ClamAV/scanner worker |
| **PRQ-07** | Quantitative Calibration | Explicit caller `RegimeThresholds` (no silent defaults), provisional `AlphaBandPolicy` & `calibration-diagnostics` warnings, finance benchmark/factor weights | Empirical threshold sign-off by Quant/Investment Committee (rebalance thresholds, regime bands, liquidation `AlphaBandPolicy`) | Proprietary historical India equity/MF/portfolio backtest datasets & walk-forward evaluation reports |

---

## Detailed Owner Packets

### `PRQ-01`: Authentication, IdP Binding & RBAC Scope Policy

* **Safe Interim Behavior & Preflight:**
  * `ENVIRONMENT="production"` rejects `AUTH_ENFORCEMENT_MODE="disabled"`, symmetric/none JWT algorithms (`HS256`/`none`), and non-HTTPS `OIDC_JWKS_URL`.
  * `create_app()` fails closed when no custom `AuthVerifier` is supplied and OIDC settings are partial (`OIDC_ISSUER`, `OIDC_AUDIENCE`, `OIDC_JWKS_URL` incomplete).
  * `python -m src.core.preflight --json` validates auth posture and OIDC completeness without connecting to untrusted URLs.
* **Owner Decisions & Required Config Fields:**
  1. Supply verified HTTPS endpoints: `OIDC_ISSUER`, `OIDC_AUDIENCE`, `OIDC_JWKS_URL`.
  2. Confirm JWT claim names (`OIDC_TENANT_CLAIM`, default `"tenant_id"`; `OIDC_SCOPE_CLAIM`, default `"scope"`), signing algorithms (`OIDC_ALGORITHMS`, default `["RS256", "ES256"]`), and `OIDC_CLOCK_SKEW_LEEWAY_SECONDS` (`0..300`, default `30`).
  3. Confirm endpoint-level RBAC scope strings before attaching `require_scopes(...)` across read vs write routes (e.g., `portfolio:read`, `portfolio:write`, `audit:read`).
* **Security Implications:** Changing claim names or scopes without matching IdP token templates locks out valid callers or admits cross-tenant tokens if the IdP omits `tenant_id`.
* **Acceptance Evidence:** Signed staging JWT issued by the real IdP verified via `OidcJwtAuthVerifier` and passing `python -m src.core.preflight` (`oidc_configuration: PASS`) plus 401/403 negative test verification.

---

### `PRQ-02`: Managed PostgreSQL 15/16 & Row-Level Security (`RLS`)

* **Safe Interim Behavior & Preflight:**
  * Application-layer tenant filtering (`tenant_id` mandatory on all repository reads/writes), Alembic migrations `0001`–`0002`, SQLite rejected in `production`, and bounded pool/statement timeouts verified in CI against `postgres:16-alpine`.
  * When `DATABASE_URL` is unset, database-backed audit/snapshot endpoints fail safely with `503`.
* **Owner Decisions & Provisioning:**
  1. Provision managed PostgreSQL 15/16 (`DATABASE_URL=postgresql+psycopg://...` injected via secrets manager; TLS `sslmode=require` / `verify-full` recommended).
  2. Size `DATABASE_POOL_SIZE` + `DATABASE_MAX_OVERFLOW` against total API worker count and PostgreSQL `max_connections`.
  3. Decide whether to add database-level PostgreSQL `RLS` policies (`ALTER TABLE ... ENABLE ROW LEVEL SECURITY` scoped by `current_setting('app.tenant_id', true)`) in Alembic revision `0003` (requires database role separation so app role is non-superuser / non-`BYPASSRLS`).
  4. Define backup retention / PITR window and DB credential rotation cadence.
* **Security Implications:** Without RLS and a non-owner application DB role, compromised raw SQL or misconfigured direct DB clients bypass application `WHERE tenant_id = ...` predicates.
* **Acceptance Evidence:** `alembic upgrade head` against managed PostgreSQL, `python -m src.core.preflight --json` returning `database_connectivity: PASS` and `alembic_migration_head: PASS`, and (if RLS approved) cross-tenant SQL role isolation tests.

---

### `PRQ-03`: Market-Data, Macro & Filing Feeds

* **Safe Interim Behavior:** Audited CSV/manual providers (`CsvMarketDataProvider`, `CsvFundamentalFilingProvider`, `persist_filing_batch`) enforce bounded bytes/rows/columns, truncated-row rejection, SHA-256 digests, corporate-action split invariance, PIT `available_as_of <= as_of_date`, and atomic UoW rollback without fabricating missing data.
* **Owner Decisions & Dependencies:**
  1. Select **Option A** (batch audited CSV drops) or **Option B** (licensed vendor adapters implementing `MarketDataProvider` / `FundamentalFilingProvider`).
  2. Supply vendor API contracts, credentials, and retry/rate-limit SLAs if Option B is chosen.
* **Security & Correctness Implications:** Unverified or lookahead vendor payloads corrupt quantitative scoring and equity/MF backtests.
* **Acceptance Evidence:** Reproducible vendor contract fixtures passing PIT restatement, duplicate/replay, and corporate-action market-cap invariance tests.

---

### `PRQ-04`: Gold LSTM ONNX Weights, Scaler & Runtime

* **Safe Interim Behavior & Preflight:** `GoldModelArtifactManifest` & `verify_gold_artifact_bundle` (`src/recommendations/artifacts.py`) fail closed (`ArtifactNotAvailableError` / `ArtifactValidationError`) whenever `.onnx` weights or `onnxruntime` are missing. `python -m src.core.preflight --json` reports `WARN` (`gold_onnx_runtime`) while gated; `/api/v1/recommendations/gold` uses explicit caller-supplied Block 1 & Block 5 inputs without fabricating forecasts.
* **Owner Dependencies Required:**
  1. Historical dataset (`Gold_data.csv`), exported `.onnx` model binary (`feature_count=19`, `sequence_length=60`, `forecast_horizon_days=30`), exact SHA-256 digest (`onnx_sha256`), and fitted `GoldScalerArtifact` (`feature_names`, `data_min`, `data_max`, `scaler_sha256`).
  2. Runtime approval to add `onnxruntime` to production image dependencies (`requirements.txt`).
* **Acceptance Evidence:** Validated `GoldModelArtifactManifest` passing `verify_gold_artifact_bundle(..., require_onnxruntime=True)` and parity test comparing `.onnx` output against the notebook baseline.

---

### `PRQ-05`: OMS Execution Order Generation

* **Safe Interim Behavior:** `/api/v1/portfolio/rebalance-proposal` operates strictly in `PROPOSAL_ONLY` mode, emitting deterministic weight/notional deltas + SHA-256 proposal digest while rejecting execution assumptions. `OmsExecutionPolicyConfig` (`src/portfolio/oms_policy.py`) rejects instantiation with zero defaults.
* **Owner Decisions Required (all fields of `OmsExecutionPolicyConfig`):**
  * `tax_lot_method`: `FIFO | LIFO | SPECIFIC_ID | HIFO`
  * `lot_rounding_mode`: `FLOOR | TRUNCATE_TO_STEP | FAIL_BELOW_MIN`
  * `cash_settlement_cycle`: `T0 | T1 | T2`
  * `net_buy_sell_cash_recycling`: `bool`
  * `require_settled_cash_for_buys`: `bool`
  * `min_trade_notional`: `> 0`
  * `asset_type_rules`: per-`AssetType` `ExchangeAssetExecutionRule(min_order_units, step_size_units, settlement_cycle, allow_fractional_units)`
  * `owner_policy_ref`: audit reference string (e.g., `"COMPLIANCE-OMS-2026-01"`)
* **Security & Regulatory Implications:** Incorrect tax-lot ordering or unapproved unsettled-cash recycling causes realized capital-gains misreporting and broker short-sale/settlement rejections.
* **Acceptance Evidence:** Signed `OmsExecutionPolicyConfig` JSON checked into governance config plus deterministic unit/rounding/settlement test fixtures.

---

### `PRQ-06`: Secure Financial Document Vault

* **Safe Interim Behavior:** Pure lifecycle, AEAD AAD, and header-hygiene contracts ship in `src/core/vault_contracts.py` with **zero upload routes** and **zero local disk writes**. `require_vault_signoff(None)` fails closed (`VaultNotApprovedError`).
* **Owner Decisions Required (all fields of `VaultSignOffConfig`):**
  * `threat_model_signed_off`: `True` + `threat_model_signoff_ref`
  * `object_storage_backend`: `AWS_S3 | GCP_CLOUD_STORAGE | AZURE_BLOB | MINIO_S3`
  * `kms_provider`: `AWS_KMS | GCP_KMS | AZURE_KEY_VAULT | HASHICORP_VAULT_TRANSIT`
  * `dedicated_tenant_cmk_for_tier3`: `bool`
  * `malware_scanner`: `CLAMAV_ISOLATED_WORKER | CLOUD_MANAGED_AV`
  * `max_upload_bytes` (`<= 26_214_400`), `presigned_url_ttl_seconds` (`<= 300`), `tier3_download_ttl_seconds` (`<= presigned_url_ttl_seconds` & `<= 60`), `default_retention_days`, `ocr_enabled`
* **Acceptance Evidence:** Signed [`document-vault-spec.md`](./document-vault-spec.md) review, provisioned encrypted bucket + KMS CMK IAM policy, and end-to-end quarantine AV scan tests before adding any FastAPI upload routes.

---

### `PRQ-07`: Empirical Quantitative Threshold Calibration

* **Safe Interim Behavior:** Risk regime (`POST /api/v1/risk/regime`) requires explicit caller `RegimeThresholds` with zero fabricated defaults; `GET /api/v1/liquidation/calibration-diagnostics` surfaces reachability warnings explicitly for provisional `AlphaBandPolicy`.
* **Owner Dependencies Required:** Proprietary historical backtest dataset and Quant/IC sign-off approving versioned threshold tables per regime/sector before promoting any `PROVISIONAL` parameter set to `APPROVED`.
* **Acceptance Evidence:** Reproducible walk-forward calibration notebook/report linked to immutable `config_version` identifiers.
