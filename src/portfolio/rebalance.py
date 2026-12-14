"""Proposal-only multi-asset portfolio reallocation engine (`PROPOSAL_ONLY`).

Generates deterministic, explainable weight and notional trade proposals without
dispatching orders or fabricating tax-lot (FIFO/LIFO), exchange lot-rounding, or
T+1/T+2 settlement rules (`PRQ-05`).
"""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import Field, model_validator

from src.core.persistence import (
    AuditRunStatus,
    CalculationAuditRecord,
    UnitOfWork,
    compute_canonical_payload_digest,
)
from src.financial.enums import UnitScale, ValidityStatus
from src.liquidation.enums import AssetClass, AssetType
from src.portfolio.schemas import (
    FiniteFloat,
    OptionalFiniteFloat,
    PortfolioAnalysisResponse,
    PortfolioDataIssue,
    PortfolioValuationRequest,
    _StrictModel,
)
from src.portfolio.valuation import evaluate_portfolio

_OMITTED_EXECUTION_RULES: tuple[str, ...] = (
    "Tax-lot selection method (FIFO/LIFO/Specific-ID) and realized capital-gains tax excluded (PRQ-05).",
    "Exchange minimum share-lot sizing and mutual-fund minimum/step-size rounding excluded (PRQ-05).",
    "Settlement cycle timing (T+1/T+2 cash netting and margin rules) excluded (PRQ-05).",
    "No broker or OMS order routing executed (execution_mode=PROPOSAL_ONLY).",
)


def _clean_zero(value: float) -> float:
    return 0.0 if abs(value) < 1e-10 else float(value)


class RebalanceProposalRequest(_StrictModel):
    """Input payload for generating a deterministic `PROPOSAL_ONLY` reallocation plan."""

    portfolio: PortfolioValuationRequest
    target_weights: Optional[dict[str, FiniteFloat]] = Field(default=None, max_length=2000)
    target_cash_reserve_weight: FiniteFloat = Field(default=0.0, ge=0.0, le=1.0)
    external_cash_contribution: FiniteFloat = Field(default=0.0, ge=0.0)
    min_trade_threshold_weight: FiniteFloat = Field(default=0.0, ge=0.0, le=0.5)
    max_turnover: OptionalFiniteFloat = Field(default=None, gt=0.0, le=1.0)
    dampen_to_max_turnover: bool = False
    min_cash_buffer_weight: OptionalFiniteFloat = Field(default=None, ge=0.0, le=1.0)
    max_single_name_weight: OptionalFiniteFloat = Field(default=None, gt=0.0, le=1.0)
    transaction_cost_rate: OptionalFiniteFloat = Field(default=None, ge=0.0, le=0.10)
    idempotency_key: Optional[str] = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def validate_targets_and_options(self) -> "RebalanceProposalRequest":
        if self.target_weights is not None and self.portfolio.construction_config is not None:
            raise ValueError(
                "Provide either explicit target_weights or portfolio.construction_config, not both."
            )
        if self.target_weights is None and self.portfolio.construction_config is None:
            raise ValueError(
                "Either target_weights or portfolio.construction_config must be supplied."
            )
        if self.idempotency_key is not None:
            cleaned_key = self.idempotency_key.strip()
            if not cleaned_key or any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned_key):
                raise ValueError("idempotency_key must be a clean non-empty string when supplied.")
            self.idempotency_key = cleaned_key

        if self.target_weights is not None:
            cleaned_targets: dict[str, float] = {}
            for raw_id, weight in self.target_weights.items():
                hid = raw_id.strip()
                if not hid:
                    raise ValueError("target_weights keys must be non-empty holding IDs.")
                if weight < 0.0 or weight > 1.0:
                    raise ValueError(
                        f"target_weights[{hid!r}] must lie in [0.0, 1.0], got {weight}."
                    )
                if hid in cleaned_targets:
                    raise ValueError(f"Duplicate holding ID {hid!r} in target_weights.")
                cleaned_targets[hid] = float(weight)
            total_w = sum(cleaned_targets.values()) + float(self.target_cash_reserve_weight)
            if abs(total_w - 1.0) > 1e-4:
                raise ValueError(
                    "sum(target_weights) + target_cash_reserve_weight must equal 1.0 "
                    f"(got {total_w:.6f})."
                )
            self.target_weights = cleaned_targets
        return self


