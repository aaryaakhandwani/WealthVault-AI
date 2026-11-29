"""Neutral factor weight container (see Spec Section 8 for the regime weights it excludes).

Holds one caller-supplied weight per ``FactorName`` after technical validation only.
No default weights, regime tables, sum-to-one requirement or rescaling are provided;
weight normalization and urgency adjustment depend on pending decisions DEC-B01 and
DEC-B02.
"""

from dataclasses import dataclass
import math
from types import MappingProxyType
from typing import Mapping

from src.liquidation.exceptions import LiquidationValidationError
from src.liquidation.factors import FactorName


@dataclass(frozen=True)
class FactorWeights:
    """Validated per-factor weights. Construct via :meth:`from_mapping`."""

    _weights: Mapping[FactorName, float]

    @classmethod
    def from_mapping(cls, weights: Mapping[FactorName, float]) -> "FactorWeights":
        """Validate and store a weight for exactly each ``FactorName``.

        Raises:
            LiquidationValidationError: On missing/extra keys, non-real, bool,
                non-finite or negative values, or a non-positive total.
        """
        keys = set(weights.keys())
        expected = set(FactorName)
        if not all(isinstance(k, FactorName) for k in keys):
            raise LiquidationValidationError("Weight keys must be FactorName members.")
        missing = expected - keys
        extra = keys - expected
        if missing:
            names = ", ".join(sorted(m.name for m in missing))
            raise LiquidationValidationError(f"Missing weights for: {names}.")
        if extra:
            raise LiquidationValidationError("Unexpected weight keys supplied.")

        validated: dict[FactorName, float] = {}
        for name in FactorName:
            value = weights[name]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise LiquidationValidationError(
                    f"Weight for {name.name} must be a real number."
                )
            numeric = float(value)
            if not math.isfinite(numeric):
                raise LiquidationValidationError(f"Weight for {name.name} must be finite.")
            if numeric < 0.0:
                raise LiquidationValidationError(
                    f"Weight for {name.name} must be non-negative."
                )
            validated[name] = 0.0 if numeric == 0.0 else numeric

        try:
            total = math.fsum(validated.values())
        except OverflowError:
            total = math.inf
        if not math.isfinite(total) or total <= 0.0:
            raise LiquidationValidationError(
                "Total of weights must be finite and strictly greater than zero."
            )
        return cls(_weights=MappingProxyType(validated))

    def __getitem__(self, name: FactorName) -> float:
        return self._weights[name]

    def as_mapping(self) -> Mapping[FactorName, float]:
        """Read-only view of the weights."""
        return self._weights

    @property
    def total(self) -> float:
        """Sum of all weights (not required to equal 1.0)."""
        return math.fsum(self._weights.values())
