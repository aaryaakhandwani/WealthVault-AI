"""Tests for alpha_i calibration diagnostics, safety bounds, ETL assumptions, and API contracts."""

from datetime import datetime, timezone

from fastapi.testclient import TestClient
import pytest

from src.api.v1.endpoints import liquidation as liquidation_endpoint
from src.liquidation.engine import LiquidationPlanStatus, SmartLiquidationEngine
from src.liquidation.enums import MarketState
from src.liquidation.exceptions import LiquidationValidationError
from src.liquidation.policies import (
    AlphaBandPolicy,
    IntelligenceOverlayPolicy,
    RealEstateStrategyPolicy,
    SellScoreFormulaPolicy,
    UrgencyWeightPolicy,
    WeightNormalizationPolicy,
    create_phase2_policy_registry,
)
from src.liquidation.schemas import LiquidationRequest, PortfolioAsset
from src.liquidation.scoring import (
    compute_score_bounds,
    diagnose_alpha_calibration,
    resolve_market_weights,
)
from src.main import app


def _sample_asset_payload(asset_id: str = "eq-1", **overrides) -> dict:
    payload = {
        "asset_id": asset_id,
        "asset_type": "stock",
        "asset_class": "equity",
        "timestamp": "2026-12-02T12:00:00Z",
        "current_value": 100_000.0,
        "purchase_value": 80_000.0,
        "liquidity": 0.8,
        "expected_return": 0.08,
        "volatility": 0.20,
        "max_drawdown": 0.25,
        "loss_probability": 0.25,
        "tax_rate": 0.15,
        "lock_in": 0,
        "maturity": 0,
        "sell_allowed": 1,
    }
    payload.update(overrides)
    return payload


class TestAlphaBandPolicyAndCalibrationDiagnostics:
    def test_alpha_band_policy_enforces_monotonic_and_positive_fractions(self):
        with pytest.raises(LiquidationValidationError):
            AlphaBandPolicy(high_fraction=0.30, mid_fraction=0.40, low_fraction=0.20)
        with pytest.raises(LiquidationValidationError):
            AlphaBandPolicy(high_fraction=0.70, mid_fraction=0.10, low_fraction=0.20)
        with pytest.raises(LiquidationValidationError):
            AlphaBandPolicy(high_fraction=0.0, mid_fraction=0.0, low_fraction=0.0)

    @pytest.mark.parametrize(
        "market_state,urgency_days,exp_min_base,exp_max_base,exp_max_adj,exp_high_base,exp_high_adj",
        [
            (MarketState.NEUTRAL, 14, -0.40, 0.60, 0.65, False, False),
            (MarketState.NEUTRAL, 5, -0.35 / 1.05, 0.70 / 1.05, (0.70 / 1.05) + 0.10, False, True),
            (MarketState.RISK_ON, 14, -0.55, 0.45, 0.50, False, False),
            (MarketState.RISK_ON, 5, -0.50 / 1.05, 0.55 / 1.05, (0.55 / 1.05) + 0.10, False, False),
            (
                MarketState.RISK_OFF,
                14,
                -0.35 / 1.15,
                0.80 / 1.15,
                (0.80 / 1.15) + 0.10,
                False,
                True,
            ),
            (MarketState.RISK_OFF, 5, -0.25, 0.75, 0.90, True, True),
        ],
    )
    def test_score_bounds_and_reachability_across_regimes(
        self,
        market_state: MarketState,
        urgency_days: int,
        exp_min_base: float,
        exp_max_base: float,
        exp_max_adj: float,
        exp_high_base: bool,
        exp_high_adj: bool,
    ):
        formula = SellScoreFormulaPolicy.interpretation_a()
        overlay = IntelligenceOverlayPolicy()
        weights = resolve_market_weights(
            market_state,
            urgency_days,
            WeightNormalizationPolicy.UNCONDITIONAL,
            UrgencyWeightPolicy(),
        )
        bounds = compute_score_bounds(
            weights,
            formula,
            market_state,
            urgency_days,
            overlay,
            RealEstateStrategyPolicy.PROTECT_ILLIQUID,
        )
        assert bounds.min_base_score == pytest.approx(exp_min_base)
        assert bounds.max_base_score == pytest.approx(exp_max_base)
        assert bounds.max_adj_score == pytest.approx(exp_max_adj)

        diag = diagnose_alpha_calibration(
            AlphaBandPolicy(), bounds, market_state, urgency_days
        )
        assert diag.high_tier_reachable_from_base is exp_high_base
        assert diag.high_tier_reachable_with_overlay is exp_high_adj
        assert diag.mid_tier_reachable_with_overlay is True
        if not exp_high_base:
            assert len(diag.warnings) >= 1
        else:
            assert diag.warnings == ()

    def test_engine_surfaces_calibration_warning_in_neutral_and_caps_conservatively(self):
        engine = SmartLiquidationEngine(create_phase2_policy_registry())
        ts = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)
        assets = [
            PortfolioAsset(
                **{
                    **_sample_asset_payload("eq-1", timestamp=ts),
                    "liquidity": 0.95,
                    "volatility": 0.40,
                    "max_drawdown": 0.50,
                    "loss_probability": 0.80,
                    "expected_return": 0.01,
                    "tax_rate": 0.0,
                }
            ),
            PortfolioAsset(
                **{
                    **_sample_asset_payload(
                        "debt-1",
                        asset_type="bond",
                        asset_class="debt",
                        timestamp=ts,
                    ),
                    "liquidity": 0.10,
                    "volatility": 0.05,
                    "max_drawdown": 0.05,
                    "loss_probability": 0.05,
                    "expected_return": 0.12,
                    "tax_rate": 0.30,
                }
            ),
        ]
        plan = engine.evaluate(
            LiquidationRequest(
                required_amount=10_000.0,
                urgency_days=14,
                market_state=MarketState.NEUTRAL,
                assets=assets,
            )
        )
        assert len(plan.calibration_warnings) == 1
        assert "unreachable" in plan.calibration_warnings[0].lower()
        assert all(score.alpha_fraction <= 0.40 for score in plan.scores)


class TestEtlAssumptionsAndApiIntegration:
    def test_api_rejects_unconverted_etl_drawdown_percentage_and_naive_timestamps(self):
        client = TestClient(app)
        base_req = {
            "required_amount": 10_000.0,
            "urgency_days": 5,
            "market_state": "NEUTRAL",
            "assets": [_sample_asset_payload()],
        }

        # Negative max_drawdown (ETL failed to convert) -> 422
        neg_dd = {**base_req, "assets": [_sample_asset_payload(max_drawdown=-0.25)]}
        assert client.post("/api/v1/liquidation/plan", json=neg_dd).status_code == 422

        # Percentage max_drawdown -> 422
        pct_dd = {**base_req, "assets": [_sample_asset_payload(max_drawdown=25.0)]}
        assert client.post("/api/v1/liquidation/plan", json=pct_dd).status_code == 422

        # Percentage rebalance_threshold -> 422
        pct_rebal = {
            **base_req,
            "rebalance": {"rebalance_threshold": 5.0},
        }
        assert client.post("/api/v1/liquidation/plan", json=pct_rebal).status_code == 422

        # Naive timestamp -> 422
        naive_ts = {
            **base_req,
            "assets": [_sample_asset_payload(timestamp="2026-12-02T12:00:00")],
        }
        assert client.post("/api/v1/liquidation/plan", json=naive_ts).status_code == 422

    def test_api_handles_overflow_empty_portfolio_and_asset_limit(self, monkeypatch):
        client = TestClient(app)

        # Arithmetic overflow inside derived calculations -> caught LiquidationError -> 422
        overflow_req = {
            "required_amount": 1_000.0,
            "urgency_days": 5,
            "market_state": "NEUTRAL",
            "assets": [
                _sample_asset_payload(
                    expected_return=1e200,
                    current_value=1e200,
                    purchase_value=100.0,
                )
            ],
        }
        assert client.post("/api/v1/liquidation/plan", json=overflow_req).status_code == 422

        # Empty portfolio -> 200 HOLD with calibration warning
        empty_req = {
            "required_amount": 5_000.0,
            "urgency_days": 14,
            "market_state": "NEUTRAL",
            "assets": [],
        }
        empty_resp = client.post("/api/v1/liquidation/plan", json=empty_req)
        assert empty_resp.status_code == 200
        empty_body = empty_resp.json()
        assert empty_body["status"] == LiquidationPlanStatus.HOLD.value
        assert empty_body["shortfall"] == pytest.approx(5_000.0)
        assert len(empty_body["calibration_warnings"]) == 1

        # API payload asset cap protection
        monkeypatch.setattr(liquidation_endpoint, "MAX_API_ASSETS", 1)
        too_many_req = {
            "required_amount": 1_000.0,
            "urgency_days": 5,
            "market_state": "NEUTRAL",
            "assets": [
                _sample_asset_payload("a1"),
                _sample_asset_payload("a2"),
            ],
        }
        assert client.post("/api/v1/liquidation/plan", json=too_many_req).status_code == 422

    def test_get_calibration_diagnostics_endpoint(self):
        client = TestClient(app)

        neutral = client.get(
            "/api/v1/liquidation/calibration-diagnostics",
            params={"market_state": "NEUTRAL", "urgency_days": 14},
        )
        assert neutral.status_code == 200
        neutral_body = neutral.json()
        assert neutral_body["max_base_score"] == pytest.approx(0.60)
        assert neutral_body["max_adj_score"] == pytest.approx(0.65)
        assert neutral_body["high_tier_reachable_with_overlay"] is False
        assert len(neutral_body["warnings"]) == 1

        risk_off_urgent = client.get(
            "/api/v1/liquidation/calibration-diagnostics",
            params={"market_state": "RISK_OFF", "urgency_days": 3},
        )
        assert risk_off_urgent.status_code == 200
        ro_body = risk_off_urgent.json()
        assert ro_body["max_base_score"] == pytest.approx(0.75)
        assert ro_body["max_adj_score"] == pytest.approx(0.90)
        assert ro_body["high_tier_reachable_from_base"] is True
        assert ro_body["warnings"] == []