class HoldingRebalanceDelta(_StrictModel):
    """Per-holding proposed reallocation weight and notional delta (`PROPOSAL_ONLY`)."""

    holding_id: str
    held_in_portfolio: bool
    asset_class: Optional[AssetClass] = None
    asset_type: Optional[AssetType] = None
    current_market_value: FiniteFloat
    current_weight: OptionalFiniteFloat = None
    pre_trade_post_funding_weight: OptionalFiniteFloat = None
    target_weight: FiniteFloat
    proposed_weight: FiniteFloat
    delta_weight: FiniteFloat
    proposed_action: Literal["BUY", "SELL", "HOLD"]
    proposed_trade_value: FiniteFloat
    proposed_post_trade_value: FiniteFloat
    rationale: str


class RebalanceProposalResponse(_StrictModel):
    """Audited, deterministic `PROPOSAL_ONLY` portfolio reallocation output."""

    portfolio_id: str
    valuation_date: str
    currency: str = "INR"
    unit_scale: UnitScale
    execution_mode: Literal["PROPOSAL_ONLY"] = "PROPOSAL_ONLY"
    target_source: Literal["EXPLICIT_TARGET_WEIGHTS", "CONSTRUCTION_CONFIG"]
    feasible: bool
    proposal_status: ValidityStatus
    current_total_value: OptionalFiniteFloat = None
    external_cash_contribution: FiniteFloat
    post_rebalance_total_value: OptionalFiniteFloat = None
    target_cash_reserve_weight: FiniteFloat
    proposed_cash_reserve_weight: OptionalFiniteFloat = None
    proposed_cash_reserve_value: OptionalFiniteFloat = None
    total_buy_value: FiniteFloat = 0.0
    total_sell_value: FiniteFloat = 0.0
    gross_traded_value: FiniteFloat = 0.0
    net_cash_used_by_trades: FiniteFloat = 0.0
    turnover: OptionalFiniteFloat = None
    transaction_cost_rate: OptionalFiniteFloat = None
    estimated_transaction_cost: OptionalFiniteFloat = None
    holdings: list[HoldingRebalanceDelta] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    omitted_execution_rules: list[str] = Field(
        default_factory=lambda: list(_OMITTED_EXECUTION_RULES)
    )
    issues: list[PortfolioDataIssue] = Field(default_factory=list)
    idempotency_key: Optional[str] = None
    input_digest_sha256: str
    proposal_digest_sha256: str
    analysis: PortfolioAnalysisResponse


def _build_digest(
    *,
    portfolio_id: str,
    valuation_date: str,
    unit_scale: UnitScale,
    target_source: str,
    feasible: bool,
    proposal_status: ValidityStatus,
    input_digest_sha256: str,
    holdings: list[HoldingRebalanceDelta],
    turnover: Optional[float],
    total_buy_value: float,
    total_sell_value: float,
    estimated_transaction_cost: Optional[float],
    proposed_cash_reserve_value: Optional[float],
) -> str:
    return compute_canonical_payload_digest(
        {
            "portfolio_id": portfolio_id,
            "valuation_date": valuation_date,
            "unit_scale": unit_scale,
            "execution_mode": "PROPOSAL_ONLY",
            "target_source": target_source,
            "feasible": feasible,
            "proposal_status": proposal_status,
            "input_digest_sha256": input_digest_sha256,
            "holdings": holdings,
            "turnover": turnover,
            "total_buy_value": total_buy_value,
            "total_sell_value": total_sell_value,
            "estimated_transaction_cost": estimated_transaction_cost,
            "proposed_cash_reserve_value": proposed_cash_reserve_value,
        }
    )


