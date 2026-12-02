"""WealthVault-AI quantitative risk, drawdown, market-regime, and stress-testing engine."""

from src.risk.exceptions import RiskError, RiskValidationError
from src.risk.metrics import (
    HistoricalVaRResult,
    compute_annualized_volatility,
    compute_average_recovery_days,
    compute_diversification_score,
    compute_drawdown_series,
    compute_historical_var_cvar,
    compute_max_drawdown,
    compute_sharpe_ratio,
    compute_simple_returns,
    compute_sortino_ratio,
    compute_volatility_clustering,
)
from src.risk.regime import (
    EquityMarketRegime,
    MarketRegimeAssessment,
    RegimeThresholds,
    classify_market_regime,
)
from src.risk.stress import (
    CrashWindowOutcome,
    StressScenarioResult,
    apply_portfolio_stress_shocks,
    evaluate_crash_windows,
)

__all__ = [
    "CrashWindowOutcome",
    "EquityMarketRegime",
    "HistoricalVaRResult",
    "MarketRegimeAssessment",
    "RegimeThresholds",
    "RiskError",
    "RiskValidationError",
    "StressScenarioResult",
    "apply_portfolio_stress_shocks",
    "classify_market_regime",
    "compute_annualized_volatility",
    "compute_average_recovery_days",
    "compute_diversification_score",
    "compute_drawdown_series",
    "compute_historical_var_cvar",
    "compute_max_drawdown",
    "compute_sharpe_ratio",
    "compute_simple_returns",
    "compute_sortino_ratio",
    "compute_volatility_clustering",
    "evaluate_crash_windows",
]
