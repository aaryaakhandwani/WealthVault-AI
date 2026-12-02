"""FastAPI v1 endpoint for the Smart Liquidation Engine."""

from fastapi import APIRouter, HTTPException, status

from src.liquidation.engine import LiquidationPlan, SmartLiquidationEngine
from src.liquidation.exceptions import LiquidationError
from src.liquidation.policies import create_phase2_policy_registry
from src.liquidation.schemas import LiquidationRequest

router = APIRouter(prefix="/liquidation", tags=["Smart Liquidation"])

_ENGINE = SmartLiquidationEngine(create_phase2_policy_registry())


@router.post(
    "/plan",
    response_model=LiquidationPlan,
    summary="Compute Smart Liquidation Plan",
    description=(
        "Evaluates portfolio holdings under the Phase 2 Smart Liquidation Engine "
        "using the owner-delegated 2026-12-02 policy configuration and returns "
        "ranked liquidation allocations, holds, factor scores, and explanations."
    ),
)
async def create_liquidation_plan(request: LiquidationRequest) -> LiquidationPlan:
    """Compute a deterministic liquidation plan for a validated request."""
    try:
        return _ENGINE.evaluate(request)
    except LiquidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
