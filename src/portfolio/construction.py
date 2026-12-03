"""Portfolio construction, constraint enforcement, turnover, and Active Share."""

from __future__ import annotations

import math
from typing import Mapping, Optional

from src.financial.enums import ValidityStatus
from src.portfolio.schemas import (
    ConstructionResult,
    HoldingPositionInput,
    PortfolioConstructionConfig,
    PortfolioDataIssue,
)

_SUM_TOL = 1e-7
_CAP_TOL = 1e-6


def _clean_zero(value: float) -> float:
    return 0.0 if value == 0.0 else float(value)


def _quantile_threshold(values: list[float], quantile: float) -> float:
    if quantile == 0.0:
        return min(values)
    sorted_vals = sorted(values)
    pos = (len(sorted_vals) - 1) * quantile
    lo = math.floor(pos)
    hi = math.ceil(pos)
    frac = pos - lo
    return sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo])


def _apply_feasible_caps(
    raw_weights: dict[str, float],
    holdings_by_id: Mapping[str, HoldingPositionInput],
    config: PortfolioConstructionConfig,
) -> tuple[dict[str, float], bool, bool, list[str]]:
    """Enforce per-name, sector, and asset-class caps while maintaining full investment.

    Uses iterative cap projection + remaining-slack renormalization per Section 7.3
    (Equations 56-60) after checking mathematical capacity feasibility.
    """
    notes: list[str] = []
    if not raw_weights:
        return {}, False, False, ["No scored holdings selected."]

    selected_ids = list(raw_weights.keys())
    max_name = config.max_single_name_weight if config.max_single_name_weight is not None else 1.0

    # 1. Exact feasibility lower check: can individual caps even sum to >= 1.0?
    if len(selected_ids) * max_name < 1.0 - _CAP_TOL:
        return (
            {},
            False,
            False,
            [
                f"Infeasible single-name cap: {len(selected_ids)} selected holding(s) * "
                f"max_single_name_weight={max_name:.4f} < 1.0."
            ],
        )

    # Check total capacity across partitioned groups when sector or asset-class caps apply.
    if config.sector_caps and all(holdings_by_id[h].sector in config.sector_caps for h in selected_ids):
        active_sectors = {holdings_by_id[h].sector for h in selected_ids if holdings_by_id[h].sector}
        total_sector_cap = sum(
            min(
                config.sector_caps[s],
                sum(1 for h in selected_ids if holdings_by_id[h].sector == s) * max_name,
            )
            for s in active_sectors
        )
        if total_sector_cap < 1.0 - _CAP_TOL:
            return (
                {},
                False,
                False,
                [f"Infeasible sector_caps: maximum allowable sum across selected sectors is {total_sector_cap:.4f} < 1.0."],
            )

    if config.asset_class_caps and all(holdings_by_id[h].asset_class in config.asset_class_caps for h in selected_ids):
        active_classes = {holdings_by_id[h].asset_class for h in selected_ids}
        total_class_cap = sum(
            min(
                config.asset_class_caps[c],
                sum(1 for h in selected_ids if holdings_by_id[h].asset_class == c) * max_name,
            )
            for c in active_classes
        )
        if total_class_cap < 1.0 - _CAP_TOL:
            return (
                {},
                False,
                False,
                [f"Infeasible asset_class_caps: maximum allowable sum across selected classes is {total_class_cap:.4f} < 1.0."],
            )

    weights = dict(raw_weights)
    caps_applied = False

    for _ in range(100):
        changed = False

        # Step A: single-name ceiling + reallocate slack among uncapped names
        excess = 0.0
        for hid, w in list(weights.items()):
            if w > max_name + _SUM_TOL:
                excess += w - max_name
                weights[hid] = max_name
                caps_applied = True
                changed = True
        if excess > _SUM_TOL:
            slack_ids = [hid for hid, w in weights.items() if w < max_name - _SUM_TOL]
            slack_sum = sum(weights[hid] for hid in slack_ids)
            if slack_ids and slack_sum > 0.0:
                for hid in slack_ids:
                    weights[hid] += excess * (weights[hid] / slack_sum)
            elif slack_ids:
                for hid in slack_ids:
                    weights[hid] += excess / len(slack_ids)

        # Step B: sector caps multiplicative scaling + normalize (Eq. 59-60)
        for sector, cap in config.sector_caps.items():
            sec_ids = [hid for hid in selected_ids if holdings_by_id[hid].sector == sector]
            if not sec_ids:
                continue
            sec_sum = sum(weights[hid] for hid in sec_ids)
            if sec_sum > cap + _SUM_TOL:
                scale = cap / sec_sum
                for hid in sec_ids:
                    weights[hid] *= scale
                caps_applied = True
                changed = True

        # Step C: asset class caps multiplicative scaling
        for asset_cls, cap in config.asset_class_caps.items():
            cls_ids = [hid for hid in selected_ids if holdings_by_id[hid].asset_class == asset_cls]
            if not cls_ids:
                continue
            cls_sum = sum(weights[hid] for hid in cls_ids)
            if cls_sum > cap + _SUM_TOL:
                scale = cap / cls_sum
                for hid in cls_ids:
                    weights[hid] *= scale
                caps_applied = True
                changed = True

        total = sum(weights.values())
        if total <= 0.0:
            return {}, False, caps_applied, ["Weights collapsed during cap projection."]

        if abs(total - 1.0) > _SUM_TOL:
            weights = {hid: w / total for hid, w in weights.items()}
            changed = True

        # Verify all constraints satisfied within tolerance
        name_ok = all(w <= max_name + _CAP_TOL for w in weights.values())
        sector_ok = all(
            sum(weights[h] for h in selected_ids if holdings_by_id[h].sector == sec) <= cap + _CAP_TOL
            for sec, cap in config.sector_caps.items()
        )
        cls_ok = all(
            sum(weights[h] for h in selected_ids if holdings_by_id[h].asset_class == cls) <= cap + _CAP_TOL
            for cls, cap in config.asset_class_caps.items()
        )
        if name_ok and sector_ok and cls_ok and abs(sum(weights.values()) - 1.0) <= _CAP_TOL:
            return {k: _clean_zero(v) for k, v in weights.items()}, True, caps_applied, notes

        if not changed:
            break

    return (
        {k: _clean_zero(v) for k, v in weights.items()},
        False,
        caps_applied,
        ["Coupled constraints did not simultaneously converge to full investment; verify cap feasibility."],
    )


