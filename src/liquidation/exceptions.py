"""Domain exceptions for the Smart Liquidation Engine."""


class LiquidationError(Exception):
    """Base exception for all Smart Liquidation Engine errors."""


class LiquidationValidationError(LiquidationError, ValueError):
    """Raised when liquidation inputs fail domain validation."""


class NormalizationError(LiquidationError, ValueError):
    """Raised when feature normalization encounters invalid numeric inputs."""


class NoEligibleAssetsError(LiquidationError):
    """Raised when no portfolio assets are eligible for liquidation."""


class PendingDecisionLogicError(LiquidationError, NotImplementedError):
    """Raised when invoking Phase 2 decision logic pending product sign-off."""


class PolicyNotConfiguredError(PendingDecisionLogicError):
    """Raised when a required Phase 2 policy has not been supplied by the caller.

    Attributes:
        decision_id: Identifier of the unresolved decision (for example ``DEC-A01``).
    """

    def __init__(self, decision_id: str, topic: str = "") -> None:
        self.decision_id = decision_id
        self.topic = topic
        topic_part = f" ({topic})" if topic else ""
        super().__init__(
            f"Policy for {decision_id}{topic_part} is unresolved and pending sign-off; "
            f"no default is assumed. Configure it explicitly before use."
        )

    def __reduce__(self):
        # Preserve decision_id/topic across pickle and copy round-trips.
        return (type(self), (self.decision_id, self.topic))
