"""Tests for audited CSV market, corporate-action, and point-in-time filing ingestion."""

from __future__ import annotations

import hashlib
from datetime import date
from pathlib import Path

import pytest

from src.core.csv_ingestion import (
    CsvFundamentalFilingProvider,
    CsvMarketDataProvider,
    parse_corporate_actions_csv,
    parse_market_prices_csv,
    parse_point_in_time_filings_csv,
    sanitize_csv_export_cell,
)
from src.core.ingestion_contracts import (
    FundamentalFilingProvider,
    IngestionValidationError,
    MarketDataProvider,
)


def test_csv_market_data_provider_parses_adjusts_and_guards_paths(tmp_path: Path) -> None:
    """Verify CSV market + split loading, SHA-256 provenance, BOM, and path-traversal jail."""
    prices_csv = (
        "\ufeffsymbol,trade_date,raw_close,raw_shares_outstanding,source_reference\n"
        "tcs,2026-02-27,2000.0,100.0,NSE_BHAV\n"
        "tcs,2026-03-02,1010.0,200.0,NSE_BHAV\n"
    )
    actions_csv = (
        "symbol,ex_date,ratio_new_per_old,action_type,source_reference\n"
        "tcs,2026-03-01,2.0,SPLIT,NSE_CA\n"
    )
    p_file = tmp_path / "prices.csv"
    a_file = tmp_path / "actions.csv"
    p_file.write_bytes(prices_csv.encode("utf-8"))
    a_file.write_bytes(actions_csv.encode("utf-8"))

    provider = CsvMarketDataProvider.from_files(
        p_file, actions_path=a_file, allowed_base_dir=tmp_path
    )
    assert isinstance(provider, MarketDataProvider)
    expected_digest = hashlib.sha256(prices_csv.encode("utf-8")).hexdigest()
    assert provider.price_batch_digest == expected_digest

    adjusted = provider.fetch_adjusted_price_history(
        "TCS", start_date=date(2026, 2, 1), end_date=date(2026, 3, 15)
    )
    assert len(adjusted) == 2
    assert adjusted[0].adjusted_close == pytest.approx(1000.0)
    assert adjusted[0].adjusted_shares_outstanding == pytest.approx(200.0)
    assert adjusted[1].adjusted_close == pytest.approx(1010.0)

    # Point-in-time as_of_date prevents future corporate action AND future price leakage
    pre_split = provider.fetch_adjusted_price_history(
        "TCS",
        start_date=date(2026, 2, 1),
        end_date=date(2026, 3, 15),
        as_of_date=date(2026, 2, 28),
    )
    assert len(pre_split) == 1
    assert pre_split[0].adjusted_close == pytest.approx(2000.0)
    assert pre_split[0].adjustment_applied is False

    # Path traversal outside allowed_base_dir (direct or relative ..) rejected
    outside = tmp_path.parent / "outside.csv"
    with pytest.raises(IngestionValidationError, match="escapes allowed_base_dir"):
        CsvMarketDataProvider.from_files(outside, allowed_base_dir=tmp_path)
    with pytest.raises(IngestionValidationError, match="escapes allowed_base_dir"):
        CsvMarketDataProvider.from_files(tmp_path / ".." / "outside.csv", allowed_base_dir=tmp_path)

    # Missing file rejected cleanly
    with pytest.raises(IngestionValidationError, match="not found"):
        CsvMarketDataProvider.from_files(tmp_path / "missing.csv", allowed_base_dir=tmp_path)


