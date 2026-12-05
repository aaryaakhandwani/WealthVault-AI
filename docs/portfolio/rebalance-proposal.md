# Proposal-Only Portfolio Reallocation Engine (`PROPOSAL_ONLY`)

## 1. Non-Execution Boundary (`PRQ-05`)

[`src/portfolio/rebalance.py`](../../src/portfolio/rebalance.py) and `POST /api/v1/portfolio/rebalance-proposal` compute deterministic, auditable weight and notional reallocation deltas **strictly in non-executing `PROPOSAL_ONLY` mode** (`execution_mode = "PROPOSAL_ONLY"`).

Until the owner specifies production OMS execution rules (`PRQ-05`), this engine **explicitly omits and never fabricates**:
1. Tax-lot selection methods (`FIFO` / `LIFO` / `Specific-ID`) or realized capital-gains tax liabilities.
2. Exchange minimum share-lot sizing or mutual-fund minimum/step-size unit rounding.
3. Settlement cycle timing (`T+1` / `T+2` cash netting or margin collateral constraints).
4. Any live broker or order-management-system (`OMS`) order dispatch.

Every `RebalanceProposalResponse` surfaces these exact exclusions verbatim in `omitted_execution_rules`.

---

## 2. Deterministic Inputs, Constraints & Failure Modes

* **Evaluation Gate:** Always runs `evaluate_portfolio(request.portfolio)` first. If any holding lacks a valid market value (`valued_holding_count < total_holding_count` or missing weights) or `post_rebalance_total_value <= 0`, the engine returns `feasible=False` with `REBALANCE_BLOCKED_INCOMPLETE_VALUATION` and zero fabricated trades (`holdings=[]`).
* **Target Source (Mutually Exclusive):**
  * **Explicit Target Weights (`EXPLICIT_TARGET_WEIGHTS`):** Caller-supplied `target_weights` keyed by `holding_id` (existing or new assets), validated so each weight lies in `[0.0, 1.0]` and `sum(target_weights.values()) + target_cash_reserve_weight == 1.0 ± 1e-4` (never silently renormalized).
  * **Construction Config (`CONSTRUCTION_CONFIG`):** Reuses feasible `construction.target_weights` produced by `build_portfolio_construction(...)` (scaled cleanly by `1 - target_cash_reserve_weight` when a cash reserve is requested).
* **Supported Deterministic Controls:**
  * `external_cash_contribution` (`>= 0.0`): Increases `post_rebalance_total_value` so inflows fund `BUY` proposals without forcing needless sells.
  * `min_trade_threshold_weight`: Deadband suppressing small churn deltas (`|delta_w| < min_trade_threshold_weight` -> `HOLD` with zero trade value).
  * `max_turnover` & `dampen_to_max_turnover`: Computes exact `0.5 * L1` two-sided/one-way turnover including cash-reserve weight moves; either flags `MAX_TURNOVER_EXCEEDED` (`feasible=False`, `OUTLIER_REVIEW`) or uniformly dampens moves to satisfy `max_turnover`.
  * `min_cash_buffer_weight` & `max_single_name_weight`: Validates post-trade effective cash (held `AssetClass.CASH`/`AssetType.CASH` + unallocated `proposed_cash_reserve_weight`) and non-cash concentration limits, surfacing `CASH_BUFFER_BREACH` / `SINGLE_NAME_CAP_BREACH`.
  * `transaction_cost_rate`: Optional caller-supplied linear fee rate (`gross_traded_value * transaction_cost_rate`); remains `None` when omitted.

---

## 3. Canonical Digests & Tenant-Isolated Audit Persistence

* **Canonical Input & Proposal Hashes:** Computes deterministic SHA-256 hashes `input_digest_sha256` and `proposal_digest_sha256` via `compute_canonical_payload_digest` (`src/core/persistence.py`).
* **Audited Execution Helper (`execute_audited_rebalance_proposal`):** Persists an immutable `CalculationAuditRecord` scoped strictly to `tenant_id`, honoring `idempotency_key` replay and raising `IdempotencyConflictError` if an identical key is reused with a different canonical input payload.
