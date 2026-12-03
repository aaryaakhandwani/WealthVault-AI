"""FastAPI routes for Portfolio Engine Phase 1."""

from fastapi import APIRouter, HTTPException, status

from src.portfolio.exceptions import PortfolioError
from src.portfolio.schemas import PortfolioAnalysisResponse, PortfolioValuationRequest
from src.portfolio.valuation import evaluate_portfolio

router = APIRouter(prefix="/portfolio", tags=["Portfolio"])


@router.post(
    "/analyze",
    response_model=PortfolioAnalysisResponse,
    status_code=status.HTTP_200_OK,
    summary="Evaluate multi-asset portfolio valuation, allocations, risk, and sizing",
)
def analyze_portfolio(request: PortfolioValuationRequest) -> PortfolioAnalysisResponse:
    """Evaluate holding snapshots, allocations, diversification, performance, and construction."""
    try:
        return evaluate_portfolio(request)
    except PortfolioError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
