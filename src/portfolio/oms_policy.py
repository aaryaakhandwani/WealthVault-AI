"""Zero-default OMS execution policy contracts (`PRQ-05`).

Reallocation (`src/portfolio/rebalance.py`) operates strictly in `PROPOSAL_ONLY` mode
until a product/compliance owner specifies tax-lot selection, exchange lot-size rounding,
and settlement timing (`PRQ-05`). Every field in `OmsExecutionPolicyConfig` intentionally
has NO default value so callers cannot fabricate policy decisions silently.
"""

from __future__ import annotations

from enum import Enum

from pydantic import Field, model_validator

from src.liquidation.enums import AssetType
from src.portfolio.schemas import FiniteFloat, _StrictModel


class TaxLotMethod(str, Enum):
    """Supported tax-lot selection strategies awaiting owner sign-off (`PRQ-05`)."""

    FIFO = "FIFO"
    LIFO = "LIFO"
    SPECIFIC_ID = "SPECIFIC_ID"
    HIFO = "HIFO"


class LotRoundingMode(str, Enum):
    """Rounding behavior when converting notional deltas into executable asset units."""

    FLOOR = "FLOOR"
    TRUNCATE_TO_STEP = "TRUNCATE_TO_STEP"
    FAIL_BELOW_MIN = "FAIL_BELOW_MIN"


class SettlementCycle(str, Enum):
    """Cash settlement cycle conventions awaiting product/broker confirmation (`PRQ-05`)."""

    T0 = "T0"
    T1 = "T1"
    T2 = "T2"


class ExchangeAssetExecutionRule(_StrictModel):
    """Per-`AssetType` minimum order and step-size contract with zero fabricated defaults."""

    min_order_units: FiniteFloat = Field(gt=0.0)
    step_size_units: FiniteFloat = Field(gt=0.0)
    settlement_cycle: SettlementCycle
    allow_fractional_units: bool

    @model_validator(mode="after")
    def validate_unit_constraints(self) -> "ExchangeAssetExecutionRule":
        if self.min_order_units < self.step_size_units:
            raise ValueError(
                "min_order_units must be greater than or equal to step_size_units."
            )
        if not self.allow_fractional_units:
            if not float(self.min_order_units).is_integer():
                raise ValueError(
                    "min_order_units must be a whole number when allow_fractional_units=False."
                )
            if not float(self.step_size_units).is_integer():
                raise ValueError(
                    "step_size_units must be a whole number when allow_fractional_units=False."
                )
        return self


class OmsExecutionPolicyConfig(_StrictModel):
    """Explicit owner-signed OMS execution policy required before order generation (`PRQ-05`).

    Every field is strictly required with no defaults to prevent silent policy fabrication.
    """

    tax_lot_method: TaxLotMethod
    lot_rounding_mode: LotRoundingMode
    cash_settlement_cycle: SettlementCycle
    net_buy_sell_cash_recycling: bool
    require_settled_cash_for_buys: bool
    min_trade_notional: FiniteFloat = Field(gt=0.0)
    asset_type_rules: dict[AssetType, ExchangeAssetExecutionRule] = Field(min_length=1)
    owner_policy_ref: str = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def validate_policy_metadata(self) -> "OmsExecutionPolicyConfig":
        cleaned_ref = self.owner_policy_ref.strip()
        if not cleaned_ref:
            raise ValueError("owner_policy_ref must be a non-empty string.")
        if "\x00" in cleaned_ref or "\n" in cleaned_ref or "\r" in cleaned_ref:
            raise ValueError("owner_policy_ref contains disallowed control characters.")
        object.__setattr__(self, "owner_policy_ref", cleaned_ref)
        return self


__all__ = [
    "ExchangeAssetExecutionRule",
    "LotRoundingMode",
    "OmsExecutionPolicyConfig",
    "SettlementCycle",
    "TaxLotMethod",
]
