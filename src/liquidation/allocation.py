"""Eligibility, churn/stability, rebalancing, allocation, safety, and override logic.

Implements Spec Sections 10, 13, 14, 15, 16, 17, 18, and 19.
"""

from dataclasses import dataclass
import math
from typing import Mapping, Optional, Sequence

from src.liquidation.enums import AssetClass
from src.liquidation.policies import (
    AlphaBandPolicy,
    ChurnStabilityPolicy,
    SafetyAllocationPolicy,
    ShortfallBehavior,
    SingleAssetOverridePolicy,
)
from src.liquidation.schemas import LiquidationRequest, PortfolioAsset
from src.liquidation.scoring import evaluate_sell_fraction


@dataclass(frozen=True)
class EligibilityResult:
    """Result of upfront eligibility and churn filtering (Spec Sections 10 & 18)."""

    eligible_assets: tuple[PortfolioAsset, ...]
    ineligible_reasons: Mapping[str, str]


@dataclass(frozen=True)
class RebalanceEvaluation:
    """Result of optional Spec Section 19 rebalancing deviation checks."""

    triggered_assets: tuple[str, ...]
    triggered_classes: tuple[AssetClass, ...]
    overweight_excess_by_asset: Mapping[str, float]
    total_overweight_excess: float


@dataclass(frozen=True)
class ScoredCandidate:
    """Scored eligible asset passed into the allocation pipeline."""

    asset: PortfolioAsset
    adj_sell_score: float
    l_norm: float
    tax_norm: float
    is_stable: bool
    alpha_fraction: float


@dataclass(frozen=True)
class AllocationOutcome:
    """Final allocations after multi-asset loop, safety layer, and single-asset override."""

    sell_amounts: Mapping[str, float]
    total_liquidated: float
    requested_target: float
    shortfall: float
    single_asset_override_applied: bool
    override_asset_id: Optional[str]
    safety_warnings: tuple[str, ...]


def _resolve_holding_days(asset: PortfolioAsset) -> Optional[float]:
    if asset.holding_period_days is not None:
        return asset.holding_period_days
    if asset.purchase_timestamp is not None:
        return (asset.timestamp - asset.purchase_timestamp).total_seconds() / 86_400.0
    return None


def _resolve_days_since_last_sell(asset: PortfolioAsset) -> Optional[float]:
    if asset.days_since_last_sell is not None:
        return asset.days_since_last_sell
    if asset.last_sell_timestamp is not None:
        return (asset.timestamp - asset.last_sell_timestamp).total_seconds() / 86_400.0
    return None


def evaluate_eligibility_and_churn(
    assets: Sequence[PortfolioAsset],
    churn_policy: ChurnStabilityPolicy,
) -> EligibilityResult:
    """Filter ineligible and upfront churn-blocked assets (Spec Sec 10 & 18 / DEC-G01)."""
    eligible: list[PortfolioAsset] = []
    reasons: dict[str, str] = {}

    for asset in assets:
        if asset.lock_in:
            reasons[asset.asset_id] = "Locked in (LC=1)"
            continue
        if asset.maturity:
            reasons[asset.asset_id] = "Not yet matured (MC=1)"
            continue
        if not asset.sell_allowed:
            reasons[asset.asset_id] = "Selling blocked (SA=0)"
            continue
        if asset.current_value <= 0.0:
            reasons[asset.asset_id] = "Zero current value"
            continue

        if churn_policy.filter_churn_upfront:
            holding_days = _resolve_holding_days(asset)
            if holding_days is not None and holding_days < churn_policy.min_holding_days:
                reasons[asset.asset_id] = (
                    f"Holding period {holding_days:.1f}d < {churn_policy.min_holding_days:.0f}d"
                )
                continue
            cooldown_days = _resolve_days_since_last_sell(asset)
            if (
                cooldown_days is not None
                and cooldown_days < churn_policy.cooldown_after_sell_days
            ):
                reasons[asset.asset_id] = (
                    f"Cooldown after sell {cooldown_days:.1f}d < "
                    f"{churn_policy.cooldown_after_sell_days:.0f}d"
                )
                continue

        eligible.append(asset)

    return EligibilityResult(
        eligible_assets=tuple(eligible),
        ineligible_reasons=reasons,
    )


