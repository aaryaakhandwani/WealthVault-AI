"""Tests for the unresolved-policy boundary (Phase 2 foundations, no policy values)."""

import copy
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


class TestPolicyRegistryCopyEqualityHash:
    @staticmethod
    def _registry():
        return PolicyRegistry({DecisionId.DEC_A01: 1, DecisionId.DEC_H01: "conf"})

    def test_copy_deepcopy_pickle_round_trip(self):
        registry = self._registry()
        for clone in (
            copy.copy(registry),
            copy.deepcopy(registry),
            pickle.loads(pickle.dumps(registry)),
        ):
            assert isinstance(clone, PolicyRegistry)
            assert clone == registry
            assert hash(clone) == hash(registry)
            assert clone.unresolved() == registry.unresolved()

    def test_copy_stays_immutable_and_usable(self):
        registry = self._registry()
        for clone in (copy.copy(registry), copy.deepcopy(registry)):
            assert clone is not registry
            with pytest.raises(AttributeError):
                clone._policies = {}  # type: ignore[misc]
            with pytest.raises(AttributeError):
                clone.extra = 1  # type: ignore[attr-defined]
            with pytest.raises(TypeError):
                clone.policies[DecisionId.DEC_B01] = 2  # type: ignore[index]
            extended = clone.with_policy(DecisionId.DEC_B01, 2)
            assert extended.require(DecisionId.DEC_B01) == 2
            assert not clone.is_configured(DecisionId.DEC_B01)
            assert not registry.is_configured(DecisionId.DEC_B01)

    def test_deepcopy_copies_policy_objects_and_copy_shares_them(self):
        policy = _DummyPolicy()
        registry = PolicyRegistry({DecisionId.DEC_A01: policy})
        assert copy.copy(registry).require(DecisionId.DEC_A01) is policy
        assert copy.deepcopy(registry).require(DecisionId.DEC_A01) is not policy
        assert isinstance(
            pickle.loads(pickle.dumps(registry)).require(DecisionId.DEC_A01), _DummyPolicy
        )

    def test_empty_registry_round_trips(self):
        registry = PolicyRegistry()
        clone = pickle.loads(pickle.dumps(registry))
        assert clone == registry
        assert clone.unresolved() == tuple(DecisionId)

    def test_equality_ignores_insertion_order(self):
        a = PolicyRegistry({DecisionId.DEC_A01: 1, DecisionId.DEC_H01: "x"})
        b = PolicyRegistry({DecisionId.DEC_H01: "x", DecisionId.DEC_A01: 1})
        assert a == b
        assert hash(a) == hash(b)
        assert len({a, b}) == 1

    def test_different_contents_are_unequal(self):
        base = self._registry()
        assert base != PolicyRegistry({DecisionId.DEC_A01: 1})
        assert base != PolicyRegistry({DecisionId.DEC_A01: 2, DecisionId.DEC_H01: "conf"})
        assert base != PolicyRegistry({DecisionId.DEC_A01: 1, DecisionId.DEC_B01: "conf"})
        assert PolicyRegistry() != base

    def test_equality_with_non_registry_is_false(self):
        registry = self._registry()
        assert registry != object()
        assert registry != dict(registry.policies)
        assert not (registry == None)  # noqa: E711

    def test_policies_with_identity_equality_compare_by_identity(self):
        policy = _DummyPolicy()
        a = PolicyRegistry({DecisionId.DEC_A01: policy})
        b = PolicyRegistry({DecisionId.DEC_A01: policy})
        c = PolicyRegistry({DecisionId.DEC_A01: _DummyPolicy()})
        assert a == b
        assert hash(a) == hash(b)
        assert a != c

    def test_hash_raises_type_error_for_unhashable_policy(self):
        registry = PolicyRegistry({DecisionId.DEC_A01: [1, 2]})
        with pytest.raises(TypeError):
            hash(registry)
        with pytest.raises(TypeError):
            {registry}
        assert registry == PolicyRegistry({DecisionId.DEC_A01: [1, 2]})
        assert copy.deepcopy(registry) == registry


class TestRequireExpectedType:
    def test_tuple_of_types_match_returns_policy(self):
        registry = PolicyRegistry({DecisionId.DEC_A01: "text", DecisionId.DEC_B01: 5})
        assert registry.require(DecisionId.DEC_A01, (int, str)) == "text"
        assert registry.require(DecisionId.DEC_B01, (int, str)) == 5
        assert registry.require(DecisionId.DEC_B01, (str, (int, float))) == 5

    def test_tuple_of_types_mismatch_raises_validation_error(self):
        registry = PolicyRegistry({DecisionId.DEC_A01: 1.5})
        with pytest.raises(LiquidationValidationError) as excinfo:
            registry.require(DecisionId.DEC_A01, (int, str))
        message = str(excinfo.value)
        assert "DEC-A01" in message
        assert "int or str" in message
        assert "float" in message

    def test_single_type_mismatch_message_names_types(self):
        registry = PolicyRegistry({DecisionId.DEC_A01: 1})
        with pytest.raises(LiquidationValidationError, match="str, got int"):
            registry.require(DecisionId.DEC_A01, str)

    def test_none_means_no_type_check(self):
        registry = PolicyRegistry({DecisionId.DEC_A01: 1})
        assert registry.require(DecisionId.DEC_A01, None) == 1

    def test_union_type_is_accepted(self):
        registry = PolicyRegistry({DecisionId.DEC_A01: 1})
        assert registry.require(DecisionId.DEC_A01, int | str) == 1
        with pytest.raises(LiquidationValidationError):
            registry.require(DecisionId.DEC_A01, float | str)

    @pytest.mark.parametrize(
        "bad",
        [123, "int", [int], (), (int, "x"), (object, "x"), ((),), list[int], {int}],
        ids=repr,
    )
    def test_invalid_expected_type_raises_validation_error(self, bad):
        registry = PolicyRegistry({DecisionId.DEC_A01: 1})
        with pytest.raises(LiquidationValidationError, match="expected_type"):
            registry.require(DecisionId.DEC_A01, bad)

    @pytest.mark.parametrize("bad", [123, "int", [int], (), (int, "x"), list[int]], ids=repr)
    def test_invalid_expected_type_wins_over_unconfigured_decision(self, bad):
        with pytest.raises(LiquidationValidationError, match="expected_type") as excinfo:
            PolicyRegistry().require(DecisionId.DEC_A01, bad)
        assert not isinstance(excinfo.value, PolicyNotConfiguredError)

    def test_valid_tuple_does_not_mask_missing_policy(self):
        with pytest.raises(PolicyNotConfiguredError):
            PolicyRegistry().require(DecisionId.DEC_A01, (int, str))

    def test_invalid_expected_type_error_does_not_leak_type_error(self):
        registry = PolicyRegistry({DecisionId.DEC_A01: 1})
        try:
            registry.require(DecisionId.DEC_A01, 123)  # type: ignore[arg-type]
        except LiquidationValidationError as exc:
            assert exc.__cause__ is None
        else:
            pytest.fail("expected LiquidationValidationError")
