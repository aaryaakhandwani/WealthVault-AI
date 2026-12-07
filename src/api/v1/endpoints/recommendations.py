"""FastAPI routes for Recommendations Engine (Gold DecisionScoreGold v1.0)."""

from fastapi import APIRouter, HTTPException, Request, Response, status

from src.api.openapi import AUDITED_CALCULATION_RESPONSES
from src.core.audit_runtime import execute_audited_endpoint
from src.core.persistence import AuditRunStatus
from src.financial.enums import ValidityStatus
from src.recommendations.exceptions import RecommendationError
from src.recommendations.gold import evaluate_gold_recommendation
from src.recommendations.schemas import GoldDecisionRequest, GoldDecisionResponse

router = APIRouter(prefix="/recommendations", tags=["Recommendations"], responses=AUDITED_CALCULATION_RESPONSES)


@router.post(
    "/gold",
    response_model=GoldDecisionResponse,
    status_code=status.HTTP_200_OK,
    summary="Evaluate DecisionScoreGold across Blocks 1-5",
)
def evaluate_gold_decision(
    request: GoldDecisionRequest,
    http_request: Request,
    http_response: Response,
) -> GoldDecisionResponse:
    """Compute Gold composite block scores, confidence multiplier, and action band."""
    try:
        return execute_audited_endpoint(
            http_request=http_request,
            http_response=http_response,
            request_payload=request,
            engine_name="gold_decision",
            engine_version="1.0.0",
            config_version="blocks_1_5",
            as_of_date=request.evaluation_date,
            subject_id=request.asset_symbol,
            run_fn=lambda: evaluate_gold_recommendation(request),
            status_extractor=lambda res: (
                AuditRunStatus.SUCCEEDED
                if res.overall_status == ValidityStatus.VALID
                else AuditRunStatus.PARTIAL
            ),
            summary_extractor=lambda res: {
                "asset_symbol": res.asset_symbol,
                "decision_score": res.decision_score,
                "recommendation": res.recommendation.value if res.recommendation else None,
            },
        )
    except RecommendationError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc
