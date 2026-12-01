"""Factor preparation for the Smart Liquidation Engine (Spec Sections 5 and 6).

Derives the six per-asset features and min-max normalizes each across the supplied
assets, keeping raw values alongside. Only Phase 1 ``compute_derived_metrics`` and
``min_max_normalize`` are used. No signs, weights, thresholds or unit conversions are
applied here; those depend on pending decisions (see ``policy.DecisionId``).

The caller decides which assets form the normalization set. Eligibility filtering is
intentionally not performed here.
"""

from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping, Optional, Sequence

from src.liquidation.calculations import compute_derived_metrics
from src.liquidation.exceptions import LiquidationValidationError
from src.liquidation.normalization import min_max_normalize
from src.liquidation.schemas import PortfolioAsset


class FactorName(str, Enum):
    """The six features normalized per Spec Sections 5 and 6."""

    LIQUIDITY = "liquidity"
    RISK = "risk"
    TAX = "tax"
    LOSS_PROBABILITY = "loss_probability"
    OPPORTUNITY_COST = "opportunity_cost"
    ADJUSTED_RETURN = "adjusted_return"


@dataclass(frozen=True)
class AssetFactors:
    """Raw and normalized factor values for one asset.

    ``raw`` values are ``None`` when the underlying inputs are missing. ``normalized``
    values are in ``[0.0, 1.0]`` with missing values mapped to ``0.5``.

    Equality is by value and the hash is derived from the same contents, so equal
    instances hash equally. ``copy``, ``deepcopy`` and ``pickle`` rebuild the
    instance through the constructor.
    """

    asset_id: str
    raw: Mapping[FactorName, Optional[float]]
    normalized: Mapping[FactorName, float]

    def __post_init__(self) -> None:
        object.__setattr__(self, "raw", MappingProxyType(dict(self.raw)))
        object.__setattr__(self, "normalized", MappingProxyType(dict(self.normalized)))

    def __reduce__(self) -> tuple[Any, ...]:
        return (type(self), (self.asset_id, dict(self.raw), dict(self.normalized)))

    def __hash__(self) -> int:
        return hash(
            (
                self.asset_id,
                frozenset(self.raw.items()),
                frozenset(self.normalized.items()),
            )
        )


@dataclass(frozen=True)
class FactorTable:
    """Ordered collection of ``AssetFactors`` rows.

    Equality and hashing are by value over the rows (the table is hashable
    because every row is).
    """

    rows: tuple[AssetFactors, ...]

    @property
    def asset_ids(self) -> tuple[str, ...]:
        return tuple(row.asset_id for row in self.rows)

    def __len__(self) -> int:
        return len(self.rows)

    def get(self, asset_id: str) -> AssetFactors:
        """Return the row for ``asset_id`` or raise ``LiquidationValidationError``."""
        for row in self.rows:
            if row.asset_id == asset_id:
                return row
        raise LiquidationValidationError(f"Unknown asset_id '{asset_id}' in factor table.")


def prepare_factors(assets: Sequence[PortfolioAsset]) -> FactorTable:
    """Derive and normalize the six features for ``assets`` without mutating them.

    Normalization is per-factor across the supplied assets in input order, using the
    Phase 1 semantics (missing -> 0.5, equal values -> 0.5, single asset -> 0.5).
    An empty input returns an empty table.

    Caveat (DEC-J01): raw and normalized RISK, TAX and OPPORTUNITY_COST values are
    provisional. They pass the unresolved drawdown sign, tax-rate unit and horizon
    unit conventions through unchanged from Phase 1. Once DEC-J01 is decided, these
    columns may change meaning (the min-max result is recomputed from a different
    composite, not merely inverted or rescaled), so do not treat them as final
    scoring inputs before then.

    Raises:
        LiquidationValidationError: If any element is not a ``PortfolioAsset`` or an
            ``asset_id`` is duplicated.
    """
    asset_list = list(assets)
    seen: set[str] = set()
    for asset in asset_list:
        if not isinstance(asset, PortfolioAsset):
            raise LiquidationValidationError(
                f"assets must contain PortfolioAsset instances, got {type(asset).__name__}."
            )
        if asset.asset_id in seen:
            raise LiquidationValidationError(f"Duplicate asset_id '{asset.asset_id}'.")
        seen.add(asset.asset_id)

    raw_rows: list[dict[FactorName, Optional[float]]] = []
    for asset in asset_list:
        metrics = compute_derived_metrics(asset)
        raw_rows.append(
            {
                FactorName.LIQUIDITY: asset.liquidity,
                FactorName.RISK: metrics.risk,
                FactorName.TAX: metrics.tax,
                FactorName.LOSS_PROBABILITY: asset.loss_probability,
                FactorName.OPPORTUNITY_COST: metrics.opportunity_cost,
                FactorName.ADJUSTED_RETURN: metrics.adjusted_return,
            }
        )

    columns = {
        name: min_max_normalize([row[name] for row in raw_rows]) for name in FactorName
    }

    rows = tuple(
        AssetFactors(
            asset_id=asset.asset_id,
            raw=raw_rows[i],
            normalized={name: columns[name][i] for name in FactorName},
        )
        for i, asset in enumerate(asset_list)
    )
    return FactorTable(rows=rows)
