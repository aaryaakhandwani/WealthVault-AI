"""Tests for Phase 2 Smart Liquidation scoring, weights, intelligence, confidence, and explanations."""

from datetime import datetime, timezone
import math

import pytest

from src.liquidation.enums import AssetClass, AssetType, MarketState
from src.liquidation.exceptions import LiquidationValidationError
from src.liquidation.explainability import build_asset_explanation, select_top_contributors
from src.liquidation.factors import AssetFactors, FactorName, prepare_factors
from src.liquidation.policies import (
    ConfidenceScorePolicy,
    IntelligenceOverlayPolicy,
    RealEstateStrategyPolicy,
    SellScoreFormulaPolicy,
    UrgencyWeightPolicy,
    WeightNormalizationPolicy,
)
from src.liquidation.schemas import PortfolioAsset
from src.liquidation.scoring import (
    compute_base_sell_score,
    compute_confidence_score,
    compute_intelligence_overlay,
    resolve_market_weights,
)
from src.liquidation.scoring_utils import check_contribution_reconciliation
from src.liquidation.weights import FactorWeights

TS = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)


def _asset(asset_id: str, **overrides) -> PortfolioAsset:
    payload = {
        "asset_id": asset_id,
        "asset_type": AssetType.STOCK,
        "asset_class": AssetClass.EQUITY,
        "timestamp": TS,
        "current_value": 100_000.0,
        "purchase_value": 80_000.0,
        "liquidity": 0.5,
        "expected_return": 0.10,
        "volatility": 0.20,
        "max_drawdown": 0.30,
        "loss_probability": 0.20,
        "tax_rate": 0.15,
        "lock_in": False,
        "maturity": False,
        "sell_allowed": True,
    }
    payload.update(overrides)
    return PortfolioAsset(**payload)


class TestRegimeAndUrgencyWeights:
    def test_weight_config_neutral_regime(self):
        weights = resolve_market_weights(
            MarketState.NEUTRAL,
            14,
            WeightNormalizationPolicy.UNCONDITIONAL,
            UrgencyWeightPolicy(),
        )
        assert weights.total == pytest.approx(1.0)
        assert weights[FactorName.LIQUIDITY] == pytest.approx(0.25)
        assert weights[FactorName.RISK] == pytest.approx(0.20)
        assert weights[FactorName.TAX] == pytest.approx(0.15)
        assert weights[FactorName.LOSS_PROBABILITY] == pytest.approx(0.15)
        assert weights[FactorName.OPPORTUNITY_COST] == pytest.approx(0.15)
        assert weights[FactorName.ADJUSTED_RETURN] == pytest.approx(0.10)

    def test_weight_config_risk_on_regime(self):
        weights = resolve_market_weights(
            MarketState.RISK_ON,
            14,
            WeightNormalizationPolicy.UNCONDITIONAL,
            UrgencyWeightPolicy(),
        )
        assert weights.total == pytest.approx(1.0)
        assert weights[FactorName.LIQUIDITY] == pytest.approx(0.20)
        assert weights[FactorName.RISK] == pytest.approx(0.15)
        assert weights[FactorName.TAX] == pytest.approx(0.15)
        assert weights[FactorName.LOSS_PROBABILITY] == pytest.approx(0.10)
        assert weights[FactorName.OPPORTUNITY_COST] == pytest.approx(0.15)
        assert weights[FactorName.ADJUSTED_RETURN] == pytest.approx(0.25)

    def test_weight_config_risk_off_policies(self):
        unconditional = resolve_market_weights(
            MarketState.RISK_OFF,
            14,
            WeightNormalizationPolicy.UNCONDITIONAL,
            UrgencyWeightPolicy(),
        )
        assert unconditional.total == pytest.approx(1.0)
        assert unconditional[FactorName.LIQUIDITY] == pytest.approx(0.30 / 1.15)
        assert unconditional[FactorName.RISK] == pytest.approx(0.30 / 1.15)

        conditional = resolve_market_weights(
            MarketState.RISK_OFF,
            14,
            WeightNormalizationPolicy.CONDITIONAL_ON_URGENCY,
            UrgencyWeightPolicy(),
        )
        assert conditional.total == pytest.approx(1.15)

    def test_weight_config_urgency_adjustments(self):
        neutral_urgent = resolve_market_weights(
            MarketState.NEUTRAL,
            5,
            WeightNormalizationPolicy.UNCONDITIONAL,
            UrgencyWeightPolicy(),
        )
        assert neutral_urgent.total == pytest.approx(1.0)
        assert neutral_urgent[FactorName.LIQUIDITY] == pytest.approx(0.35 / 1.05)
        assert neutral_urgent[FactorName.ADJUSTED_RETURN] == pytest.approx(0.05 / 1.05)

        risk_on_urgent = resolve_market_weights(
            MarketState.RISK_ON,
            2,
            WeightNormalizationPolicy.UNCONDITIONAL,
            UrgencyWeightPolicy(),
        )
        assert risk_on_urgent.total == pytest.approx(1.0)
        assert risk_on_urgent[FactorName.LIQUIDITY] == pytest.approx(0.30 / 1.05)
        assert risk_on_urgent[FactorName.ADJUSTED_RETURN] == pytest.approx(0.20 / 1.05)

        risk_off_urgent = resolve_market_weights(
            MarketState.RISK_OFF,
            1,
            WeightNormalizationPolicy.UNCONDITIONAL,
            UrgencyWeightPolicy(),
        )
        assert risk_off_urgent.total == pytest.approx(1.0)
        assert risk_off_urgent[FactorName.LIQUIDITY] == pytest.approx(0.40 / 1.20)
        assert risk_off_urgent[FactorName.ADJUSTED_RETURN] == pytest.approx(0.0)


