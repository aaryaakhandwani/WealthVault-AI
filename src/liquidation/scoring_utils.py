"""Neutral technical helpers for Phase 2 scoring.

Neither helper has a default limit or tolerance. Callers must supply them, because the
approved values depend on pending decisions (see ``policy.DecisionId``).
"""

import math
from typing import Mapping

from src.liquidation.exceptions import LiquidationValidationError


def _finite_real(value: float, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LiquidationValidationError(f"{name} must be a real number.")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise LiquidationValidationError(f"{name} must be finite.")
    return numeric


def _non_negative(value: float, name: str) -> float:
    numeric = _finite_real(value, name)
    if numeric < 0.0:
        raise LiquidationValidationError(f"{name} must be non-negative.")
    return numeric


def clip_symmetric(value: float, limit: float) -> float:
    """Clamp ``value`` to ``[-limit, +limit]``.

    Args:
        value: Finite real number to clamp.
        limit: Required finite, non-negative bound.

    Returns:
        The clamped value, with ``-0.0`` canonicalized to ``0.0``.
    """
    v = _finite_real(value, "value")
    lim = _non_negative(limit, "limit")
    clipped = min(lim, max(-lim, v))
    return 0.0 if clipped == 0.0 else clipped


def check_contribution_reconciliation(
    contributions: Mapping[str, float], total: float, *, tolerance: float
) -> None:
    """Verify that ``sum(contributions.values())`` matches ``total`` within ``tolerance``.

    Raises:
        LiquidationValidationError: If inputs are invalid or the absolute difference
            exceeds ``tolerance``.
    """
    tol = _non_negative(tolerance, "tolerance")
    target = _finite_real(total, "total")
    parts = [
        _finite_real(value, f"contribution '{key}'") for key, value in contributions.items()
    ]
    try:
        difference = abs(math.fsum(parts) - target)
    except OverflowError:
        difference = math.inf
    if difference > tol:
        raise LiquidationValidationError(
            f"Contributions do not reconcile with total: difference {difference} "
            f"exceeds tolerance {tol}."
        )
