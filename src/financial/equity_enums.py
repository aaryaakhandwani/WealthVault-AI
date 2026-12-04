"""Enumerations for the Multi-Factor Equity Scoring Engine."""

from enum import Enum


class EquityRecommendationAction(str, Enum):
    """Deterministic action mapping bands (`wealth_vault_app` §7.1)."""

    BUY = "BUY"
    HOLD = "HOLD"
    SELL = "SELL"


class PeerGroupScope(str, Enum):
    """Peer normalization group chosen per Section 2.1 (`N >= 20` sector vs universe)."""

    SECTOR = "SECTOR"
    UNIVERSE = "UNIVERSE"
    UNAVAILABLE = "UNAVAILABLE"
