"""FastAPI routes for Finance Engine V1 statement normalization and ratio analysis."""

from fastapi import APIRouter, HTTPException, status

from src.financial.engine import analyze_company_financials
from src.financial.equity_schemas import EquityScoringRequest, EquityScoringResponse
from src.financial.equity_scoring import score_equity_universe
from src.financial.exceptions import FinancialValidationError
from src.financial.health_and_risk import assess_company_financial_health
from src.financial.health_schemas import (
    CompanyHealthAssessmentRequest,
    CompanyHealthAssessmentResponse,
)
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


@router.post(
    "/health-score",
    response_model=CompanyHealthAssessmentResponse,
    status_code=status.HTTP_200_OK,
    summary="Evaluate 0-100 Financial Health Score, Peer Benchmarks, Risk Rules, and ML Features",
)
def assess_financial_health(
    request: CompanyHealthAssessmentRequest,
) -> CompanyHealthAssessmentResponse:
    """Execute Finance Engine V1 Sections 10-16 health, benchmark, beta, TTM, and risk pipeline."""
    try:
        return assess_company_financial_health(request)
    except FinancialValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc
