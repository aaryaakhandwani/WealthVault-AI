"""FastAPI routes for Recommendations Engine (Gold DecisionScoreGold v1.0)."""

from fastapi import APIRouter, HTTPException, status

from src.recommendations.exceptions import RecommendationError
from src.recommendations.gold import evaluate_gold_recommendation
from src.recommendations.schemas import GoldDecisionRequest, GoldDecisionResponse

router = APIRouter(prefix="/recommendations", tags=["Recommendations"])


@router.post(
    "/gold",
    response_model=GoldDecisionResponse,
    status_code=status.HTTP_200_OK,
    summary="Evaluate DecisionScoreGold across Blocks 1-5",
)
def evaluate_gold_decision(request: GoldDecisionRequest) -> GoldDecisionResponse:
    """Compute Gold composite block scores, confidence multiplier, and action band."""
    try:
        return evaluate_gold_recommendation(request)
    except RecommendationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