def build_portfolio_construction(
    holdings: list[HoldingPositionInput],
    current_weights: dict[str, Optional[float]],
    config: PortfolioConstructionConfig,
    *,
    gross_return: Optional[float] = None,
) -> tuple[ConstructionResult, list[PortfolioDataIssue]]:
    """Execute Section 7 score selection, capped sizing, turnover, and net return."""
    issues: list[PortfolioDataIssue] = []
    scored = [h for h in holdings if h.score is not None]
    if not scored:
        issues.append(
            PortfolioDataIssue(
                code="CONSTRUCTION_MISSING_SCORES",
                status=ValidityStatus.MISSING_INPUT,
                message="construction_config provided but no holdings supplied a score in [0, 1].",
                holding_ids=[h.holding_id for h in holdings],
            )
        )
        return (
            ConstructionResult(
                feasible=True,
                status=ValidityStatus.MISSING_INPUT,
                notes=["No holding supplied a valid factor/decision score."],
            ),
            issues,
        )

    all_scores = [float(h.score) for h in scored if h.score is not None]
    threshold = _quantile_threshold(all_scores, float(config.selection_percentile))
    selected = [h for h in scored if float(h.score) >= threshold - 1e-12]
    selected_ids = [h.holding_id for h in selected]

    score_sum = sum(float(h.score) for h in selected if h.score is not None)
    if score_sum <= 0.0:
        return (
            ConstructionResult(
                selection_threshold=_clean_zero(threshold),
                selected_holding_ids=selected_ids,
                feasible=True,
                status=ValidityStatus.NOT_INTERPRETABLE,
                notes=["Selected holding scores sum to zero; proportional sizing undefined."],
            ),
            issues,
        )

    raw_weights = {
        h.holding_id: _clean_zero(float(h.score) / score_sum)
        for h in selected
        if h.score is not None
    }
    holdings_by_id = {h.holding_id: h for h in holdings}
    target_weights, feasible, caps_applied, cap_notes = _apply_feasible_caps(
        raw_weights, holdings_by_id, config
    )
    if not feasible:
        issues.append(
            PortfolioDataIssue(
                code="INFEASIBLE_PORTFOLIO_CONSTRAINTS",
                status=ValidityStatus.INVALID_INPUT,
                message=" ".join(cap_notes),
                holding_ids=selected_ids,
            )
        )
        return (
            ConstructionResult(
                selection_threshold=_clean_zero(threshold),
                selected_holding_ids=selected_ids,
                raw_proportional_weights=raw_weights,
                target_weights={},
                caps_applied=caps_applied,
                feasible=False,
                status=ValidityStatus.INVALID_INPUT,
                notes=cap_notes,
            ),
            issues,
        )

    # Eq. (62): Turnover = 0.5 * sum |w_new - w_old| when current weights are valid
    turnover: Optional[float] = None
    notes = list(cap_notes)
    if current_weights and all(w is not None for w in current_weights.values()):
        all_keys = set(current_weights.keys()) | set(target_weights.keys())
        turnover = _clean_zero(
            0.5 * sum(abs(target_weights.get(k, 0.0) - (current_weights.get(k) or 0.0)) for k in all_keys)
        )
    else:
        notes.append("Turnover omitted because current holding weights are incomplete or missing.")

    # Eq. (61): NetReturn = GrossReturn - CostRate * Turnover
    net_return: Optional[float] = None
    if gross_return is not None and config.transaction_cost_rate is not None and turnover is not None:
        net_return = _clean_zero(gross_return - float(config.transaction_cost_rate) * turnover)

    return (
        ConstructionResult(
            selection_threshold=_clean_zero(threshold),
            selected_holding_ids=selected_ids,
            raw_proportional_weights=raw_weights,
            target_weights=target_weights,
            turnover=turnover,
            net_return=net_return,
            caps_applied=caps_applied,
            feasible=True,
            status=ValidityStatus.VALID,
            notes=notes,
        ),
        issues,
    )