def test_csv_bounds_empty_and_malformed_inputs_rejected(tmp_path: Path) -> None:
    """Verify CSV byte/row caps, empty/header-only inputs, and malformed dates/numbers."""
    # Empty, whitespace-only, header-only
    for bad in ("", "   \n  ", "symbol,trade_date,raw_close\n"):
        with pytest.raises(IngestionValidationError):
            parse_market_prices_csv(bad)

    # Byte size limit on text and file-on-disk
    big_csv = "symbol,trade_date,raw_close\n" + ("TCS,2026-03-01,100.0\n" * 10)
    with pytest.raises(IngestionValidationError, match="max_bytes"):
        parse_market_prices_csv(big_csv, max_bytes=64)

    big_file = tmp_path / "too_big.csv"
    big_file.write_text(big_csv, encoding="utf-8")
    with pytest.raises(IngestionValidationError, match="max_bytes"):
        CsvMarketDataProvider.from_files(big_file, allowed_base_dir=tmp_path, max_bytes=64)

    # Row limit
    three_rows = (
        "symbol,trade_date,raw_close\n"
        "TCS,2026-03-01,100.0\n"
        "TCS,2026-03-02,101.0\n"
        "TCS,2026-03-03,102.0\n"
    )
    with pytest.raises(IngestionValidationError, match="max_rows"):
        parse_market_prices_csv(three_rows, max_rows=2)

    # Malformed dates & non-numeric/non-finite/non-positive numbers
    with pytest.raises(IngestionValidationError, match="invalid ISO date"):
        parse_market_prices_csv("symbol,trade_date,raw_close\nTCS,2026-02-30,100.0\n")
    with pytest.raises(IngestionValidationError, match="invalid float"):
        parse_market_prices_csv("symbol,trade_date,raw_close\nTCS,2026-03-01,abc\n")
    with pytest.raises(IngestionValidationError, match="non-finite value"):
        parse_market_prices_csv("symbol,trade_date,raw_close\nTCS,2026-03-01,inf\n")
    with pytest.raises(IngestionValidationError, match="raw_close must be > 0"):
        parse_market_prices_csv("symbol,trade_date,raw_close\nTCS,2026-03-01,-10.0\n")

    # Non-UTF8 file and NUL bytes rejected cleanly
    bad_bytes_file = tmp_path / "binary.csv"
    bad_bytes_file.write_bytes(b"\xff\xfe\x00bad")
    with pytest.raises(IngestionValidationError, match="not valid UTF-8"):
        CsvMarketDataProvider.from_files(bad_bytes_file, allowed_base_dir=tmp_path)
    with pytest.raises(IngestionValidationError, match="NUL"):
        parse_market_prices_csv("symbol,trade_date,raw_close\nTCS\x00,2026-03-01,100.0\n")


def test_csv_duplicate_checks_and_header_validation() -> None:
    """Reject duplicate price rows, duplicate corporate actions, duplicate headers, and extra cols."""
    with pytest.raises(IngestionValidationError, match="duplicate price row"):
        parse_market_prices_csv(
            "symbol,trade_date,raw_close\n"
            "TCS,2026-03-01,100.0\n"
            "TCS,2026-03-01,101.0\n"
        )
    with pytest.raises(IngestionValidationError, match="duplicate corporate action"):
        parse_corporate_actions_csv(
            "symbol,ex_date,ratio_new_per_old,action_type\n"
            "TCS,2026-03-01,2.0,SPLIT\n"
            "tcs,2026-03-01,2.0,split\n"
        )
    with pytest.raises(IngestionValidationError, match="missing required column"):
        parse_market_prices_csv("symbol,trade_date\nTCS,2026-03-01\n")
    with pytest.raises(IngestionValidationError, match="non-empty and unique"):
        parse_market_prices_csv("symbol,trade_date,raw_close,symbol\nTCS,2026-03-01,10,X\n")
    with pytest.raises(IngestionValidationError, match="unexpected extra columns"):
        parse_market_prices_csv("symbol,trade_date,raw_close\nTCS,2026-03-01,10,EXTRA\n")


def test_csv_formula_injection_and_export_safety() -> None:
    """Block spreadsheet formula prefixes on ingestion metadata and neutralize on export."""
    for malicious in ("=cmd|'/C calc'!A0", "+1+1", "-1+1", "@SUM(1+1)*cmd"):
        with pytest.raises(IngestionValidationError, match="formula prefix"):
            parse_market_prices_csv(f"symbol,trade_date,raw_close\n{malicious},2026-03-01,100.0\n")
        with pytest.raises(IngestionValidationError, match="formula prefix"):
            parse_market_prices_csv(
                f"symbol,trade_date,raw_close,source_reference\nTCS,2026-03-01,100.0,{malicious}\n"
            )

    assert sanitize_csv_export_cell("=HYPERLINK(\"http://evil\")") == "'=HYPERLINK(\"http://evil\")"
    assert sanitize_csv_export_cell("  +cmd|calc") == "'  +cmd|calc"
    assert sanitize_csv_export_cell("@SUM(A1:A2)") == "'@SUM(A1:A2)"
    assert sanitize_csv_export_cell("\t=1+1") == "'\t=1+1"
    assert sanitize_csv_export_cell("-2+3") == "'-2+3"
    assert sanitize_csv_export_cell("NSE_BHAV") == "NSE_BHAV"
    assert sanitize_csv_export_cell(123.45) == "123.45"
    assert sanitize_csv_export_cell(None) == ""
    with pytest.raises(IngestionValidationError, match="non-finite"):
        sanitize_csv_export_cell(float("nan"))


