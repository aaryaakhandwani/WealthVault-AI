"""Gold LSTM ONNX artifact manifest, checksum, path-jail, and runtime gatekeeper (`PRQ-04`).

Strictly validates caller-supplied model manifests and local `.onnx` artifacts against
the documented `Gold_Portfolio_Insight_Model_v1_1_Fixed.ipynb` architecture
(`19` features, `60` sequence length, `30`-day forecast horizon) without shipping or
fabricating model weights, scaler parameters, or fallback predictions.
"""

from __future__ import annotations

import hashlib
import importlib.util
import re
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Literal, Optional, Protocol, Sequence, runtime_checkable

from pydantic import Field, model_validator

from src.recommendations.exceptions import RecommendationError
from src.recommendations.schemas import FiniteFloat, GoldForwardInput, _StrictModel

GOLD_LSTM_EXPECTED_FEATURE_COUNT = 19
GOLD_LSTM_EXPECTED_SEQUENCE_LENGTH = 60
GOLD_LSTM_EXPECTED_FORECAST_HORIZON_DAYS = 30

_SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")


class ArtifactValidationError(RecommendationError, ValueError):
    """Raised when an artifact manifest, scaler schema, path, or SHA-256 digest is invalid."""


class ArtifactNotAvailableError(RecommendationError, RuntimeError):
    """Raised when required `.onnx` weights or `onnxruntime` runtime dependencies are absent."""


def _validate_non_empty_str(value: str, *, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} must be a non-empty string.")
    if "\x00" in cleaned or "\n" in cleaned or "\r" in cleaned:
        raise ValueError(f"{field_name} contains disallowed control characters.")
    return cleaned


def _validate_sha256_hex(value: str, *, field_name: str) -> str:
    cleaned = value.strip().lower()
    if not _SHA256_HEX_RE.fullmatch(cleaned):
        raise ValueError(f"{field_name} must be a 64-character hexadecimal SHA-256 digest.")
    return cleaned


class GoldScalerArtifact(_StrictModel):
    """Fitted `MinMaxScaler` metadata contract (`PRQ-04`); no default fitted weights exist."""

    feature_names: tuple[str, ...] = Field(min_length=1, max_length=256)
    data_min: tuple[FiniteFloat, ...] = Field(min_length=1, max_length=256)
    data_max: tuple[FiniteFloat, ...] = Field(min_length=1, max_length=256)
    feature_range: tuple[FiniteFloat, FiniteFloat] = (0.0, 1.0)
    scaler_sha256: Optional[str] = None

    @model_validator(mode="after")
    def validate_scaler_bounds(self) -> "GoldScalerArtifact":
        cleaned_names: list[str] = []
        seen: set[str] = set()
        for raw_name in self.feature_names:
            name = _validate_non_empty_str(raw_name, field_name="feature_names entry")
            if name in seen:
                raise ValueError(f"Duplicate feature name in scaler metadata: {name!r}.")
            seen.add(name)
            cleaned_names.append(name)
        object.__setattr__(self, "feature_names", tuple(cleaned_names))

        count = len(self.feature_names)
        if len(self.data_min) != count or len(self.data_max) != count:
            raise ValueError(
                "feature_names, data_min, and data_max must have identical lengths "
                f"(got {count}, {len(self.data_min)}, {len(self.data_max)})."
            )

        for idx, (low, high) in enumerate(zip(self.data_min, self.data_max)):
            if high <= low:
                raise ValueError(
                    f"Scaler bounds must satisfy data_max > data_min for feature "
                    f"{self.feature_names[idx]!r} (got min={low}, max={high})."
                )

        if self.feature_range[1] <= self.feature_range[0]:
            raise ValueError("feature_range must satisfy feature_range[1] > feature_range[0].")

        if self.scaler_sha256 is not None:
            object.__setattr__(
                self,
                "scaler_sha256",
                _validate_sha256_hex(self.scaler_sha256, field_name="scaler_sha256"),
            )
        return self


