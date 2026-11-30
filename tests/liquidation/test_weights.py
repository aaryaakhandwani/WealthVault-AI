"""Tests for the neutral FactorWeights container (no defaults, no normalization)."""

import copy
import dataclasses
import inspect
import math
import pickle

import pytest

from src.liquidation.exceptions import LiquidationValidationError
from src.liquidation.factors import FactorName
from src.liquidation.weights import FactorWeights


def _valid(**overrides):
    base = {name: 0.1 for name in FactorName}
    base.update(overrides)
    return base


class TestFactorWeights:
    def test_accepts_valid_mapping(self):
        weights = FactorWeights.from_mapping(_valid())
        assert weights[FactorName.RISK] == pytest.approx(0.1)
        assert weights.total == pytest.approx(0.6)

    def test_sum_above_one_is_accepted_and_not_rescaled(self):
        raw = {
            FactorName.LIQUIDITY: 0.30,
            FactorName.RISK: 0.25,
            FactorName.TAX: 0.15,
            FactorName.LOSS_PROBABILITY: 0.15,
            FactorName.OPPORTUNITY_COST: 0.20,
            FactorName.ADJUSTED_RETURN: 0.10,
        }
        weights = FactorWeights.from_mapping(raw)
        assert weights.total == pytest.approx(1.15)
        for name, value in raw.items():
            assert weights[name] == value
            assert weights.as_mapping()[name] == value

    def test_accepts_ints_and_individual_zero_weights(self):
        weights = FactorWeights.from_mapping(
            {name: 0 for name in FactorName} | {FactorName.TAX: 2}
        )
        assert weights.total == 2.0
        assert weights[FactorName.RISK] == 0.0

    def test_negative_zero_is_canonicalized(self):
        weights = FactorWeights.from_mapping(_valid(**{}) | {FactorName.TAX: -0.0})
        assert math.copysign(1.0, weights[FactorName.TAX]) == 1.0

    def test_rejects_negative_weight(self):
        with pytest.raises(LiquidationValidationError):
            FactorWeights.from_mapping(_valid() | {FactorName.RISK: -0.01})

    def test_rejects_all_zero(self):
        with pytest.raises(LiquidationValidationError):
            FactorWeights.from_mapping({name: 0.0 for name in FactorName})

    def test_rejects_missing_key(self):
        data = _valid()
        del data[FactorName.TAX]
        with pytest.raises(LiquidationValidationError):
            FactorWeights.from_mapping(data)

    def test_rejects_extra_key(self):
        with pytest.raises(LiquidationValidationError):
            FactorWeights.from_mapping(_valid() | {"extra": 0.1})  # type: ignore[arg-type]

    @pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf, True, False, "0.1", None])
    def test_rejects_bad_values(self, bad):
        with pytest.raises(LiquidationValidationError):
            FactorWeights.from_mapping(_valid() | {FactorName.LIQUIDITY: bad})

    def test_rejects_overflowing_total(self):
        with pytest.raises(LiquidationValidationError):
            FactorWeights.from_mapping({name: 1e308 for name in FactorName})

    def test_as_mapping_is_read_only(self):
        weights = FactorWeights.from_mapping(_valid())
        with pytest.raises(TypeError):
            weights.as_mapping()[FactorName.RISK] = 5.0  # type: ignore[index]

    def test_input_mapping_mutation_does_not_affect_instance(self):
        data = _valid()
        weights = FactorWeights.from_mapping(data)
        data[FactorName.RISK] = 99.0
        assert weights[FactorName.RISK] == pytest.approx(0.1)

    def test_direct_constructor_runs_validation(self):
        with pytest.raises(LiquidationValidationError):
            FactorWeights(_weights={FactorName.TAX: -5})  # type: ignore[arg-type]
        with pytest.raises(LiquidationValidationError):
            FactorWeights(_weights={})  # type: ignore[arg-type]
        with pytest.raises(LiquidationValidationError):
            FactorWeights(_weights={name: 0.0 for name in FactorName})  # type: ignore[arg-type]

    def test_direct_constructor_accepts_valid_and_is_read_only(self):
        weights = FactorWeights(_weights=_valid())  # type: ignore[arg-type]
        assert weights.total == pytest.approx(0.6)
        with pytest.raises(TypeError):
            weights.as_mapping()[FactorName.RISK] = 5.0  # type: ignore[index]

    def test_dataclasses_replace_runs_validation(self):
        weights = FactorWeights.from_mapping(_valid())
        with pytest.raises(LiquidationValidationError):
            dataclasses.replace(weights, _weights={FactorName.TAX: -5})  # type: ignore[arg-type]

    @pytest.mark.parametrize("bad", [None, [], [(FactorName.TAX, 1.0)], 1.0, "weights"])
    def test_rejects_non_mapping(self, bad):
        with pytest.raises(LiquidationValidationError):
            FactorWeights.from_mapping(bad)  # type: ignore[arg-type]

    def test_no_default_values_in_from_mapping_signature(self):
        params = inspect.signature(FactorWeights.from_mapping).parameters
        assert all(p.default is inspect.Parameter.empty for p in params.values())
        with pytest.raises(TypeError):
            FactorWeights.from_mapping()  # type: ignore[call-arg]


