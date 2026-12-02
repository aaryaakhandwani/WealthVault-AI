"""End-to-end tests for SmartLiquidationEngine, allocation, safety, churn, override, and API."""

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
import pytest

from src.liquidation.engine import (
    LiquidationAction,
    LiquidationPlanStatus,
    SmartLiquidationEngine,
)
from src.liquidation.enums import AssetClass, AssetType, MarketState
from src.liquidation.exceptions import PolicyNotConfiguredError
from src.liquidation.policies import (
    AlphaBandPolicy,
    ChurnStabilityPolicy,
    RealEstateStrategyPolicy,
    SafetyAllocationPolicy,
    ShortfallBehavior,
    SingleAssetOverridePolicy,
    create_phase2_policy_registry,
)
from src.liquidation.policy import PolicyRegistry
from src.liquidation.schemas import LiquidationRequest, PortfolioAsset, RebalanceInfo
from src.liquidation.scoring_utils import check_contribution_reconciliation
from src.main import app

TS = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)


def _asset(asset_id: str, **overrides) -> PortfolioAsset:
    payload = {
        "asset_id": asset_id,
        "asset_type": AssetType.STOCK,
        "asset_class": AssetClass.EQUITY,
        "timestamp": TS,
        "current_value": 100_000.0,
        "purchase_value": 90_000.0,
        "liquidity": 0.6,
        "expected_return": 0.08,
        "volatility": 0.20,
        "max_drawdown": 0.25,
        "loss_probability": 0.25,
        "tax_rate": 0.15,
        "lock_in": False,
        "maturity": False,
        "sell_allowed": True,
        "holding_period_days": 90.0,
        "days_since_last_sell": 30.0,
    }
    payload.update(overrides)
    return PortfolioAsset(**payload)


class TestEnginePolicyGateAndEmptyStates:
    def test_empty_policy_registry_raises_policy_not_configured(self):
        with pytest.raises(PolicyNotConfiguredError) as exc_info:
            SmartLiquidationEngine(PolicyRegistry())
        assert exc_info.value.decision_id == "DEC-A01"

    def test_empty_portfolio_returns_deterministic_hold(self):
        engine = SmartLiquidationEngine(create_phase2_policy_registry())
        plan = engine.evaluate(
            LiquidationRequest(
                required_amount=10_000.0,
                urgency_days=5,
                market_state=MarketState.NEUTRAL,
                assets=[],
            )
        )
        assert plan.status is LiquidationPlanStatus.HOLD
        assert plan.allocations == ()
        assert plan.total_liquidated == 0.0
        assert plan.shortfall == pytest.approx(10_000.0)
        assert plan.shortfall_warning is not None

    def test_all_locked_or_blocked_assets_return_hold(self):
        engine = SmartLiquidationEngine(create_phase2_policy_registry())
        plan = engine.evaluate(
            LiquidationRequest(
                required_amount=20_000.0,
                urgency_days=10,
                market_state=MarketState.RISK_OFF,
                assets=[
                    _asset("locked", lock_in=True),
                    _asset("unmatured", maturity=True),
                    _asset("blocked", sell_allowed=False),
                ],
            )
        )
        assert plan.status is LiquidationPlanStatus.HOLD
        assert plan.allocations == ()
        assert len(plan.holds) == 3
        assert plan.total_liquidated == 0.0
        assert plan.shortfall == pytest.approx(20_000.0)


class TestEndToEndAllocationSafetyChurnOverride:
    def test_multi_asset_end_to_end_reconciliation_and_determinism(self):
        engine = SmartLiquidationEngine(create_phase2_policy_registry())
        assets = [
            _asset(
                "eq-high-risk",
                asset_class=AssetClass.EQUITY,
                current_value=100_000.0,
                purchase_value=95_000.0,
                liquidity=0.95,
                volatility=0.40,
                max_drawdown=0.50,
                loss_probability=0.70,
                expected_return=0.02,
                tax_rate=0.10,
            ),
            _asset(
                "debt-bond",
                asset_type=AssetType.BOND,
                asset_class=AssetClass.DEBT,
                current_value=100_000.0,
                purchase_value=98_000.0,
                liquidity=0.80,
                volatility=0.10,
                max_drawdown=0.10,
                loss_probability=0.10,
                expected_return=0.06,
                tax_rate=0.10,
            ),
            _asset(
                "gold-etf",
                asset_type=AssetType.GOLD,
                asset_class=AssetClass.GOLD,
                current_value=80_000.0,
                purchase_value=60_000.0,
                liquidity=0.70,
                volatility=0.18,
                max_drawdown=0.20,
                loss_probability=0.20,
                expected_return=0.08,
                tax_rate=0.20,
            ),
            _asset(
                "eq-winner",
                asset_class=AssetClass.EQUITY,
                current_value=120_000.0,
                purchase_value=60_000.0,
                liquidity=0.60,
                volatility=0.15,
                max_drawdown=0.15,
                loss_probability=0.10,
                expected_return=0.18,
                tax_rate=0.25,
            ),
            _asset(
                "re-prop",
                asset_type=AssetType.REAL_ESTATE,
                asset_class=AssetClass.REAL_ESTATE,
                current_value=300_000.0,
                purchase_value=200_000.0,
                liquidity=0.10,
                volatility=0.12,
                max_drawdown=0.15,
                loss_probability=0.15,
                expected_return=0.09,
                tax_rate=0.20,
            ),
        ]
        request = LiquidationRequest(
            required_amount=40_000.0,
            urgency_days=4,
            market_state=MarketState.RISK_OFF,
            assets=assets,
        )

        plan_a = engine.evaluate(request)
        plan_b = engine.evaluate(request)
        assert plan_a == plan_b
        assert plan_a.status is LiquidationPlanStatus.EXECUTED
        assert plan_a.total_liquidated == pytest.approx(40_000.0)
        assert plan_a.shortfall == 0.0
        assert sum(a.sell_amount for a in plan_a.allocations) == pytest.approx(40_000.0)
        for score in plan_a.scores:
            check_contribution_reconciliation(
                {**score.contributions, "intelligence_delta": score.intelligence_delta},
                score.adj_sell_score,
                tolerance=1e-9,
            )

    def test_upfront_churn_filtering_and_stable_deprioritization(self):
        engine = SmartLiquidationEngine(
            create_phase2_policy_registry(
                single_asset_override=SingleAssetOverridePolicy(enabled=False),
                safety_allocation=SafetyAllocationPolicy(
                    alpha_bands=AlphaBandPolicy(
                        high_score_cutoff=0.50,
                        mid_score_cutoff=0.20,
                        high_fraction=0.70,
                        mid_fraction=0.40,
                        low_fraction=0.20,
                    )
                ),
            )
        )
        recent_buy = _asset(
            "recent-buy",
            asset_class=AssetClass.EQUITY,
            holding_period_days=None,
            purchase_timestamp=TS - timedelta(days=5),
            liquidity=0.99,
            volatility=0.50,
            max_drawdown=0.60,
        )
        recent_sell = _asset(
            "recent-sell",
            asset_class=AssetClass.DEBT,
            asset_type=AssetType.BOND,
            days_since_last_sell=3.0,
            liquidity=0.95,
        )
        stable_asset = _asset(
            "stable-high",
            asset_class=AssetClass.EQUITY,
            liquidity=0.90,
            volatility=0.40,
            max_drawdown=0.40,
            loss_probability=0.75,
            previous_score=0.55,
        )
        # Compute stable_asset's actual adj_sell_score indirectly by picking previous_score near it,
        # or inspect plan.scores and verify non-STABLE asset is preferred first.
        non_stable = _asset(
            "active-gold",
            asset_type=AssetType.GOLD,
            asset_class=AssetClass.GOLD,
            current_value=100_000.0,
            liquidity=0.70,
            volatility=0.25,
            max_drawdown=0.25,
            previous_score=-0.50,
        )
        # First run to get exact adj_sell_score of stable-high so |adj - prev| < 0.10
        probe = engine.evaluate(
            LiquidationRequest(
                required_amount=10_000.0,
                urgency_days=14,
                market_state=MarketState.NEUTRAL,
                assets=[recent_buy, recent_sell, stable_asset, non_stable],
            )
        )
        stable_score = next(
            s.adj_sell_score for s in probe.scores if s.asset_id == "stable-high"
        )
        stable_asset_exact = stable_asset.model_copy(update={"previous_score": stable_score})
        plan = engine.evaluate(
            LiquidationRequest(
                required_amount=10_000.0,
                urgency_days=14,
                market_state=MarketState.NEUTRAL,
                assets=[recent_buy, recent_sell, stable_asset_exact, non_stable],
            )
        )
        allocated_ids = {a.asset_id for a in plan.allocations}
        assert "recent-buy" not in allocated_ids
        assert "recent-sell" not in allocated_ids
        assert plan.allocations[0].asset_id == "active-gold"

    def test_concentration_cap_redistribution_and_shortfall_warning(self):
        engine = SmartLiquidationEngine(
            create_phase2_policy_registry(
                single_asset_override=SingleAssetOverridePolicy(enabled=False),
                safety_allocation=SafetyAllocationPolicy(
                    class_concentration_cap=0.80,
                    min_surviving_classes=2,
                    shortfall_behavior=ShortfallBehavior.STRICT_ADVISORY,
                    alpha_bands=AlphaBandPolicy(
                        high_score_cutoff=0.40,
                        mid_score_cutoff=0.10,
                        high_fraction=0.70,
                        mid_fraction=0.40,
                        low_fraction=0.20,
                    ),
                ),
            )
        )
        # Equity can sell plenty (100k * 0.70 = 70k), Debt can only sell at most 10k * 0.20 = 2k.
        # Strict 80% cap forces Equity <= 4 * 2k = 8k, Total <= 10k, triggering SHORTFALL for R=50k.
        eq = _asset(
            "eq-1",
            asset_class=AssetClass.EQUITY,
            current_value=100_000.0,
            purchase_value=100_000.0,
            liquidity=0.95,
            volatility=0.40,
            max_drawdown=0.40,
            loss_probability=0.70,
            expected_return=0.01,
        )
        debt = _asset(
            "debt-1",
            asset_type=AssetType.BOND,
            asset_class=AssetClass.DEBT,
            current_value=10_000.0,
            purchase_value=10_000.0,
            liquidity=0.10,
            volatility=0.05,
            max_drawdown=0.05,
            loss_probability=0.05,
            expected_return=0.12,
        )
        plan = engine.evaluate(
            LiquidationRequest(
                required_amount=50_000.0,
                urgency_days=5,
                market_state=MarketState.RISK_OFF,
                assets=[eq, debt],
            )
        )
        assert plan.status is LiquidationPlanStatus.PARTIAL_SHORTFALL
        assert plan.shortfall > 0.0
        assert plan.shortfall_warning is not None
        assert plan.total_liquidated == pytest.approx(10_000.0)
        eq_sell = next(a.sell_amount for a in plan.allocations if a.asset_id == "eq-1")
        assert eq_sell <= 0.80 * plan.total_liquidated + 1e-6

    def test_two_class_survival_curtails_penultimate_wipeout(self):
        engine = SmartLiquidationEngine(
            create_phase2_policy_registry(
                single_asset_override=SingleAssetOverridePolicy(enabled=False),
                safety_allocation=SafetyAllocationPolicy(
                    class_concentration_cap=1.0,
                    min_surviving_classes=2,
                    shortfall_behavior=ShortfallBehavior.AUTO_RELAX_ALPHA,
                ),
            )
        )
        # Two classes each worth 50k, R=100k -> auto-relax could try selling both to 0,
        # but 2-class survival must keep >= 2 classes with V_after > 0.
        eq = _asset("eq-1", asset_class=AssetClass.EQUITY, current_value=50_000.0, liquidity=0.9)
        debt = _asset(
            "debt-1",
            asset_type=AssetType.BOND,
            asset_class=AssetClass.DEBT,
            current_value=50_000.0,
            liquidity=0.2,
        )
        plan = engine.evaluate(
            LiquidationRequest(
                required_amount=100_000.0,
                urgency_days=14,
                market_state=MarketState.NEUTRAL,
                assets=[eq, debt],
            )
        )
        remaining_by_class = {}
        sell_by_id = {a.asset_id: a.sell_amount for a in plan.allocations}
        for asset in (eq, debt):
            remaining_by_class[asset.asset_class] = (
                remaining_by_class.get(asset.asset_class, 0.0)
                + asset.current_value
                - sell_by_id.get(asset.asset_id, 0.0)
            )
        surviving = sum(1 for val in remaining_by_class.values() if val > 0.0)
        assert surviving >= 2
        assert plan.shortfall > 0.0

    def test_single_asset_override_triggers_only_above_multi_plus_delta(self):
        engine = SmartLiquidationEngine(
            create_phase2_policy_registry(
                safety_allocation=SafetyAllocationPolicy(
                    alpha_bands=AlphaBandPolicy(
                        high_score_cutoff=0.40,
                        mid_score_cutoff=0.10,
                        high_fraction=0.70,
                        mid_fraction=0.40,
                        low_fraction=0.20,
                    )
                ),
                churn_stability=ChurnStabilityPolicy(),
                single_asset_override=SingleAssetOverridePolicy(enabled=True, margin_delta=0.05),
            )
        )
        # Asset 1 has V=100k (>= R=50k) and high AdjSellScore; multi-asset would split
        # across eq-top (limited by alpha*V or 80% cap) and a much lower-scoring bond,
        # pulling MultiScore down so SingleScore > MultiScore + 0.05 triggers override.
        eq_top = _asset(
            "eq-top",
            asset_class=AssetClass.EQUITY,
            current_value=60_000.0,
            purchase_value=60_000.0,
            liquidity=0.95,
            volatility=0.45,
            max_drawdown=0.50,
            loss_probability=0.80,
            expected_return=-0.05,
            tax_rate=0.0,
        )
        debt_low = _asset(
            "debt-low",
            asset_type=AssetType.BOND,
            asset_class=AssetClass.DEBT,
            current_value=100_000.0,
            purchase_value=40_000.0,
            liquidity=0.10,
            volatility=0.05,
            max_drawdown=0.05,
            loss_probability=0.05,
            expected_return=0.15,
            tax_rate=0.30,
        )
        plan = engine.evaluate(
            LiquidationRequest(
                required_amount=50_000.0,
                urgency_days=3,
                market_state=MarketState.RISK_OFF,
                assets=[eq_top, debt_low],
            )
        )
        assert plan.single_asset_override_applied is True
        assert plan.override_asset_id == "eq-top"
        assert len(plan.allocations) == 1
        assert plan.allocations[0].asset_id == "eq-top"
        assert plan.allocations[0].sell_amount == pytest.approx(50_000.0)
        assert plan.allocations[0].action is LiquidationAction.SELL

    def test_zero_required_amount_with_rebalance_trigger_identifies_sales(self):
        engine = SmartLiquidationEngine(create_phase2_policy_registry())
        eq = _asset("eq-over", asset_class=AssetClass.EQUITY, current_value=80_000.0)
        debt = _asset(
            "debt-under",
            asset_type=AssetType.BOND,
            asset_class=AssetClass.DEBT,
            current_value=20_000.0,
        )
        plan = engine.evaluate(
            LiquidationRequest(
                required_amount=0.0,
                urgency_days=14,
                market_state=MarketState.NEUTRAL,
                assets=[eq, debt],
                rebalance=RebalanceInfo(
                    asset_target_weights={"eq-over": 0.50, "debt-under": 0.50},
                    rebalance_threshold=0.05,
                ),
            )
        )
        assert "eq-over" in plan.rebalance_triggered_assets
        assert "debt-under" in plan.rebalance_triggered_assets
        assert plan.effective_target_amount == pytest.approx(30_000.0)
        assert plan.total_liquidated > 0.0