class GoldModelArtifactManifest(_StrictModel):
    """Signed/verified manifest for an external Gold LSTM `.onnx` model bundle (`PRQ-04`)."""

    model_id: str = Field(min_length=1, max_length=128)
    model_version: str = Field(min_length=1, max_length=64)
    onnx_relative_path: str = Field(min_length=1, max_length=512)
    onnx_sha256: str = Field(min_length=64, max_length=64)
    feature_count: Literal[19] = GOLD_LSTM_EXPECTED_FEATURE_COUNT
    sequence_length: Literal[60] = GOLD_LSTM_EXPECTED_SEQUENCE_LENGTH
    forecast_horizon_days: Literal[30] = GOLD_LSTM_EXPECTED_FORECAST_HORIZON_DAYS
    scaler: GoldScalerArtifact

    @model_validator(mode="after")
    def validate_manifest(self) -> "GoldModelArtifactManifest":
        object.__setattr__(
            self, "model_id", _validate_non_empty_str(self.model_id, field_name="model_id")
        )
        object.__setattr__(
            self,
            "model_version",
            _validate_non_empty_str(self.model_version, field_name="model_version"),
        )
        object.__setattr__(
            self,
            "onnx_sha256",
            _validate_sha256_hex(self.onnx_sha256, field_name="onnx_sha256"),
        )

        raw_path = _validate_non_empty_str(
            self.onnx_relative_path, field_name="onnx_relative_path"
        )
        posix_path = PurePosixPath(raw_path.replace("\\", "/"))
        win_path = PureWindowsPath(raw_path)
        if (
            raw_path.startswith(("/", "\\"))
            or ":" in raw_path
            or posix_path.is_absolute()
            or win_path.is_absolute()
            or ".." in posix_path.parts
            or ".." in win_path.parts
        ):
            raise ValueError(
                "onnx_relative_path must be a relative path inside allowed_base_dir without '..' or drive/root prefixes."
            )
        if posix_path.suffix.lower() != ".onnx":
            raise ValueError("onnx_relative_path must reference an '.onnx' model artifact.")
        object.__setattr__(self, "onnx_relative_path", raw_path)

        if len(self.scaler.feature_names) != self.feature_count:
            raise ValueError(
                f"scaler.feature_names length ({len(self.scaler.feature_names)}) must match "
                f"feature_count ({self.feature_count})."
            )
        return self


@runtime_checkable
class GoldForwardInferenceProvider(Protocol):
    """Protocol implemented only once external `.onnx` weights and `onnxruntime` are provisioned."""

    def predict_forward_30d(
        self,
        *,
        current_price: float,
        feature_window: Sequence[Sequence[float]],
    ) -> GoldForwardInput:
        """Return caller-facing 30-day forward forecast inputs (or raise if unavailable)."""
        ...


def compute_file_sha256(path: Path) -> str:
    """Compute lowercase hexadecimal SHA-256 digest using bounded chunk reads."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def verify_gold_artifact_bundle(
    manifest: GoldModelArtifactManifest,
    *,
    allowed_base_dir: Path,
    require_onnxruntime: bool = True,
) -> Path:
    """Verify `.onnx` artifact confinement, existence, SHA-256 digest, and runtime availability.

    Fails closed (`ArtifactNotAvailableError` / `ArtifactValidationError`) rather than
    fabricating forecasts whenever model files or `onnxruntime` are missing.
    """
    base_path = Path(allowed_base_dir)
    if not base_path.exists() or not base_path.is_dir():
        raise ArtifactNotAvailableError(
            f"Artifact base directory does not exist or is not a directory: {str(base_path)!r}."
        )

    resolved_base = base_path.resolve()
    rel_candidate = Path(manifest.onnx_relative_path)
    if rel_candidate.is_absolute() or ".." in rel_candidate.parts:
        raise ArtifactValidationError(
            "Artifact path escapes allowed_base_dir: relative path without '..' required."
        )

    resolved_artifact = (resolved_base / rel_candidate).resolve()
    try:
        resolved_artifact.relative_to(resolved_base)
    except ValueError as exc:
        raise ArtifactValidationError(
            "Resolved ONNX artifact path escapes allowed_base_dir."
        ) from exc

    if not resolved_artifact.exists() or not resolved_artifact.is_file():
        raise ArtifactNotAvailableError(
            f"ONNX model artifact not found at verified path {str(resolved_artifact)!r} (PRQ-04)."
        )

    actual_sha256 = compute_file_sha256(resolved_artifact)
    if actual_sha256 != manifest.onnx_sha256:
        raise ArtifactValidationError(
            f"ONNX artifact SHA-256 mismatch: expected {manifest.onnx_sha256}, got {actual_sha256}."
        )

    if require_onnxruntime and importlib.util.find_spec("onnxruntime") is None:
        raise ArtifactNotAvailableError(
            "onnxruntime is not installed in the runtime environment; Gold LSTM inference "
            "remains gated until PRQ-04 prerequisites are provisioned."
        )

    return resolved_artifact


__all__ = [
    "ArtifactNotAvailableError",
    "ArtifactValidationError",
    "GOLD_LSTM_EXPECTED_FEATURE_COUNT",
    "GOLD_LSTM_EXPECTED_FORECAST_HORIZON_DAYS",
    "GOLD_LSTM_EXPECTED_SEQUENCE_LENGTH",
    "GoldForwardInferenceProvider",
    "GoldModelArtifactManifest",
    "GoldScalerArtifact",
    "compute_file_sha256",
    "verify_gold_artifact_bundle",
]
