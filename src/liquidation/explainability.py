"""Explanation engine for the Smart Liquidation Engine (Spec Section 21A)."""

from typing import Mapping, Sequence

from src.liquidation.factors import FactorName
from src.liquidation.scoring import IntelligenceAdjustment

_POSITIVE_FACTOR_LABELS: Mapping[FactorName, str] = {
    FactorName.LIQUIDITY: "High liquidity",
    FactorName.RISK: "Higher risk relative to alternatives",
    FactorName.TAX: "Tax factor contribution",
    FactorName.LOSS_PROBABILITY: "Elevated loss probability",
    FactorName.OPPORTUNITY_COST: "Opportunity cost contribution",
    FactorName.ADJUSTED_RETURN: "Adjusted return factor contribution",
}

_NEGATIVE_FACTOR_LABELS: Mapping[FactorName, str] = {
    FactorName.LIQUIDITY: "Lower liquidity",
    FactorName.RISK: "Lower risk relative to alternatives",
    FactorName.TAX: "Higher realized tax cost offsets sell priority",
    FactorName.LOSS_PROBABILITY: "Lower loss probability",
    FactorName.OPPORTUNITY_COST: "Higher opportunity cost offsets sell priority",
    FactorName.ADJUSTED_RETURN: "Stronger adjusted return offsets sell priority",
}


def select_top_contributors(
    contributions: Mapping[FactorName, float],
    *,
    min_magnitude: float,
    max_drivers: int,
) -> list[tuple[FactorName, float]]:
    """Rank factor contributions by absolute magnitude, dropping trivial terms (< min_magnitude)."""
    significant = [
        (name, value)
        for name, value in contributions.items()
        if abs(value) >= min_magnitude
    ]
    significant.sort(key=lambda item: (-abs(item[1]), item[0].value))
    return significant[:max_drivers]


def build_asset_explanation(
    asset_id: str,
    sell_amount: float,
    contributions: Mapping[FactorName, float],
    intelligence: IntelligenceAdjustment,
    *,
    min_magnitude: float = 0.02,
    max_drivers: int = 3,
    is_stable: bool = False,
    hold_reason: str = "",
) -> str:
    """Build deterministic, non-contradictory Spec Section 21A explanation text."""
    if sell_amount <= 0.0:
        if hold_reason:
            return f"Hold {asset_id}: {hold_reason}."
        return f"Hold {asset_id}: Not required to meet liquidation target."

    top_drivers = select_top_contributors(
        contributions,
        min_magnitude=min_magnitude,
        max_drivers=max_drivers,
    )

    sell_reasons: list[str] = []
    offset_reasons: list[str] = []
    for name, value in top_drivers:
        if value > 0.0:
            sell_reasons.append(_POSITIVE_FACTOR_LABELS[name])
        elif value < 0.0:
            offset_reasons.append(_NEGATIVE_FACTOR_LABELS[name])

    overlay_notes: list[str] = []
    if intelligence.urgency_delta >= min_magnitude:
        overlay_notes.append("Urgent timeline favors liquid holdings")
    if intelligence.loss_probability_delta >= min_magnitude:
        overlay_notes.append("High loss probability penalty applied")
    if intelligence.risk_off_delta >= min_magnitude:
        overlay_notes.append("RISK_OFF regime de-risking applied")
    if abs(intelligence.real_estate_delta) >= min_magnitude:
        if intelligence.real_estate_delta < 0.0:
            overlay_notes.append("Illiquid real estate protection applied")
        else:
            overlay_notes.append("Big-ticket real estate prioritization applied")

    parts: list[str] = []
    if sell_reasons:
        parts.append("Primary sell drivers: " + "; ".join(sell_reasons))
    if overlay_notes:
        parts.append("Context adjustments: " + "; ".join(overlay_notes))
    if offset_reasons:
        parts.append("Offsetting hold factors: " + "; ".join(offset_reasons))
    if is_stable:
        parts.append("Allocated from second-tier STABLE bucket after non-STABLE assets")

    if not parts:
        return f"Sell {sell_amount:,.2f} from {asset_id} based on composite ranking."

    return f"Sell {sell_amount:,.2f} from {asset_id} — " + ". ".join(parts) + "."
