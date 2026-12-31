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
    resolve_point_in_time_records,
)

T = TypeVar("T")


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
    if not retryable_exceptions:
        raise ValueError("retryable_exceptions must contain at least one exception class.")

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
        clean_symbol = symbol.strip().upper()
        if not clean_symbol:
            raise IngestionValidationError("symbol must be non-empty.")
        if end_date < start_date:
            raise IngestionValidationError("end_date must be >= start_date.")

        rows = retry_with_backoff(
            lambda: self._provider.fetch_price_history(
                clean_symbol, start_date=start_date, end_date=end_date
            ),
            max_attempts=self._max_attempts,
            base_delay_seconds=self._base_delay_seconds,
            max_delay_seconds=self._max_delay_seconds,
            retryable_exceptions=self._retryable_exceptions,
            sleep_fn=self._sleep_fn,
        )

        seen_dates: set[date] = set()
        for obs in rows:
            if obs.trade_date < start_date or obs.trade_date > end_date:
                raise IngestionValidationError(
                    f"Observation trade_date {obs.trade_date} outside requested window "
                    f"[{start_date}, {end_date}]."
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
        clean_symbol = symbol.strip().upper()
        if not clean_symbol:
            raise IngestionValidationError("symbol must be non-empty.")
        if end_date < start_date:
            raise IngestionValidationError("end_date must be >= start_date.")

        events = retry_with_backoff(
            lambda: self._provider.fetch_corporate_actions(
                clean_symbol, start_date=start_date, end_date=end_date
            ),
            max_attempts=self._max_attempts,
            base_delay_seconds=self._base_delay_seconds,
            max_delay_seconds=self._max_delay_seconds,
            retryable_exceptions=self._retryable_exceptions,
            sleep_fn=self._sleep_fn,
        )

        seen_keys: set[tuple[date, str]] = set()
        for ev in events:
            if ev.ex_date < start_date or ev.ex_date > end_date:
                raise IngestionValidationError(
                    f"Corporate action ex_date {ev.ex_date} outside requested window "
                    f"[{start_date}, {end_date}]."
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
        clean_entity = entity_id.strip().upper()
        if not clean_entity:
            raise IngestionValidationError("entity_id must be non-empty.")

        records = retry_with_backoff(
            lambda: self._provider.fetch_filings(clean_entity, as_of_date=as_of_date),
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

        resolution = resolve_point_in_time_records(records, as_of_date=as_of_date)
        if self._reject_lookahead and resolution.excluded_future_records:
            future_dates = [r.available_as_of.isoformat() for r in resolution.excluded_future_records]
            raise IngestionValidationError(
                f"Provider violated point-in-time contract for {clean_entity!r}: "
                f"returned filing(s) after as_of_date={as_of_date.isoformat()} ({future_dates})."
            )
        return resolution.resolved_records


__all__ = [
    "ValidatedFundamentalFilingProvider",
    "ValidatedMarketDataProvider",
    "retry_with_backoff",
]