def evaluate_rebalance_triggers(
    request: LiquidationRequest,
    total_portfolio: float,
) -> RebalanceEvaluation:
    """Evaluate Spec Section 19 rebalancing triggers against target weights."""
    if request.rebalance is None or total_portfolio <= 0.0:
        return RebalanceEvaluation(
            triggered_assets=(),
            triggered_classes=(),
            overweight_excess_by_asset={},
            total_overweight_excess=0.0,
        )

    threshold = request.rebalance.rebalance_threshold
    if threshold is None:
        return RebalanceEvaluation(
            triggered_assets=(),
            triggered_classes=(),
            overweight_excess_by_asset={},
            total_overweight_excess=0.0,
        )

    asset_targets: dict[str, float] = dict(request.rebalance.asset_target_weights)
    for asset in request.assets:
        if asset.target_weight is not None:
            asset_targets[asset.asset_id] = asset.target_weight

    triggered_assets: list[str] = []
    overweight_excess: dict[str, float] = {}
    for asset in request.assets:
        target = asset_targets.get(asset.asset_id)
        if target is None:
            continue
        current_weight = asset.current_value / total_portfolio
        if abs(current_weight - target) > threshold:
            triggered_assets.append(asset.asset_id)
            if current_weight > target:
                overweight_excess[asset.asset_id] = max(
                    0.0, asset.current_value - (target * total_portfolio)
                )

    class_values: dict[AssetClass, float] = {}
    for asset in request.assets:
        class_values[asset.asset_class] = (
            class_values.get(asset.asset_class, 0.0) + asset.current_value
        )
    triggered_classes: list[AssetClass] = []
    for asset_class, target in request.rebalance.asset_class_target_weights.items():
        current_weight = class_values.get(asset_class, 0.0) / total_portfolio
        if abs(current_weight - target) > threshold:
            triggered_classes.append(asset_class)

    return RebalanceEvaluation(
        triggered_assets=tuple(triggered_assets),
        triggered_classes=tuple(triggered_classes),
        overweight_excess_by_asset=overweight_excess,
        total_overweight_excess=math.fsum(overweight_excess.values()),
    )


def _apply_concentration_cap_and_redistribution(
    sorted_candidates: Sequence[ScoredCandidate],
    sell_amounts: dict[str, float],
    max_sell_by_id: Mapping[str, float],
    cap: float,
) -> tuple[dict[str, float], list[str]]:
    """Enforce Spec Section 16.1/16.2 per-class concentration cap and redistribution."""
    warnings: list[str] = []
    amounts = dict(sell_amounts)
    total_sell = math.fsum(amounts.values())
    if total_sell <= 0.0 or cap >= 1.0:
        return amounts, warnings

    class_by_id = {c.asset.asset_id: c.asset.asset_class for c in sorted_candidates}
    class_totals: dict[AssetClass, float] = {}
    for asset_id, amount in amounts.items():
        cls = class_by_id[asset_id]
        class_totals[cls] = class_totals.get(cls, 0.0) + amount

    capped_classes: set[AssetClass] = set()
    excess_sell = 0.0
    max_allowed_per_class = cap * total_sell

    for cls, cls_total in list(class_totals.items()):
        if cls_total > max_allowed_per_class + 1e-9:
            capped_classes.add(cls)
            scale = max_allowed_per_class / cls_total
            for c in sorted_candidates:
                if c.asset.asset_class is cls and amounts[c.asset.asset_id] > 0.0:
                    reduced = amounts[c.asset.asset_id] * scale
                    excess_sell += amounts[c.asset.asset_id] - reduced
                    amounts[c.asset.asset_id] = reduced

    if excess_sell > 1e-9:
        for c in sorted_candidates:
            if excess_sell <= 1e-9:
                break
            if c.asset.asset_class in capped_classes:
                continue
            aid = c.asset.asset_id
            addable = max(0.0, max_sell_by_id[aid] - amounts[aid])
            if addable <= 1e-9:
                continue
            # Also respect the recipient class's own concentration cap on total_sell
            cls_current = math.fsum(
                amounts[x.asset.asset_id]
                for x in sorted_candidates
                if x.asset.asset_class is c.asset.asset_class
            )
            cls_room = max(0.0, max_allowed_per_class - cls_current)
            delta = min(addable, cls_room, excess_sell)
            if delta > 1e-9:
                amounts[aid] += delta
                excess_sell -= delta

    # Re-verify strict cap against actual post-redistribution TotalSell
    for _ in range(len(AssetClass) + 1):
        total_after = math.fsum(amounts.values())
        if total_after <= 1e-9:
            break
        class_totals_after: dict[AssetClass, float] = {}
        for asset_id, amount in amounts.items():
            cls = class_by_id[asset_id]
            class_totals_after[cls] = class_totals_after.get(cls, 0.0) + amount

        violating = [
            (cls, cls_tot)
            for cls, cls_tot in class_totals_after.items()
            if cls_tot > cap * total_after + 1e-9
        ]
        if not violating:
            break
        for cls, cls_tot in violating:
            other_total = total_after - cls_tot
            if other_total <= 1e-9:
                for c in sorted_candidates:
                    if c.asset.asset_class is cls:
                        amounts[c.asset.asset_id] = 0.0
                warnings.append(
                    f"Concentration cap ({cap:.0%}) prevented liquidation solely from {cls.value}."
                )
            else:
                target_cls_sell = (cap / (1.0 - cap)) * other_total
                scale = target_cls_sell / cls_tot
                for c in sorted_candidates:
                    if c.asset.asset_class is cls and amounts[c.asset.asset_id] > 0.0:
                        amounts[c.asset.asset_id] *= scale

    return amounts, warnings


