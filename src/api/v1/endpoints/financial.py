"""FastAPI routes for Finance Engine V1 statement normalization and ratio analysis."""

from fastapi import APIRouter, HTTPException, Request, Response, status

from src.api.openapi import AUDITED_CALCULATION_RESPONSES
from src.core.audit_runtime import execute_audited_endpoint
from src.core.persistence import AuditRunStatus
from src.financial.engine import analyze_company_financials
from src.financial.enums import ValidityStatus
from src.financial.equity_schemas import EquityScoringRequest, EquityScoringResponse
from src.financial.equity_scoring import score_equity_universe
from src.financial.exceptions import FinancialValidationError
from src.financial.health_and_risk import assess_company_financial_health
from src.financial.health_schemas import (
    CompanyHealthAssessmentRequest,
    CompanyHealthAssessmentResponse,
)
from src.financial.schemas import FinancialAnalysisRequest, FinancialAnalysisResponse

router = APIRouter(prefix="/financial", tags=["Financial"], responses=AUDITED_CALCULATION_RESPONSES)


@router.post(
    "/analyze",
    response_model=FinancialAnalysisResponse,
    status_code=status.HTTP_200_OK,
    summary="Normalize financial statements to INR Crore and evaluate core ratios",
)
def analyze_financials(
    request: FinancialAnalysisRequest,
    http_request: Request,
    http_response: Response,
) -> FinancialAnalysisResponse:
    """Execute Finance Engine V1 normalization, quality checks, and ratio computation."""
    try:
        return execute_audited_endpoint(
            http_request=http_request,
            http_response=http_response,
            request_payload=request,
            engine_name="financial_statement_analysis",
            engine_version="1.0.0",
            config_version=request.accounting_standard,
            as_of_date=request.current_metadata.period_end,
            subject_id=request.company_id,
            run_fn=lambda: analyze_company_financials(request),
            status_extractor=lambda res: (
                AuditRunStatus.OUT_OF_SCOPE
                if res.scope_status == ValidityStatus.OUT_OF_SCOPE_V1
                else (
                    AuditRunStatus.SUCCEEDED
                    if res.scope_status == ValidityStatus.VALID
                    else AuditRunStatus.PARTIAL
                )
            ),
            summary_extractor=lambda res: {
                "company_id": res.company_id,
                "scope_status": res.scope_status.value,
            },
        )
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
def score_equities(
    request: EquityScoringRequest,
    http_request: Request,
    http_response: Response,
) -> EquityScoringResponse:
    """Run Multi-Factor Equity Scoring, macro/regime weighting, and churn control."""
    try:
        return execute_audited_endpoint(
            http_request=http_request,
            http_response=http_response,
            request_payload=request,
            engine_name="equity_scoring",
            engine_version="1.0.0",
            config_version="v1",
            as_of_date=request.as_of_date,
            run_fn=lambda: score_equity_universe(request),
            status_extractor=lambda _res: AuditRunStatus.SUCCEEDED,
            summary_extractor=lambda res: {
                "scored_count": len(res.results),
                "regime": res.regime_classified.value if res.regime_classified else None,
            },
        )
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
    http_request: Request,
    http_response: Response,
) -> CompanyHealthAssessmentResponse:
    """Execute Finance Engine V1 Sections 10-16 health, benchmark, beta, TTM, and risk pipeline."""
    try:
        return execute_audited_endpoint(
            http_request=http_request,
            http_response=http_response,
            request_payload=request,
            engine_name="financial_health_score",
            engine_version="1.0.0",
            config_version="sections_10_16",
            as_of_date=request.available_as_of,
            run_fn=lambda: assess_company_financial_health(request),
            subject_extractor=lambda res: res.company_id,
            status_extractor=lambda res: (
                AuditRunStatus.OUT_OF_SCOPE
                if res.overall_score_status == "OUT_OF_SCOPE_V1"
                else (
                    AuditRunStatus.SUCCEEDED
                    if res.overall_score_status == "SCORED"
                    else AuditRunStatus.PARTIAL
                )
            ),
            summary_extractor=lambda res: {
                "company_id": res.company_id,
                "overall_score": res.overall_score,
                "overall_score_status": res.overall_score_status,
            },
        )
    except FinancialValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc
