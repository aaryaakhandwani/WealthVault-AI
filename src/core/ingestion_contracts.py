"""Vendor-neutral ETL normalization, point-in-time resolution, and corporate-action contracts.

Grounded strictly in established WealthVault-AI specifications:
- `docs/smart-liquidation/phase-2-alpha-calibration-and-etl-audit.md` (DEC-J01 ETL rules)
- `finance/FINANCE ENGINE V1 multi investment (1).docx` (§09.1, §18.1, §20.1–20.3)

No market-data vendor SDK, credentials, or synthetic price/FX values are introduced.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from enum import Enum
from typing import Any, Literal, Optional, Protocol, Sequence, runtime_checkable


class IngestionValidationError(ValueError):
    """Raised when ETL inputs violate explicit unit, sign, finite, or date contracts."""


class DrawdownInputConvention(str, Enum):
    """Explicit upstream drawdown sign and scale conventions (`DEC-J01`)."""

    SIGNED_DECIMAL = "SIGNED_DECIMAL"        # [-1.0, 0.0], e.g. -0.25 -> 0.25
    SIGNED_PERCENT = "SIGNED_PERCENT"        # [-100.0, 0.0], e.g. -25.0 -> 0.25
    MAGNITUDE_DECIMAL = "MAGNITUDE_DECIMAL"  # [0.0, 1.0], e.g. 0.25 -> 0.25
    MAGNITUDE_PERCENT = "MAGNITUDE_PERCENT"  # [0.0, 100.0], e.g. 25.0 -> 0.25


class RateInputUnit(str, Enum):
    """Explicit upstream rate units (`tax_rate`, `rebalance_threshold`)."""

    DECIMAL = "DECIMAL"                      # [0.0, 1.0], e.g. 0.15
    PERCENTAGE_POINTS = "PERCENTAGE_POINTS"  # [0.0, 100.0], e.g. 15.0 -> 0.15


def _check_finite_real(value: Any, *, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise IngestionValidationError(
            f"{field_name} must be a finite real number, got {type(value).__name__}."
        )
    numeric = float(value)
    if not math.isfinite(numeric):
        raise IngestionValidationError(f"{field_name} must be finite, got {value!r}.")
    return 0.0 if numeric == 0.0 else numeric


def normalize_drawdown_magnitude(
    raw_value: Any,
    *,
    convention: DrawdownInputConvention,
) -> float:
    """Convert an explicitly typed upstream drawdown to non-negative `[0.0, 1.0]` magnitude."""
    val = _check_finite_real(raw_value, field_name="raw_value")
    if convention == DrawdownInputConvention.SIGNED_DECIMAL:
        if val < -1.0 or val > 0.0:
            raise IngestionValidationError(
                f"SIGNED_DECIMAL drawdown must lie in [-1.0, 0.0], got {val}."
            )
        return 0.0 if val == 0.0 else abs(val)
    if convention == DrawdownInputConvention.SIGNED_PERCENT:
        if val < -100.0 or val > 0.0:
            raise IngestionValidationError(
                f"SIGNED_PERCENT drawdown must lie in [-100.0, 0.0], got {val}."
            )
        return 0.0 if val == 0.0 else abs(val) / 100.0
    if convention == DrawdownInputConvention.MAGNITUDE_DECIMAL:
        if val < 0.0 or val > 1.0:
            raise IngestionValidationError(
                f"MAGNITUDE_DECIMAL drawdown must lie in [0.0, 1.0], got {val}."
            )
        return val
    if convention == DrawdownInputConvention.MAGNITUDE_PERCENT:
        if val < 0.0 or val > 100.0:
            raise IngestionValidationError(
                f"MAGNITUDE_PERCENT drawdown must lie in [0.0, 100.0], got {val}."
            )
        return 0.0 if val == 0.0 else val / 100.0
    raise IngestionValidationError(f"Unsupported drawdown convention: {convention!r}.")


def normalize_rate_decimal(
    raw_value: Any,
    *,
    unit: RateInputUnit,
    field_name: str = "rate",
) -> float:
    """Convert an explicitly typed rate/threshold (`DECIMAL` or `PERCENTAGE_POINTS`) to `[0.0, 1.0]`."""
    val = _check_finite_real(raw_value, field_name=field_name)
    if unit == RateInputUnit.DECIMAL:
        if val < 0.0 or val > 1.0:
            raise IngestionValidationError(
                f"{field_name} in DECIMAL units must lie in [0.0, 1.0], got {val}."
            )
        return val
    if unit == RateInputUnit.PERCENTAGE_POINTS:
        if val < 0.0 or val > 100.0:
            raise IngestionValidationError(
                f"{field_name} in PERCENTAGE_POINTS must lie in [0.0, 100.0], got {val}."
            )
        return 0.0 if val == 0.0 else val / 100.0
    raise IngestionValidationError(f"Unsupported rate unit: {unit!r}.")


@dataclass(frozen=True)
class CorporateActionEvent:
    """Split, bonus issue, or share-consolidation event (`FINANCE ENGINE V1` §20.3)."""

    ex_date: date
    ratio_new_per_old: float
    action_type: Literal["SPLIT", "BONUS", "CONSOLIDATION"]
    source_reference: str

    def __post_init__(self) -> None:
        ratio = _check_finite_real(self.ratio_new_per_old, field_name="ratio_new_per_old")
        if ratio <= 0.0:
            raise IngestionValidationError("ratio_new_per_old must be > 0.")
        if not self.source_reference.strip():
            raise IngestionValidationError("source_reference must be non-empty.")
        object.__setattr__(self, "ratio_new_per_old", ratio)


@dataclass(frozen=True)
class RawMarketObservation:
    """Raw market observation prior to corporate-action adjustment."""

    trade_date: date
    raw_close: float
    raw_shares_outstanding: Optional[float] = None
    source_reference: str = "MARKET_FEED"

    def __post_init__(self) -> None:
        close = _check_finite_real(self.raw_close, field_name="raw_close")
        if close <= 0.0:
            raise IngestionValidationError("raw_close must be > 0.")
        object.__setattr__(self, "raw_close", close)
        if self.raw_shares_outstanding is not None:
            shares = _check_finite_real(
                self.raw_shares_outstanding, field_name="raw_shares_outstanding"
            )
            if shares <= 0.0:
                raise IngestionValidationError("raw_shares_outstanding must be > 0.")
            object.__setattr__(self, "raw_shares_outstanding", shares)


@dataclass(frozen=True)
class AdjustedMarketObservation:
    """Corporate-action adjusted close and share count preserving market-cap invariance."""

    trade_date: date
    raw_close: float
    adjusted_close: float
    raw_shares_outstanding: Optional[float]
    adjusted_shares_outstanding: Optional[float]
    cumulative_share_factor: float
    adjustment_applied: bool


def adjust_series_for_corporate_actions(
    observations: Sequence[RawMarketObservation],
    actions: Sequence[CorporateActionEvent],
) -> list[AdjustedMarketObservation]:
    """Back-adjust historical prices (`/ factor`) and shares (`* factor`) for splits/bonuses."""
    sorted_obs = sorted(observations, key=lambda o: o.trade_date)
    adjusted: list[AdjustedMarketObservation] = []
    for obs in sorted_obs:
        factor = 1.0
        for act in actions:
            if act.ex_date > obs.trade_date:
                factor *= act.ratio_new_per_old
        adj_close = obs.raw_close / factor
        adj_shares = (
            obs.raw_shares_outstanding * factor
            if obs.raw_shares_outstanding is not None
            else None
        )
        adjusted.append(
            AdjustedMarketObservation(
                trade_date=obs.trade_date,
                raw_close=obs.raw_close,
                adjusted_close=adj_close,
                raw_shares_outstanding=obs.raw_shares_outstanding,
                adjusted_shares_outstanding=adj_shares,
                cumulative_share_factor=factor,
                adjustment_applied=factor != 1.0,
            )
        )
    return adjusted


@dataclass(frozen=True)
class PointInTimeFilingRecord:
    """Versioned point-in-time filing record with explicit public availability date."""

    entity_id: str
    period_end: date
    statement_basis: str
    available_as_of: date
    restatement_sequence: int = 0
    source_reference: str = "FILING_FEED"
    payload: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.entity_id.strip() or not self.statement_basis.strip():
            raise IngestionValidationError("entity_id and statement_basis must be non-empty.")
        if self.available_as_of < self.period_end:
            raise IngestionValidationError(
                "available_as_of cannot predate period_end."
            )
        if isinstance(self.restatement_sequence, bool) or self.restatement_sequence < 0:
            raise IngestionValidationError("restatement_sequence must be an integer >= 0.")


@dataclass(frozen=True)
class PointInTimeResolutionResult:
    """Resolved non-leaking filing records plus full exclusion & restatement audit logs."""

    resolved_records: list[PointInTimeFilingRecord]
    excluded_future_records: list[PointInTimeFilingRecord]
    superseded_restatements: list[PointInTimeFilingRecord]


def resolve_point_in_time_records(
    records: Sequence[PointInTimeFilingRecord],
    *,
    as_of_date: date,
) -> PointInTimeResolutionResult:
    """Enforce `available_as_of <= as_of_date` and resolve restatements deterministically."""
    eligible: list[PointInTimeFilingRecord] = []
    future: list[PointInTimeFilingRecord] = []

    for rec in records:
        if rec.available_as_of <= as_of_date:
            eligible.append(rec)
        else:
            future.append(rec)

    grouped: dict[tuple[str, date, str], list[PointInTimeFilingRecord]] = {}
    for rec in eligible:
        key = (rec.entity_id, rec.period_end, rec.statement_basis)
        grouped.setdefault(key, []).append(rec)

    resolved: list[PointInTimeFilingRecord] = []
    superseded: list[PointInTimeFilingRecord] = []
    for key in sorted(grouped.keys()):
        versions = sorted(
            grouped[key],
            key=lambda r: (r.available_as_of, r.restatement_sequence, r.source_reference),
        )
        resolved.append(versions[-1])
        superseded.extend(versions[:-1])

    return PointInTimeResolutionResult(
        resolved_records=resolved,
        excluded_future_records=future,
        superseded_restatements=superseded,
    )


@runtime_checkable
class MarketDataProvider(Protocol):
    """Vendor-agnostic protocol for fetching point-in-time market prices & corporate actions."""

    def fetch_price_history(
        self,
        symbol: str,
        *,
        start_date: date,
        end_date: date,
    ) -> list[RawMarketObservation]:
        """Return chronological raw market observations without fabricating missing bars."""
        ...

    def fetch_corporate_actions(
        self,
        symbol: str,
        *,
        start_date: date,
        end_date: date,
    ) -> list[CorporateActionEvent]:
        """Return split/bonus/consolidation events over `[start_date, end_date]`."""
        ...


@runtime_checkable
class FundamentalFilingProvider(Protocol):
    """Vendor-agnostic protocol for point-in-time financial statement retrieval."""

    def fetch_filings(
        self,
        entity_id: str,
        *,
        as_of_date: date,
    ) -> list[PointInTimeFilingRecord]:
        """Return filings strictly public on or before `as_of_date`."""
        ...
