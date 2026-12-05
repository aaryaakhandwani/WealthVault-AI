"""FastAPI routes for Portfolio Engine & 12-Layer Mutual Fund Engine."""

from fastapi import APIRouter, HTTPException, Request, Response, status

from src.core.audit_runtime import execute_audited_endpoint
from src.core.persistence import AuditRunStatus
from src.financial.enums import ValidityStatus
from src.portfolio.exceptions import PortfolioError
from src.portfolio.mf_schemas import MutualFundEvaluationRequest, MutualFundEvaluationResponse
from src.portfolio.mutual_funds import evaluate_mutual_funds
from src.portfolio.rebalance import (
    RebalanceProposalRequest,
    RebalanceProposalResponse,
    generate_rebalance_proposal,
)
from src.portfolio.schemas import PortfolioAnalysisResponse, PortfolioValuationRequest
from src.portfolio.valuation import evaluate_portfolio

router = APIRouter(prefix="/portfolio", tags=["Portfolio"])


@router.post(
    "/analyze",
    response_model=PortfolioAnalysisResponse,
    status_code=status.HTTP_200_OK,
    summary="Evaluate multi-asset portfolio valuation, allocations, risk, and sizing",
)
def analyze_portfolio(
    request: PortfolioValuationRequest,
    http_request: Request,
    http_response: Response,
) -> PortfolioAnalysisResponse:
    """Evaluate holding snapshots, allocations, diversification, performance, and construction."""
    try:
        return execute_audited_endpoint(
            http_request=http_request,
            http_response=http_response,
            request_payload=request,
            engine_name="portfolio_analysis",
            engine_version="1.0.0",
            config_version=request.output_unit_scale.value,
            as_of_date=request.valuation_date,
            subject_id=request.portfolio_id,
            run_fn=lambda: evaluate_portfolio(request),
            status_extractor=lambda res: (
                AuditRunStatus.SUCCEEDED
                if res.overall_status == ValidityStatus.VALID
                else AuditRunStatus.PARTIAL
            ),
            summary_extractor=lambda res: {
                "portfolio_id": res.portfolio_id,
                "overall_status": res.overall_status.value,
                "total_market_value": res.total_market_value,
                "turnover": res.construction.turnover if res.construction else None,
            },
        )
    except PortfolioError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc


@router.post(
    "/mutual-funds/evaluate",
    response_model=MutualFundEvaluationResponse,
    status_code=status.HTTP_200_OK,
    summary="Evaluate peer-normalized 12-layer mutual fund scores (`DecisionScoreMF`)",
)
def evaluate_mutual_funds_endpoint(
    request: MutualFundEvaluationRequest,
    http_request: Request,
    http_response: Response,
) -> MutualFundEvaluationResponse:
    """Run 12-layer Mutual Fund evaluation, investor suitability, and churn control."""
    try:
        return execute_audited_endpoint(
            http_request=http_request,
            http_response=http_response,
            request_payload=request,
            engine_name="mutual_fund_12_layer",
            engine_version="1.0.0",
            config_version="v1",
            as_of_date=request.evaluation_date,
            run_fn=lambda: evaluate_mutual_funds(request),
            status_extractor=lambda _res: AuditRunStatus.SUCCEEDED,
            summary_extractor=lambda res: {"fund_count": res.fund_count},
        )
    except PortfolioError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc


@router.post(
    "/rebalance-proposal",
    response_model=RebalanceProposalResponse,
    status_code=status.HTTP_200_OK,
    summary="Generate deterministic PROPOSAL_ONLY portfolio reallocation deltas",
)
def generate_rebalance_proposal_endpoint(
    request: RebalanceProposalRequest,
    http_request: Request,
    http_response: Response,
) -> RebalanceProposalResponse:
    """Compute explainable reallocation proposals without OMS execution or fabricated tax/lot rules."""
    try:
        return execute_audited_endpoint(
            http_request=http_request,
            http_response=http_response,
            request_payload=request,
            engine_name="portfolio_rebalance_proposal",
            engine_version="1.0.0",
            config_version="PRQ-05_PROPOSAL_ONLY",
            as_of_date=request.portfolio.valuation_date,
            subject_id=request.portfolio.portfolio_id,
            body_idempotency_key=request.idempotency_key,
            run_fn=lambda: generate_rebalance_proposal(request),
            status_extractor=lambda res: (
                AuditRunStatus.SUCCEEDED
                if res.feasible and res.proposal_status == ValidityStatus.VALID
                else (
                    AuditRunStatus.PARTIAL
                    if res.feasible
                    else AuditRunStatus.REJECTED
                )
            ),
            summary_extractor=lambda res: {
                "execution_mode": res.execution_mode,
                "feasible": res.feasible,
                "proposal_status": res.proposal_status.value,
                "proposal_digest_sha256": res.proposal_digest_sha256,
                "turnover": res.turnover,
            },
        )
    except PortfolioError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc
