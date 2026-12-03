"""Domain enumerations for Gold Decision Engine v1.0 (`finance/gold_v1 (1).docx`)."""

from enum import Enum


class TrendDirection(str, Enum):
    """Expected 30-day gold price trend classification (§5)."""

    UPTREND = "Uptrend"
    DOWNTREND = "Downtrend"
    STABLE = "Stable"


class RsiSignal(str, Enum):
    """RSI momentum regime label (§2.1, §5.1)."""

    OVERBOUGHT = "Overbought"
    OVERSOLD = "Oversold"
    NEUTRAL = "Neutral"


class MacdSignal(str, Enum):
    """MACD crossover state (§2.1, §5.2)."""

    BULLISH = "Bullish"
    BEARISH = "Bearish"


class RealRateRegime(str, Enum):
    """Macro real interest-rate environment (§2.2, §6.1)."""

    NEGATIVE = "NEGATIVE"
    LOW = "LOW"
    NEUTRAL = "NEUTRAL"
    HIGH = "HIGH"


class MacroRiskRegime(str, Enum):
    """Macro risk-appetite environment (§2.2, §6.2)."""

    RISK_ON = "RISK_ON"
    RISK_OFF = "RISK_OFF"
    TRANSITION = "TRANSITION"


class GoldRecommendationAction(str, Enum):
    """Five-band discrete gold allocation action (§9)."""

    STRONG_SELL = "STRONG_SELL"
    SELL = "SELL"
    HOLD = "HOLD"
    BUY = "BUY"
    STRONG_BUY = "STRONG_BUY"
