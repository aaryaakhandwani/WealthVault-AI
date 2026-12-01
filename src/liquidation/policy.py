"""Explicit unresolved-policy boundary for Phase 2 (Spec Sections 8-21).

Eleven Phase 2 business decisions (DEC-A01 through DEC-J01) are pending Finance and
Product sign-off. This module defines no policy values and no concrete policy types.
It only provides a registry through which a caller must supply each policy explicitly.
Requesting a policy that was not supplied raises ``PolicyNotConfiguredError``; nothing
is defaulted or inferred.
"""

from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping, Optional, Type, TypeVar, Union

from src.liquidation.exceptions import (
    LiquidationValidationError,
    PolicyNotConfiguredError,
)

T = TypeVar("T")

_INVALID_EXPECTED_TYPE = (
    "expected_type must be a type or a non-empty tuple of types, as accepted by "
    "isinstance."
)


class DecisionId(str, Enum):
    """Identifiers of the pending Phase 2 business decisions."""

    DEC_A01 = "DEC-A01"
    DEC_B01 = "DEC-B01"
    DEC_B02 = "DEC-B02"
    DEC_C01 = "DEC-C01"
    DEC_D01 = "DEC-D01"
    DEC_E01 = "DEC-E01"
    DEC_F01 = "DEC-F01"
    DEC_G01 = "DEC-G01"
    DEC_H01 = "DEC-H01"
    DEC_I01 = "DEC-I01"
    DEC_J01 = "DEC-J01"


DECISION_TOPICS: Mapping[DecisionId, str] = MappingProxyType(
    {
        DecisionId.DEC_A01: "SellScore directionality and factor signs",
        DecisionId.DEC_B01: "Regime weight normalization",
        DecisionId.DEC_B02: "Urgency weight adjustment",
        DecisionId.DEC_C01: "Intelligence layer overlays and thresholds",
        DecisionId.DEC_D01: "Real estate strategy",
        DecisionId.DEC_E01: "Single-asset optimization and override",
        DecisionId.DEC_F01: "Safety layer caps, redistribution and shortfall",
        DecisionId.DEC_G01: "Stability check and churn control ordering",
        DecisionId.DEC_H01: "Confidence score",
        DecisionId.DEC_I01: "Output contract, action bands and empty portfolio",
        DecisionId.DEC_J01: "Input conventions for drawdown, tax rate, horizon",
    }
)


_PROBE = object()


def _is_instance(value: object, expected_type: Any) -> bool:
    """``isinstance`` that reports an invalid ``expected_type`` as a validation error."""
    try:
        return isinstance(value, expected_type)
    except TypeError:
        raise LiquidationValidationError(_INVALID_EXPECTED_TYPE) from None


def _validate_expected_type(expected_type: Any) -> None:
    """Accept what ``isinstance`` accepts, but reject empty tuples and bad members.

    Each tuple member is probed on its own because ``isinstance`` short-circuits on
    the first matching member and would otherwise hide an invalid later member.
    """
    if isinstance(expected_type, tuple):
        if not expected_type:
            raise LiquidationValidationError(_INVALID_EXPECTED_TYPE)
        for member in expected_type:
            _validate_expected_type(member)
        return
    _is_instance(_PROBE, expected_type)


def _describe_type(expected_type: Any) -> str:
    """Readable name for a type, a tuple of types, or an object without ``__name__``."""
    if isinstance(expected_type, tuple):
        return " or ".join(_describe_type(member) for member in expected_type)
    name = getattr(expected_type, "__name__", None)
    return name if isinstance(name, str) else repr(expected_type)


class PolicyRegistry:
    """Immutable container of caller-supplied policies keyed by ``DecisionId``.

    The registry has no defaults. An empty registry reports every decision as
    unresolved. Policy objects are opaque to this class.

    Contract:

    * Equality is by contents: two registries are equal when they hold equal
      policies for the same decision ids, regardless of insertion order.
    * The hash is derived from the contents, like a tuple's hash. It therefore
      raises ``TypeError`` if any supplied policy object is unhashable. The
      registry itself never mutates.
    * ``copy.copy``, ``copy.deepcopy`` and ``pickle`` rebuild the registry through
      the constructor. A shallow copy shares the policy objects; a deep copy
      copies them. Pickling requires the policy objects to be picklable and should
      only be used in-process or with trusted data.
    """

    __slots__ = ("_policies",)

    def __init__(self, policies: Optional[Mapping[DecisionId, object]] = None) -> None:
        items: dict[DecisionId, object] = {}
        if policies is not None:
            for key, value in policies.items():
                if not isinstance(key, DecisionId):
                    raise LiquidationValidationError(
                        f"Policy registry keys must be DecisionId members, got {key!r}."
                    )
                if value is None:
                    raise LiquidationValidationError(
                        f"Policy for {key.value} must not be None."
                    )
                items[key] = value
        object.__setattr__(self, "_policies", MappingProxyType(items))

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("PolicyRegistry is immutable.")

    def __delattr__(self, name: str) -> None:
        raise AttributeError("PolicyRegistry is immutable.")

    def __reduce__(self) -> tuple[Any, ...]:
        return (type(self), (dict(self._policies),))

    def __eq__(self, other: object) -> bool:
        if other.__class__ is not self.__class__:
            return NotImplemented
        return dict(self._policies) == dict(other._policies)

    def __hash__(self) -> int:
        return hash(frozenset(self._policies.items()))

    @property
    def policies(self) -> Mapping[DecisionId, object]:
        """Read-only view of the configured policies."""
        return self._policies

    def is_configured(self, decision_id: DecisionId) -> bool:
        """Return True if a policy has been supplied for ``decision_id``."""
        return decision_id in self._policies

    def require(
        self,
        decision_id: DecisionId,
        expected_type: Optional[Union[Type[T], tuple[Any, ...]]] = None,
    ) -> Any:
        """Return the configured policy or fail clearly.

        ``expected_type`` may be a type or a non-empty tuple of types, with the
        same meaning as in ``isinstance``. It is validated before the policy is
        looked up, so an invalid value fails the same way whether or not the
        decision is configured.

        Raises:
            PolicyNotConfiguredError: If no policy was supplied for ``decision_id``.
            LiquidationValidationError: If ``decision_id`` is not a ``DecisionId``,
                ``expected_type`` is not a type or non-empty tuple of types, or the
                policy is not an instance of ``expected_type``.
        """
        if not isinstance(decision_id, DecisionId):
            raise LiquidationValidationError(
                f"decision_id must be a DecisionId member, got {decision_id!r}."
            )
        if expected_type is not None:
            _validate_expected_type(expected_type)
        if decision_id not in self._policies:
            raise PolicyNotConfiguredError(
                decision_id.value, DECISION_TOPICS[decision_id]
            )
        policy = self._policies[decision_id]
        if expected_type is not None and not _is_instance(policy, expected_type):
            raise LiquidationValidationError(
                f"Policy for {decision_id.value} must be an instance of "
                f"{_describe_type(expected_type)}, got {type(policy).__name__}."
            )
        return policy

    def with_policy(self, decision_id: DecisionId, policy: object) -> "PolicyRegistry":
        """Return a new registry with ``policy`` set for ``decision_id``."""
        updated = dict(self._policies)
        updated[decision_id] = policy
        return PolicyRegistry(updated)

    def unresolved(self) -> tuple[DecisionId, ...]:
        """Return unconfigured decision ids in enum order."""
        return tuple(d for d in DecisionId if d not in self._policies)
