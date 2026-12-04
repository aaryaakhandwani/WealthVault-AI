"""FastAPI routes for Finance Engine V1 statement normalization and ratio analysis."""

from fastapi import APIRouter, HTTPException, status

from src.financial.engine import analyze_company_financials
from src.financial.equity_schemas import EquityScoringRequest, EquityScoringResponse
from src.financial.equity_scoring import score_equity_universe
from src.financial.exceptions import FinancialValidationError
from src.financial.schemas import FinancialAnalysisRequest, FinancialAnalysisResponse

router = APIRouter(prefix="/financial", tags=["financial"])


@router.post(
    "/analyze",
    response_model=FinancialAnalysisResponse,
    status_code=status.HTTP_200_OK,
    summary="Normalize financial statements to INR Crore and evaluate core ratios",
)
def analyze_financials(request: FinancialAnalysisRequest) -> FinancialAnalysisResponse:
    """Execute Finance Engine V1 normalization, quality checks, and ratio computation."""
    try:
        return analyze_company_financials(request)
    except FinancialValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc


@router.post(
    "/equity/score",
    response_model=EquityScoringResponse,
    status_code=status.HTTP_200_OK,
    summary="Evaluate Multi-Factor Equity Scoring across a point-in-time stock universe",
)
def score_equities(request: EquityScoringRequest) -> EquityScoringResponse:
    """Run Multi-Factor Equity Scoring, macro/regime weighting, and churn control."""
    try:
        return score_equity_universe(request)
    except FinancialValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc
