"""Domain enumerations for WealthVault-AI Finance Engine V1."""

from enum import Enum


class CompanySectorType(str, Enum):
    """Company classification for V1 scope eligibility (Section 00.1)."""

    NON_FINANCIAL = "NON_FINANCIAL"
    BANK = "BANK"
    NBFC = "NBFC"
    INSURANCE = "INSURANCE"
    OTHER_FINANCIAL = "OTHER_FINANCIAL"


class ValidityStatus(str, Enum):
    """Standard calculation and validation statuses (Section 00.3)."""

    VALID = "VALID"
    MISSING_INPUT = "MISSING_INPUT"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    NOT_INTERPRETABLE = "NOT_INTERPRETABLE"
    INVALID_INPUT = "INVALID_INPUT"
    PERIOD_MISMATCH = "PERIOD_MISMATCH"
    BASIS_MISMATCH = "BASIS_MISMATCH"
    UNIT_MISMATCH = "UNIT_MISMATCH"
    LOW_CONFIDENCE = "LOW_CONFIDENCE"
    OUTLIER_REVIEW = "OUTLIER_REVIEW"
    OUT_OF_SCOPE_V1 = "OUT_OF_SCOPE_V1"


class PeriodType(str, Enum):
    """Reporting period types for financial inputs (Section 00.4)."""

    ANNUAL = "ANNUAL"
    QUARTERLY = "QUARTERLY"
    TTM = "TTM"
    POINT_IN_TIME = "POINT_IN_TIME"


class StatementBasis(str, Enum):
    """Accounting consolidation basis (Section 00.4)."""

    CONSOLIDATED = "CONSOLIDATED"
    STANDALONE = "STANDALONE"


class UnitScale(str, Enum):
    """Reported monetary scale (Section 02.1)."""

    RUPEES = "RUPEES"
    THOUSANDS = "THOUSANDS"
    LAKHS = "LAKHS"
    CRORES = "CRORES"


class IssueSeverity(str, Enum):
    """Severity of a data-quality or screening issue."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class ProfitabilityTrendLabel(str, Enum):
    """Special-case profit change classifications (Section 03.9)."""

    GROWTH = "GROWTH"
    DECLINE = "DECLINE"
    FLAT = "FLAT"
    LOSS_TO_PROFIT = "LOSS_TO_PROFIT"
    PROFIT_TO_LOSS = "PROFIT_TO_LOSS"
    LOSS_CONTINUED = "LOSS_CONTINUED"
    NOT_INTERPRETABLE = "NOT_INTERPRETABLE"
