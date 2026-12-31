"""Unit tests for non-fabricating PRQ-04, PRQ-05, and PRQ-06 typed validation contracts."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import pytest
from pydantic import ValidationError

from src.core.vault_contracts import (
    VaultContractError,
    VaultDataClassification,
    VaultDocumentStatus,
    VaultKmsProvider,
    VaultMalwareScannerKind,
    VaultNotApprovedError,
    VaultObjectStorageBackend,
    VaultSignOffConfig,
    VaultStateTransitionError,
    build_envelope_aad,
    require_vault_signoff,
    sanitize_content_disposition_filename,
    validate_vault_state_transition,
)
from src.liquidation.enums import AssetType
from src.portfolio import (
    ExchangeAssetExecutionRule,
    LotRoundingMode,
    OmsExecutionPolicyConfig,
    SettlementCycle,
    TaxLotMethod,
)
from src.recommendations import (
    GOLD_LSTM_EXPECTED_FEATURE_COUNT,
    GOLD_LSTM_EXPECTED_FORECAST_HORIZON_DAYS,
    GOLD_LSTM_EXPECTED_SEQUENCE_LENGTH,
    ArtifactNotAvailableError,
    ArtifactValidationError,
    GoldModelArtifactManifest,
    GoldScalerArtifact,
    verify_gold_artifact_bundle,
)


def _sample_scaler(feature_count: int = 19) -> GoldScalerArtifact:
    names = tuple(f"feat_{i}" for i in range(feature_count))
    mins = tuple(float(i) for i in range(feature_count))
    maxs = tuple(float(i + 10) for i in range(feature_count))
    return GoldScalerArtifact(feature_names=names, data_min=mins, data_max=maxs)


# ---------------------------------------------------------------------------
# PRQ-04: Gold LSTM ONNX Artifact & Runtime Gatekeeper Tests
# ---------------------------------------------------------------------------


def test_gold_artifact_manifest_rejects_wrong_dimensions_and_paths() -> None:
    with pytest.raises(ValidationError):
        GoldModelArtifactManifest(
            model_id="gold-lstm-v1",
            model_version="1.0.0",
            onnx_relative_path="gold.onnx",
            onnx_sha256="a" * 64,
            scaler=_sample_scaler(feature_count=18),  # must equal 19
        )

    with pytest.raises(ValidationError):
        GoldModelArtifactManifest(
            model_id="gold-lstm-v1",
            model_version="1.0.0",
            onnx_relative_path="../escape/gold.onnx",
            onnx_sha256="a" * 64,
            scaler=_sample_scaler(),
        )

    with pytest.raises(ValidationError):
        GoldModelArtifactManifest(
            model_id="gold-lstm-v1",
            model_version="1.0.0",
            onnx_relative_path="gold.weights.bin",  # must be .onnx
            onnx_sha256="a" * 64,
            scaler=_sample_scaler(),
        )

    with pytest.raises(ValidationError):
        GoldScalerArtifact(
            feature_names=("x",),
            data_min=(5.0,),
            data_max=(5.0,),  # zero scale division risk
        )


def test_verify_gold_artifact_bundle_checks_jail_checksum_and_runtime(tmp_path: Path) -> None:
    artifact_bytes = b"not-a-real-onnx-binary-just-test-payload"
    artifact_sha = hashlib.sha256(artifact_bytes).hexdigest()
    model_file = tmp_path / "models" / "gold_lstm.onnx"
    model_file.parent.mkdir(parents=True)
    model_file.write_bytes(artifact_bytes)

    manifest = GoldModelArtifactManifest(
        model_id="gold-lstm",
        model_version="1.1.0",
        onnx_relative_path="models/gold_lstm.onnx",
        onnx_sha256=artifact_sha.upper(),
        feature_count=GOLD_LSTM_EXPECTED_FEATURE_COUNT,
        sequence_length=GOLD_LSTM_EXPECTED_SEQUENCE_LENGTH,
        forecast_horizon_days=GOLD_LSTM_EXPECTED_FORECAST_HORIZON_DAYS,
        scaler=_sample_scaler(),
    )

    verified = verify_gold_artifact_bundle(
        manifest, allowed_base_dir=tmp_path, require_onnxruntime=False
    )
    assert verified == model_file.resolve()

    # Checksum mismatch must fail closed with ArtifactValidationError
    bad_manifest = manifest.model_copy(update={"onnx_sha256": "0" * 64})
    with pytest.raises(ArtifactValidationError, match="SHA-256 mismatch"):
        verify_gold_artifact_bundle(
            bad_manifest, allowed_base_dir=tmp_path, require_onnxruntime=False
        )

    # Missing file fails closed with ArtifactNotAvailableError
    missing_manifest = manifest.model_copy(update={"onnx_relative_path": "models/missing.onnx"})
    with pytest.raises(ArtifactNotAvailableError, match="not found"):
        verify_gold_artifact_bundle(
            missing_manifest, allowed_base_dir=tmp_path, require_onnxruntime=False
        )

    # When require_onnxruntime=True and onnxruntime is absent, fail closed
    with pytest.raises(ArtifactNotAvailableError, match="onnxruntime is not installed"):
        verify_gold_artifact_bundle(
            manifest, allowed_base_dir=tmp_path, require_onnxruntime=True
        )


# ---------------------------------------------------------------------------
# PRQ-05: Zero-Default OMS Execution Policy Tests
# ---------------------------------------------------------------------------


def test_oms_execution_policy_has_zero_defaults_and_validates_lot_rules() -> None:
    with pytest.raises(ValidationError):
        OmsExecutionPolicyConfig()  # type: ignore[call-arg]

    with pytest.raises(ValidationError):
        ExchangeAssetExecutionRule(
            min_order_units=1.5,
            step_size_units=1.0,
            settlement_cycle=SettlementCycle.T1,
            allow_fractional_units=False,
        )

    policy = OmsExecutionPolicyConfig(
        tax_lot_method=TaxLotMethod.FIFO,
        lot_rounding_mode=LotRoundingMode.FLOOR,
        cash_settlement_cycle=SettlementCycle.T1,
        net_buy_sell_cash_recycling=True,
        require_settled_cash_for_buys=True,
        min_trade_notional=1000.0,
        asset_type_rules={
            AssetType.STOCK: ExchangeAssetExecutionRule(
                min_order_units=1.0,
                step_size_units=1.0,
                settlement_cycle=SettlementCycle.T1,
                allow_fractional_units=False,
            ),
            AssetType.MF: ExchangeAssetExecutionRule(
                min_order_units=0.001,
                step_size_units=0.001,
                settlement_cycle=SettlementCycle.T2,
                allow_fractional_units=True,
            ),
        },
        owner_policy_ref="  FIN-OMS-SPEC-001  ",
    )
    assert policy.owner_policy_ref == "FIN-OMS-SPEC-001"
    assert policy.tax_lot_method is TaxLotMethod.FIFO
    assert policy.asset_type_rules[AssetType.STOCK].settlement_cycle is SettlementCycle.T1


# ---------------------------------------------------------------------------
# PRQ-06: Vault Sign-Off Gate, State Transitions, AAD & Header Hygiene Tests
# ---------------------------------------------------------------------------


def test_vault_signoff_gate_fails_closed_without_security_approval() -> None:
    with pytest.raises(VaultNotApprovedError):
        require_vault_signoff(None)

    with pytest.raises(ValidationError):
        VaultSignOffConfig(
            threat_model_signed_off=False,  # type: ignore[arg-type]
            threat_model_signoff_ref="SEC-001",
            object_storage_backend=VaultObjectStorageBackend.AWS_S3,
            kms_provider=VaultKmsProvider.AWS_KMS,
            dedicated_tenant_cmk_for_tier3=True,
            malware_scanner=VaultMalwareScannerKind.CLAMAV_ISOLATED_WORKER,
            max_upload_bytes=10_485_760,
            presigned_url_ttl_seconds=120,
            tier3_download_ttl_seconds=60,
            default_retention_days=2920,
            ocr_enabled=False,
        )

    config = VaultSignOffConfig(
        threat_model_signed_off=True,
        threat_model_signoff_ref="SEC-VAULT-2026-01",
        object_storage_backend=VaultObjectStorageBackend.AWS_S3,
        kms_provider=VaultKmsProvider.AWS_KMS,
        dedicated_tenant_cmk_for_tier3=True,
        malware_scanner=VaultMalwareScannerKind.CLAMAV_ISOLATED_WORKER,
        max_upload_bytes=26_214_400,
        presigned_url_ttl_seconds=180,
        tier3_download_ttl_seconds=60,
        default_retention_days=2920,
        ocr_enabled=False,
    )
    assert require_vault_signoff(config) is config
    assert VaultDataClassification.TIER_3_RESTRICTED_PII.value == "TIER_3_RESTRICTED_PII"


def test_vault_state_machine_and_legal_hold_enforcement() -> None:
    status = validate_vault_state_transition(
        VaultDocumentStatus.PENDING_UPLOAD, VaultDocumentStatus.QUARANTINED
    )
    status = validate_vault_state_transition(status, VaultDocumentStatus.SCANNING)
    status = validate_vault_state_transition(status, VaultDocumentStatus.CLEAN_ACTIVE)
    assert status is VaultDocumentStatus.CLEAN_ACTIVE

    # Disallowed jump directly from PENDING_UPLOAD to CLEAN_ACTIVE
    with pytest.raises(VaultStateTransitionError):
        validate_vault_state_transition(
            VaultDocumentStatus.PENDING_UPLOAD, VaultDocumentStatus.CLEAN_ACTIVE
        )

    # Legal hold blocks SOFT_DELETED and CRYPTO_SHREDDED
    with pytest.raises(VaultStateTransitionError, match="legal_hold=True"):
        validate_vault_state_transition(
            VaultDocumentStatus.CLEAN_ACTIVE,
            VaultDocumentStatus.SOFT_DELETED,
            legal_hold=True,
        )

    # Once CRYPTO_SHREDDED, no further transitions allowed
    deleted = validate_vault_state_transition(
        VaultDocumentStatus.CLEAN_ACTIVE,
        VaultDocumentStatus.SOFT_DELETED,
        legal_hold=False,
    )
    shredded = validate_vault_state_transition(
        deleted, VaultDocumentStatus.CRYPTO_SHREDDED, legal_hold=False
    )
    with pytest.raises(VaultStateTransitionError, match="terminal"):
        validate_vault_state_transition(shredded, VaultDocumentStatus.CLEAN_ACTIVE)


def test_vault_aad_and_filename_sanitization() -> None:
    aad = build_envelope_aad(
        tenant_id="tenant-a",
        document_id="doc-123",
        key_version="v1",
        plaintext_sha256="A" * 64,
    )
    parsed = json.loads(aad.decode("utf-8"))
    assert parsed == {
        "document_id": "doc-123",
        "key_version": "v1",
        "plaintext_sha256": "a" * 64,
        "tenant_id": "tenant-a",
    }

    with pytest.raises(VaultContractError):
        build_envelope_aad(
            tenant_id="   ",
            document_id="doc-123",
            key_version="v1",
            plaintext_sha256="a" * 64,
        )

    ascii_name, rfc5987 = sanitize_content_disposition_filename(
        "../../secret/Tax Statement (FY26); evil.pdf"
    )
    assert "/" not in ascii_name and "\\" not in ascii_name and ";" not in ascii_name
    assert ascii_name.endswith(".pdf")
    assert "%20" in rfc5987 and ".." not in rfc5987

    with pytest.raises(VaultContractError, match="control characters"):
        sanitize_content_disposition_filename("bad\r\nheader.pdf")


def test_prq04_artifact_path_and_gold_regime_input_validation() -> None:
    from pydantic import ValidationError

    from src.recommendations.artifacts import GoldModelArtifactManifest
    from src.recommendations.schemas import GoldModelQualityInput

    base_manifest = {
        "schema_version": "1.0.0",
        "model_version": "gold-v1",
        "trained_at_utc": "2026-12-01T00:00:00Z",
        "model_sha256": "a" * 64,
        "onnx_size_bytes": 128,
        "feature_names": ["f1"],
        "scaler": {"mean": [0.0], "scale": [1.0]},
    }
    for bad_path in (r"\escape\gold.onnx", "C:gold.onnx", "models/../gold.onnx"):
        with pytest.raises(ValidationError):
            GoldModelArtifactManifest(**base_manifest, onnx_relative_path=bad_path)

    with pytest.raises(ValidationError, match="Duplicate"):
        GoldModelQualityInput(
            current_macro_regime_key="regime_a",
            training_regime_counts={"regime_a": 100, " regime_a ": 50},
        )

    with pytest.raises(ValidationError, match="clean non-empty string"):
        GoldModelQualityInput(
            current_macro_regime_key="regime\n_a",
            training_regime_counts={"regime_a": 100},
        )

    with pytest.raises(ValidationError, match="clean non-empty string"):
        GoldModelQualityInput(
            current_macro_regime_key="regime_a",
            training_regime_counts={"regime\t_a": 100},
        )

    from src.recommendations.artifacts import GoldScalerArtifact

    with pytest.raises(ValidationError, match="control characters"):
        GoldScalerArtifact(feature_names=("gold\t_close",), data_min=(0.0,), data_max=(1.0,))
