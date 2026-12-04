"""FastAPI routes for Portfolio Engine & 12-Layer Mutual Fund Engine."""

from fastapi import APIRouter, HTTPException, status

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
def analyze_portfolio(request: PortfolioValuationRequest) -> PortfolioAnalysisResponse:
    """Evaluate holding snapshots, allocations, diversification, performance, and construction."""
    try:
        return evaluate_portfolio(request)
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
) -> MutualFundEvaluationResponse:
    """Run 12-layer Mutual Fund evaluation, investor suitability, and churn control."""
    try:
        return evaluate_mutual_funds(request)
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
) -> RebalanceProposalResponse:
    """Compute explainable reallocation proposals without OMS execution or fabricated tax/lot rules."""
    try:
        return generate_rebalance_proposal(request)
    except PortfolioError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc
