"""Tests for the unresolved-policy boundary (Phase 2 foundations, no policy values)."""

import inspect
import pickle

import pytest

import src.liquidation as liquidation_pkg
from src.liquidation.exceptions import (
    LiquidationError,
    LiquidationValidationError,
    PendingDecisionLogicError,
    PolicyNotConfiguredError,
)
from src.liquidation.factors import prepare_factors
from src.liquidation.policy import DECISION_TOPICS, DecisionId, PolicyRegistry
from src.liquidation.scoring_utils import check_contribution_reconciliation, clip_symmetric

EXPECTED_DECISION_IDS = [
    "DEC-A01",
    "DEC-B01",
    "DEC-B02",
    "DEC-C01",
    "DEC-D01",
    "DEC-E01",
    "DEC-F01",
    "DEC-G01",
    "DEC-H01",
    "DEC-I01",
    "DEC-J01",
]

PHASE_1_EXPORTS = [
    "AssetClass",
    "AssetType",
    "DerivedAssetMetrics",
    "LiquidationError",
    "LiquidationRequest",
    "LiquidationValidationError",
    "MarketState",
    "NEUTRAL_NORMALIZED_VALUE",
    "NoEligibleAssetsError",
    "NormalizationError",
    "PendingDecisionLogicError",
    "PortfolioAsset",
    "RebalanceInfo",
    "calculate_adjusted_return",
    "calculate_gain",
    "calculate_opportunity_cost",
    "calculate_risk",
    "calculate_tax",
    "compute_derived_metrics",
    "min_max_normalize",
    "min_max_normalize_mapping",
]


class _DummyPolicy:
    pass


class TestDecisionIds:
    def test_enum_has_exactly_the_eleven_pending_decisions(self):
        assert [d.value for d in DecisionId] == EXPECTED_DECISION_IDS

    def test_topics_cover_exactly_the_eleven_ids(self):
        assert set(DECISION_TOPICS.keys()) == set(DecisionId)
        assert len(DECISION_TOPICS) == 11
        assert all(isinstance(t, str) and t for t in DECISION_TOPICS.values())

    def test_topics_are_read_only(self):
        with pytest.raises(TypeError):
            DECISION_TOPICS[DecisionId.DEC_A01] = "changed"  # type: ignore[index]


class TestPolicyNotConfiguredError:
    def test_hierarchy(self):
        err = PolicyNotConfiguredError("DEC-A01")
        assert isinstance(err, PendingDecisionLogicError)
        assert isinstance(err, LiquidationError)
        assert isinstance(err, NotImplementedError)
        assert err.decision_id == "DEC-A01"
        assert "DEC-A01" in str(err)

    def test_pickle_round_trip_preserves_decision_id_and_topic(self):
        err = PolicyNotConfiguredError("DEC-B02", "Urgency weight adjustment")
        clone = pickle.loads(pickle.dumps(err))
        assert isinstance(clone, PolicyNotConfiguredError)
        assert clone.decision_id == "DEC-B02"
        assert clone.topic == "Urgency weight adjustment"
        assert str(clone) == str(err)


