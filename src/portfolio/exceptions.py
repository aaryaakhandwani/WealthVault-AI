"""Domain exceptions for the WealthVault-AI Portfolio Engine."""


class PortfolioError(Exception):
    """Base exception for portfolio engine failures."""


class PortfolioValidationError(PortfolioError, ValueError):
    """Raised when portfolio inputs or constraints fail validation."""
