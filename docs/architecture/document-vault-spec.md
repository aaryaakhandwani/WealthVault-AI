# Secure Financial Document Vault — Architecture Specification & STRIDE Threat Model (`PRQ-06`)

> **Status: Specification Only (Implementation Intentionally Gated on Owner Prerequisites)**  
> Per WealthVault-AI engineering guardrails, **no vault storage, file-upload, or OCR endpoints are implemented** until the product/infrastructure owner confirms KMS provider, object storage backend, malware scanning infrastructure, retention policy, and PII/OCR boundaries (`PRQ-06`). Shipping ad-hoc local disk uploads or unauthenticated blob URLs would create irreversible confidentiality and tenant-isolation risks.

---

## 1. Scope & Objectives

The Secure Financial Document Vault will store and verify customer-uploaded financial evidence — tax statements, bank/demat holdings statements, CAS PDFs, audited corporate filings, and manual portfolio CSV uploads — and feed **verified, provenance-tagged** extracts into WealthVault-AI's quantitative engines without fabricating missing fields.

### Explicit Non-Goals (Until Owner Sign-Off)
* No arbitrary file writes to ephemeral container filesystems (`/tmp`, app working directories).
* No silent client-side or server-side encryption key hardcoding.
* No unverified OCR auto-population of portfolio balances or tax basis without user/analyst verification and immutable `source_reference` + `sha256` provenance.

---

## 2. Reference Architecture

```text
+------------------+       1. Request signed upload (JWT + tenant_id)      +----------------------------+
| Client / Advisor | ----------------------------------------------------> | WealthVault-AI API         |
| UI / BFF         | <---------------------------------------------------- | (OidcJwtAuthVerifier)      |
+------------------+       2. Pre-signed PUT URL + DocumentIntent          +----------------------------+
         |                                                                       |            |
         | 3. Direct TLS upload (size/Content-Type capped)                       |            |
         v                                                                       v            v
+------------------------------+     4. Quarantine event     +-------------------------+   +--------------------+
| Quarantine Object Bucket     | --------------------------> | Async Sanitization &    |   | PostgreSQL (Vault  |
| (Zero public read, SSE-KMS)  |                             | Malware Worker          |   | Metadata Ledger +  |
+------------------------------+                             | (ClamAV + Magic Bytes + |   | Audit Trail)       |
                                                             |  PDF Re-raster/Strip)   |   +--------------------+
                                                             +-------------------------+              ^
                                                                    |            |                    |
                                           5. Clean -> Re-encrypt   |            | 6. Update state &  |
                                              & move to Clean Vault |            |    SHA-256 digests |
                                                                    v            +--------------------+
                                                             +-------------------------+
                                                             | Clean Vault Object Store|
                                                             | (Envelope AES-256-GCM + |
                                                             |  Tenant AAD Binding)    |
                                                             +-------------------------+
```

### Key Architectural Separation
1. **Control Plane (`WealthVault-AI` API + PostgreSQL):** Authenticates caller (`AuthPrincipal`), enforces `tenant_id` scoping, validates metadata quotas, issues time-bounded (`<= 300s`) pre-signed upload/download URLs, and maintains an immutable state machine (`PENDING_UPLOAD -> QUARANTINED -> SCANNING -> CLEAN_ACTIVE | QUARANTINE_REJECTED -> CRYPTO_SHREDDED`).
2. **Untrusted Staging Zone (`Quarantine`):** Uploaded objects land in an isolated quarantine prefix/bucket where direct downloads are strictly denied. Objects cannot be read by downstream OCR or quantitative pipelines while `status != CLEAN_ACTIVE`.
3. **Isolated Inspection & Sanitization Worker:** Runs outside the API request path in an unprivileged, network-restricted container (`no egress`) with strict CPU/memory/timeout limits (`cgroups`) to run AV signatures, verify MIME magic bytes against allowed extensions (`PDF`, `CSV`, `PNG`, `JPEG`), and strip active script/macro/XXE content.
4. **Verified Vault Data Plane (`Clean`):** Re-encrypted via Envelope Encryption bound to `(tenant_id, document_id)` AAD and stored under opaque UUID keys (`vault/{tenant_id}/{document_uuid}` — never trusting user filenames on disk/object keys).

---

## 3. Envelope Encryption & Key Management (`PRQ-06` Decision Required)

### Recommended Cryptographic Design (AES-256-GCM + Envelope KMS)
1. **Per-Object Data Encryption Key (DEK):** For every document verified clean, generate a fresh 256-bit DEK via KMS `GenerateDataKey`.
2. **Authenticated Encryption (AEAD):** Encrypt plaintext bytes using `AES-256-GCM` with a unique 96-bit random nonce and deterministic **Additional Authenticated Data (AAD)** binding the ciphertext permanently to its tenant and metadata:
   `AAD = canonical_json({"tenant_id": ..., "document_id": ..., "key_version": ..., "plaintext_sha256": ...})`.
   Any cross-tenant object swap or metadata tampering causes decryption authentication to fail closed.
3. **KMS Key Encryption Key (KEK) Options:**
   * **Option A (Cloud Managed — Recommended):** AWS KMS CMK (with S3 SSE-KMS + Bucket Keys or per-tenant CMKs for enterprise tier) or GCP Cloud KMS / Azure Key Vault HSM.
   * **Option B (Self-Hosted / Multi-Cloud):** HashiCorp Vault Transit secrets engine with automatic KEK rotation policies.
4. **Cryptographic Erasure (GDPR / DPDP Act Compliance):** Deleting a tenant's or document's wrapped DEK (or dedicated tenant CMK) plus purging object versions provides verifiable destruction even across immutable backups.

---

## 4. Tenant Isolation, Access Control & Data Boundaries

1. **Mandatory Tenant Claim:** Access requires a verified `AuthPrincipal` (`AUTH_ENFORCEMENT_MODE="required"`) with non-empty `tenant_id` and explicit vault scopes (`vault:read`, `vault:write`, `vault:delete`, `vault:admin`).
2. **Database & Storage Isolation:**
   * Every PostgreSQL row in `vault_documents` and `vault_access_audit` includes `tenant_id NOT NULL` indexed in every query (`SELECT ... WHERE tenant_id = :tenant_id AND document_id = :document_id`).
   * Optional PostgreSQL Row-Level Security (`ENABLE ROW LEVEL SECURITY`) provides defense-in-depth at the DB session boundary.
3. **Audit Logging:** Every pre-signed URL issuance, scan verdict, download attempt, OCR extraction, and deletion writes an append-only `vault_access_audit` event storing `(audit_id, tenant_id, document_id, actor_subject, action, request_id, source_ip_hash, outcome, recorded_at_utc)` without logging PII payloads or pre-signed URL query tokens.
4. **Export & Filename Hygiene:** Never reflect caller filenames unsanitized in `Content-Disposition`, logs, or CSV exports (enforce basename sanitization + RFC 5987 encoding and apply `sanitize_csv_export_cell` from `src/core/csv_ingestion.py` on any CSV export).

---

## 5. Malware, Parser Safety & Input Hardening

* **Content-Type & Magic-Byte Enforcement:** Enforce strict allowlist (`application/pdf`, `text/csv`, `image/png`, `image/jpeg`). Reject polyglots, executables, ZIP archives (unless explicitly added later with bomb bounds), Office macros (`.docm`/`.xlsm`), and mismatched MIME vs magic signatures.
* **Resource Bounds:** Cap single-file upload size (e.g., `<= 25 MiB` at pre-signed policy level via `content-length-range`), PDF page count, decompression ratio, and CSV row/byte caps (aligning with `src/core/csv_ingestion.py` `_DEFAULT_MAX_CSV_BYTES` / `_DEFAULT_MAX_CSV_ROWS`).
* **Active Content Stripping:** Re-render or flatten PDFs/images (`PDF/A` sanitization) inside the isolated worker to neutralize embedded `/JavaScript`, `/Launch`, external URI actions, or EXIF metadata payloads before downstream viewing or OCR.

---

## 6. STRIDE Threat Model

| Category | Threat Scenario | Likelihood / Impact | Required Control / Mitigation | Verification Control |
|---|---|---|---|---|
| **Spoofing** | Attacker forges JWT or guesses `document_id` to obtain download URL | High / Critical | `OidcJwtAuthVerifier` asymmetric `RS256`/`ES256` signature + `iss`/`aud` check; UUIDv7/UUIDv4 unguessable IDs; DB lookup always predicates `tenant_id` + `document_id`. | Automated cross-tenant access tests returning `404`/`403`; auth fail-closed startup checks. |
| **Tampering** | Swapping ciphertext objects across tenants or modifying uploaded financial CSV | Medium / Critical | AES-256-GCM AAD binds `tenant_id` & `document_id`; `plaintext_sha256` & `ciphertext_sha256` stored immutably before linking to `InputSnapshotRecord`. | Ciphertext swap integration test verifies GCM tag failure; SHA-256 mismatch aborts ingestion. |
| **Repudiation** | User denies uploading/deleting a tax document or triggering rebalance | Medium / High | Append-only `vault_access_audit` & `calculation_audit_runs` capturing `actor_subject`, `request_id`, `input_digest_sha256`, and UTC timestamps. | Verify DB migration triggers/permissions prevent `UPDATE`/`DELETE` on audit ledger tables. |
| **Information Disclosure** | Leakage via pre-signed URL logs, DB dump, path traversal, or OCR PII logs | High / Critical | Envelope KMS encryption; redact query signatures from HTTP logs; opaque UUID storage keys; PII-minimized OCR extraction payloads (`redact raw PAN/Aadhaar` unless authorized). | Log-redaction tests; static scan verifying no unencrypted secret/bucket credential falls into repo. |
| **Denial of Service** | PDF zip-bombs, huge CSVs, or unauthenticated upload flooding exhaust worker/disk | High / High | Strict upload pre-auth + per-tenant byte/count quotas + S3 `content-length-range` + worker memory/CPU `cgroups` timeout + quarantine TTL cleanup. | Stress test oversized uploads, zip-bombs, and CSV `max_bytes`/`max_rows` limits. |
| **Elevation of Privilege** | Malicious PDF/image exploits parser library inside API server to reach DB/KMS credentials | Medium / Critical | Parse/AV-scan **exclusively** inside ephemeral, non-root, network-isolated worker with zero KMS/DB secrets; API container never parses raw uploaded PDFs directly. | Container security audit (read-only rootfs, dropped capabilities, IAM least privilege). |

