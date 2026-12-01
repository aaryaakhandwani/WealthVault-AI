"""Tests for factor preparation (Spec Sections 5 and 6), without signs or weights."""

import copy
import dataclasses
import pickle
from datetime import datetime, timezone

import pytest

from src.liquidation.calculations import compute_derived_metrics
from src.liquidation.enums import AssetClass, AssetType
from src.liquidation.exceptions import LiquidationValidationError
from src.liquidation.factors import AssetFactors, FactorName, FactorTable, prepare_factors
from src.liquidation.normalization import min_max_normalize
from src.liquidation.schemas import PortfolioAsset

TS = datetime(2026, 1, 15, 12, 0, 0, tzinfo=timezone.utc)


def make_asset(asset_id: str, **overrides) -> PortfolioAsset:
    data = {
        "asset_id": asset_id,
        "asset_type": AssetType.STOCK,
        "asset_class": AssetClass.EQUITY,
        "timestamp": TS,
        "current_value": 110_000.0,
        "purchase_value": 100_000.0,
        "lock_in": False,
        "maturity": False,
        "sell_allowed": True,
    }
    data.update(overrides)
    return PortfolioAsset(**data)


def full_asset(asset_id: str, **overrides) -> PortfolioAsset:
    base = {
        "liquidity": 0.5,
        "expected_return": 0.08,
        "volatility": 0.2,
        "max_drawdown": 0.3,
        "loss_probability": 0.2,
        "tax_rate": 0.15,
    }
    base.update(overrides)
    return make_asset(asset_id, **base)


class TestPrepareFactors:
    def test_all_features_present_matches_min_max_of_raw_columns(self):
        assets = [
            full_asset("A", liquidity=0.9, expected_return=0.10, volatility=0.10,
                       max_drawdown=0.20, loss_probability=0.10, tax_rate=0.10),
            full_asset("B", liquidity=0.5, expected_return=0.05, volatility=0.20,
                       max_drawdown=0.30, loss_probability=0.30, tax_rate=0.20,
                       current_value=120_000.0),
            full_asset("C", liquidity=0.1, expected_return=-0.02, volatility=0.30,
                       max_drawdown=0.50, loss_probability=0.60, tax_rate=0.30,
                       current_value=90_000.0),
        ]
        table = prepare_factors(assets)
        metrics = [compute_derived_metrics(a) for a in assets]

        raw_columns = {
            FactorName.LIQUIDITY: [a.liquidity for a in assets],
            FactorName.RISK: [m.risk for m in metrics],
            FactorName.TAX: [m.tax for m in metrics],
            FactorName.LOSS_PROBABILITY: [a.loss_probability for a in assets],
            FactorName.OPPORTUNITY_COST: [m.opportunity_cost for m in metrics],
            FactorName.ADJUSTED_RETURN: [m.adjusted_return for m in metrics],
        }
        for name, column in raw_columns.items():
            expected = min_max_normalize(column)
            for i, row in enumerate(table.rows):
                assert row.raw[name] == column[i]
                assert row.normalized[name] == pytest.approx(expected[i])

        assert table.asset_ids == ("A", "B", "C")
        assert len(table) == 3

    def test_missing_tax_rate_is_isolated_to_tax_factor(self):
        assets = [
            make_asset("A", tax_rate=None),
            make_asset("B", tax_rate=0.15),
            make_asset("C", tax_rate=0.20),
        ]
        table = prepare_factors(assets)
        assert [r.raw[FactorName.TAX] for r in table.rows] == [None, 1500.0, 2000.0]
        assert [r.normalized[FactorName.TAX] for r in table.rows] == [0.5, 0.0, 1.0]

    def test_equal_derived_risk_normalizes_to_neutral(self):
        assets = [
            make_asset(i, volatility=0.18, max_drawdown=0.30) for i in ("A", "B", "C")
        ]
        table = prepare_factors(assets)
        for row in table.rows:
            assert row.raw[FactorName.RISK] == pytest.approx(0.24)
            assert row.normalized[FactorName.RISK] == 0.5

    def test_single_asset_is_neutral_for_every_factor(self):
        table = prepare_factors([full_asset("ONLY")])
        assert all(v == 0.5 for v in table.rows[0].normalized.values())
        assert set(table.rows[0].normalized) == set(FactorName)

    def test_missing_loss_probability_and_liquidity_map_to_neutral(self):
        assets = [
            full_asset("A", liquidity=None, loss_probability=None),
            full_asset("B", liquidity=0.2, loss_probability=0.1),
            full_asset("C", liquidity=0.8, loss_probability=0.5),
        ]
        table = prepare_factors(assets)
        a = table.get("A")
        assert a.raw[FactorName.LIQUIDITY] is None
        assert a.raw[FactorName.LOSS_PROBABILITY] is None
        assert a.normalized[FactorName.LIQUIDITY] == 0.5
        assert a.normalized[FactorName.LOSS_PROBABILITY] == 0.5
        assert a.raw[FactorName.ADJUSTED_RETURN] is None
        assert table.get("B").normalized[FactorName.LIQUIDITY] == 0.0
        assert table.get("C").normalized[FactorName.LIQUIDITY] == 1.0

    def test_negative_expected_return_handled(self):
        assets = [
            full_asset("A", expected_return=-0.10),
            full_asset("B", expected_return=0.0),
            full_asset("C", expected_return=0.10),
        ]
        table = prepare_factors(assets)
        assert table.get("A").raw[FactorName.OPPORTUNITY_COST] == pytest.approx(-11_000.0)
        assert [r.normalized[FactorName.OPPORTUNITY_COST] for r in table.rows] == [
            pytest.approx(0.0),
            pytest.approx(0.5),
            pytest.approx(1.0),
        ]

    def test_no_unit_conversion_or_sign_applied_to_raw_values(self):
        asset = full_asset("A", tax_rate=15.0, max_drawdown=-0.3)
        row = prepare_factors([asset]).get("A")
        metrics = compute_derived_metrics(asset)
        assert row.raw[FactorName.TAX] == metrics.tax
        assert row.raw[FactorName.RISK] == metrics.risk

    def test_duplicate_asset_id_raises(self):
        with pytest.raises(LiquidationValidationError):
            prepare_factors([make_asset("A"), make_asset("A")])

    def test_non_portfolio_asset_raises(self):
        with pytest.raises(LiquidationValidationError):
            prepare_factors([make_asset("A"), {"asset_id": "B"}])  # type: ignore[list-item]

    def test_empty_input_gives_empty_table(self):
        table = prepare_factors([])
        assert isinstance(table, FactorTable)
        assert len(table) == 0
        assert table.rows == ()
        assert table.asset_ids == ()

    def test_input_list_and_assets_not_mutated(self):
        assets = [full_asset("A"), full_asset("B", expected_return=0.01)]
        snapshot_list = list(assets)
        snapshot_dumps = [a.model_dump() for a in assets]
        prepare_factors(assets)
        assert assets == snapshot_list
        assert [a.model_dump() for a in assets] == snapshot_dumps

    def test_deterministic_across_calls(self):
        assets = [full_asset("A"), full_asset("B", expected_return=0.01, liquidity=0.9)]
        assert prepare_factors(assets) == prepare_factors(assets)

    def test_get_unknown_id_raises(self):
        table = prepare_factors([make_asset("A")])
        assert isinstance(table.get("A"), AssetFactors)
        with pytest.raises(LiquidationValidationError):
            table.get("missing")

    def test_rows_expose_read_only_mappings(self):
        row = prepare_factors([make_asset("A")]).get("A")
        with pytest.raises(TypeError):
            row.raw[FactorName.TAX] = 1.0  # type: ignore[index]
        with pytest.raises(TypeError):
            row.normalized[FactorName.TAX] = 1.0  # type: ignore[index]

    def test_normalization_set_is_exactly_the_supplied_assets(self):
        both = prepare_factors([make_asset("A", liquidity=0.2), make_asset("B", liquidity=0.8)])
        solo = prepare_factors([make_asset("A", liquidity=0.2)])
        assert both.get("A").normalized[FactorName.LIQUIDITY] == 0.0
        assert solo.get("A").normalized[FactorName.LIQUIDITY] == 0.5