def generate_rebalance_proposal(
    request: RebalanceProposalRequest,
) -> RebalanceProposalResponse:
    """Compute a deterministic, non-executing (`PROPOSAL_ONLY`) reallocation plan."""
    input_digest = compute_canonical_payload_digest(request)
    analysis = evaluate_portfolio(request.portfolio)
    issues = list(analysis.issues)
    target_source: Literal["EXPLICIT_TARGET_WEIGHTS", "CONSTRUCTION_CONFIG"] = (
        "EXPLICIT_TARGET_WEIGHTS"
        if request.target_weights is not None
        else "CONSTRUCTION_CONFIG"
    )
    cost_rate = (
        request.transaction_cost_rate
        if request.transaction_cost_rate is not None
        else (
            request.portfolio.construction_config.transaction_cost_rate
            if request.portfolio.construction_config is not None
            else None
        )
    )
    assumptions = [
        f"Execution mode strictly PROPOSAL_ONLY using valuation_date={request.portfolio.valuation_date.isoformat()}.",
        f"Portfolio scaled consistently in {request.portfolio.output_unit_scale.value}.",
        f"External cash contribution applied to funding base: {float(request.external_cash_contribution):.4f}.",
        f"Minimum single-holding trade band threshold: {float(request.min_trade_threshold_weight):.6f}.",
    ]
    if cost_rate is not None:
        assumptions.append(
            f"Linear transaction cost modeled as gross_traded_value * {float(cost_rate):.6f}."
        )
    else:
        assumptions.append(
            "Transaction cost omitted because no transaction_cost_rate was supplied."
        )

    def _non_executable(
        status_out: ValidityStatus,
    ) -> RebalanceProposalResponse:
        digest = _build_digest(
            portfolio_id=analysis.portfolio_id,
            valuation_date=analysis.valuation_date.isoformat(),
            unit_scale=analysis.unit_scale,
            target_source=target_source,
            feasible=False,
            proposal_status=status_out,
            input_digest_sha256=input_digest,
            holdings=[],
            turnover=None,
            total_buy_value=0.0,
            total_sell_value=0.0,
            estimated_transaction_cost=None,
            proposed_cash_reserve_value=None,
        )
        return RebalanceProposalResponse(
            portfolio_id=analysis.portfolio_id,
            valuation_date=analysis.valuation_date.isoformat(),
            currency=analysis.currency,
            unit_scale=analysis.unit_scale,
            target_source=target_source,
            feasible=False,
            proposal_status=status_out,
            current_total_value=analysis.total_market_value,
            external_cash_contribution=request.external_cash_contribution,
            post_rebalance_total_value=(
                _clean_zero(
                    float(analysis.total_market_value) + float(request.external_cash_contribution)
                )
                if analysis.total_market_value is not None
                else None
            ),
            target_cash_reserve_weight=request.target_cash_reserve_weight,
            transaction_cost_rate=cost_rate,
            holdings=[],
            assumptions=assumptions,
            issues=issues,
            idempotency_key=request.idempotency_key,
            input_digest_sha256=input_digest,
            proposal_digest_sha256=digest,
            analysis=analysis,
        )

    incomplete_valuation = (
        analysis.total_market_value is None
        or analysis.valued_holding_count < analysis.total_holding_count
        or any(h.weight is None for h in analysis.holdings)
    )
    if incomplete_valuation:
        issues.append(
            PortfolioDataIssue(
                code="REBALANCE_BLOCKED_INCOMPLETE_VALUATION",
                status=analysis.overall_status,
                message=(
                    "Rebalance proposal blocked because one or more holdings lack complete "
                    "valuation weights or total market value is non-positive."
                ),
            )
        )
        return _non_executable(analysis.overall_status)

    assert analysis.total_market_value is not None
    current_total = float(analysis.total_market_value)
    post_total = _clean_zero(current_total + float(request.external_cash_contribution))
    if post_total <= 0.0:
        issues.append(
            PortfolioDataIssue(
                code="NON_POSITIVE_REBALANCE_BASE",
                status=ValidityStatus.NOT_INTERPRETABLE,
                message="Post-funding portfolio total value must be > 0.",
            )
        )
        return _non_executable(ValidityStatus.NOT_INTERPRETABLE)

    if request.target_weights is not None:
        resolved_targets = dict(request.target_weights)
    else:
        if analysis.construction is None or not analysis.construction.feasible:
            issues.append(
                PortfolioDataIssue(
                    code="CONSTRUCTION_TARGETS_UNAVAILABLE",
                    status=ValidityStatus.OUTLIER_REVIEW,
                    message="Portfolio construction did not yield feasible target weights.",
                )
            )
            return _non_executable(ValidityStatus.OUTLIER_REVIEW)
        invested_scale = 1.0 - float(request.target_cash_reserve_weight)
        resolved_targets = {
            hid: _clean_zero(w * invested_scale)
            for hid, w in analysis.construction.target_weights.items()
        }
        if request.target_cash_reserve_weight > 0.0:
            assumptions.append(
                f"Construction weights scaled by {invested_scale:.6f} to honor target_cash_reserve_weight."
            )

    current_by_id = {h.holding_id: h for h in analysis.holdings}
    ordered_ids = [h.holding_id for h in analysis.holdings]
    for tid in sorted(resolved_targets.keys()):
        if tid not in current_by_id:
            ordered_ids.append(tid)

    pre_funding_weights: dict[str, float] = {}
    proposed_weights: dict[str, float] = {}
    held_flags: dict[str, bool] = {}

    for hid in ordered_ids:
        cur_item = current_by_id.get(hid)
        held = cur_item is not None
        held_flags[hid] = held
        cur_mv = float(cur_item.market_value or 0.0) if cur_item is not None else 0.0
        pre_w = _clean_zero(cur_mv / post_total)
        tgt_w = float(resolved_targets.get(hid, 0.0))
        pre_funding_weights[hid] = pre_w

        if abs(tgt_w - pre_w) < float(request.min_trade_threshold_weight):
            proposed_weights[hid] = pre_w
        else:
            proposed_weights[hid] = tgt_w

    pre_cash_reserve_w = _clean_zero(float(request.external_cash_contribution) / post_total)
    raw_prop_cash_w = _clean_zero(1.0 - sum(proposed_weights.values()))
    raw_turnover = _clean_zero(
        0.5
        * (
            sum(abs(proposed_weights[hid] - pre_funding_weights[hid]) for hid in ordered_ids)
            + abs(raw_prop_cash_w - pre_cash_reserve_w)
        )
    )

    feasible = True
    if raw_prop_cash_w < -1e-6:
        feasible = False
        issues.append(
            PortfolioDataIssue(
                code="DEADBAND_FUNDING_SHORTFALL",
                status=ValidityStatus.OUTLIER_REVIEW,
                message=(
                    f"Retaining positions within min_trade_threshold_weight left allocated weight sum "
                    f"{sum(proposed_weights.values()):.6f} > 1.0 (funding deficit {-raw_prop_cash_w:.6f})."
                ),
            )
        )

    if request.max_turnover is not None and raw_turnover > float(request.max_turnover) + 1e-9:
        if request.dampen_to_max_turnover and raw_turnover > 0.0:
            scale = float(request.max_turnover) / raw_turnover
            for hid in ordered_ids:
                proposed_weights[hid] = _clean_zero(
                    pre_funding_weights[hid]
                    + scale * (proposed_weights[hid] - pre_funding_weights[hid])
                )
            assumptions.append(
                f"Turnover {raw_turnover:.6f} exceeded max_turnover={float(request.max_turnover):.6f}; "
                f"proposed weight deltas scaled uniformly by {scale:.6f}."
            )
        else:
            feasible = False
            issues.append(
                PortfolioDataIssue(
                    code="MAX_TURNOVER_EXCEEDED",
                    status=ValidityStatus.OUTLIER_REVIEW,
                    message=(
                        f"Proposed turnover {raw_turnover:.6f} exceeds max_turnover "
                        f"{float(request.max_turnover):.6f}."
                    ),
                )
            )

    prop_cash_reserve_w = _clean_zero(1.0 - sum(proposed_weights.values()))
    prop_cash_reserve_val = _clean_zero(prop_cash_reserve_w * post_total)
    final_turnover = _clean_zero(
        0.5
        * (
            sum(abs(proposed_weights[hid] - pre_funding_weights[hid]) for hid in ordered_ids)
            + abs(prop_cash_reserve_w - pre_cash_reserve_w)
        )
    )

    total_buy = 0.0
    total_sell = 0.0
    holding_deltas: list[HoldingRebalanceDelta] = []
    cash_holdings_weight = 0.0

    for hid in ordered_ids:
        cur_item = current_by_id.get(hid)
        cur_mv = float(cur_item.market_value or 0.0) if cur_item is not None else 0.0
        cur_w = cur_item.weight if cur_item is not None else 0.0
        pre_w = pre_funding_weights[hid]
        tgt_w = float(resolved_targets.get(hid, 0.0))
        prop_w = proposed_weights[hid]
        delta_w = _clean_zero(prop_w - pre_w)
        post_val = _clean_zero(prop_w * post_total)
        trade_val = _clean_zero(post_val - cur_mv)

        if abs(delta_w) < float(request.min_trade_threshold_weight) and prop_w == pre_w and tgt_w != pre_w:
            action: Literal["BUY", "SELL", "HOLD"] = "HOLD"
            trade_val = 0.0
            post_val = cur_mv
            rationale = (
                f"HOLD within deadband |delta_w|={abs(tgt_w - pre_w):.4f} "
                f"< min_trade_threshold_weight={float(request.min_trade_threshold_weight):.4f}."
            )
        elif trade_val > 1e-9:
            action = "BUY"
            total_buy += trade_val
            rationale = f"BUY to raise weight from {pre_w:.4f} to {prop_w:.4f}."
        elif trade_val < -1e-9:
            action = "SELL"
            total_sell += abs(trade_val)
            rationale = f"SELL to reduce weight from {pre_w:.4f} to {prop_w:.4f}."
        else:
            action = "HOLD"
            trade_val = 0.0
            post_val = cur_mv
            rationale = f"HOLD at target weight {prop_w:.4f}."

        is_cash_asset = cur_item is not None and (
            cur_item.asset_class == AssetClass.CASH or cur_item.asset_type == AssetType.CASH
        )
        if is_cash_asset:
            cash_holdings_weight += prop_w
        elif (
            request.max_single_name_weight is not None
            and prop_w > float(request.max_single_name_weight) + 1e-6
        ):
            feasible = False
            issues.append(
                PortfolioDataIssue(
                    code="SINGLE_NAME_CAP_BREACH",
                    status=ValidityStatus.OUTLIER_REVIEW,
                    message=(
                        f"Holding {hid!r} proposed weight {prop_w:.6f} exceeds "
                        f"max_single_name_weight={float(request.max_single_name_weight):.6f}."
                    ),
                    holding_ids=[hid],
                )
            )

        holding_deltas.append(
            HoldingRebalanceDelta(
                holding_id=hid,
                held_in_portfolio=held_flags[hid],
                asset_class=cur_item.asset_class if cur_item is not None else None,
                asset_type=cur_item.asset_type if cur_item is not None else None,
                current_market_value=_clean_zero(cur_mv),
                current_weight=cur_w,
                pre_trade_post_funding_weight=pre_w,
                target_weight=_clean_zero(tgt_w),
                proposed_weight=_clean_zero(prop_w),
                delta_weight=delta_w,
                proposed_action=action,
                proposed_trade_value=trade_val,
                proposed_post_trade_value=post_val,
                rationale=rationale,
            )
        )

    effective_post_cash_weight = _clean_zero(cash_holdings_weight + prop_cash_reserve_w)
    if (
        request.min_cash_buffer_weight is not None
        and effective_post_cash_weight < float(request.min_cash_buffer_weight) - 1e-6
    ):
        feasible = False
        issues.append(
            PortfolioDataIssue(
                code="CASH_BUFFER_BREACH",
                status=ValidityStatus.OUTLIER_REVIEW,
                message=(
                    f"Effective post-trade cash weight {effective_post_cash_weight:.6f} "
                    f"is below min_cash_buffer_weight={float(request.min_cash_buffer_weight):.6f}."
                ),
            )
        )

    total_buy_clean = _clean_zero(total_buy)
    total_sell_clean = _clean_zero(total_sell)
    gross_traded = _clean_zero(total_buy_clean + total_sell_clean)
    net_cash_used = _clean_zero(total_buy_clean - total_sell_clean)
    est_cost = (
        _clean_zero(gross_traded * float(cost_rate))
        if cost_rate is not None
        else None
    )

    if not feasible:
        proposal_status = ValidityStatus.OUTLIER_REVIEW
    elif analysis.overall_status != ValidityStatus.VALID:
        proposal_status = analysis.overall_status
    else:
        proposal_status = ValidityStatus.VALID

    proposal_digest = _build_digest(
        portfolio_id=analysis.portfolio_id,
        valuation_date=analysis.valuation_date.isoformat(),
        unit_scale=analysis.unit_scale,
        target_source=target_source,
        feasible=feasible,
        proposal_status=proposal_status,
        input_digest_sha256=input_digest,
        holdings=holding_deltas,
        turnover=final_turnover,
        total_buy_value=total_buy_clean,
        total_sell_value=total_sell_clean,
        estimated_transaction_cost=est_cost,
        proposed_cash_reserve_value=prop_cash_reserve_val,
    )

    return RebalanceProposalResponse(
        portfolio_id=analysis.portfolio_id,
        valuation_date=analysis.valuation_date.isoformat(),
        currency=analysis.currency,
        unit_scale=analysis.unit_scale,
        target_source=target_source,
        feasible=feasible,
        proposal_status=proposal_status,
        current_total_value=_clean_zero(current_total),
        external_cash_contribution=request.external_cash_contribution,
        post_rebalance_total_value=post_total,
        target_cash_reserve_weight=request.target_cash_reserve_weight,
        proposed_cash_reserve_weight=prop_cash_reserve_w,
        proposed_cash_reserve_value=prop_cash_reserve_val,
        total_buy_value=total_buy_clean,
        total_sell_value=total_sell_clean,
        gross_traded_value=gross_traded,
        net_cash_used_by_trades=net_cash_used,
        turnover=final_turnover,
        transaction_cost_rate=cost_rate,
        estimated_transaction_cost=est_cost,
        holdings=holding_deltas,
        assumptions=assumptions,
        issues=issues,
        idempotency_key=request.idempotency_key,
        input_digest_sha256=input_digest,
        proposal_digest_sha256=proposal_digest,
        analysis=analysis,
    )