---

## 7. Data Classification & Handling Matrix

| Classification Tier | Examples | Storage & Encryption Requirement | Access / Retention / Telemetry Rules |
|---|---|---|---|
| **Tier 1 — Public / Reference** | Public corporate annual report filings (`AR`), AMFI scheme factsheets, exchange bhavcopy CSVs | Standard SSE-KMS at rest; integrity tracked via `payload_digest_sha256` | Readable by authorized tenants per workspace; never logged with user PII |
| **Tier 2 — Confidential Tenant Financial** | Broker CSV tradebooks, portfolio valuation snapshots, CAS holding summaries, advisory proposals | Envelope `AES-256-GCM` with tenant-bound AAD (`tenant_id`, `document_id`) | Strictly isolated to `tenant_id`; `Cache-Control: no-store`; zero pre-signed URLs in logs |
| **Tier 3 — Restricted KYC / Tax / PII** | Income tax returns/AIS, PAN/Aadhaar redacted scans, bank statements with account numbers | Dedicated tenant-scoped CMK (Enterprise Option) or strict KMS key-policy Condition on `kms:EncryptionContext:tenant_id` | Short-lived download TTL (`<= 60s`), masked PII in OCR JSON summaries, prioritized for cryptographic erasure upon retention expiry or DPDP deletion request |

---

## 8. Key Lifecycle Management (KEK / DEK)

1. **Provisioning & Key Hierarchy:** Root HSM Master Key (cloud KMS managed) -> Customer Managed Key encryption key (**KEK**) -> Unique 256-bit Data Encryption Key (**DEK**) generated per clean object via KMS `GenerateDataKey`. Plaintext DEKs reside exclusively in transient worker RAM during encryption/decryption and are zeroized immediately after use.
2. **Normal Rotation:** Annual automatic KEK rotation (preserving historical KMS key material so prior wrapped DEKs decrypt cleanly during reads) plus optional lazy background re-wrap (`ReEncrypt` without re-uploading plaintext bytes) whenever Tier 3 objects are accessed.
3. **Compromise / Emergency Revocation:**
   * If a worker role or credential is suspected compromised: immediately revoke IAM session tokens, trigger out-of-band CMK key rotation / KMS `ScheduleKeyDeletion` staging (only after re-wrapping uncompromised ciphertext under fresh CMK version), and invalidate all outstanding upload/download intents in PostgreSQL (`status = SUSPENDED_KEY_ROTATION`).
   * If a single tenant experiences an incident: disable that tenant's CMK / KMS EncryptionContext grant immediately to isolate blast radius without impacting other tenants.
4. **IAM Split:** API control-plane instances hold permission only to mint short-lived pre-signed URLs and issue `kms:GenerateDataKeyWithoutPlaintext` / metadata writes; **only** the isolated sanitization/vault worker interacts with `Encrypt`/`Decrypt` streams.

---

## 9. Retention, Legal Hold & Verifiable Deletion

* **Policy Table (`tenant_retention_policies`):** Configurable minimum retention window and auto-purge TTL per `(tenant_id, data_classification, document_type)` aligned with Indian Income-Tax / SEBI advisory record-keeping requirements (`PRQ-06`).
* **Legal Hold Guard:** Any document flagged `legal_hold = true` cannot be soft-deleted, purged, or crypto-shredded until explicitly released by an authorized compliance admin (`vault:admin` + immutable audit event).
* **Two-Phase Verifiable Erasure (Non-Legal-Hold):**
  1. **Logical Tombstone (`SOFT_DELETED`):** Immediate revocation of download access for configurable grace window (e.g., `7–30` days).
  2. **Cryptographic Erasure (`CRYPTO_SHREDDED`):** Permanently overwrite/delete the wrapped DEK column (`wrapped_dek = NULL`, `dek_destroyed_at_utc = NOW()`) in PostgreSQL and issue asynchronous object version `DeleteObject` across primary bucket + replicas, logging a signed erasure certificate in `vault_access_audit`.

---

## 10. Encrypted Backups & Restore Isolation

* **Database Backups:** Automated encrypted PostgreSQL PITR / snapshots using KMS CMK distinct from application runtime credentials; backup restore jobs require break-glass MFA approval.
* **Object Replication:** Cross-region replication (if enabled) replicates only **Clean Vault** ciphertext objects (never `Quarantine`) encrypted under target-region KMS KEK.
* **Restore Resurrection Prevention:** Because wrapped DEKs live in PostgreSQL (`vault_documents`) or KMS grants while erasure sets `dek_destroyed_at_utc` + immutable deletion ledger rows, a point-in-time DB restore must replay `vault_erasure_tombstones` inside a staging VPC before re-attaching traffic so crypto-shredded user documents are **never resurrected** from backup snapshots.

---

## 11. Incident Response Playbook (Vault Boundary)

| Phase | Triggered Action | Verification |
|---|---|---|
| **1. Detect & Triage** | Alert on KMS `AccessDenied` spike, cross-tenant `document_id` 404 probe bursts, AV detection in `Quarantine`, or anomalous bulk download rate | Correlate via `X-Request-ID`, `tenant_id`, and `vault_access_audit` |
| **2. Contain** | Freeze offending `subject`/`tenant_id` tokens; disable tenant KMS grant or pre-signed URL minter flag; isolate worker autoscaling group | Confirm HTTP `403`/`503` on affected tenant download intents |
| **3. Eradicate & Re-key** | Purge malicious quarantine objects; rotate affected KEK/credentials; re-wrap unaffected Tier 2/3 DEKs if key exposure is confirmed | Audit all object digests (`ciphertext_sha256`) match metadata ledger |
| **4. Notify & Recover** | Deliver compliance breach assessment per DPDP Act / GDPR timelines using `vault_access_audit` scope window without exposing document contents | Re-enable service post threat-hunt sign-off |

---

## 12. OCR & Downstream Quantitative Provenance Contract

When an optional OCR/extraction stage is approved:
1. **Strict Sandbox Isolation:** OCR/PDF text extraction executes exclusively in an ephemeral, non-root, no-network worker (`no internet egress`, read-only root filesystem, tight CPU/RAM `cgroups` timeout) consuming only sanitized/AV-cleared objects.
2. **Provenance Tagging:** Extracted numbers remain tagged `extraction_method = "OCR" | "MANUAL_CSV"`, `document_id`, `document_sha256`, and per-field confidence score.
3. **No Silent Fabrication:** Blank/unreadable fields remain `None` (never coerced to `0.0`), preserving WealthVault-AI's missing-input and confidence gating across `src/financial/`, `src/portfolio/`, and `src/liquidation/`.
4. **Point-in-Time Alignment:** Document dates (`statement_date` / `available_as_of`) must be preserved explicitly to feed `InputSnapshotRepository.resolve_point_in_time(...)`.

---

## 13. Privacy & Regulatory Considerations

* **India Digital Personal Data Protection (DPDP) Act, 2023 & GDPR Alignment:** Explicit purpose limitation per document upload category (`tax_evidence`, `holdings_statement`, `kyc_redacted`), tenant consent timestamps stored alongside metadata, and verifiable right-to-erasure via Two-Phase Crypto-Shredding.
* **SEBI / Statutory Audit Retention vs Deletion:** Compliance hold flags (`legal_hold`) resolve conflicts between regulatory record retention and user deletion requests deterministically with audit explanations.
* **PII Minimization:** Mask raw identifiers (`PAN`, `Aadhaar`, bank account digits) from OCR structured outputs and exclude all filenames, tokens, and PII fields from application logs, APM traces, and Prometheus metrics.

---

## 14. Owner Decision Checklist Required Before Coding (`PRQ-06`)

1. **Object Store Selection:** Managed S3 / GCS / Azure Blob vs self-hosted MinIO (plus bucket versioning and lifecycle TTL rules for quarantine/shredded objects).
2. **KMS Provider & Key Granularity:** Shared CMK with tenant AAD vs dedicated CMK per enterprise tenant.
3. **Malware / Sanitization Pipeline:** ClamAV container + PDF flattening library vs managed cloud threat-scanning service.
4. **Retention & Regulatory Policy:** Jurisdiction retention windows (e.g., SEBI / income-tax record retention vs DPDP erasure SLA).
5. **Document Types & OCR Scope:** In-scope templates (NSDL/CDSL CAS, broker tradebooks, bank statements, AIS) and human-in-the-loop review threshold.
6. **Threat-Model Sign-Off:** Formal security sign-off on STRIDE mitigations (Sections 6–13) before creating any vault upload/storage endpoint or Alembic migration.