def _enforce_survival_constraint(
    all_assets: Sequence[PortfolioAsset],
    sorted_candidates: Sequence[ScoredCandidate],
    amounts: dict[str, float],
    min_surviving_classes: int,
) -> tuple[dict[str, float], list[str]]:
    """Enforce Spec Section 16.3 minimum surviving asset classes with V_after > 0."""
    warnings: list[str] = []
    initial_value_by_class: dict[AssetClass, float] = {}
    for asset in all_assets:
        initial_value_by_class[asset.asset_class] = (
            initial_value_by_class.get(asset.asset_class, 0.0) + asset.current_value
        )

    live_classes = [cls for cls, val in initial_value_by_class.items() if val > 1e-9]
    if len(live_classes) < min_surviving_classes:
        if live_classes:
            warnings.append(
                f"Portfolio has only {len(live_classes)} non-zero asset class(es); "
                f"{min_surviving_classes}-class survival cannot be guaranteed."
            )
        return amounts, warnings

    updated = dict(amounts)
    class_remaining: dict[AssetClass, float] = {}
    for asset in all_assets:
        rem = asset.current_value - updated.get(asset.asset_id, 0.0)
        class_remaining[asset.asset_class] = (
            class_remaining.get(asset.asset_class, 0.0) + max(0.0, rem)
        )

    surviving = [cls for cls in live_classes if class_remaining.get(cls, 0.0) > 1e-9]
    if len(surviving) >= min_surviving_classes:
        return updated, warnings

    needed = min_surviving_classes - len(surviving)
    # Restore wiped-out classes in reverse liquidation priority (last class first)
    wiped_classes: list[AssetClass] = []
    for candidate in reversed(sorted_candidates):
        cls = candidate.asset.asset_class
        if (
            cls in live_classes
            and class_remaining.get(cls, 0.0) <= 1e-9
            and cls not in wiped_classes
        ):
            wiped_classes.append(cls)

    for cls in wiped_classes[:needed]:
        cls_value = initial_value_by_class[cls]
        reserve_needed = min(cls_value * 0.5, max(0.01, cls_value * 1e-6))
        for candidate in reversed(sorted_candidates):
            if candidate.asset.asset_class is not cls:
                continue
            aid = candidate.asset.asset_id
            sold = updated.get(aid, 0.0)
            if sold <= 0.0:
                continue
            reduction = min(sold, reserve_needed)
            updated[aid] = sold - reduction
            reserve_needed -= reduction
            if reserve_needed <= 1e-9:
                break
        warnings.append(
            f"Curtailed {cls.value} liquidation to preserve at least "
            f"{min_surviving_classes} surviving asset classes (Spec Sec 16.3)."
        )

    return updated, warnings


