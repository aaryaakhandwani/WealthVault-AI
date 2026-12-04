# WealthVault-AI

AI-powered portfolio intelligence platform for quantitative financial analysis, equity scoring, risk analytics, smart liquidation, multi-asset portfolio construction, and asset-level recommendations.

---

## Architecture & Project Structure

The project follows a modular Python package architecture separating core configuration, FastAPI routing, and quantitative financial computation engines:

```text
WealthVault-AI/
├── src/
│   ├── api/
│   │   └── v1/
│   │       ├── endpoints/
│   │       │   ├── financial.py        # /financial/analyze, /equity/score, /health-score
│   │       │   ├── health.py           # /health & /ready (+ /api/v1/*)
│   │       │   ├── liquidation.py      # /liquidation/plan & /calibration-diagnostics
│   │       │   ├── portfolio.py        # /portfolio/analyze & /portfolio/mutual-funds/evaluate
│   │       │   └── recommendations.py  # /recommendations/gold
│   │       └── router.py               # API v1 endpoint aggregator
│   ├── core/
│   │   └── config.py                   # Pydantic Settings & environment config
│   ├── financial/                      # Finance V1 ratios/ROIC/growth, Health Scoring, Equity Scoring
│   ├── liquidation/                    # 23-step Smart Liquidation Engine & PolicyRegistry (DEC-A01..J01)
│   ├── portfolio/                      # Multi-asset Valuation/Construction & 12-Layer Mutual Fund Engine
│   ├── recommendations/                # Gold Quantitative Decision Engine v1.0 (Blocks 1-5)
│   ├── risk/                           # Volatility, Sharpe/Sortino, Drawdown, VaR/CVaR, Regimes, Stress
│   └── main.py                         # FastAPI application factory & X-Request-ID middleware
├── docs/                               # Per-engine specifications, compliance matrices & policy logs
├── finance/                            # Quantitative mathematical specifications (Word/PDF)
├── notebooks/                          # Gold LSTM ML prototyping notebook (training exploration)
├── tests/                              # Automated unit, integration & API test suite (Pytest)
├── Dockerfile                          # Production container image with non-root user & HEALTHCHECK
├── pyproject.toml                      # Project metadata and pytest configuration
├── requirements.txt                    # Production runtime dependencies
└── requirements-dev.txt                # Testing and development dependencies
```

---

## Implemented Engines & Endpoints

* **System & Observability (`src/api/v1/endpoints/health.py`, `src/main.py`):** `GET /health`, `GET /ready`, `GET /api/v1/health`, `GET /api/v1/ready`, and sanitized `X-Request-ID` propagation middleware.
* **Quantitative Risk & Regime (`src/risk/`):** Daily returns, 252-day annualized volatility, Sharpe/Sortino ratios, non-negative/signed drawdown & `MaxDD`, recovery days, historical VaR/CVaR, volatility clustering, `DiversificationScore`, 4-state `EquityMarketRegime`, and crash/shock stress testing.
* **Finance Statement, Peer Benchmarking, Health & Equity Scoring (`src/financial/`):**
  * `POST /api/v1/financial/analyze`: Scope guard (`OUT_OF_SCOPE_V1`), INR Crore / FX normalization, balance-sheet reconciliation, profitability/ROIC, liquidity, leverage, cash-flow persistence warnings, CCC/efficiency, YoY & 3Y/5Y growth consistency, valuation multiples.
  * `POST /api/v1/financial/equity/score`: Multi-factor equity scoring (`FundamentalScore`, `QuarterlyScore`, `MomentumScore`/`MomentumScore*`, `RiskScore`, `ValueScore`, `USPScore`/`USPScore*`, `BaselineHealth`, IC/RankIC `OptimizedWeightedScore`, regime-aware `FinalScore^(r)`, churn control).
  * `POST /api/v1/financial/health-score`: Date-aligned Beta, reusable sector/industry peer benchmarking, 0–100 multi-dimension health scoring (with 60% coverage gate), risk-rule detection & cluster deduplication, quarterly-to-TTM aggregation, and point-in-time ML feature export.
* **Smart Liquidation (`src/liquidation/`):** `POST /api/v1/liquidation/plan` and `GET /api/v1/liquidation/calibration-diagnostics`.
* **Portfolio & 12-Layer Mutual Funds (`src/portfolio/`):** `POST /api/v1/portfolio/analyze` and `POST /api/v1/portfolio/mutual-funds/evaluate`.
* **Gold Decision Engine v1.0 (`src/recommendations/`):** `POST /api/v1/recommendations/gold`.

---

## Getting Started

### Prerequisites

* **Python 3.10+** (Tested on Python 3.10 and 3.11 via CI)
* **Git**

### 1. Environment Setup & Dependency Installation

```bash
python -m venv .venv
# Windows: .venv\Scripts\Activate.ps1
# Linux / macOS: source .venv/bin/activate

pip install -r requirements-dev.txt
```

### 2. Running Locally or via Docker

```bash
uvicorn src.main:app --reload --host 0.0.0.0 --port 8000
```

```bash
docker build -t wealthvault-ai .
docker run --rm -p 8000:8000 wealthvault-ai
```

### 3. Running Automated Tests

```bash
pytest -v
```

---

## Roadmap & External Dependencies

* **Completed (Phase 1 & Quantitative Phase 2):** FastAPI foundation, Risk/Regime engine, Finance Statement V1 (Sections 00–16), Multi-Factor Equity Scoring & Regime Extensions, Smart Liquidation Phase 1–2, Portfolio Phase 1 & 12-Layer Mutual Fund Engine, Gold Decision Engine v1.0, cross-engine API integration tests, and container/readiness packaging.
* **Upcoming / External Infrastructure Required (Phase 3+):**
  * Database persistence layer (PostgreSQL / SQLAlchemy / Alembic) — pending target schema & database provisioning.
  * Live market-data & broker/filing ingestion connectors — pending upstream provider credentials and feeds.
  * Exported Gold LSTM ONNX model & scaler runtime artifacts (for `notebooks/Gold_Portfolio_Insight_Model_v1_1_Fixed.ipynb`).