class TestPolicyRegistry:
    def test_empty_registry_reports_all_unresolved_in_enum_order(self):
        registry = PolicyRegistry()
        assert registry.unresolved() == tuple(DecisionId)
        assert len(registry.unresolved()) == 11
        assert not any(registry.is_configured(d) for d in DecisionId)

    @pytest.mark.parametrize("decision_id", list(DecisionId))
    def test_require_on_empty_registry_names_the_decision(self, decision_id):
        with pytest.raises(PolicyNotConfiguredError) as exc_info:
            PolicyRegistry().require(decision_id)
        assert exc_info.value.decision_id == decision_id.value
        message = str(exc_info.value)
        assert decision_id.value in message
        assert "no default" in message.lower()
        assert "pending" in message.lower()

    def test_with_policy_returns_new_registry_and_leaves_original(self):
        original = PolicyRegistry()
        policy = _DummyPolicy()
        updated = original.with_policy(DecisionId.DEC_A01, policy)

        assert updated is not original
        assert updated.require(DecisionId.DEC_A01) is policy
        assert updated.is_configured(DecisionId.DEC_A01)
        assert DecisionId.DEC_A01 not in updated.unresolved()
        assert len(updated.unresolved()) == 10
        assert not original.is_configured(DecisionId.DEC_A01)
        assert len(original.unresolved()) == 11

    def test_constructor_copies_input_mapping(self):
        source = {DecisionId.DEC_B01: _DummyPolicy()}
        registry = PolicyRegistry(source)
        source[DecisionId.DEC_C01] = _DummyPolicy()
        assert not registry.is_configured(DecisionId.DEC_C01)

    def test_require_with_expected_type(self):
        policy = _DummyPolicy()
        registry = PolicyRegistry({DecisionId.DEC_H01: policy})
        assert registry.require(DecisionId.DEC_H01, _DummyPolicy) is policy
        with pytest.raises(LiquidationValidationError):
            registry.require(DecisionId.DEC_H01, str)

    def test_expected_type_does_not_mask_missing_policy(self):
        with pytest.raises(PolicyNotConfiguredError):
            PolicyRegistry().require(DecisionId.DEC_H01, _DummyPolicy)

    def test_rejects_none_value(self):
        with pytest.raises(LiquidationValidationError):
            PolicyRegistry({DecisionId.DEC_A01: None})

    def test_rejects_non_decision_id_key(self):
        with pytest.raises(LiquidationValidationError):
            PolicyRegistry({"DEC-A01": _DummyPolicy()})  # type: ignore[dict-item]

    def test_require_rejects_non_decision_id(self):
        with pytest.raises(LiquidationValidationError):
            PolicyRegistry().require("DEC-A01")  # type: ignore[arg-type]

    def test_policies_view_is_read_only(self):
        registry = PolicyRegistry({DecisionId.DEC_A01: _DummyPolicy()})
        with pytest.raises(TypeError):
            registry.policies[DecisionId.DEC_B01] = _DummyPolicy()  # type: ignore[index]

    def test_registry_is_immutable(self):
        registry = PolicyRegistry()
        with pytest.raises(AttributeError):
            registry.extra = 1  # type: ignore[attr-defined]


class TestNoDefaultsGuards:
    def test_phase_1_exports_preserved(self):
        for name in PHASE_1_EXPORTS:
            assert name in liquidation_pkg.__all__
            assert hasattr(liquidation_pkg, name)

    def test_new_public_names_exported(self):
        for name in [
            "DecisionId",
            "DECISION_TOPICS",
            "PolicyRegistry",
            "PolicyNotConfiguredError",
            "FactorName",
            "AssetFactors",
            "FactorTable",
            "prepare_factors",
            "FactorWeights",
            "clip_symmetric",
            "check_contribution_reconciliation",
        ]:
            assert name in liquidation_pkg.__all__
            assert hasattr(liquidation_pkg, name)

    def test_policy_parameters_have_no_defaults(self):
        limit = inspect.signature(clip_symmetric).parameters["limit"]
        assert limit.default is inspect.Parameter.empty
        tolerance = inspect.signature(check_contribution_reconciliation).parameters["tolerance"]
        assert tolerance.default is inspect.Parameter.empty
        assert tolerance.kind is inspect.Parameter.KEYWORD_ONLY
        for param in inspect.signature(prepare_factors).parameters.values():
            assert param.default is inspect.Parameter.empty

    def test_no_default_policy_attributes_exposed(self):
        banned = ("DEFAULT", "REGIME_WEIGHTS", "SIGN", "THRESHOLD")
        for name in dir(liquidation_pkg):
            assert not any(token in name.upper() for token in banned), name
