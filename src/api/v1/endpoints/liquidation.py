"""FastAPI v1 endpoints for the Smart Liquidation Engine."""

from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict

from src.api.openapi import AUDITED_CALCULATION_RESPONSES, PROTECTED_READ_RESPONSES
from src.core.audit_runtime import execute_audited_endpoint_async
from src.core.persistence import AuditRunStatus
from src.liquidation.engine import LiquidationPlan, SmartLiquidationEngine
from src.liquidation.enums import MarketState
from src.liquidation.exceptions import LiquidationError
from src.liquidation.policies import (
    AlphaBandPolicy,
    IntelligenceOverlayPolicy,
    RealEstateStrategyPolicy,
    SellScoreFormulaPolicy,
    UrgencyWeightPolicy,
    WeightNormalizationPolicy,
    create_phase2_policy_registry,
)
from src.liquidation.policy import DecisionId
from src.liquidation.schemas import LiquidationRequest
from src.liquidation.scoring import (
    compute_score_bounds,
    diagnose_alpha_calibration,
    resolve_market_weights,
)

MAX_API_ASSETS = 10_000

router = APIRouter(prefix="/liquidation", tags=["Smart Liquidation"])

_REGISTRY = create_phase2_policy_registry()
_ENGINE = SmartLiquidationEngine(_REGISTRY)


class CalibrationDiagnosticsResponse(BaseModel):
    """API response reporting alpha_i band reachability under active policies."""

    model_config = ConfigDict(frozen=True)

    market_state: MarketState
    urgency_days: int
    min_base_score: float
    max_base_score: float
    min_adj_score: float
    max_adj_score: float
    neutral_midpoint_score: float
    high_score_cutoff: float
    mid_score_cutoff: float
    high_tier_reachable_from_base: bool
    high_tier_reachable_with_overlay: bool
    mid_tier_reachable_from_base: bool
    mid_tier_reachable_with_overlay: bool
    warnings: tuple[str, ...]


@router.post(
    "/plan",
    response_model=LiquidationPlan,
    responses=AUDITED_CALCULATION_RESPONSES,
    summary="Compute Smart Liquidation Plan",
    description=(
        "Evaluates portfolio holdings under the Phase 2 Smart Liquidation Engine "
        "using the owner-delegated 2026-12-02 policy configuration and returns "
        "ranked liquidation allocations, holds, factor scores, calibration warnings, "
        "and explanations. Per DEC-J01, negative max_drawdown feeds must be converted "
        "to non-negative [0, 1] magnitudes by ETL prior to calling this endpoint."
    ),
)
async def create_liquidation_plan(
    request: LiquidationRequest,
    http_request: Request,
    http_response: Response,
) -> LiquidationPlan:
    """Compute a deterministic liquidation plan for a validated request."""
    if len(request.assets) > MAX_API_ASSETS:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Portfolio asset count {len(request.assets)} exceeds API limit "
                f"of {MAX_API_ASSETS} assets."
            ),
        )
    as_of = max(
        (a.timestamp.date() for a in request.assets),
        default=datetime.now(timezone.utc).date(),
    )
    try:
        return await execute_audited_endpoint_async(
            http_request=http_request,
            http_response=http_response,
            request_payload=request,
            engine_name="smart_liquidation",
            engine_version="2.0.0",
            config_version="DEC-A01..J01",
            as_of_date=as_of,
            run_fn=lambda: _ENGINE.evaluate(request),
            status_extractor=lambda _plan: AuditRunStatus.SUCCEEDED,
            summary_extractor=lambda plan: {
                "requested_amount": plan.requested_amount,
                "total_liquidated": plan.total_liquidated,
                "shortfall": plan.shortfall,
                "scored_assets": len(plan.scores),
            },
        )
    except LiquidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc


@router.get(
    "/calibration-diagnostics",
    response_model=CalibrationDiagnosticsResponse,
    responses=PROTECTED_READ_RESPONSES,
    summary="Inspect Alpha Band Reachability Diagnostics",
    description=(
        "Reports theoretical BaseSellScore and AdjSellScore bounds and whether "
        "Section 14 alpha_i thresholds are reachable under the given MarketState "
        "and urgency_days."
    ),
)
async def get_calibration_diagnostics(
    market_state: MarketState = Query(default=MarketState.NEUTRAL),
    urgency_days: int = Query(default=14, ge=0),
) -> CalibrationDiagnosticsResponse:
    """Return mathematical score bounds and alpha_i reachability diagnostics."""
    formula: SellScoreFormulaPolicy = _REGISTRY.require(DecisionId.DEC_A01)
    norm: WeightNormalizationPolicy = _REGISTRY.require(DecisionId.DEC_B01)
    urgency: UrgencyWeightPolicy = _REGISTRY.require(DecisionId.DEC_B02)
    overlay: IntelligenceOverlayPolicy = _REGISTRY.require(DecisionId.DEC_C01)
    real_estate: RealEstateStrategyPolicy = _REGISTRY.require(DecisionId.DEC_D01)
    safety = _REGISTRY.require(DecisionId.DEC_F01)
    alpha_bands: AlphaBandPolicy = safety.alpha_bands

    weights = resolve_market_weights(market_state, urgency_days, norm, urgency)
    bounds = compute_score_bounds(
        weights, formula, market_state, urgency_days, overlay, real_estate
    )
    diag = diagnose_alpha_calibration(alpha_bands, bounds, market_state, urgency_days)
    return CalibrationDiagnosticsResponse(
        market_state=market_state,
        urgency_days=urgency_days,
        min_base_score=bounds.min_base_score,
        max_base_score=bounds.max_base_score,
        min_adj_score=bounds.min_adj_score,
        max_adj_score=bounds.max_adj_score,
        neutral_midpoint_score=bounds.neutral_midpoint_score,
        high_score_cutoff=alpha_bands.high_score_cutoff,
        mid_score_cutoff=alpha_bands.mid_score_cutoff,
        high_tier_reachable_from_base=diag.high_tier_reachable_from_base,
        high_tier_reachable_with_overlay=diag.high_tier_reachable_with_overlay,
        mid_tier_reachable_from_base=diag.mid_tier_reachable_from_base,
        mid_tier_reachable_with_overlay=diag.mid_tier_reachable_with_overlay,
        warnings=diag.warnings,
    )
