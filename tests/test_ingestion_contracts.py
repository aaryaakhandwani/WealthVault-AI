"""Tests for DEC-J01 ETL normalizers, corporate-action adjustment, and point-in-time resolver."""

from __future__ import annotations

from datetime import date

import pytest

from src.core.ingestion_contracts import (
    CorporateActionEvent,
    DrawdownInputConvention,
    IngestionValidationError,
    PointInTimeFilingRecord,
    RateInputUnit,
    RawMarketObservation,
    adjust_series_for_corporate_actions,
    normalize_drawdown_magnitude,
    normalize_rate_decimal,
    resolve_point_in_time_records,
)


def test_dec_j01_drawdown_and_rate_normalizers_strict_bounds() -> None:
    """Verify explicit convention conversions without silent guessing."""
    assert normalize_drawdown_magnitude(-0.25, convention=DrawdownInputConvention.SIGNED_DECIMAL) == pytest.approx(0.25)
    assert normalize_drawdown_magnitude(-25.0, convention=DrawdownInputConvention.SIGNED_PERCENT) == pytest.approx(0.25)
    assert normalize_drawdown_magnitude(0.25, convention=DrawdownInputConvention.MAGNITUDE_DECIMAL) == pytest.approx(0.25)
    assert normalize_drawdown_magnitude(25.0, convention=DrawdownInputConvention.MAGNITUDE_PERCENT) == pytest.approx(0.25)
    assert normalize_drawdown_magnitude(-0.0, convention=DrawdownInputConvention.SIGNED_DECIMAL) == 0.0

    with pytest.raises(IngestionValidationError):
        normalize_drawdown_magnitude(0.25, convention=DrawdownInputConvention.SIGNED_DECIMAL)
    with pytest.raises(IngestionValidationError):
        normalize_drawdown_magnitude(-0.25, convention=DrawdownInputConvention.MAGNITUDE_DECIMAL)
    with pytest.raises(IngestionValidationError):
        normalize_drawdown_magnitude(True, convention=DrawdownInputConvention.MAGNITUDE_DECIMAL)

    assert normalize_rate_decimal(15.0, unit=RateInputUnit.PERCENTAGE_POINTS) == pytest.approx(0.15)
    assert normalize_rate_decimal(0.05, unit=RateInputUnit.DECIMAL) == pytest.approx(0.05)
    with pytest.raises(IngestionValidationError):
        normalize_rate_decimal(5.0, unit=RateInputUnit.DECIMAL)


def test_corporate_action_back_adjustment_preserves_market_cap_invariance() -> None:
    """2:1 split on 2026-03-01 halves pre-split adjusted_close and doubles adjusted_shares."""
    obs = [
        RawMarketObservation(trade_date=date(2026, 2, 27), raw_close=2000.0, raw_shares_outstanding=100.0),
        RawMarketObservation(trade_date=date(2026, 3, 1), raw_close=1020.0, raw_shares_outstanding=200.0),
    ]
    actions = [
        CorporateActionEvent(
            ex_date=date(2026, 3, 1),
            ratio_new_per_old=2.0,
            action_type="SPLIT",
            source_reference="NSE-SPLIT-2FOR1",
        )
    ]
    adjusted = adjust_series_for_corporate_actions(obs, actions)
    assert len(adjusted) == 2

    pre = adjusted[0]
    assert pre.adjustment_applied is True
    assert pre.adjusted_close == pytest.approx(1000.0)
    assert pre.adjusted_shares_outstanding == pytest.approx(200.0)
    assert pre.adjusted_close * pre.adjusted_shares_outstanding == pytest.approx(  # type: ignore[operator]
        pre.raw_close * pre.raw_shares_outstanding  # type: ignore[operator]
    )

    post = adjusted[1]
    assert post.adjustment_applied is False
    assert post.adjusted_close == pytest.approx(1020.0)
    assert post.adjusted_shares_outstanding == pytest.approx(200.0)


def test_point_in_time_filing_resolver_prevents_lookahead_and_resolves_restatements() -> None:
    """Excludes filings published after as_of_date and picks latest valid restatement."""
    records = [
        PointInTimeFilingRecord(
            entity_id="TCS",
            period_end=date(2026, 3, 31),
            statement_basis="CONSOLIDATED",
            available_as_of=date(2026, 4, 20),
            restatement_sequence=0,
            source_reference="ORIG-FY26",
            payload={"revenue": 250000.0},
        ),
        PointInTimeFilingRecord(
            entity_id="TCS",
            period_end=date(2026, 3, 31),
            statement_basis="CONSOLIDATED",
            available_as_of=date(2026, 5, 10),
            restatement_sequence=1,
            source_reference="RESTATED-MAY-FY26",
            payload={"revenue": 251000.0},
        ),
        PointInTimeFilingRecord(
            entity_id="TCS",
            period_end=date(2026, 3, 31),
            statement_basis="CONSOLIDATED",
            available_as_of=date(2026, 8, 1),
            restatement_sequence=2,
            source_reference="FUTURE-AUG-FY26",
            payload={"revenue": 252000.0},
        ),
    ]

    # As of 2026-04-30: must see ONLY ORIG-FY26 (never May or August restatements!)
    res_apr = resolve_point_in_time_records(records, as_of_date=date(2026, 4, 30))
    assert len(res_apr.resolved_records) == 1
    assert res_apr.resolved_records[0].source_reference == "ORIG-FY26"
    assert len(res_apr.excluded_future_records) == 2

    # As of 2026-06-30: May restatement wins; ORIG-FY26 recorded as superseded; Aug still excluded
    res_jun = resolve_point_in_time_records(records, as_of_date=date(2026, 6, 30))
    assert len(res_jun.resolved_records) == 1
    assert res_jun.resolved_records[0].source_reference == "RESTATED-MAY-FY26"
    assert [r.source_reference for r in res_jun.superseded_restatements] == ["ORIG-FY26"]
    assert [r.source_reference for r in res_jun.excluded_future_records] == ["FUTURE-AUG-FY26"]
