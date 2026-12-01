"""Neutral factor weight container (see Spec Section 8 for the regime weights it excludes).

Holds one caller-supplied weight per ``FactorName`` after technical validation only.
No default weights, regime tables, sum-to-one requirement or rescaling are provided;
weight normalization and urgency adjustment depend on pending decisions DEC-B01 and
DEC-B02. The rule that weights must be non-negative is a technical convention that
assumes factor signs are applied elsewhere (DEC-A01); it must be revisited if that
decision encodes sign in the weights.
"""

from dataclasses import dataclass
import math
from types import MappingProxyType
from typing import Any, Mapping

from src.liquidation.exceptions import LiquidationValidationError
from src.liquidation.factors import FactorName


def _validate_weights(weights: Mapping[FactorName, float]) -> dict[FactorName, float]:
    """Technical validation only; returns a new dict with -0.0 canonicalized."""
    if not isinstance(weights, Mapping):
        raise LiquidationValidationError("Weights must be a mapping of FactorName to number.")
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
            raise LiquidationValidationError(f"Weight for {name.name} must be a real number.")
        numeric = float(value)
        if not math.isfinite(numeric):
            raise LiquidationValidationError(f"Weight for {name.name} must be finite.")
        if numeric < 0.0:
            raise LiquidationValidationError(f"Weight for {name.name} must be non-negative.")
        validated[name] = 0.0 if numeric == 0.0 else numeric

    try:
        total = math.fsum(validated.values())
    except OverflowError:
        total = math.inf
    if not math.isfinite(total) or total <= 0.0:
        raise LiquidationValidationError(
            "Total of weights must be finite and strictly greater than zero."
        )
    return validated


@dataclass(frozen=True)
class FactorWeights:
    """Validated per-factor weights.

    Validation runs on every construction path, including the direct dataclass
    constructor and ``dataclasses.replace``. :meth:`from_mapping` is the intended
    entry point.

    Equality is by value over the weights. The hash is derived from the same
    contents, so equal instances hash equally and instances can be used in sets
    and as dict keys. ``copy``, ``deepcopy`` and ``pickle`` rebuild the instance
    through the validating constructor.
    """

    _weights: Mapping[FactorName, float]

    def __post_init__(self) -> None:
        object.__setattr__(self, "_weights", MappingProxyType(_validate_weights(self._weights)))

    @classmethod
    def from_mapping(cls, weights: Mapping[FactorName, float]) -> "FactorWeights":
        """Validate and store a weight for exactly each ``FactorName``.

        Raises:
            LiquidationValidationError: If ``weights`` is not a mapping, on
                missing/extra keys, non-real, bool, non-finite or negative values,
                or a non-positive total.
        """
        return cls(_weights=weights)

    def __reduce__(self) -> tuple[Any, ...]:
        return (type(self), (dict(self._weights),))

    def __hash__(self) -> int:
        return hash(frozenset(self._weights.items()))

    def __getitem__(self, name: FactorName) -> float:
        return self._weights[name]

    def as_mapping(self) -> Mapping[FactorName, float]:
        """Read-only view of the weights."""
        return self._weights

    @property
    def total(self) -> float:
        """Sum of all weights (not required to equal 1.0)."""
        return math.fsum(self._weights.values())