class TestFactorTableCopyEqualityHash:
    @staticmethod
    def _table():
        return prepare_factors(
            [
                full_asset("A", liquidity=0.2),
                make_asset("B"),
                full_asset("C", liquidity=0.9, volatility=0.4),
            ]
        )

    def test_asset_factors_round_trips(self):
        row = self._table().get("A")
        for clone in (copy.copy(row), copy.deepcopy(row), pickle.loads(pickle.dumps(row))):
            assert isinstance(clone, AssetFactors)
            assert clone == row
            assert hash(clone) == hash(row)

    def test_factor_table_round_trips(self):
        table = self._table()
        for clone in (
            copy.copy(table),
            copy.deepcopy(table),
            pickle.loads(pickle.dumps(table)),
        ):
            assert isinstance(clone, FactorTable)
            assert clone == table
            assert hash(clone) == hash(table)
            assert clone.asset_ids == table.asset_ids

    def test_deepcopy_is_independent_and_still_read_only(self):
        table = self._table()
        clone = copy.deepcopy(table)
        assert clone is not table
        assert clone.rows[0] is not table.rows[0]
        assert clone.rows[0].raw is not table.rows[0].raw
        with pytest.raises(TypeError):
            clone.rows[0].raw[FactorName.TAX] = 1.0  # type: ignore[index]
        with pytest.raises(TypeError):
            clone.rows[0].normalized[FactorName.TAX] = 1.0  # type: ignore[index]
        with pytest.raises(dataclasses.FrozenInstanceError):
            clone.rows[0].asset_id = "Z"  # type: ignore[misc]

    def test_missing_raw_values_survive_round_trip(self):
        row = self._table().get("B")
        assert row.raw[FactorName.LIQUIDITY] is None
        clone = pickle.loads(pickle.dumps(row))
        assert clone.raw[FactorName.LIQUIDITY] is None
        assert clone == row

    def test_equality_is_by_value(self):
        assert self._table() == self._table()
        assert self._table() != prepare_factors([full_asset("A", liquidity=0.2)])
        assert self._table().get("A") != self._table().get("C")
        assert self._table() != object()

    def test_hash_is_content_based_and_usable_in_sets(self):
        a, b = self._table(), self._table()
        assert a is not b
        assert hash(a) == hash(b)
        assert len({a, b}) == 1
        assert self._table().get("A") in {self._table().get("A")}
        assert {a: 1}[b] == 1

    def test_reconstruction_keeps_row_order(self):
        table = self._table()
        assert pickle.loads(pickle.dumps(table)).asset_ids == ("A", "B", "C")