def compute_active_share(
    current_weights: dict[str, Optional[float]],
    holdings: list[HoldingPositionInput],
    explicit_benchmark: Optional[dict[str, float]],
) -> tuple[Optional[float], ValidityStatus, list[PortfolioDataIssue]]:
    """Compute ActiveShare = 0.5 * sum |w_p - w_b| when full valid weights & benchmark exist."""
    issues: list[PortfolioDataIssue] = []
    if not current_weights or any(w is None for w in current_weights.values()):
        return None, ValidityStatus.MISSING_INPUT, issues

    if explicit_benchmark is not None:
        bench_map = explicit_benchmark
    elif any(h.benchmark_weight is not None for h in holdings):
        bench_map = {
            h.holding_id: float(h.benchmark_weight or 0.0)
            for h in holdings
        }
    else:
        return None, ValidityStatus.MISSING_INPUT, issues

    for k, bw in bench_map.items():
        if bw < 0.0 or bw > 1.0:
            issues.append(
                PortfolioDataIssue(
                    code="INVALID_BENCHMARK_WEIGHT",
                    status=ValidityStatus.INVALID_INPUT,
                    message=f"benchmark_weights[{k!r}] must lie in [0, 1], got {bw}.",
                )
            )
            return None, ValidityStatus.INVALID_INPUT, issues

    bench_sum = sum(bench_map.values())
    if abs(bench_sum - 1.0) > 1e-4:
        issues.append(
            PortfolioDataIssue(
                code="BENCHMARK_WEIGHTS_NOT_NORMALIZED",
                status=ValidityStatus.INVALID_INPUT,
                message=f"Benchmark weights must sum to 1.0 (got {bench_sum:.6f}).",
            )
        )
        return None, ValidityStatus.INVALID_INPUT, issues

    keys = set(current_weights.keys()) | set(bench_map.keys())
    active = 0.5 * sum(abs((current_weights.get(k) or 0.0) - bench_map.get(k, 0.0)) for k in keys)
    return _clean_zero(active), ValidityStatus.VALID, issues