def allocate_liquidation(
    all_assets: Sequence[PortfolioAsset],
    scored_candidates: Sequence[ScoredCandidate],
    target_amount: float,
    safety_policy: SafetyAllocationPolicy,
    override_policy: SingleAssetOverridePolicy,
    *,
    allow_single_asset_override: bool = True,
) -> AllocationOutcome:
    """Run Spec Sections 15-17 allocation, safety caps, survival, and single-asset override."""
    if target_amount <= 0.0 or not scored_candidates:
        return AllocationOutcome(
            sell_amounts={c.asset.asset_id: 0.0 for c in scored_candidates},
            total_liquidated=0.0,
            requested_target=target_amount,
            shortfall=max(0.0, target_amount),
            single_asset_override_applied=False,
            override_asset_id=None,
            safety_warnings=(),
        )

    sorted_candidates = sorted(
        scored_candidates,
        key=lambda c: (
            c.is_stable,
            -c.adj_sell_score,
            -c.l_norm,
            c.tax_norm,
            c.asset.asset_id,
        ),
    )

    max_sell_by_id = {
        c.asset.asset_id: c.asset.current_value * c.alpha_fraction
        for c in sorted_candidates
    }
    if safety_policy.shortfall_behavior is ShortfallBehavior.AUTO_RELAX_ALPHA:
        pass

    sell_amounts: dict[str, float] = {c.asset.asset_id: 0.0 for c in sorted_candidates}
    remaining = target_amount
    for c in sorted_candidates:
        if remaining <= 1e-9:
            break
        aid = c.asset.asset_id
        sell = min(max_sell_by_id[aid], remaining)
        sell_amounts[aid] = sell
        remaining -= sell

    warnings: list[str] = []
    if (
        remaining > 1e-9
        and safety_policy.shortfall_behavior is ShortfallBehavior.AUTO_RELAX_ALPHA
    ):
        for c in sorted_candidates:
            if remaining <= 1e-9:
                break
            aid = c.asset.asset_id
            extra_cap = c.asset.current_value - sell_amounts[aid]
            add = min(max(0.0, extra_cap), remaining)
            sell_amounts[aid] += add
            remaining -= add
            max_sell_by_id[aid] = max(max_sell_by_id[aid], sell_amounts[aid])

    sell_amounts, cap_warnings = _apply_concentration_cap_and_redistribution(
        sorted_candidates,
        sell_amounts,
        max_sell_by_id,
        safety_policy.class_concentration_cap,
    )
    warnings.extend(cap_warnings)

    sell_amounts, survival_warnings = _enforce_survival_constraint(
        all_assets,
        sorted_candidates,
        sell_amounts,
        safety_policy.min_surviving_classes,
    )
    warnings.extend(survival_warnings)

    total_liquidated = math.fsum(sell_amounts.values())
    override_applied = False
    override_asset_id: Optional[str] = None

    if allow_single_asset_override and override_policy.enabled and total_liquidated > 1e-9:
        initial_live_classes = {
            a.asset_class for a in all_assets if a.current_value > 1e-9
        }
        required_surviving = min(
            len(initial_live_classes), safety_policy.min_surviving_classes
        )
        single_eligible: list[ScoredCandidate] = []
        for c in sorted_candidates:
            if c.asset.current_value + 1e-9 < target_amount:
                continue
            # Check Spec 16.3 survival if this single asset funds target_amount
            surviving = 0
            for cls in initial_live_classes:
                cls_rem = math.fsum(
                    (
                        max(0.0, a.current_value - target_amount)
                        if a.asset_id == c.asset.asset_id
                        else a.current_value
                    )
                    for a in all_assets
                    if a.asset_class is cls
                )
                if cls_rem > 1e-9:
                    surviving += 1
            if surviving >= required_surviving:
                single_eligible.append(c)

        if single_eligible:
            best_single = max(
                single_eligible,
                key=lambda c: (
                    c.adj_sell_score,
                    c.l_norm,
                    -c.tax_norm,
                    c.asset.asset_id,
                ),
            )
            multi_score = math.fsum(
                (sell_amounts[c.asset.asset_id] / total_liquidated) * c.adj_sell_score
                for c in sorted_candidates
                if sell_amounts[c.asset.asset_id] > 0.0
            )
            if best_single.adj_sell_score > multi_score + override_policy.margin_delta:
                override_applied = True
                override_asset_id = best_single.asset.asset_id
                sell_amounts = {
                    c.asset.asset_id: (
                        min(c.asset.current_value, target_amount)
                        if c.asset.asset_id == override_asset_id
                        else 0.0
                    )
                    for c in sorted_candidates
                }
                total_liquidated = sell_amounts[override_asset_id]

    total_liquidated = math.fsum(sell_amounts.values())
    shortfall = max(0.0, target_amount - total_liquidated)
    if shortfall <= 1e-9:
        shortfall = 0.0

    return AllocationOutcome(
        sell_amounts=sell_amounts,
        total_liquidated=0.0 if total_liquidated == 0.0 else total_liquidated,
        requested_target=target_amount,
        shortfall=shortfall,
        single_asset_override_applied=override_applied,
        override_asset_id=override_asset_id,
        safety_warnings=tuple(warnings),
    )
