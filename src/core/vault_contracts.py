"""Secure Financial Document Vault typed gatekeepers, state machine & protocols (`PRQ-06`).

Defines pure, side-effect-free validation contracts aligned with
`docs/architecture/document-vault-spec.md`:
- Explicit owner sign-off gate (`VaultSignOffConfig`) that fails closed without
  `threat_model_signed_off=True` and explicit storage/KMS/AV selections
- Immutable document lifecycle transitions enforcing `legal_hold` protections
- Deterministic envelope AEAD Associated Authenticated Data (`build_envelope_aad`)
- Safe filename + RFC 5987 `Content-Disposition` header hygiene
- Pure `Protocol` interfaces for object storage, KMS envelope encryption, and AV scanning

Intentionally ships zero FastAPI upload routes, zero local disk writes, and zero vendor SDKs.
"""

from __future__ import annotations

import json
import re
from enum import Enum
from pathlib import PurePosixPath, PureWindowsPath
from typing import Literal, Optional, Protocol, runtime_checkable
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.core.persistence import PersistenceValidationError, require_non_empty_tenant_id

_SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_SAFE_ASCII_RE = re.compile(r"[^A-Za-z0-9._-]+")


class VaultContractError(ValueError):
    """Base error raised for vault contract or policy violations (`PRQ-06`)."""


class VaultStateTransitionError(VaultContractError):
    """Raised when a vault document lifecycle transition violates spec or legal hold rules."""


class VaultNotApprovedError(VaultContractError):
    """Raised when vault operations are attempted without owner & security sign-off (`PRQ-06`)."""


class VaultDataClassification(str, Enum):
    """Data classification tiers per `document-vault-spec.md` §7."""

    TIER_1_PUBLIC_REFERENCE = "TIER_1_PUBLIC_REFERENCE"
    TIER_2_CONFIDENTIAL_FINANCIAL = "TIER_2_CONFIDENTIAL_FINANCIAL"
    TIER_3_RESTRICTED_PII = "TIER_3_RESTRICTED_PII"


class VaultDocumentStatus(str, Enum):
    """Document lifecycle state machine per `document-vault-spec.md` §2, §8, §9."""

    PENDING_UPLOAD = "PENDING_UPLOAD"
    QUARANTINED = "QUARANTINED"
    SCANNING = "SCANNING"
    CLEAN_ACTIVE = "CLEAN_ACTIVE"
    QUARANTINE_REJECTED = "QUARANTINE_REJECTED"
    SUSPENDED_KEY_ROTATION = "SUSPENDED_KEY_ROTATION"
    SOFT_DELETED = "SOFT_DELETED"
    CRYPTO_SHREDDED = "CRYPTO_SHREDDED"


class VaultObjectStorageBackend(str, Enum):
    """Selectable object storage options requiring owner sign-off (`PRQ-06`)."""

    AWS_S3 = "AWS_S3"
    GCP_CLOUD_STORAGE = "GCP_CLOUD_STORAGE"
    AZURE_BLOB = "AZURE_BLOB"
    MINIO_S3 = "MINIO_S3"


class VaultKmsProvider(str, Enum):
    """Selectable KMS envelope key providers requiring owner sign-off (`PRQ-06`)."""

    AWS_KMS = "AWS_KMS"
    GCP_KMS = "GCP_KMS"
    AZURE_KEY_VAULT = "AZURE_KEY_VAULT"
    HASHICORP_VAULT_TRANSIT = "HASHICORP_VAULT_TRANSIT"


class VaultMalwareScannerKind(str, Enum):
    """Selectable quarantine scanning pipeline implementations (`PRQ-06`)."""

    CLAMAV_ISOLATED_WORKER = "CLAMAV_ISOLATED_WORKER"
    CLOUD_MANAGED_AV = "CLOUD_MANAGED_AV"