def execute_audited_rebalance_proposal(
    request: RebalanceProposalRequest,
    *,
    unit_of_work: UnitOfWork,
    tenant_id: str,
    subject_id: Optional[str] = None,
    request_id: Optional[str] = None,
) -> RebalanceProposalResponse:
    """Run `generate_rebalance_proposal` and persist a tenant-isolated audit ledger entry."""
    response = generate_rebalance_proposal(request)
    run_status = (
        AuditRunStatus.SUCCEEDED
        if response.feasible and response.proposal_status == ValidityStatus.VALID
        else (
            AuditRunStatus.PARTIAL
            if response.feasible
            else AuditRunStatus.REJECTED
        )
    )
    audit_record = CalculationAuditRecord(
        tenant_id=tenant_id,
        engine_name="portfolio_rebalance_proposal",
        engine_version="1.0.0",
        config_version="PRQ-05_PROPOSAL_ONLY",
        input_digest_sha256=response.input_digest_sha256,
        as_of_date=request.portfolio.valuation_date,
        status=run_status,
        request_id=request_id,
        subject_id=subject_id or request.portfolio.portfolio_id,
        idempotency_key=request.idempotency_key,
        outputs_json={
            "execution_mode": response.execution_mode,
            "feasible": response.feasible,
            "proposal_status": response.proposal_status.value,
            "proposal_digest_sha256": response.proposal_digest_sha256,
            "turnover": response.turnover,
            "total_buy_value": response.total_buy_value,
            "total_sell_value": response.total_sell_value,
            "estimated_transaction_cost": response.estimated_transaction_cost,
        },
    )
    with unit_of_work:
        unit_of_work.audit_ledger.record_run(audit_record)
        unit_of_work.commit()
    return response
