"""FastAPI v1 routes for Quantitative Risk, Market Regime, and Stress Testing."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request, Response, status

from src.api.openapi import AUDITED_CALCULATION_RESPONSES
from src.core.audit_runtime import execute_audited_endpoint
from src.core.persistence import AuditRunStatus
from src.risk.exceptions import RiskError
from src.risk.schemas import (
    RiskMetricsRequest,
    RiskMetricsResponse,
    RiskRegimeRequest,
    RiskRegimeResponse,
    RiskStressRequest,
    RiskStressResponse,
    evaluate_risk_metrics,
    evaluate_risk_regime,
    evaluate_risk_stress,
)

router = APIRouter(prefix="/risk", tags=["Risk"], responses=AUDITED_CALCULATION_RESPONSES)


@router.post(
    "/metrics",
    response_model=RiskMetricsResponse,
    status_code=status.HTTP_200_OK,
    summary="Compute annualized volatility, Sharpe/Sortino, historical VaR/CVaR, and drawdown metrics",
)
def risk_metrics_endpoint(
    request: RiskMetricsRequest,
    http_request: Request,
    http_response: Response,
) -> RiskMetricsResponse:
    """Compute risk metrics strictly from caller-supplied price/return series."""
    as_of = request.as_of_date or datetime.now(timezone.utc).date()
    try:
        return execute_audited_endpoint(
            http_request=http_request,
            http_response=http_response,
            request_payload=request,
            engine_name="risk_metrics",
            engine_version="1.0.0",
            config_version="v1",
            as_of_date=as_of,
            subject_id=request.subject_id,
            run_fn=lambda: evaluate_risk_metrics(request),
            status_extractor=lambda _res: AuditRunStatus.SUCCEEDED,
            summary_extractor=lambda res: {
                "return_count": res.return_count,
                "annualized_volatility": res.annualized_volatility,
                "max_drawdown": res.max_drawdown,
                "var_loss": res.historical_var.var_loss,
            },
        )
    except RiskError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post(
    "/regime",
    response_model=RiskRegimeResponse,
    status_code=status.HTTP_200_OK,
    summary="Classify 4-state equity market regime from index prices and explicit thresholds",
)
def risk_regime_endpoint(
    request: RiskRegimeRequest,
    http_request: Request,
    http_response: Response,
) -> RiskRegimeResponse:
    """Classify market regime without fabricated default calibration thresholds."""
    as_of = request.as_of_date or datetime.now(timezone.utc).date()
    try:
        return execute_audited_endpoint(
            http_request=http_request,
            http_response=http_response,
            request_payload=request,
            engine_name="risk_regime",
            engine_version="1.0.0",
            config_version="caller_thresholds",
            as_of_date=as_of,
            subject_id=request.subject_id,
            run_fn=lambda: evaluate_risk_regime(request),
            status_extractor=lambda _res: AuditRunStatus.SUCCEEDED,
            summary_extractor=lambda res: {
                "regime": res.regime.value,
                "realized_volatility": res.realized_volatility,
                "index_max_drawdown": res.index_max_drawdown,
            },
        )
    except RiskError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post(
    "/stress",
    response_model=RiskStressResponse,
    status_code=status.HTTP_200_OK,
    summary="Evaluate instantaneous portfolio shocks and historical crash windows",
)
def risk_stress_endpoint(
    request: RiskStressRequest,
    http_request: Request,
    http_response: Response,
) -> RiskStressResponse:
    """Run deterministic portfolio stress shocks and historical crash-window comparisons."""
    as_of = request.as_of_date or datetime.now(timezone.utc).date()
    try:
        return execute_audited_endpoint(
            http_request=http_request,
            http_response=http_response,
            request_payload=request,
            engine_name="risk_stress",
            engine_version="1.0.0",
            config_version="v1",
            as_of_date=as_of,
            subject_id=request.subject_id,
            run_fn=lambda: evaluate_risk_stress(request),
            status_extractor=lambda _res: AuditRunStatus.SUCCEEDED,
            summary_extractor=lambda res: {
                "portfolio_drawdown": (
                    res.shock_scenario.portfolio_drawdown if res.shock_scenario else None
                ),
                "weighted_mean_excess_return": (
                    res.crash_window_summary.weighted_mean_excess_return
                    if res.crash_window_summary
                    else None
                ),
            },
        )
    except RiskError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
