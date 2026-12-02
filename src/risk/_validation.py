"""Shared validation helpers for the WealthVault-AI quantitative risk engine."""

from __future__ import annotations

import math
from typing import Iterable

from src.risk.exceptions import RiskValidationError


def canonical_zero(value: float) -> float:
    """Normalize IEEE-754 negative zero to positive zero."""
    return 0.0 if value == 0.0 else float(value)


def validate_finite_number(value: object, *, field_name: str) -> float:
    """Validate that a value is a real finite float/int (never bool, NaN, or inf)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RiskValidationError(f"{field_name} must be a real number, got {type(value).__name__}.")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise RiskValidationError(f"{field_name} must be finite, got {value!r}.")
    return canonical_zero(numeric)


def validate_positive_int(value: object, *, field_name: str, minimum: int = 1) -> int:
    """Validate that a value is an integer >= minimum (rejecting booleans)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise RiskValidationError(f"{field_name} must be an integer, got {type(value).__name__}.")
    if value < minimum:
        raise RiskValidationError(f"{field_name} must be >= {minimum}, got {value}.")
    return int(value)


def validate_non_empty_string_key(key: object, *, container_name: str) -> str:
    """Validate that a mapping key is a non-empty string."""
    if not isinstance(key, str) or not key.strip():
        raise RiskValidationError(f"{container_name} keys must be non-empty strings.")
    return key


def validate_float_sequence(
    values: Iterable[object],
    *,
    field_name: str,
    min_length: int = 1,
    strictly_positive: bool = False,
    non_negative: bool = False,
) -> list[float]:
    """Convert an iterable into a validated list of finite floats."""
    if isinstance(values, (str, bytes)) or not isinstance(values, Iterable):
        raise RiskValidationError(
            f"{field_name} must be a numeric sequence, got {type(values).__name__}."
        )

    result: list[float] = []
    for idx, item in enumerate(values):
        numeric = validate_finite_number(item, field_name=f"{field_name}[{idx}]")
        if strictly_positive and numeric <= 0.0:
            raise RiskValidationError(f"{field_name}[{idx}] must be > 0, got {numeric}.")
        if non_negative and numeric < 0.0:
            raise RiskValidationError(f"{field_name}[{idx}] must be >= 0, got {numeric}.")
        result.append(numeric)

    if len(result) < min_length:
        raise RiskValidationError(
            f"{field_name} requires at least {min_length} element(s), got {len(result)}."
        )
    return result
