"""Provider-neutral retry and invariant-validating wrappers for ingestion adapters.

These wrappers enforce bounded retries, date-window containment, chronological
ordering, duplicate rejection, and point-in-time (no-lookahead) invariants for
any future vendor adapter conforming to `MarketDataProvider` or
`FundamentalFilingProvider` — without introducing vendor SDKs, credentials, or
fabricated market/filing data.
"""

from __future__ import annotations

import math
import time
from datetime import date
from typing import Callable, TypeVar

from src.core.ingestion_contracts import (
    CorporateActionEvent,
    FundamentalFilingProvider,
    IngestionValidationError,
    MarketDataProvider,
    PointInTimeFilingRecord,
    RawMarketObservation,
    _check_non_empty_text,
    _check_strict_date,
    resolve_point_in_time_records,
)

T = TypeVar("T")


def _validate_retry_config(
    *,
    max_attempts: int,
    base_delay_seconds: float,
    max_delay_seconds: float,
    retryable_exceptions: tuple[type[BaseException], ...],
) -> None:
    if isinstance(max_attempts, bool) or max_attempts < 1:
        raise ValueError("max_attempts must be an integer >= 1.")
    if (
        isinstance(base_delay_seconds, bool)
        or not math.isfinite(base_delay_seconds)
        or base_delay_seconds < 0.0
    ):
        raise ValueError("base_delay_seconds must be a finite number >= 0.0.")
    if (
        isinstance(max_delay_seconds, bool)
        or not math.isfinite(max_delay_seconds)
        or max_delay_seconds < base_delay_seconds
    ):
        raise ValueError("max_delay_seconds must be finite and >= base_delay_seconds.")
    if not retryable_exceptions or not all(
        isinstance(exc_type, type) and issubclass(exc_type, BaseException)
        for exc_type in retryable_exceptions
    ):
        raise ValueError("retryable_exceptions must contain one or more BaseException subclasses.")


def retry_with_backoff(
    operation: Callable[[], T],
    *,
    max_attempts: int = 3,
    base_delay_seconds: float = 0.25,
    max_delay_seconds: float = 5.0,
    retryable_exceptions: tuple[type[BaseException], ...] = (TimeoutError, ConnectionError),
    sleep_fn: Callable[[float], None] = time.sleep,
) -> T:
    """Execute `operation` with bounded exponential backoff on explicit retryable errors."""
    _validate_retry_config(
        max_attempts=max_attempts,
        base_delay_seconds=base_delay_seconds,
        max_delay_seconds=max_delay_seconds,
        retryable_exceptions=retryable_exceptions,
    )

    attempt = 1
    while True:
        try:
            return operation()
        except retryable_exceptions:
            if attempt >= max_attempts:
                raise
            delay = min(base_delay_seconds * (2.0 ** (attempt - 1)), max_delay_seconds)
            if delay > 0.0:
                sleep_fn(delay)
            attempt += 1