class TestSellScoreAndIntelligenceLayer:
    def test_sell_score_calculation_invariants_interpretation_a(self):
        weights = resolve_market_weights(
            MarketState.NEUTRAL,
            14,
            WeightNormalizationPolicy.UNCONDITIONAL,
            UrgencyWeightPolicy(),
        )
        af = AssetFactors(
            asset_id="A",
            raw={name: 0.5 for name in FactorName},
            normalized={
                FactorName.LIQUIDITY: 0.8,
                FactorName.RISK: 0.6,
                FactorName.TAX: 0.4,
                FactorName.LOSS_PROBABILITY: 0.5,
                FactorName.OPPORTUNITY_COST: 0.3,
                FactorName.ADJUSTED_RETURN: 0.2,
            },
        )
        score, contribs = compute_base_sell_score(
            af, weights, SellScoreFormulaPolicy.interpretation_a()
        )
        expected = (
            0.25 * 0.8 + 0.20 * 0.6 + 0.15 * 0.5 - 0.15 * 0.4 - 0.15 * 0.3 - 0.10 * 0.2
        )
        assert score == pytest.approx(expected)
        assert contribs[FactorName.TAX] == pytest.approx(-0.06)
        assert contribs[FactorName.OPPORTUNITY_COST] == pytest.approx(-0.045)
        check_contribution_reconciliation(
            {k.value: v for k, v in contribs.items()}, score, tolerance=1e-9
        )

    def test_intelligence_urgency_loss_prob_risk_off_and_real_estate(self):
        overlay_policy = IntelligenceOverlayPolicy()
        af_high = AssetFactors(
            asset_id="A",
            raw={name: 1.0 for name in FactorName},
            normalized={
                FactorName.LIQUIDITY: 0.9,
                FactorName.RISK: 0.7,
                FactorName.TAX: 0.0,
                FactorName.LOSS_PROBABILITY: 0.8,
                FactorName.OPPORTUNITY_COST: 0.0,
                FactorName.ADJUSTED_RETURN: 0.0,
            },
        )
        # Case 1: raw LP=0.75 > 0.6 triggers; Case 2: raw LP=0.75 with LP_norm=0.4 triggers;
        # Case 3: raw LP=0.40 with LP_norm=0.9 does NOT trigger raw threshold.
        a_high_lp = _asset("A", loss_probability=0.75)
        adj1 = compute_intelligence_overlay(
            a_high_lp,
            af_high,
            MarketState.RISK_OFF,
            5,
            overlay_policy,
            RealEstateStrategyPolicy.PROTECT_ILLIQUID,
        )
        assert adj1.urgency_delta == pytest.approx(0.045)
        assert adj1.loss_probability_delta == pytest.approx(0.040)
        assert adj1.risk_off_delta == pytest.approx(0.035)
        assert adj1.clipped_delta == pytest.approx(0.120)

        af_low_norm_lp = AssetFactors(
            asset_id="A2",
            raw={name: 0.5 for name in FactorName},
            normalized={**dict(af_high.normalized), FactorName.LOSS_PROBABILITY: 0.4},
        )
        adj2 = compute_intelligence_overlay(
            a_high_lp,
            af_low_norm_lp,
            MarketState.NEUTRAL,
            14,
            overlay_policy,
            RealEstateStrategyPolicy.PROTECT_ILLIQUID,
        )
        assert adj2.loss_probability_delta == pytest.approx(0.020)

        a_low_raw_lp = _asset("A3", loss_probability=0.40)
        adj3 = compute_intelligence_overlay(
            a_low_raw_lp,
            AssetFactors(
                asset_id="A3",
                raw={name: 0.5 for name in FactorName},
                normalized={**dict(af_high.normalized), FactorName.LOSS_PROBABILITY: 0.9},
            ),
            MarketState.NEUTRAL,
            14,
            overlay_policy,
            RealEstateStrategyPolicy.PROTECT_ILLIQUID,
        )
        assert adj3.loss_probability_delta == 0.0

    def test_real_estate_strategies_protect_vs_big_ticket_vs_neutral(self):
        re_asset = _asset(
            "RE-1",
            asset_type=AssetType.REAL_ESTATE,
            asset_class=AssetClass.REAL_ESTATE,
            loss_probability=0.1,
        )
        af = AssetFactors(
            asset_id="RE-1",
            raw={name: 0.2 for name in FactorName},
            normalized={
                FactorName.LIQUIDITY: 0.2,
                FactorName.RISK: 0.2,
                FactorName.TAX: 0.2,
                FactorName.LOSS_PROBABILITY: 0.1,
                FactorName.OPPORTUNITY_COST: 0.2,
                FactorName.ADJUSTED_RETURN: 0.2,
            },
        )
        overlay_policy = IntelligenceOverlayPolicy()
        protect = compute_intelligence_overlay(
            re_asset,
            af,
            MarketState.NEUTRAL,
            14,
            overlay_policy,
            RealEstateStrategyPolicy.PROTECT_ILLIQUID,
        )
        big_ticket = compute_intelligence_overlay(
            re_asset,
            af,
            MarketState.NEUTRAL,
            14,
            overlay_policy,
            RealEstateStrategyPolicy.BIG_TICKET_LIQUIDATION,
        )
        neutral = compute_intelligence_overlay(
            re_asset,
            af,
            MarketState.NEUTRAL,
            14,
            overlay_policy,
            RealEstateStrategyPolicy.NEUTRAL,
        )
        assert protect.real_estate_delta == pytest.approx(-0.040)
        assert big_ticket.real_estate_delta == pytest.approx(0.040)
        assert neutral.real_estate_delta == 0.0

    def test_intelligence_overlay_bounds_and_cap_enforcement(self):
        af_extreme = AssetFactors(
            asset_id="EXT",
            raw={name: 1.0 for name in FactorName},
            normalized={name: 1.0 for name in FactorName},
        )
        extreme_asset = _asset("EXT", loss_probability=0.99)
        adj = compute_intelligence_overlay(
            extreme_asset,
            af_extreme,
            MarketState.RISK_OFF,
            1,
            IntelligenceOverlayPolicy(),
            RealEstateStrategyPolicy.PROTECT_ILLIQUID,
        )
        assert adj.clipped_delta == pytest.approx(0.15)
        assert -0.05 <= adj.clipped_delta <= 0.15

        # Verify cap clips deltas exceeding +/- 0.15 when configured modifiers sum higher
        high_mod_policy = IntelligenceOverlayPolicy(
            urgency_boost=0.10,
            loss_prob_boost=0.10,
            risk_off_boost=0.10,
            cap_limit=0.15,
        )
        capped = compute_intelligence_overlay(
            extreme_asset,
            af_extreme,
            MarketState.RISK_OFF,
            1,
            high_mod_policy,
            RealEstateStrategyPolicy.PROTECT_ILLIQUID,
        )
        assert capped.raw_delta == pytest.approx(0.30)
        assert capped.clipped_delta == pytest.approx(0.15)


