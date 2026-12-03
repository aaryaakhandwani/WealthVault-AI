"""Domain exceptions for the WealthVault-AI Recommendations Engine."""


class RecommendationError(Exception):
    """Base exception for recommendation engine failures."""


class RecommendationValidationError(RecommendationError, ValueError):
    """Raised when recommendation inputs fail domain or numeric validation."""