_ALLOWED_TRANSITIONS: dict[VaultDocumentStatus, frozenset[VaultDocumentStatus]] = {
    VaultDocumentStatus.PENDING_UPLOAD: frozenset(
        {VaultDocumentStatus.QUARANTINED, VaultDocumentStatus.SOFT_DELETED}
    ),
    VaultDocumentStatus.QUARANTINED: frozenset(
        {
            VaultDocumentStatus.SCANNING,
            VaultDocumentStatus.QUARANTINE_REJECTED,
            VaultDocumentStatus.SOFT_DELETED,
        }
    ),
    VaultDocumentStatus.SCANNING: frozenset(
        {VaultDocumentStatus.CLEAN_ACTIVE, VaultDocumentStatus.QUARANTINE_REJECTED}
    ),
    VaultDocumentStatus.CLEAN_ACTIVE: frozenset(
        {VaultDocumentStatus.SUSPENDED_KEY_ROTATION, VaultDocumentStatus.SOFT_DELETED}
    ),
    VaultDocumentStatus.SUSPENDED_KEY_ROTATION: frozenset(
        {VaultDocumentStatus.CLEAN_ACTIVE, VaultDocumentStatus.SOFT_DELETED}
    ),
    VaultDocumentStatus.QUARANTINE_REJECTED: frozenset(
        {VaultDocumentStatus.SOFT_DELETED, VaultDocumentStatus.CRYPTO_SHREDDED}
    ),
    VaultDocumentStatus.SOFT_DELETED: frozenset({VaultDocumentStatus.CRYPTO_SHREDDED}),
    VaultDocumentStatus.CRYPTO_SHREDDED: frozenset(),
}

_DELETION_STATES = frozenset(
    {VaultDocumentStatus.SOFT_DELETED, VaultDocumentStatus.CRYPTO_SHREDDED}
)


class VaultSignOffConfig(BaseModel):
    """Zero-default owner & security sign-off gate required before Vault implementation (`PRQ-06`)."""

    model_config = ConfigDict(extra="forbid")

    threat_model_signed_off: Literal[True]
    threat_model_signoff_ref: str = Field(min_length=1, max_length=128)
    object_storage_backend: VaultObjectStorageBackend
    kms_provider: VaultKmsProvider
    dedicated_tenant_cmk_for_tier3: bool
    malware_scanner: VaultMalwareScannerKind
    max_upload_bytes: int = Field(ge=1, le=26_214_400)
    presigned_url_ttl_seconds: int = Field(ge=1, le=300)
    tier3_download_ttl_seconds: int = Field(ge=1, le=60)
    default_retention_days: int = Field(ge=1, le=36500)
    ocr_enabled: bool

    @model_validator(mode="after")
    def validate_signoff_constraints(self) -> "VaultSignOffConfig":
        cleaned_ref = self.threat_model_signoff_ref.strip()
        if not cleaned_ref:
            raise ValueError("threat_model_signoff_ref must be non-empty.")
        if "\x00" in cleaned_ref or "\n" in cleaned_ref or "\r" in cleaned_ref:
            raise ValueError("threat_model_signoff_ref contains disallowed control characters.")
        object.__setattr__(self, "threat_model_signoff_ref", cleaned_ref)

        if self.tier3_download_ttl_seconds > self.presigned_url_ttl_seconds:
            raise ValueError(
                "tier3_download_ttl_seconds cannot exceed presigned_url_ttl_seconds."
            )
        return self


def require_vault_signoff(config: Optional[VaultSignOffConfig]) -> VaultSignOffConfig:
    """Fail closed when PRQ-06 sign-off configuration has not been supplied."""
    if config is None:
        raise VaultNotApprovedError(
            "Secure Document Vault remains gated until PRQ-06 owner & security sign-off is supplied."
        )
    return config


def validate_vault_state_transition(
    current: VaultDocumentStatus,
    target: VaultDocumentStatus,
    *,
    legal_hold: bool = False,
) -> VaultDocumentStatus:
    """Enforce `document-vault-spec.md` lifecycle state machine and `legal_hold` invariant."""
    if current == VaultDocumentStatus.CRYPTO_SHREDDED:
        raise VaultStateTransitionError(
            "CRYPTO_SHREDDED is terminal; no further state transitions are allowed."
        )

    if legal_hold and target in _DELETION_STATES:
        raise VaultStateTransitionError(
            f"Cannot transition from {current.value} to {target.value} while legal_hold=True (PRQ-06 §9)."
        )

    allowed = _ALLOWED_TRANSITIONS.get(current, frozenset())
    if target not in allowed:
        raise VaultStateTransitionError(
            f"Disallowed vault state transition: {current.value} -> {target.value}."
        )
    return target


def _require_clean_token(value: str, *, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise VaultContractError(f"{field_name} must be a non-empty string.")
    if "\x00" in cleaned or "\n" in cleaned or "\r" in cleaned:
        raise VaultContractError(f"{field_name} contains disallowed control characters.")
    return cleaned


def build_envelope_aad(
    *,
    tenant_id: str,
    document_id: str,
    key_version: str,
    plaintext_sha256: str,
) -> bytes:
    """Build canonical tenant-bound AEAD Associated Authenticated Data (`PRQ-06 §3`)."""
    try:
        safe_tenant = require_non_empty_tenant_id(tenant_id)
    except PersistenceValidationError as exc:
        raise VaultContractError(str(exc)) from exc
    safe_doc = _require_clean_token(document_id, field_name="document_id")
    safe_key_ver = _require_clean_token(key_version, field_name="key_version")
    cleaned_sha = plaintext_sha256.strip().lower()
    if not _SHA256_HEX_RE.fullmatch(cleaned_sha):
        raise VaultContractError(
            "plaintext_sha256 must be a 64-character hexadecimal SHA-256 digest."
        )

    payload = {
        "tenant_id": safe_tenant,
        "document_id": safe_doc,
        "key_version": safe_key_ver,
        "plaintext_sha256": cleaned_sha,
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "utf-8"
    )


def sanitize_content_disposition_filename(
    raw_filename: str,
    *,
    fallback_stem: str = "document",
) -> tuple[str, str]:
    """Return `(ascii_filename, rfc5987_utf8_filename)` safe against header injection & paths."""
    if "\x00" in raw_filename or "\n" in raw_filename or "\r" in raw_filename:
        raise VaultContractError("Filename contains disallowed control characters.")

    normalized_posix = PurePosixPath(raw_filename.replace("\\", "/")).name
    basename = PureWindowsPath(normalized_posix).name.strip()
    if basename in ("", ".", ".."):
        basename = fallback_stem

    ascii_candidate = _SAFE_ASCII_RE.sub("_", basename).strip("._")
    if not ascii_candidate:
        ascii_candidate = fallback_stem
    ascii_candidate = ascii_candidate[:120]

    rfc5987_value = quote(basename[:180], safe="")
    return ascii_candidate, rfc5987_value


@runtime_checkable
class VaultObjectStorageProtocol(Protocol):
    """Protocol boundary for pre-signed upload/download and multi-version erasure (`PRQ-06`)."""

    def create_presigned_upload_url(
        self,
        *,
        tenant_id: str,
        object_key: str,
        content_type: str,
        max_bytes: int,
        ttl_seconds: int,
    ) -> str:
        ...

    def create_presigned_download_url(
        self,
        *,
        tenant_id: str,
        object_key: str,
        ttl_seconds: int,
        content_disposition: str,
    ) -> str:
        ...

    def delete_object_versions(self, *, tenant_id: str, object_key: str) -> None:
        ...


@runtime_checkable
class VaultKmsEnvelopeProtocol(Protocol):
    """Protocol boundary for KMS DEK generation and tenant-AAD unwrap (`PRQ-06`)."""

    def generate_data_key(self, *, tenant_id: str, key_id: str) -> tuple[bytes, bytes]:
        ...

    def decrypt_data_key(self, *, tenant_id: str, wrapped_dek: bytes) -> bytes:
        ...


@runtime_checkable
class VaultMalwareScannerProtocol(Protocol):
    """Protocol boundary for isolated quarantine AV + magic-byte inspection (`PRQ-06`)."""

    def scan_and_sanitize(
        self,
        *,
        tenant_id: str,
        quarantine_key: str,
        expected_mime_type: str,
    ) -> VaultDocumentStatus:
        ...


__all__ = [
    "VaultContractError",
    "VaultDataClassification",
    "VaultDocumentStatus",
    "VaultKmsEnvelopeProtocol",
    "VaultKmsProvider",
    "VaultMalwareScannerKind",
    "VaultMalwareScannerProtocol",
    "VaultNotApprovedError",
    "VaultObjectStorageBackend",
    "VaultObjectStorageProtocol",
    "VaultSignOffConfig",
    "VaultStateTransitionError",
    "build_envelope_aad",
    "require_vault_signoff",
    "sanitize_content_disposition_filename",
    "validate_vault_state_transition",
]