class TestFactorWeightsCopyEqualityHash:
    def test_copy_deepcopy_pickle_round_trip(self):
        weights = FactorWeights.from_mapping(_valid(**{}) | {FactorName.TAX: 0.4})
        for clone in (
            copy.copy(weights),
            copy.deepcopy(weights),
            pickle.loads(pickle.dumps(weights)),
        ):
            assert clone == weights
            assert hash(clone) == hash(weights)
            assert isinstance(clone, FactorWeights)
            assert clone.as_mapping() == weights.as_mapping()

    def test_deepcopy_is_independent_and_still_read_only(self):
        weights = FactorWeights.from_mapping(_valid())
        clone = copy.deepcopy(weights)
        assert clone is not weights
        assert clone.as_mapping() is not weights.as_mapping()
        with pytest.raises(TypeError):
            clone.as_mapping()[FactorName.TAX] = 9.0  # type: ignore[index]
        with pytest.raises(dataclasses.FrozenInstanceError):
            clone._weights = {}  # type: ignore[misc]

    def test_copy_is_still_validated_on_reconstruction(self):
        weights = FactorWeights.from_mapping(_valid())
        cls, args = weights.__reduce__()
        assert cls is FactorWeights
        bad = dict(args[0])
        bad[FactorName.TAX] = -1.0
        with pytest.raises(LiquidationValidationError):
            cls(bad)

    def test_unpickling_tampered_state_is_validated(self):
        weights = FactorWeights.from_mapping(_valid())
        cls, args = weights.__reduce__()
        bad = dict(args[0])
        bad[FactorName.TAX] = -1.0

        class _Tampered:
            def __reduce__(self):
                return (cls, (bad,))

        payload = pickle.dumps(_Tampered())
        with pytest.raises(LiquidationValidationError):
            pickle.loads(payload)

    def test_equality_is_by_value(self):
        a = FactorWeights.from_mapping(_valid())
        b = FactorWeights.from_mapping(_valid())
        c = FactorWeights.from_mapping(_valid(**{}) | {FactorName.RISK: 0.2})
        assert a == b
        assert a != c
        assert a != object()
        assert a != _valid()

    def test_hash_is_consistent_with_equality(self):
        a = FactorWeights.from_mapping(_valid())
        b = FactorWeights.from_mapping({name: 0.1 for name in reversed(list(FactorName))})
        c = FactorWeights.from_mapping(_valid(**{}) | {FactorName.RISK: 0.2})
        assert a == b
        assert hash(a) == hash(b)
        assert len({a, b, c}) == 2
        assert {a: "x"}[b] == "x"

    def test_negative_zero_and_zero_are_equal_with_equal_hash(self):
        base = {name: 0.1 for name in FactorName}
        pos = FactorWeights.from_mapping(base | {FactorName.TAX: 0.0})
        neg = FactorWeights.from_mapping(base | {FactorName.TAX: -0.0})
        assert pos == neg
        assert hash(pos) == hash(neg)

    def test_int_and_float_weights_hash_equally(self):
        ints = FactorWeights.from_mapping({name: 1 for name in FactorName})
        floats = FactorWeights.from_mapping({name: 1.0 for name in FactorName})
        assert ints == floats
        assert hash(ints) == hash(floats)