class TestLiquidationApiEndpoint:
    def test_post_liquidation_plan_success_and_validation_error(self):
        client = TestClient(app)
        valid_payload = {
            "required_amount": 15_000.0,
            "urgency_days": 5,
            "market_state": "RISK_OFF",
            "assets": [
                {
                    "asset_id": "eq-1",
                    "asset_type": "stock",
                    "asset_class": "equity",
                    "timestamp": "2026-12-02T12:00:00Z",
                    "current_value": 60_000.0,
                    "purchase_value": 50_000.0,
                    "liquidity": 0.9,
                    "expected_return": 0.08,
                    "volatility": 0.25,
                    "max_drawdown": 0.30,
                    "loss_probability": 0.25,
                    "tax_rate": 0.15,
                    "lock_in": 0,
                    "maturity": 0,
                    "sell_allowed": 1,
                },
                {
                    "asset_id": "bond-1",
                    "asset_type": "bond",
                    "asset_class": "debt",
                    "timestamp": "2026-12-02T12:00:00Z",
                    "current_value": 40_000.0,
                    "purchase_value": 40_000.0,
                    "liquidity": 0.5,
                    "expected_return": 0.05,
                    "volatility": 0.08,
                    "max_drawdown": 0.10,
                    "loss_probability": 0.05,
                    "tax_rate": 0.10,
                    "lock_in": 0,
                    "maturity": 0,
                    "sell_allowed": 1,
                },
            ],
        }
        resp = client.post("/api/v1/liquidation/plan", json=valid_payload)
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "EXECUTED"
        assert body["total_liquidated"] == pytest.approx(15_000.0)
        assert body["shortfall"] == 0.0
        assert len(body["allocations"]) >= 1

        # DEC-J01: percentage-point tax_rate or negative max_drawdown rejected (422)
        bad_payload = {
            **valid_payload,
            "assets": [{**valid_payload["assets"][0], "tax_rate": 15.0}],
        }
        bad_resp = client.post("/api/v1/liquidation/plan", json=bad_payload)
        assert bad_resp.status_code == 422
