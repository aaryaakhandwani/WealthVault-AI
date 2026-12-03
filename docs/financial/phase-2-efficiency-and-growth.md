# Phase 2: Finance Engine V1 — ROIC, Working-Capital Efficiency, Growth & Warning Rules

## Stacked Scope

Branched on top of `feature/financial-statement-engine` (`PR #14`) to complete **Sections 03.8, 06.6, 07, and 08** of `finance/FINANCE ENGINE V1 multi investment (1).docx`.

## Added Capabilities

1. **ROIC & NOPAT (`Section 03.8`, `src/financial/efficiency_and_growth.py`)**:
   - Computes `effective_tax_rate`, validates against configurable `[plausible_tax_rate_min, plausible_tax_rate_max]`, falls back to `normalized_tax_rate` only when explicitly configured, computes `nopat = ebit * (1 - selected_tax_rate)` and `roic_pct` over average invested capital (`gross_debt + total_equity - unrestricted_cash`).
2. **Consecutive Cash-Flow Warning Rules (`Section 06.6`)**:
   - Adds `previous_cash_flow` support (subject to compatible basis and period checks) to emit `PERSISTENT_NEGATIVE_OPERATING_CASH_FLOW`, `EARNINGS_CASH_CONVERSION_STRESS`, `PERSISTENT_NEGATIVE_FCF`, and `CASH_FLOW_AND_DEBT_STRESS`.
3. **Operating Efficiency & Cash Conversion Cycle (`Section 07.1–07.7`)**:
   - Actual calendar `days_in_period` from `[period_start, period_end]` (with documented `365`-day `LOW_CONFIDENCE` fallback only for `ANNUAL`/`TTM` when `period_start` is omitted).
   - `asset_turnover`, `inventory_turnover`, `inventory_days`, `receivables_days` (or `receivables_days_revenue_proxy`), `payables_days` (or `payables_days_cogs_proxy`), `cash_conversion_cycle_days` (negative CCC preserved), and YoY `*_change` working-capital deterioration metrics.
4. **Growth, Multi-Year CAGR/Consistency & Growth Quality (`Section 08.1–08.5`)**:
   - `revenue_growth_yoy_pct`, `net_profit_margin_change_pp`, `RevenueConsistencySummary` (`revenue_growth_yoy_series`, `revenue_cagr_3y_pct`, `revenue_cagr_5y_pct`, `revenue_positive_growth_years`, `revenue_negative_growth_years`, `revenue_growth_volatility`, `revenue_series_completeness_pct`), and growth-quality indicators (`REVENUE_UP_PAT_DOWN`, `REVENUE_UP_OCF_DOWN`, `MARGIN_COMPRESSION`, `REVENUE_DECLINE_REPEAT`, `GROWTH_WITH_RISING_RECEIVABLES`, `GROWTH_WITH_RISING_DEBT`).
