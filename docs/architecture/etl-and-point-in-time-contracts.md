# ETL Normalization, Point-in-Time & Corporate-Action Contracts

Implements the vendor-agnostic ingestion normalization rules established in `docs/smart-liquidation/phase-2-alpha-calibration-and-etl-audit.md` (`DEC-J01`) and `finance/FINANCE ENGINE V1 multi investment (1).docx` (§09.1, §18.1, §20.1–20.3) without binding external APIs or fabricating market values.

## Capabilities (`src/core/ingestion_contracts.py`)
1. **`DEC-J01` Explicit Unit & Sign Normalizers:**
   - `normalize_drawdown_magnitude(raw_value, convention=...)`: converts explicitly declared `SIGNED_DECIMAL`, `SIGNED_PERCENT`, `MAGNITUDE_DECIMAL`, or `MAGNITUDE_PERCENT` values into non-negative `[0.0, 1.0]` drawdown magnitudes while rejecting out-of-range or boolean values.
   - `normalize_rate_decimal(raw_value, unit=...)`: converts `DECIMAL` or `PERCENTAGE_POINTS` into `[0.0, 1.0]` decimals.
2. **Corporate Action Back-Adjustment (§20.3):** `adjust_series_for_corporate_actions` adjusts pre-`ex_date` closes (`/ factor`) and share counts (`* factor`) so market capitalization stays split-invariant.
3. **Point-in-Time Filing & Restatement Resolution (§20.1–20.2):** `resolve_point_in_time_records` enforces `available_as_of <= as_of_date` (quarantining future filings) and deterministically selects the latest valid restatement known on `as_of_date`.
4. **Vendor-Neutral Protocols:** `MarketDataProvider` and `FundamentalFilingProvider` define typed seams ready for live broker/exchange/vendor adapters once `PRQ-03` credentials and providers are approved.
5. **CSV/Manual Ingestion Adapters ([`src/core/csv_ingestion.py`](../../src/core/csv_ingestion.py)):** Zero-credential, deterministic `CsvMarketDataProvider` and `CsvFundamentalFilingProvider` implementations with bounded byte/row/column limits (checked prior to reading files or encoding large buffers), strict column-count checking (rejecting both short/truncated and extra-column rows), UTF-8 BOM support, SHA-256 content digests, duplicate price/action/filing checks, blank-as-`None` preservation, formula-prefix & Unicode-digit rejection, `sanitize_csv_export_cell` for OWASP CSV export escaping, `allowed_base_dir` path-traversal protection, safe structured `wealthvault.ingestion` logging without financial/PII leakage, and transactional tenant-scoped `persist_filing_batch` persistence into `UnitOfWork`.
