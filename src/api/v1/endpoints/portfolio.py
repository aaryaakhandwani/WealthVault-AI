"""FastAPI routes for Portfolio Engine, 12-Layer Mutual Fund Engine, and Portfolio Snapshots."""

from __future__ import annotations

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response, status
from pydantic import ConfigDict, Field, model_validator

from src.api.openapi import (
    AUDITED_CALCULATION_RESPONSES,
    TENANT_LIST_RESPONSES,
    TENANT_WRITE_RESPONSES,
)
from src.core.audit_runtime import execute_audited_endpoint, run_tenant_db_operation
from src.core.persistence import AuditRunStatus, PortfolioSnapshotRecord
from src.core.security import AuthPrincipal, require_tenant_principal
from src.financial.enums import ValidityStatus
from src.portfolio.exceptions import PortfolioError
from src.portfolio.mf_schemas import MutualFundEvaluationRequest, MutualFundEvaluationResponse
from src.portfolio.mutual_funds import evaluate_mutual_funds
from src.portfolio.rebalance import (
    RebalanceProposalRequest,
    RebalanceProposalResponse,
    generate_rebalance_proposal,
)
from src.portfolio.schemas import (
    FiniteFloat,
    OptionalFiniteFloat,
    PortfolioAnalysisResponse,
    PortfolioValuationRequest,
    _StrictModel,
)
from src.portfolio.valuation import evaluate_portfolio

router = APIRouter(prefix="/portfolio", tags=["Portfolio"])