def test_csv_fundamental_filing_provider_pit_and_restatements(tmp_path: Path) -> None:
    """Verify PIT filtering, restatement resolution, blank-as-None, and duplicate filing checks."""
    filings_csv = (
        "entity_id,period_end,statement_basis,available_as_of,restatement_sequence,source_reference,revenue,inventory\n"
        "TCS,2026-03-31,CONSOLIDATED,2026-04-20,0,AR-ORIG,250000,\n"
        "TCS,2026-03-31,CONSOLIDATED,2026-05-15,1,AR-RESTATE,251000,120\n"
        "TCS,2026-03-31,CONSOLIDATED,2026-09-01,2,AR-FUTURE,252000,125\n"
    )
    f_file = tmp_path / "filings.csv"
    f_file.write_bytes(filings_csv.encode("utf-8"))
    provider = CsvFundamentalFilingProvider.from_file(f_file, allowed_base_dir=tmp_path)
    assert isinstance(provider, FundamentalFilingProvider)
    assert provider.content_digest_sha256 == hashlib.sha256(filings_csv.encode("utf-8")).hexdigest()

    apr = provider.fetch_filings("TCS", as_of_date=date(2026, 4, 30))
    assert len(apr) == 1
    assert apr[0].source_reference == "AR-ORIG"
    assert apr[0].payload["inventory"] is None  # Blank stays None, never zero!

    jun = provider.resolve_filings("TCS", as_of_date=date(2026, 6, 30))
    assert jun.resolved_records[0].source_reference == "AR-RESTATE"
    assert jun.resolved_records[0].payload["inventory"] == 120.0
    assert [r.source_reference for r in jun.superseded_restatements] == ["AR-ORIG"]
    assert [r.source_reference for r in jun.excluded_future_records] == ["AR-FUTURE"]

    # Duplicate restatement sequence for same entity/period/basis rejected
    dup_csv = (
        "entity_id,period_end,statement_basis,available_as_of,restatement_sequence,revenue\n"
        "TCS,2026-03-31,CONSOLIDATED,2026-04-20,0,250000\n"
        "TCS,2026-03-31,CONSOLIDATED,2026-04-25,0,250000\n"
    )
    with pytest.raises(IngestionValidationError, match="duplicate filing record"):
        parse_point_in_time_filings_csv(dup_csv)


def test_csv_numeric_underscores_and_corporate_action_exdate_boundaries() -> None:
    """Reject Python underscore literals and verify ex_date boundary + consolidation invariance."""
    with pytest.raises(IngestionValidationError, match="invalid float"):
        parse_market_prices_csv("symbol,trade_date,raw_close\nTCS,2026-03-01,1_000.0\n")
    with pytest.raises(IngestionValidationError, match="invalid restatement_sequence"):
        parse_point_in_time_filings_csv(
            "entity_id,period_end,statement_basis,available_as_of,restatement_sequence,revenue\n"
            "TCS,2026-03-31,CONSOLIDATED,2026-04-20,1_0,250000\n"
        )

    # ex_date == trade_date must NOT back-adjust that day's price; consolidation preserves market cap
    prices = (
        "symbol,trade_date,raw_close,raw_shares_outstanding\n"
        "XYZ,2026-03-01,50.0,1000.0\n"
        "XYZ,2026-03-02,250.0,200.0\n"
    )
    actions = (
        "symbol,ex_date,ratio_new_per_old,action_type\n"
        "XYZ,2026-03-02,0.2,CONSOLIDATION\n"
    )
    provider = CsvMarketDataProvider.from_csv_texts(prices, actions_csv=actions)
    adj = provider.fetch_adjusted_price_history(
        "XYZ", start_date=date(2026, 3, 1), end_date=date(2026, 3, 2)
    )
    # 2026-03-01 (< ex_date) is back-adjusted: 50 / 0.2 = 250, shares 1000 * 0.2 = 200 (invariant cap=50k)
    assert adj[0].adjusted_close == pytest.approx(250.0)
    assert adj[0].adjusted_shares_outstanding == pytest.approx(200.0)
    assert adj[0].adjusted_close * adj[0].adjusted_shares_outstanding == pytest.approx(50_000.0)
    # 2026-03-02 (== ex_date) is NOT adjusted
    assert adj[1].adjusted_close == pytest.approx(250.0)
    assert adj[1].adjustment_applied is False
