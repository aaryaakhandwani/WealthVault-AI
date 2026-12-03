"""WealthVault-AI Portfolio Engine Phase 1: valuation, allocation, construction & risk."""

from src.portfolio.construction import build_portfolio_construction, compute_active_share
from src.portfolio.exceptions import PortfolioError, PortfolioValidationError
from src.portfolio.schemas import (
    ConstructionResult,
    HoldingPositionInput,
    HoldingValuationOutput,
    PerformanceSummary,
    PortfolioAnalysisResponse,
    PortfolioConstructionConfig,
    PortfolioDataIssue,
    PortfolioSnapshotPoint,
    PortfolioValuationRequest,
)
from src.portfolio.valuation import evaluate_portfolio

__all__ = [
    "ConstructionResult",
    "HoldingPositionInput",
    "HoldingValuationOutput",
    "PerformanceSummary",
    "PortfolioAnalysisResponse",
    "PortfolioConstructionConfig",
    "PortfolioDataIssue",
    "PortfolioError",
    "PortfolioSnapshotPoint",
    "PortfolioValidationError",
    "PortfolioValuationRequest",
    "build_portfolio_construction",
    "compute_active_share",
    "evaluate_portfolio",
]