@router.post(
    "/analyze",
    response_model=PortfolioAnalysisResponse,
    status_code=status.HTTP_200_OK,
    responses=AUDITED_CALCULATION_RESPONSES,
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
    responses=AUDITED_CALCULATION_RESPONSES,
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
    responses=AUDITED_CALCULATION_RESPONSES,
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


class PersistedPortfolioSnapshotCreate(_StrictModel):
    """Payload to record a chronological tenant-isolated portfolio valuation snapshot."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "portfolio_id": "PORT_MAIN",
                "snapshot_date": "2026-05-01",
                "total_value_inr": 1000000.0,
                "net_external_flow_inr": 25000.0,
                "target_weights_json": {"EQ_NIFTY": 0.60, "CASH_INR": 0.40},
                "turnover": 0.05,
                "audit_id": None,
            }
        },
    )

    portfolio_id: str = Field(..., min_length=1, max_length=64)
    snapshot_date: date
    total_value_inr: FiniteFloat = Field(..., ge=0.0)
    net_external_flow_inr: OptionalFiniteFloat = None
    target_weights_json: dict[str, FiniteFloat] = Field(default_factory=dict, max_length=2000)
    turnover: OptionalFiniteFloat = Field(default=None, ge=0.0, le=1.0)
    audit_id: Optional[str] = Field(default=None, max_length=36)

    @model_validator(mode="after")
    def clean_id(self) -> "PersistedPortfolioSnapshotCreate":
        cleaned = self.portfolio_id.strip()
        if not cleaned or any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
            raise ValueError("portfolio_id must be a clean non-empty string.")
        self.portfolio_id = cleaned
        if self.audit_id is not None:
            cleaned_audit = self.audit_id.strip()
            if not cleaned_audit or any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned_audit):
                raise ValueError("audit_id must be a clean non-empty string when provided.")
            self.audit_id = cleaned_audit
        cleaned_weights: dict[str, float] = {}
        for k, v in self.target_weights_json.items():
            ck = k.strip()
            if not ck or any(ord(ch) < 32 or ord(ch) == 127 for ch in ck):
                raise ValueError("target_weights_json keys must be clean non-empty strings.")
            if ck in cleaned_weights:
                raise ValueError(f"Duplicate target_weights_json key after trimming: {ck!r}.")
            cleaned_weights[ck] = v
        self.target_weights_json = cleaned_weights
        return self


class PersistedPortfolioSnapshotResponse(_StrictModel):
    """Tenant-isolated stored portfolio snapshot response."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    portfolio_snapshot_id: str
    tenant_id: str
    portfolio_id: str
    snapshot_date: date
    total_value_inr: float
    net_external_flow_inr: Optional[float] = None
    target_weights_json: dict[str, float]
    turnover: Optional[float] = None
    audit_id: Optional[str] = None


@router.post(
    "/snapshots",
    response_model=PersistedPortfolioSnapshotResponse,
    status_code=status.HTTP_201_CREATED,
    responses=TENANT_WRITE_RESPONSES,
    summary="Persist a chronological tenant-isolated portfolio snapshot",
)
async def create_portfolio_snapshot(
    payload: PersistedPortfolioSnapshotCreate,
    request: Request,
    _principal: AuthPrincipal = Depends(require_tenant_principal),
) -> PersistedPortfolioSnapshotResponse:
    """Save a valuation/target snapshot strictly scoped to caller's tenant."""

    def _save(uow, tenant_id: str) -> PortfolioSnapshotRecord:  # type: ignore[no-untyped-def]
        item = PortfolioSnapshotRecord(
            tenant_id=tenant_id,
            portfolio_id=payload.portfolio_id,
            snapshot_date=payload.snapshot_date,
            total_value_inr=float(payload.total_value_inr),
            net_external_flow_inr=payload.net_external_flow_inr,
            target_weights_json=dict(payload.target_weights_json),
            turnover=payload.turnover,
            audit_id=payload.audit_id,
        )
        uow.portfolio_snapshots.save_portfolio_snapshot(item)
        uow.commit()
        return item

    rec = await run_tenant_db_operation(
        request,
        operation_name="create_portfolio_snapshot",
        unavailable_detail="Database is not configured or unavailable.",
        work=_save,
    )
    return PersistedPortfolioSnapshotResponse(
        portfolio_snapshot_id=rec.portfolio_snapshot_id,
        tenant_id=rec.tenant_id,
        portfolio_id=rec.portfolio_id,
        snapshot_date=rec.snapshot_date,
        total_value_inr=rec.total_value_inr,
        net_external_flow_inr=rec.net_external_flow_inr,
        target_weights_json=rec.target_weights_json,
        turnover=rec.turnover,
        audit_id=rec.audit_id,
    )


@router.get(
    "/{portfolio_id}/snapshots",
    response_model=list[PersistedPortfolioSnapshotResponse],
    responses=TENANT_LIST_RESPONSES,
    summary="List chronological portfolio snapshots strictly within caller tenant",
)
async def list_portfolio_snapshots(
    request: Request,
    portfolio_id: str = Path(..., min_length=1, max_length=64),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=100_000),
    _principal: AuthPrincipal = Depends(require_tenant_principal),
) -> list[PersistedPortfolioSnapshotResponse]:
    """List chronological portfolio snapshots strictly for `(tenant_id, portfolio_id)`."""
    cleaned_portfolio_id = portfolio_id.strip()
    if not cleaned_portfolio_id:
        raise HTTPException(status_code=422, detail="portfolio_id must be non-empty.")
    rows = await run_tenant_db_operation(
        request,
        operation_name="list_portfolio_snapshots",
        unavailable_detail="Database is not configured or unavailable.",
        work=lambda uow, tenant_id: uow.portfolio_snapshots.list_portfolio_snapshots(
            tenant_id=tenant_id,
            portfolio_id=cleaned_portfolio_id,
            limit=limit,
            offset=offset,
        ),
    )
    return [
        PersistedPortfolioSnapshotResponse(
            portfolio_snapshot_id=r.portfolio_snapshot_id,
            tenant_id=r.tenant_id,
            portfolio_id=r.portfolio_id,
            snapshot_date=r.snapshot_date,
            total_value_inr=r.total_value_inr,
            net_external_flow_inr=r.net_external_flow_inr,
            target_weights_json=r.target_weights_json,
            turnover=r.turnover,
            audit_id=r.audit_id,
        )
        for r in rows
    ]
