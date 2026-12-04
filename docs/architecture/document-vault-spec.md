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

## 7. OCR & Downstream Quantitative Provenance Contract

When an optional OCR/extraction stage is approved:
1. Extracted numbers remain tagged `extraction_method = "OCR" | "MANUAL_CSV"`, `document_id`, `document_sha256`, and per-field confidence score.
2. Blank/unreadable fields remain `None` (never coerced to `0.0`), preserving WealthVault-AI's missing-input and confidence gating across `src/financial/`, `src/portfolio/`, and `src/liquidation/`.
3. Point-in-time dates (`statement_date` / `available_as_of`) must be preserved explicitly to feed `InputSnapshotRepository.resolve_point_in_time(...)`.

---

## 8. Owner Decision Checklist Required Before Coding (`PRQ-06`)

1. **Object Store Selection:** Managed S3 / GCS / Azure Blob vs self-hosted MinIO (plus bucket versioning and lifecycle TTL rules for quarantine/shredded objects).
2. **KMS Provider & Key Granularity:** Shared CMK with tenant AAD vs dedicated CMK per enterprise tenant.
3. **Malware / Sanitization Pipeline:** ClamAV container + PDF flattening library vs managed cloud threat-scanning service.
4. **Retention & Regulatory Policy:** Jurisdiction retention windows (e.g., SEBI / income-tax record retention vs DPDP erasure SLA).
5. **Document Types & OCR Scope:** In-scope templates (NSDL/CDSL CAS, broker tradebooks, bank statements, AIS) and human-in-the-loop review threshold.
