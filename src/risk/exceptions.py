"""Domain exceptions for the WealthVault-AI quantitative risk engine."""


class RiskError(Exception):
    """Base exception for risk engine failures."""


class RiskValidationError(RiskError, ValueError):
    """Raised when risk engine inputs fail numeric, shape, or domain validation."""
