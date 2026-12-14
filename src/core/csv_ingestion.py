"""Robust CSV/manual provenance ingestion pipeline and provider adapters.

Implements zero-credential, non-fabricated implementations of `MarketDataProvider`
and `FundamentalFilingProvider` backed by audited CSV payloads or local files:
- Strict row-numbered schema, finite float, ISO date, and duplicate-date checks
- Canonical SHA-256 content digest and source provenance preservation
- Safe CSV size/row caps and optional base-directory path-traversal guard
- Direct integration with DEC-J01 normalizers, corporate-action adjuster, and
  point-in-time restatement resolver (`src/core/ingestion_contracts.py`)
"""

from __future__ import annotations

import csv
import hashlib
import io
import logging
import math
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Generic, Optional, TypeVar

from src.core.ingestion_contracts import (
    AdjustedMarketObservation,
    CorporateActionEvent,
    FundamentalFilingProvider,
    IngestionValidationError,
    MarketDataProvider,
    PointInTimeFilingRecord,
    PointInTimeResolutionResult,
    RawMarketObservation,
    adjust_series_for_corporate_actions,
    resolve_point_in_time_records,
)
from src.core.persistence import (
    AuditRunStatus,
    CalculationAuditRecord,
    IdempotencyConflictError,
    InputSnapshotRecord,
    PersistenceValidationError,
    UnitOfWork,
    compute_canonical_payload_digest,
    require_non_empty_tenant_id,
)

T = TypeVar("T")
logger = logging.getLogger("wealthvault.ingestion")

_DEFAULT_MAX_CSV_BYTES = 10_485_760
_DEFAULT_MAX_CSV_ROWS = 50_000
_DEFAULT_MAX_CSV_COLUMNS = 2_000
_FORMULA_TRIGGER_CHARS = ("=", "+", "-", "@", "\t", "\r")


def _validate_limits(max_bytes: int, max_rows: int) -> None:
    if (
        isinstance(max_bytes, bool)
        or isinstance(max_rows, bool)
        or max_bytes <= 0
        or max_rows <= 0
    ):
        raise IngestionValidationError("max_bytes and max_rows must be positive integers.")


def _validate_safe_metadata(
    value: str,
    *,
    field_name: str,
    row_num: Optional[int] = None,
    max_length: Optional[int] = None,
) -> str:
    prefix = f"Row {row_num}: " if row_num is not None else ""
    if not isinstance(value, str):
        raise IngestionValidationError(f"{prefix}{field_name!r} must be a string.")
    cleaned = value.strip()
    if not cleaned:
        raise IngestionValidationError(f"{prefix}blank {field_name!r}.")
    if max_length is not None and len(cleaned) > max_length:
        raise IngestionValidationError(
            f"{prefix}{field_name!r} exceeds maximum length of {max_length} characters."
        )
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise IngestionValidationError(
            f"{prefix}{field_name!r} contains disallowed control characters."
        )
    if cleaned.startswith(_FORMULA_TRIGGER_CHARS):
        raise IngestionValidationError(
            f"{prefix}{field_name!r} starts with a disallowed spreadsheet formula prefix."
        )
    return cleaned


def _run_observed_csv_parse(
    operation: str,
    parser: Callable[[], CsvIngestionBatch[T]],
) -> CsvIngestionBatch[T]:
    try:
        batch = parser()
    except IngestionValidationError as exc:
        logger.warning(
            "csv_ingestion_rejected operation=%s error_type=%s",
            operation,
            type(exc).__name__,
            extra={"operation": operation, "error_type": type(exc).__name__},
        )
        raise
    logger.info(
        "csv_ingestion_accepted operation=%s row_count=%s digest_sha256_prefix=%s",
        operation,
        batch.row_count,
        batch.content_digest_sha256[:12],
        extra={"operation": operation},
    )
    return batch


def sanitize_csv_export_cell(value: Any) -> str:
    """Escape leading spreadsheet formula triggers (`=`, `+`, `-`, `@`, `\\t`, `\\r`) per OWASP."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)):
            raise IngestionValidationError(f"Cannot export non-finite number: {value!r}.")
        return str(value)
    text = str(value).replace("\x00", "")
    stripped_leading = text.lstrip(" ")
    if text.startswith(_FORMULA_TRIGGER_CHARS) or stripped_leading.startswith(_FORMULA_TRIGGER_CHARS):
        return "'" + text
    return text


@dataclass(frozen=True)
class CsvIngestionBatch(Generic[T]):
    """Audited result of parsing and validating a CSV ingestion payload."""

    records: T
    row_count: int
    content_digest_sha256: str
    source_reference: str


def _read_bounded_csv(
    csv_text: str,
    *,
    required_columns: set[str],
    max_bytes: int = _DEFAULT_MAX_CSV_BYTES,
    max_rows: int = _DEFAULT_MAX_CSV_ROWS,
) -> tuple[list[tuple[int, dict[str, str]]], str]:
    _validate_limits(max_bytes, max_rows)
    if not isinstance(csv_text, str):
        raise IngestionValidationError("CSV payload must be text.")
    if len(csv_text) > max_bytes:
        raise IngestionValidationError(
            f"CSV payload exceeds max_bytes={max_bytes}."
        )
    if "\x00" in csv_text:
        raise IngestionValidationError("CSV payload contains NUL bytes.")
    raw_bytes = csv_text.encode("utf-8")
    if len(raw_bytes) > max_bytes:
        raise IngestionValidationError(
            f"CSV payload ({len(raw_bytes)} bytes) exceeds max_bytes={max_bytes}."
        )
    digest = hashlib.sha256(raw_bytes).hexdigest()
    # Strip optional UTF-8 BOM only for parsing while preserving exact raw_bytes digest above.
    stripped = csv_text.lstrip("\ufeff").strip()
    if not stripped:
        raise IngestionValidationError("CSV payload is empty.")

    try:
        reader = csv.DictReader(io.StringIO(stripped), restval=None)
        if not reader.fieldnames:
            raise IngestionValidationError("CSV header row is missing.")
        if len(reader.fieldnames) > _DEFAULT_MAX_CSV_COLUMNS:
            raise IngestionValidationError(
                f"CSV header count exceeds maximum allowed columns ({_DEFAULT_MAX_CSV_COLUMNS})."
            )
        normalized_headers = [h.strip() if h else "" for h in reader.fieldnames]
        if any(not h for h in normalized_headers) or len(set(normalized_headers)) != len(
            normalized_headers
        ):
            raise IngestionValidationError("CSV headers must be non-empty and unique.")
        for header in normalized_headers:
            _validate_safe_metadata(header, field_name="header", max_length=128)
        reader.fieldnames = normalized_headers

        missing = sorted(required_columns - set(normalized_headers))
        if missing:
            raise IngestionValidationError(f"CSV missing required column(s): {missing}.")

        rows: list[tuple[int, dict[str, str]]] = []
        for row_num, raw_row in enumerate(reader, start=2):
            if len(rows) >= max_rows:
                raise IngestionValidationError(f"CSV row count exceeds max_rows={max_rows}.")
            if None in raw_row:
                raise IngestionValidationError(
                    f"Row {row_num}: unexpected extra columns relative to CSV header."
                )
            if any(v is None for v in raw_row.values()):
                raise IngestionValidationError(
                    f"Row {row_num}: missing expected columns relative to CSV header."
                )
            clean_row = {k: v.strip() for k, v in raw_row.items() if k is not None and v is not None}
            rows.append((row_num, clean_row))
    except csv.Error as exc:
        raise IngestionValidationError(f"Malformed CSV syntax: {exc}") from exc

    if not rows:
        raise IngestionValidationError("CSV contains header only and zero data rows.")
    return rows, digest


def _parse_iso_date(raw: str, *, row_num: int, col: str) -> date:
    if not raw:
        raise IngestionValidationError(f"Row {row_num}: missing required date column {col!r}.")
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise IngestionValidationError(
            f"Row {row_num}: invalid ISO date {raw!r} in column {col!r}."
        ) from exc


def _parse_finite_float(
    raw: str,
    *,
    row_num: int,
    col: str,
    allow_blank: bool = False,
) -> Optional[float]:
    if not raw:
        if allow_blank:
            return None
        raise IngestionValidationError(f"Row {row_num}: missing required numeric column {col!r}.")
    if "_" in raw:
        raise IngestionValidationError(
            f"Row {row_num}: invalid float {raw!r} in column {col!r}."
        )
    try:
        val = float(raw)
    except ValueError as exc:
        raise IngestionValidationError(
            f"Row {row_num}: invalid float {raw!r} in column {col!r}."
        ) from exc
    if not math.isfinite(val):
        raise IngestionValidationError(
            f"Row {row_num}: non-finite value {raw!r} in column {col!r}."
        )
    return 0.0 if val == 0.0 else val


def parse_market_prices_csv(
    csv_text: str,
    *,
    default_source_reference: str = "CSV_MARKET_FEED",
    max_bytes: int = _DEFAULT_MAX_CSV_BYTES,
    max_rows: int = _DEFAULT_MAX_CSV_ROWS,
) -> CsvIngestionBatch[dict[str, list[RawMarketObservation]]]:
    """Parse market close/share-count CSV into symbol-keyed `RawMarketObservation` lists."""

    def _parse() -> CsvIngestionBatch[dict[str, list[RawMarketObservation]]]:
        default_src = _validate_safe_metadata(
            default_source_reference,
            field_name="default_source_reference",
            max_length=128,
        )
        rows, digest = _read_bounded_csv(
            csv_text,
            required_columns={"symbol", "trade_date", "raw_close"},
            max_bytes=max_bytes,
            max_rows=max_rows,
        )
        grouped: dict[str, list[RawMarketObservation]] = {}
        seen_keys: set[tuple[str, date]] = set()

        for row_num, row in rows:
            symbol = _validate_safe_metadata(
                row["symbol"], field_name="symbol", row_num=row_num, max_length=64
            ).upper()
            t_date = _parse_iso_date(row["trade_date"], row_num=row_num, col="trade_date")
            if (symbol, t_date) in seen_keys:
                raise IngestionValidationError(
                    f"Row {row_num}: duplicate price row for ({symbol}, {t_date.isoformat()})."
                )
            seen_keys.add((symbol, t_date))
            raw_close = _parse_finite_float(row["raw_close"], row_num=row_num, col="raw_close")
            assert raw_close is not None
            raw_shares = _parse_finite_float(
                row.get("raw_shares_outstanding", ""),
                row_num=row_num,
                col="raw_shares_outstanding",
                allow_blank=True,
            )
            raw_src = row.get("source_reference", "")
            src_ref = (
                _validate_safe_metadata(
                    raw_src, field_name="source_reference", row_num=row_num, max_length=128
                )
                if raw_src
                else default_src
            )
            try:
                obs = RawMarketObservation(
                    trade_date=t_date,
                    raw_close=raw_close,
                    raw_shares_outstanding=raw_shares,
                    source_reference=src_ref,
                )
            except IngestionValidationError as exc:
                raise IngestionValidationError(f"Row {row_num}: {exc}") from exc
            grouped.setdefault(symbol, []).append(obs)

        for symbol in grouped:
            grouped[symbol].sort(key=lambda o: o.trade_date)

        return CsvIngestionBatch(
            records=grouped,
            row_count=len(rows),
            content_digest_sha256=digest,
            source_reference=default_src,
        )

    return _run_observed_csv_parse("parse_market_prices_csv", _parse)


def parse_corporate_actions_csv(
    csv_text: str,
    *,
    default_source_reference: str = "CSV_CORP_ACTIONS",
    max_bytes: int = _DEFAULT_MAX_CSV_BYTES,
    max_rows: int = _DEFAULT_MAX_CSV_ROWS,
) -> CsvIngestionBatch[dict[str, list[CorporateActionEvent]]]:
    """Parse corporate-action CSV into symbol-keyed `CorporateActionEvent` lists."""

    def _parse() -> CsvIngestionBatch[dict[str, list[CorporateActionEvent]]]:
        default_src = _validate_safe_metadata(
            default_source_reference,
            field_name="default_source_reference",
            max_length=128,
        )
        rows, digest = _read_bounded_csv(
            csv_text,
            required_columns={"symbol", "ex_date", "ratio_new_per_old", "action_type"},
            max_bytes=max_bytes,
            max_rows=max_rows,
        )
        grouped: dict[str, list[CorporateActionEvent]] = {}
        allowed_types = {"SPLIT", "BONUS", "CONSOLIDATION"}
        seen_actions: set[tuple[str, date, str]] = set()

        for row_num, row in rows:
            symbol = _validate_safe_metadata(
                row["symbol"], field_name="symbol", row_num=row_num, max_length=64
            ).upper()
            ex_dt = _parse_iso_date(row["ex_date"], row_num=row_num, col="ex_date")
            ratio = _parse_finite_float(
                row["ratio_new_per_old"], row_num=row_num, col="ratio_new_per_old"
            )
            assert ratio is not None
            act_type = _validate_safe_metadata(
                row["action_type"], field_name="action_type", row_num=row_num, max_length=32
            ).upper()
            if act_type not in allowed_types:
                raise IngestionValidationError(
                    f"Row {row_num}: invalid action_type {act_type!r}; expected {sorted(allowed_types)}."
                )
            action_key = (symbol, ex_dt, act_type)
            if action_key in seen_actions:
                raise IngestionValidationError(
                    f"Row {row_num}: duplicate corporate action ({symbol}, {ex_dt.isoformat()}, {act_type})."
                )
            seen_actions.add(action_key)
            raw_src = row.get("source_reference", "")
            src_ref = (
                _validate_safe_metadata(
                    raw_src, field_name="source_reference", row_num=row_num, max_length=128
                )
                if raw_src
                else default_src
            )
            try:
                evt = CorporateActionEvent(
                    ex_date=ex_dt,
                    ratio_new_per_old=ratio,
                    action_type=act_type,  # type: ignore[arg-type]
                    source_reference=src_ref,
                )
            except IngestionValidationError as exc:
                raise IngestionValidationError(f"Row {row_num}: {exc}") from exc
            grouped.setdefault(symbol, []).append(evt)

        for symbol in grouped:
            grouped[symbol].sort(key=lambda e: e.ex_date)

        return CsvIngestionBatch(
            records=grouped,
            row_count=len(rows),
            content_digest_sha256=digest,
            source_reference=default_src,
        )

    return _run_observed_csv_parse("parse_corporate_actions_csv", _parse)


def parse_point_in_time_filings_csv(
    csv_text: str,
    *,
    default_source_reference: str = "CSV_FILING_FEED",
    max_bytes: int = _DEFAULT_MAX_CSV_BYTES,
    max_rows: int = _DEFAULT_MAX_CSV_ROWS,
) -> CsvIngestionBatch[list[PointInTimeFilingRecord]]:
    """Parse versioned point-in-time filing CSV rows preserving numeric metrics."""

    def _parse() -> CsvIngestionBatch[list[PointInTimeFilingRecord]]:
        default_src = _validate_safe_metadata(
            default_source_reference,
            field_name="default_source_reference",
            max_length=128,
        )
        required = {"entity_id", "period_end", "statement_basis", "available_as_of"}
        rows, digest = _read_bounded_csv(
            csv_text,
            required_columns=required,
            max_bytes=max_bytes,
            max_rows=max_rows,
        )
        meta_cols = required | {"restatement_sequence", "source_reference"}
        out: list[PointInTimeFilingRecord] = []
        seen_filings: set[tuple[str, date, str, int]] = set()

        for row_num, row in rows:
            entity_id = _validate_safe_metadata(
                row["entity_id"], field_name="entity_id", row_num=row_num, max_length=64
            )
            basis = _validate_safe_metadata(
                row["statement_basis"],
                field_name="statement_basis",
                row_num=row_num,
                max_length=32,
            ).upper()
            period_end = _parse_iso_date(row["period_end"], row_num=row_num, col="period_end")
            avail_dt = _parse_iso_date(
                row["available_as_of"], row_num=row_num, col="available_as_of"
            )
            raw_seq = row.get("restatement_sequence", "")
            if raw_seq:
                if not (raw_seq.isascii() and raw_seq.isdigit()):
                    raise IngestionValidationError(
                        f"Row {row_num}: invalid restatement_sequence {raw_seq!r}."
                    )
                restatement_seq = int(raw_seq)
            else:
                restatement_seq = 0
            filing_key = (entity_id, period_end, basis, restatement_seq)
            if filing_key in seen_filings:
                raise IngestionValidationError(
                    f"Row {row_num}: duplicate filing record for ({entity_id}, {period_end.isoformat()}, {basis}, seq={restatement_seq})."
                )
            seen_filings.add(filing_key)
            raw_src = row.get("source_reference", "")
            src_ref = (
                _validate_safe_metadata(
                    raw_src, field_name="source_reference", row_num=row_num, max_length=128
                )
                if raw_src
                else default_src
            )

            payload: dict[str, Any] = {}
            for col, raw_val in row.items():
                if col in meta_cols:
                    continue
                if raw_val == "":
                    payload[col] = None
                else:
                    payload[col] = _parse_finite_float(
                        raw_val, row_num=row_num, col=col, allow_blank=False
                    )

            try:
                rec = PointInTimeFilingRecord(
                    entity_id=entity_id,
                    period_end=period_end,
                    statement_basis=basis,
                    available_as_of=avail_dt,
                    restatement_sequence=restatement_seq,
                    source_reference=src_ref,
                    payload=payload,
                )
            except IngestionValidationError as exc:
                raise IngestionValidationError(f"Row {row_num}: {exc}") from exc
            out.append(rec)

        return CsvIngestionBatch(
            records=out,
            row_count=len(rows),
            content_digest_sha256=digest,
            source_reference=default_src,
        )

    return _run_observed_csv_parse("parse_point_in_time_filings_csv", _parse)


def _resolve_and_read_safe_file(
    path: Path,
    *,
    allowed_base_dir: Optional[Path] = None,
    max_bytes: int = _DEFAULT_MAX_CSV_BYTES,
) -> tuple[Path, str]:
    _validate_limits(max_bytes, 1)
    resolved = path.resolve()
    if allowed_base_dir is not None:
        base_resolved = allowed_base_dir.resolve()
        try:
            resolved.relative_to(base_resolved)
        except ValueError as exc:
            raise IngestionValidationError(
                f"Path {path} escapes allowed_base_dir {allowed_base_dir}."
            ) from exc
    if not resolved.is_file():
        raise IngestionValidationError(f"CSV file not found: {resolved}")
    file_size = resolved.stat().st_size
    if file_size > max_bytes:
        raise IngestionValidationError(
            f"CSV file {resolved.name} ({file_size} bytes) exceeds max_bytes={max_bytes}."
        )
    try:
        return resolved, resolved.read_bytes().decode("utf-8")
    except UnicodeDecodeError as exc:
        raise IngestionValidationError(
            f"CSV file {resolved.name} is not valid UTF-8: {exc}"
        ) from exc


class CsvMarketDataProvider:
    """Zero-credential `MarketDataProvider` backed by validated CSV market/action data."""

    def __init__(
        self,
        *,
        prices_by_symbol: dict[str, list[RawMarketObservation]],
        actions_by_symbol: Optional[dict[str, list[CorporateActionEvent]]] = None,
        price_batch_digest: Optional[str] = None,
        actions_batch_digest: Optional[str] = None,
    ) -> None:
        self._prices = {k.upper(): list(v) for k, v in prices_by_symbol.items()}
        self._actions = {
            k.upper(): list(v) for k, v in (actions_by_symbol or {}).items()
        }
        self.price_batch_digest = price_batch_digest
        self.actions_batch_digest = actions_batch_digest

    @classmethod
    def from_csv_texts(
        cls,
        prices_csv: str,
        *,
        actions_csv: Optional[str] = None,
        source_reference: str = "CSV_MARKET_FEED",
        max_bytes: int = _DEFAULT_MAX_CSV_BYTES,
        max_rows: int = _DEFAULT_MAX_CSV_ROWS,
    ) -> "CsvMarketDataProvider":
        price_batch = parse_market_prices_csv(
            prices_csv,
            default_source_reference=source_reference,
            max_bytes=max_bytes,
            max_rows=max_rows,
        )
        actions_map: dict[str, list[CorporateActionEvent]] = {}
        act_digest: Optional[str] = None
        if actions_csv is not None and actions_csv.strip():
            act_batch = parse_corporate_actions_csv(
                actions_csv,
                default_source_reference=source_reference,
                max_bytes=max_bytes,
                max_rows=max_rows,
            )
            actions_map = act_batch.records
            act_digest = act_batch.content_digest_sha256
        return cls(
            prices_by_symbol=price_batch.records,
            actions_by_symbol=actions_map,
            price_batch_digest=price_batch.content_digest_sha256,
            actions_batch_digest=act_digest,
        )

    @classmethod
    def from_files(
        cls,
        prices_path: Path,
        *,
        actions_path: Optional[Path] = None,
        allowed_base_dir: Optional[Path] = None,
        max_bytes: int = _DEFAULT_MAX_CSV_BYTES,
        max_rows: int = _DEFAULT_MAX_CSV_ROWS,
    ) -> "CsvMarketDataProvider":
        p_file, prices_csv = _resolve_and_read_safe_file(
            prices_path, allowed_base_dir=allowed_base_dir, max_bytes=max_bytes
        )
        actions_csv: Optional[str] = None
        if actions_path is not None:
            _, actions_csv = _resolve_and_read_safe_file(
                actions_path, allowed_base_dir=allowed_base_dir, max_bytes=max_bytes
            )
        return cls.from_csv_texts(
            prices_csv,
            actions_csv=actions_csv,
            source_reference=p_file.name,
            max_bytes=max_bytes,
            max_rows=max_rows,
        )

    def fetch_price_history(
        self,
        symbol: str,
        *,
        start_date: date,
        end_date: date,
    ) -> list[RawMarketObservation]:
        """Return unfabricated raw market observations within `[start_date, end_date]`."""
        cleaned_symbol = _validate_safe_metadata(
            symbol, field_name="symbol", max_length=64
        ).upper()
        if start_date > end_date:
            raise IngestionValidationError("start_date cannot exceed end_date.")
        return [
            obs
            for obs in self._prices.get(cleaned_symbol, [])
            if start_date <= obs.trade_date <= end_date
        ]

    def fetch_corporate_actions(
        self,
        symbol: str,
        *,
        start_date: date,
        end_date: date,
    ) -> list[CorporateActionEvent]:
        """Return corporate actions whose `ex_date` falls in `[start_date, end_date]`."""
        cleaned_symbol = _validate_safe_metadata(
            symbol, field_name="symbol", max_length=64
        ).upper()
        if start_date > end_date:
            raise IngestionValidationError("start_date cannot exceed end_date.")
        return [
            evt
            for evt in self._actions.get(cleaned_symbol, [])
            if start_date <= evt.ex_date <= end_date
        ]

    def fetch_adjusted_price_history(
        self,
        symbol: str,
        *,
        start_date: date,
        end_date: date,
        as_of_date: Optional[date] = None,
    ) -> list[AdjustedMarketObservation]:
        """Return split/bonus-adjusted observations without future price or action leakage."""
        cleaned_symbol = _validate_safe_metadata(
            symbol, field_name="symbol", max_length=64
        ).upper()
        if start_date > end_date:
            raise IngestionValidationError("start_date cannot exceed end_date.")
        cutoff = as_of_date or end_date
        effective_end = min(end_date, cutoff)
        if effective_end < start_date:
            return []
        raw = self.fetch_price_history(cleaned_symbol, start_date=start_date, end_date=effective_end)
        actions = [
            evt
            for evt in self._actions.get(cleaned_symbol, [])
            if evt.ex_date <= cutoff
        ]
        return adjust_series_for_corporate_actions(raw, actions)


class CsvFundamentalFilingProvider:
    """Zero-credential `FundamentalFilingProvider` backed by point-in-time filing CSVs."""

    def __init__(
        self,
        filings: list[PointInTimeFilingRecord],
        *,
        content_digest_sha256: Optional[str] = None,
    ) -> None:
        self._filings = list(filings)
        self.content_digest_sha256 = content_digest_sha256

    @classmethod
    def from_csv_text(
        cls,
        filings_csv: str,
        *,
        source_reference: str = "CSV_FILING_FEED",
        max_bytes: int = _DEFAULT_MAX_CSV_BYTES,
        max_rows: int = _DEFAULT_MAX_CSV_ROWS,
    ) -> "CsvFundamentalFilingProvider":
        batch = parse_point_in_time_filings_csv(
            filings_csv,
            default_source_reference=source_reference,
            max_bytes=max_bytes,
            max_rows=max_rows,
        )
        return cls(batch.records, content_digest_sha256=batch.content_digest_sha256)

    @classmethod
    def from_file(
        cls,
        filings_path: Path,
        *,
        allowed_base_dir: Optional[Path] = None,
        max_bytes: int = _DEFAULT_MAX_CSV_BYTES,
        max_rows: int = _DEFAULT_MAX_CSV_ROWS,
    ) -> "CsvFundamentalFilingProvider":
        f_file, text = _resolve_and_read_safe_file(
            filings_path, allowed_base_dir=allowed_base_dir, max_bytes=max_bytes
        )
        return cls.from_csv_text(
            text,
            source_reference=f_file.name,
            max_bytes=max_bytes,
            max_rows=max_rows,
        )

    def fetch_filings(
        self,
        entity_id: str,
        *,
        as_of_date: date,
    ) -> list[PointInTimeFilingRecord]:
        """Return resolved non-leaking filings strictly public on or before `as_of_date`."""
        return self.resolve_filings(entity_id, as_of_date=as_of_date).resolved_records

    def resolve_filings(
        self,
        entity_id: str,
        *,
        as_of_date: date,
    ) -> PointInTimeResolutionResult:
        """Return full point-in-time resolution including future/superseded audit logs."""
        cleaned_entity = _validate_safe_metadata(
            entity_id, field_name="entity_id", max_length=64
        )
        scoped = [r for r in self._filings if r.entity_id == cleaned_entity]
        return resolve_point_in_time_records(scoped, as_of_date=as_of_date)


@dataclass(frozen=True)
class FilingBatchPersistenceResult:
    """Transactional outcome of persisting a tenant-attributed PIT filing batch."""

    audit_record: CalculationAuditRecord
    snapshots_persisted: int
    replayed: bool


def persist_filing_batch(
    uow: UnitOfWork,
    *,
    tenant_id: str,
    batch: CsvIngestionBatch[list[PointInTimeFilingRecord]],
    source_domain: str = "fundamental_filing",
    idempotency_key: Optional[str] = None,
    request_id: Optional[str] = None,
) -> FilingBatchPersistenceResult:
    """Atomically record audit ledger + immutable PIT snapshots within an active `UnitOfWork`.

    Must be invoked inside an active `with uow:` context; callers commit via `uow.commit()`.
    Any validation or uniqueness error propagates so `uow` rolls back the entire batch
    without leaving partial rows persisted.
    """
    operation = "persist_filing_batch"
    try:
        cleaned_tenant = require_non_empty_tenant_id(tenant_id)
        cleaned_domain = _validate_safe_metadata(
            source_domain, field_name="source_domain", max_length=64
        )
        cleaned_src = _validate_safe_metadata(
            batch.source_reference, field_name="source_reference", max_length=128
        )
        if not batch.records:
            raise IngestionValidationError("Cannot persist an empty filing batch.")
        cleaned_digest = batch.content_digest_sha256.strip().lower()
        if len(cleaned_digest) != 64 or any(ch not in "0123456789abcdef" for ch in cleaned_digest):
            raise IngestionValidationError(
                "Filing batch content_digest_sha256 must be a valid 64-character hex digest."
            )
        cleaned_idemp: Optional[str] = None
        if idempotency_key is not None:
            cleaned_idemp = idempotency_key.strip()
            if not cleaned_idemp or len(cleaned_idemp) > 128:
                raise IngestionValidationError(
                    "idempotency_key must be 1..128 non-whitespace characters."
                )
            if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned_idemp):
                raise IngestionValidationError(
                    "idempotency_key contains disallowed control characters."
                )
        cleaned_req_id: Optional[str] = None
        if request_id is not None:
            cleaned_req_id = request_id.strip()
            if not cleaned_req_id or len(cleaned_req_id) > 64:
                raise IngestionValidationError(
                    "request_id must be 1..64 non-whitespace characters."
                )
            if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned_req_id):
                raise IngestionValidationError(
                    "request_id contains disallowed control characters."
                )
        entities = {r.entity_id for r in batch.records}
        subject_id = batch.records[0].entity_id if len(entities) == 1 else f"multi:{len(entities)}"
        max_avail = max(r.available_as_of for r in batch.records)
        if isinstance(max_avail, datetime):
            max_avail = max_avail.date()

        audit_candidate = CalculationAuditRecord(
            tenant_id=cleaned_tenant,
            engine_name="csv_filing_ingestion",
            engine_version="1.0.0",
            config_version="pit_input_snapshot_v1",
            input_digest_sha256=cleaned_digest,
            as_of_date=max_avail,
            status=AuditRunStatus.SUCCEEDED,
            request_id=cleaned_req_id,
            subject_id=subject_id[:128],
            idempotency_key=cleaned_idemp,
            outputs_json={
                "row_count": len(batch.records),
                "entity_count": len(entities),
                "source_domain": cleaned_domain,
                "source_reference": cleaned_src,
            },
        )
        saved_audit = uow.audit_ledger.record_run(audit_candidate)
        if saved_audit.audit_id != audit_candidate.audit_id:
            logger.info(
                "filing_batch_replayed tenant_id=%s audit_id=%s digest_sha256_prefix=%s",
                cleaned_tenant,
                saved_audit.audit_id,
                cleaned_digest[:12],
                extra={
                    "operation": operation,
                    "tenant_id": cleaned_tenant,
                    "audit_id": saved_audit.audit_id,
                },
            )
            return FilingBatchPersistenceResult(
                audit_record=saved_audit,
                snapshots_persisted=0,
                replayed=True,
            )

        for rec in batch.records:
            payload_digest = compute_canonical_payload_digest(rec.payload)
            uow.input_snapshots.save_snapshot(
                InputSnapshotRecord(
                    tenant_id=cleaned_tenant,
                    entity_id=rec.entity_id,
                    source_domain=cleaned_domain,
                    period_end=rec.period_end,
                    available_as_of=rec.available_as_of,
                    statement_basis=rec.statement_basis,
                    restatement_sequence=rec.restatement_sequence,
                    payload_digest_sha256=payload_digest,
                    normalized_payload_json=dict(rec.payload),
                )
            )

        logger.info(
            "filing_batch_persisted tenant_id=%s audit_id=%s snapshots_persisted=%s digest_sha256_prefix=%s",
            cleaned_tenant,
            saved_audit.audit_id,
            len(batch.records),
            cleaned_digest[:12],
            extra={
                "operation": operation,
                "tenant_id": cleaned_tenant,
                "audit_id": saved_audit.audit_id,
            },
        )
        return FilingBatchPersistenceResult(
            audit_record=saved_audit,
            snapshots_persisted=len(batch.records),
            replayed=False,
        )
    except (IngestionValidationError, IdempotencyConflictError, PersistenceValidationError) as exc:
        logger.warning(
            "filing_batch_rejected operation=%s error_type=%s",
            operation,
            type(exc).__name__,
            extra={"operation": operation, "error_type": type(exc).__name__},
        )
        raise


assert isinstance(CsvMarketDataProvider(prices_by_symbol={}), MarketDataProvider)
assert isinstance(CsvFundamentalFilingProvider(filings=[]), FundamentalFilingProvider)