class TestConfidenceAndExplainability:
    def test_confidence_score_sample_vs_population_bounds(self):
        af_extremal = AssetFactors(
            asset_id="C1",
            raw={name: 0.0 for name in FactorName},
            normalized={
                FactorName.LIQUIDITY: 0.5,
                FactorName.RISK: 1.0,
                FactorName.TAX: 0.5,
                FactorName.LOSS_PROBABILITY: 0.0,
                FactorName.OPPORTUNITY_COST: 0.5,
                FactorName.ADJUSTED_RETURN: 0.0,
            },
        )
        sample_conf = compute_confidence_score(
            af_extremal, ConfidenceScorePolicy(use_normalized_factors=True, sample_variance=True)
        )
        pop_conf = compute_confidence_score(
            af_extremal, ConfidenceScorePolicy(use_normalized_factors=True, sample_variance=False)
        )
        assert sample_conf == pytest.approx(2.0 / 3.0)
        assert pop_conf == pytest.approx(7.0 / 9.0)

        af_identical = AssetFactors(
            asset_id="C2",
            raw={name: 0.5 for name in FactorName},
            normalized={name: 0.5 for name in FactorName},
        )
        assert (
            compute_confidence_score(af_identical, ConfidenceScorePolicy())
            == pytest.approx(1.0)
        )

    def test_explanation_top_contributors_and_no_trivial_or_contradictory_factors(self):
        contribs = {
            FactorName.LIQUIDITY: 0.22,
            FactorName.RISK: 0.15,
            FactorName.LOSS_PROBABILITY: 0.04,
            FactorName.TAX: -0.005,
            FactorName.OPPORTUNITY_COST: -0.08,
            FactorName.ADJUSTED_RETURN: -0.01,
        }
        top = select_top_contributors(contribs, min_magnitude=0.02, max_drivers=3)
        assert [name for name, _ in top] == [
            FactorName.LIQUIDITY,
            FactorName.RISK,
            FactorName.OPPORTUNITY_COST,
        ]

        text = build_asset_explanation(
            "EQ-1",
            25_000.0,
            contribs,
            compute_intelligence_overlay(
                _asset("EQ-1"),
                AssetFactors(
                    asset_id="EQ-1",
                    raw={name: 0.5 for name in FactorName},
                    normalized={name: 0.5 for name in FactorName},
                ),
                MarketState.NEUTRAL,
                14,
                IntelligenceOverlayPolicy(),
                RealEstateStrategyPolicy.PROTECT_ILLIQUID,
            ),
            min_magnitude=0.02,
            max_drivers=3,
        )
        assert "High liquidity" in text
        assert "Higher risk relative to alternatives" in text
        assert "Offsetting hold factors: Higher opportunity cost offsets sell priority" in text
        assert "Tax" not in text

    def test_factor_weights_validation_errors(self):
        with pytest.raises(LiquidationValidationError):
            FactorWeights.from_mapping({name: 0.0 for name in FactorName})
        with pytest.raises(LiquidationValidationError):
            FactorWeights.from_mapping(
                {**{name: 0.2 for name in FactorName}, FactorName.LIQUIDITY: -0.1}
            )
