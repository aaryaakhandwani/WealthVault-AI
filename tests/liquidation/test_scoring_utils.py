"""Tests for neutral scoring helpers. Limit/tolerance values here are test inputs only."""

import math

import pytest

from src.liquidation.exceptions import LiquidationValidationError
from src.liquidation.scoring_utils import check_contribution_reconciliation, clip_symmetric


class TestClipSymmetric:
    def test_clips_above_limit(self):
        assert clip_symmetric(0.20, 0.15) == pytest.approx(0.15)

    def test_inside_limit_unchanged(self):
        assert clip_symmetric(0.10, 0.15) == 0.10

    def test_exactly_at_limit_unchanged(self):
        assert clip_symmetric(0.15, 0.15) == 0.15
        assert clip_symmetric(-0.15, 0.15) == -0.15

    def test_symmetric_negatives(self):
        assert clip_symmetric(-0.20, 0.15) == pytest.approx(-0.15)
        assert clip_symmetric(-0.10, 0.15) == -0.10

    def test_zero_limit_clamps_everything_to_zero(self):
        assert clip_symmetric(5.0, 0.0) == 0.0
        assert math.copysign(1.0, clip_symmetric(-5.0, 0.0)) == 1.0

    def test_negative_zero_canonicalized(self):
        assert math.copysign(1.0, clip_symmetric(-0.0, 0.15)) == 1.0

    def test_limit_is_required(self):
        with pytest.raises(TypeError):
            clip_symmetric(0.1)  # type: ignore[call-arg]

    @pytest.mark.parametrize("bad_limit", [-0.01, math.nan, math.inf, True, "0.15", None])
    def test_rejects_invalid_limit(self, bad_limit):
        with pytest.raises(LiquidationValidationError):
            clip_symmetric(0.1, bad_limit)

    @pytest.mark.parametrize("bad_value", [math.nan, math.inf, -math.inf, True, "1", None])
    def test_rejects_invalid_value(self, bad_value):
        with pytest.raises(LiquidationValidationError):
            clip_symmetric(bad_value, 0.15)


class TestContributionReconciliation:
    def test_passes_within_tolerance(self):
        check_contribution_reconciliation({"a": 0.1, "b": 0.2}, 0.3, tolerance=1e-9)
        check_contribution_reconciliation({"a": 0.1, "b": 0.2}, 0.3000001, tolerance=1e-6)

    def test_passes_at_exact_tolerance_boundary(self):
        check_contribution_reconciliation({"a": 1.0}, 1.5, tolerance=0.5)

    def test_fails_outside_tolerance(self):
        with pytest.raises(LiquidationValidationError):
            check_contribution_reconciliation({"a": 0.1, "b": 0.2}, 0.31, tolerance=1e-9)

    def test_empty_contributions_reconcile_with_zero_total(self):
        check_contribution_reconciliation({}, 0.0, tolerance=1e-9)
        with pytest.raises(LiquidationValidationError):
            check_contribution_reconciliation({}, 0.1, tolerance=1e-9)

    def test_tolerance_keyword_is_required(self):
        with pytest.raises(TypeError):
            check_contribution_reconciliation({"a": 1.0}, 1.0)  # type: ignore[call-arg]
        with pytest.raises(TypeError):
            check_contribution_reconciliation({"a": 1.0}, 1.0, 1e-9)  # type: ignore[misc]

    @pytest.mark.parametrize("bad_tol", [-1e-9, math.nan, math.inf, True, "1e-9", None])
    def test_rejects_invalid_tolerance(self, bad_tol):
        with pytest.raises(LiquidationValidationError):
            check_contribution_reconciliation({"a": 1.0}, 1.0, tolerance=bad_tol)

    @pytest.mark.parametrize("bad", [math.nan, math.inf, True, "1", None])
    def test_rejects_invalid_contribution(self, bad):
        with pytest.raises(LiquidationValidationError):
            check_contribution_reconciliation({"a": bad}, 1.0, tolerance=1e-9)

    def test_overflowing_sum_is_a_validation_error(self):
        with pytest.raises(LiquidationValidationError):
            check_contribution_reconciliation(
                {"a": 1e308, "b": 1e308}, 0.0, tolerance=1e-9
            )

    @pytest.mark.parametrize("bad", [math.nan, math.inf, True, "1", None])
    def test_rejects_invalid_total(self, bad):
        with pytest.raises(LiquidationValidationError):
            check_contribution_reconciliation({"a": 1.0}, bad, tolerance=1e-9)