class ValidatedMarketDataProvider:
    """Provider-neutral wrapper enforcing retry, window, ordering, and deduplication invariants."""

    def __init__(
        self,
        provider: MarketDataProvider,
        *,
        max_attempts: int = 3,
        base_delay_seconds: float = 0.25,
        max_delay_seconds: float = 5.0,
        retryable_exceptions: tuple[type[BaseException], ...] = (TimeoutError, ConnectionError),
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        _validate_retry_config(
            max_attempts=max_attempts,
            base_delay_seconds=base_delay_seconds,
            max_delay_seconds=max_delay_seconds,
            retryable_exceptions=retryable_exceptions,
        )
        self._provider = provider
        self._max_attempts = max_attempts
        self._base_delay_seconds = base_delay_seconds
        self._max_delay_seconds = max_delay_seconds
        self._retryable_exceptions = retryable_exceptions
        self._sleep_fn = sleep_fn

    def fetch_price_history(
        self,
        symbol: str,
        *,
        start_date: date,
        end_date: date,
    ) -> list[RawMarketObservation]:
        clean_symbol = _check_non_empty_text(symbol, field_name="symbol").upper()
        checked_start = _check_strict_date(start_date, field_name="start_date")
        checked_end = _check_strict_date(end_date, field_name="end_date")
        if checked_end < checked_start:
            raise IngestionValidationError("end_date must be >= start_date.")

        rows = retry_with_backoff(
            lambda: self._provider.fetch_price_history(
                clean_symbol, start_date=checked_start, end_date=checked_end
            ),
            max_attempts=self._max_attempts,
            base_delay_seconds=self._base_delay_seconds,
            max_delay_seconds=self._max_delay_seconds,
            retryable_exceptions=self._retryable_exceptions,
            sleep_fn=self._sleep_fn,
        )

        seen_dates: set[date] = set()
        for obs in rows:
            if obs.trade_date < checked_start or obs.trade_date > checked_end:
                raise IngestionValidationError(
                    f"Observation trade_date {obs.trade_date} outside requested window "
                    f"[{checked_start}, {checked_end}]."
                )
            if obs.trade_date in seen_dates:
                raise IngestionValidationError(
                    f"Duplicate trade_date {obs.trade_date} returned for {clean_symbol!r}."
                )
            seen_dates.add(obs.trade_date)

        return sorted(rows, key=lambda o: o.trade_date)

    def fetch_corporate_actions(
        self,
        symbol: str,
        *,
        start_date: date,
        end_date: date,
    ) -> list[CorporateActionEvent]:
        clean_symbol = _check_non_empty_text(symbol, field_name="symbol").upper()
        checked_start = _check_strict_date(start_date, field_name="start_date")
        checked_end = _check_strict_date(end_date, field_name="end_date")
        if checked_end < checked_start:
            raise IngestionValidationError("end_date must be >= start_date.")

        events = retry_with_backoff(
            lambda: self._provider.fetch_corporate_actions(
                clean_symbol, start_date=checked_start, end_date=checked_end
            ),
            max_attempts=self._max_attempts,
            base_delay_seconds=self._base_delay_seconds,
            max_delay_seconds=self._max_delay_seconds,
            retryable_exceptions=self._retryable_exceptions,
            sleep_fn=self._sleep_fn,
        )

        seen_keys: set[tuple[date, str]] = set()
        for ev in events:
            if ev.ex_date < checked_start or ev.ex_date > checked_end:
                raise IngestionValidationError(
                    f"Corporate action ex_date {ev.ex_date} outside requested window "
                    f"[{checked_start}, {checked_end}]."
                )
            key = (ev.ex_date, ev.action_type)
            if key in seen_keys:
                raise IngestionValidationError(
                    f"Duplicate corporate action {key!r} returned for {clean_symbol!r}."
                )
            seen_keys.add(key)

        return sorted(events, key=lambda e: (e.ex_date, e.action_type, e.source_reference))


class ValidatedFundamentalFilingProvider:
    """Provider-neutral wrapper enforcing retry, entity scoping, and zero lookahead leakage."""

    def __init__(
        self,
        provider: FundamentalFilingProvider,
        *,
        max_attempts: int = 3,
        base_delay_seconds: float = 0.25,
        max_delay_seconds: float = 5.0,
        retryable_exceptions: tuple[type[BaseException], ...] = (TimeoutError, ConnectionError),
        sleep_fn: Callable[[float], None] = time.sleep,
        reject_lookahead: bool = True,
    ) -> None:
        _validate_retry_config(
            max_attempts=max_attempts,
            base_delay_seconds=base_delay_seconds,
            max_delay_seconds=max_delay_seconds,
            retryable_exceptions=retryable_exceptions,
        )
        self._provider = provider
        self._max_attempts = max_attempts
        self._base_delay_seconds = base_delay_seconds
        self._max_delay_seconds = max_delay_seconds
        self._retryable_exceptions = retryable_exceptions
        self._sleep_fn = sleep_fn
        self._reject_lookahead = reject_lookahead

    def fetch_filings(
        self,
        entity_id: str,
        *,
        as_of_date: date,
    ) -> list[PointInTimeFilingRecord]:
        clean_entity = _check_non_empty_text(entity_id, field_name="entity_id").upper()
        checked_as_of = _check_strict_date(as_of_date, field_name="as_of_date")

        records = retry_with_backoff(
            lambda: self._provider.fetch_filings(clean_entity, as_of_date=checked_as_of),
            max_attempts=self._max_attempts,
            base_delay_seconds=self._base_delay_seconds,
            max_delay_seconds=self._max_delay_seconds,
            retryable_exceptions=self._retryable_exceptions,
            sleep_fn=self._sleep_fn,
        )

        for rec in records:
            if rec.entity_id.strip().upper() != clean_entity:
                raise IngestionValidationError(
                    f"Provider returned entity_id {rec.entity_id!r}; expected {clean_entity!r}."
                )

        resolution = resolve_point_in_time_records(records, as_of_date=checked_as_of)
        if self._reject_lookahead and resolution.excluded_future_records:
            future_dates = [r.available_as_of.isoformat() for r in resolution.excluded_future_records]
            raise IngestionValidationError(
                f"Provider violated point-in-time contract for {clean_entity!r}: "
                f"returned filing(s) after as_of_date={checked_as_of.isoformat()} ({future_dates})."
            )
        return resolution.resolved_records


__all__ = [
    "ValidatedFundamentalFilingProvider",
    "ValidatedMarketDataProvider",
    "retry_with_backoff",
]
