"""Domain exceptions for the WealthVault-AI Finance Engine."""


class FinancialEngineError(Exception):
    """Base exception for financial statement engine failures."""


class FinancialValidationError(FinancialEngineError, ValueError):
    """Raised when financial inputs fail structural, basis, or numeric validation."""
