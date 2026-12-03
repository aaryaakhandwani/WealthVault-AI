# Phase 1: Finance Engine V1 — Statement Normalization, Validation & Core Ratios

## Scope and Independence

This deliverable implements an independent vertical slice for `src/financial/` and `POST /api/v1/financial/analyze` based on `finance/FINANCE ENGINE V1 multi investment (1).docx` (Sections 00–06 and 09).

It branches directly from `main` without depending on Smart Liquidation PRs (`#9`, `#11`, `#12`) or the Risk Engine & CI PR (`#13`). Only `src/api/v1/router.py` has a one-line additive `include_router(financial.router)` shared with API v1 routing.

## Specification Compliance Matrix

| Section | Implemented Behaviour | Reference Status |
| --- | --- | --- |
| **00.1** Scope guard | `BANK`, `NBFC`, `INSURANCE`, `OTHER_FINANCIAL` return `scope_status = OUT_OF_SCOPE_V1` with structured issue without crashing | `Fact` (`finance/FINANCE ENGINE V1 multi investment (1).docx` §00.1) |
| **00.2 / 02.2** Basis & period isolation | Prevents mixing `STANDALONE` and `CONSOLIDATED` (`BASIS_MISMATCH`) or incompatible/non-chronological prior periods (`PERIOD_MISMATCH`); preserves missing `None` fields without defaulting to `0` | `Fact` (§00.2, §02.2) |
| **02.1** INR Crore normalization | Exact scale multipliers (`RUPEES`: `1e-7`, `THOUSANDS`: `1e-4`, `LAKHS`: `1e-2`, `CRORES`: `1.0`); non-INR without `fx_rate_to_inr` fails cleanly with `UNIT_MISMATCH` | `Fact` (§02.1) |
| **02.3** Data-quality checks | Configurable relative+absolute balance-sheet reconciliation check (`OUTLIER_REVIEW`), negative `total_assets` (`INVALID_INPUT`), negative inventory/receivables/cash flagged unclipped (`OUTLIER_REVIEW`), zero/negative revenue flagged | `Fact` (§02.3) |
| **03** Profitability | `gross_profit`/`gross_margin_pct` (`NOT_APPLICABLE` if COGS missing), `ebitda` + reported-vs-derived disagreement check, `ebit_margin_pct`, `net_profit_margin_pct` (negative preserved), average-balance `roa_pct`/`roe_parent_pct`/`roe_total_equity_pct`/`roce_pct` (closing fallback `LOW_CONFIDENCE`), turnaround labels (`LOSS_TO_PROFIT`, `PROFIT_TO_LOSS`, `LOSS_CONTINUED`) | `Fact` (§03.1–03.9) |
| **04** Liquidity | `current_ratio`, `quick_ratio` (requires explicit `inventory`), `cash_ratio`, `net_working_capital`, `net_working_capital_to_revenue_pct` + configurable provisional bands | `Fact` (§04.1–04.5) |
| **05** Debt & leverage | `gross_debt_excluding_leases`, `gross_debt_including_leases`, `net_debt` (excluding restricted cash, preserving net-cash `< 0`), `net_cash_position`, `debt_to_equity`, `debt_to_assets_pct`, `net_debt_to_ebitda`, `interest_coverage` + provisional bands | `Fact` (§05.1–05.8) |
| **06** Cash-flow quality | `free_cash_flow` (`ocf - capex`; never substitutes net investing CF), `operating_cash_flow_to_ebitda`, `operating_cash_flow_to_pat`, `free_cash_flow_margin_pct`, `dividend_coverage` (`NOT_APPLICABLE` if zero dividend, `DIVIDEND_CASH_FLOW_STRESS` when OCF `< 0`) | `Fact` (§06.1–06.5) |
| **09** Valuation ratios | `market_cap`, `pe_ratio`, `price_to_book`, `enterprise_value`, `ev_to_ebitda`, `price_to_sales`, `dividend_yield_pct` with price/share-count date mismatch detection and non-positive denominator protections | `Fact` (§09.1–09.7) |

## Explicit Deferred Scope (Not Speculated)

- Full 100-point company scoring / sector peer-percentile benchmarking (§11–12) is intentionally deferred until calibrated sector peer datasets and persistence tables exist in Phase 3.
