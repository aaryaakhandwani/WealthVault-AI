"""Tests for provider-neutral ingestion adapters and RBAC scope factory hardening."""

from __future__ import annotations

from datetime import date

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from src.core.ingestion_adapters import (
    ValidatedFundamentalFilingProvider,
    ValidatedMarketDataProvider,
    retry_with_backoff,
)
from src.core.ingestion_contracts import (
    CorporateActionEvent,
    IngestionValidationError,
    PointInTimeFilingRecord,
    RawMarketObservation,
)
from src.core.security import AuthPrincipal, require_scopes


class _FlakyMarketProvider:
    def __init__(self, observations: list[RawMarketObservation], actions: list[CorporateActionEvent], fail_times: int = 0) -> None:
        self._observations = observations
        self._actions = actions
        self._remaining_failures = fail_times
        self.calls = 0

    def fetch_price_history(self, symbol: str, *, start_date: date, end_date: date) -> list[RawMarketObservation]:
        self.calls += 1
        if self._remaining_failures > 0:
            self._remaining_failures -= 1
            raise ConnectionError("transient feed blip")
        return list(self._observations)

    def fetch_corporate_actions(self, symbol: str, *, start_date: date, end_date: date) -> list[CorporateActionEvent]:
        self.calls += 1
        return list(self._actions)


class _StubFilingProvider:
    def __init__(self, records: list[PointInTimeFilingRecord]) -> None:
        self._records = records

    def fetch_filings(self, entity_id: str, *, as_of_date: date) -> list[PointInTimeFilingRecord]:
        return list(self._records)


def test_retry_with_backoff_succeeds_and_bounds_delays() -> None:
    attempts = 0
    delays: list[float] = []

    def _op() -> str:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise TimeoutError("temporary")
        return "ok"

    assert (
        retry_with_backoff(
            _op,
            max_attempts=3,
            base_delay_seconds=0.25,
            max_delay_seconds=0.4,
            sleep_fn=delays.append,
        )
        == "ok"
    )
    assert attempts == 3
    assert delays == [0.25, 0.4]

    with pytest.raises(ValueError, match="max_attempts"):
        retry_with_backoff(lambda: "ok", max_attempts=0)
    with pytest.raises(ValueError, match="retryable_exceptions"):
        retry_with_backoff(lambda: "ok", retryable_exceptions=())


def test_validated_market_data_provider_retries_sorts_and_rejects_bad_rows() -> None:
    obs1 = RawMarketObservation(trade_date=date(2026, 4, 2), raw_close=102.0)
    obs2 = RawMarketObservation(trade_date=date(2026, 4, 1), raw_close=100.0)
    act = CorporateActionEvent(
        ex_date=date(2026, 4, 2),
        ratio_new_per_old=2.0,
        action_type="SPLIT",
        source_reference="EXCH_1",
    )
    raw = _FlakyMarketProvider([obs1, obs2], [act], fail_times=1)
    delays: list[float] = []
    wrapped = ValidatedMarketDataProvider(raw, max_attempts=2, sleep_fn=delays.append)

    out = wrapped.fetch_price_history("tcs", start_date=date(2026, 4, 1), end_date=date(2026, 4, 5))
    assert [o.trade_date for o in out] == [date(2026, 4, 1), date(2026, 4, 2)]
    assert raw.calls == 2
    assert delays == [0.25]

    actions = wrapped.fetch_corporate_actions("tcs", start_date=date(2026, 4, 1), end_date=date(2026, 4, 5))
    assert len(actions) == 1

    # Reject duplicate trade_date
    dup_wrapped = ValidatedMarketDataProvider(_FlakyMarketProvider([obs2, obs2], []))
    with pytest.raises(IngestionValidationError, match="Duplicate trade_date"):
        dup_wrapped.fetch_price_history("TCS", start_date=date(2026, 4, 1), end_date=date(2026, 4, 5))

    # Reject out-of-window trade_date
    oob_wrapped = ValidatedMarketDataProvider(_FlakyMarketProvider([obs1], []))
    with pytest.raises(IngestionValidationError, match="outside requested window"):
        oob_wrapped.fetch_price_history("TCS", start_date=date(2026, 4, 1), end_date=date(2026, 4, 1))

    # Reject duplicate corporate action (ex_date, action_type)
    dup_act = ValidatedMarketDataProvider(_FlakyMarketProvider([], [act, act]))
    with pytest.raises(IngestionValidationError, match="Duplicate corporate action"):
        dup_act.fetch_corporate_actions("TCS", start_date=date(2026, 4, 1), end_date=date(2026, 4, 5))


def test_validated_filing_provider_blocks_lookahead_and_wrong_entity() -> None:
    good = PointInTimeFilingRecord(
        entity_id="TCS",
        period_end=date(2026, 3, 31),
        available_as_of=date(2026, 4, 10),
        statement_basis="CONSOLIDATED",
        restatement_sequence=0,
        source_reference="NSE_1",
        payload={"revenue": 100.0},
    )
    future = PointInTimeFilingRecord(
        entity_id="TCS",
        period_end=date(2026, 3, 31),
        available_as_of=date(2026, 4, 20),
        statement_basis="CONSOLIDATED",
        restatement_sequence=1,
        source_reference="NSE_2",
        payload={"revenue": 105.0},
    )

    wrapped = ValidatedFundamentalFilingProvider(_StubFilingProvider([good, future]))
    with pytest.raises(IngestionValidationError, match="point-in-time contract"):
        wrapped.fetch_filings("tcs", as_of_date=date(2026, 4, 15))

    # Filtering mode drops lookahead records cleanly
    filtering = ValidatedFundamentalFilingProvider(
        _StubFilingProvider([good, future]), reject_lookahead=False
    )
    resolved = filtering.fetch_filings("tcs", as_of_date=date(2026, 4, 15))
    assert [r.restatement_sequence for r in resolved] == [0]

    # Wrong entity rejected
    with pytest.raises(IngestionValidationError, match="expected 'INFY'"):
        wrapped.fetch_filings("INFY", as_of_date=date(2026, 4, 30))


def test_require_scopes_factory_validation_and_active_auth_enforcement() -> None:
    for bad_args in ((), ("",), ("   ",), ("read write",), ("bad\nscope",)):
        with pytest.raises(ValueError):
            require_scopes(*bad_args)

    class _StaticVerifier:
        def __init__(self, principal: AuthPrincipal) -> None:
            self._principal = principal

        async def verify(self, request):  # type: ignore[no-untyped-def]
            return self._principal

    app = FastAPI()
    app.state.auth_enforcement_mode = "disabled"
    app.state.auth_verifier = _StaticVerifier(
        AuthPrincipal(
            subject="user-1",
            auth_mechanism="oidc_jwt",
            scopes=frozenset({"alpha:read"}),
            tenant_id="tenant-a",
            is_authenticated=True,
        )
    )

    @app.get("/protected")
    def _protected(_p: AuthPrincipal = Depends(require_scopes("alpha:read", "alpha:write"))) -> dict[str, bool]:
        return {"ok": True}

    with TestClient(app) as client:
        res = client.get("/protected")
        assert res.status_code == 403
        assert "alpha:write" in res.json()["detail"]

    app.state.auth_verifier = _StaticVerifier(
        AuthPrincipal(
            subject="user-1",
            auth_mechanism="oidc_jwt",
            scopes=frozenset({"alpha:read", "alpha:write"}),
            tenant_id="tenant-a",
            is_authenticated=True,
        )
    )
    with TestClient(app) as client:
        assert client.get("/protected").status_code == 200


def test_ingestion_adapters_reject_non_exception_types_datetime_and_control_chars() -> None:
    from datetime import datetime

    with pytest.raises(ValueError, match="BaseException"):
        retry_with_backoff(lambda: "ok", retryable_exceptions=("not_an_exception",))  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="max_attempts"):
        ValidatedMarketDataProvider(_FlakyMarketProvider([], []), max_attempts=0)

    with pytest.raises(ValueError, match="max_attempts"):
        ValidatedFundamentalFilingProvider(_StubFilingProvider([]), max_attempts=0)

    market = ValidatedMarketDataProvider(_FlakyMarketProvider([], []))
    with pytest.raises(IngestionValidationError, match="control characters"):
        market.fetch_price_history("TCS\nBAD", start_date=date(2026, 4, 1), end_date=date(2026, 4, 2))
    with pytest.raises(IngestionValidationError, match="datetime.date"):
        market.fetch_price_history(
            "TCS",
            start_date=datetime(2026, 4, 1, 12, 0),
            end_date=date(2026, 4, 2),
        )

    filings = ValidatedFundamentalFilingProvider(_StubFilingProvider([]))
    with pytest.raises(IngestionValidationError, match="control characters"):
        filings.fetch_filings("TCS\x00BAD", as_of_date=date(2026, 4, 2))
    with pytest.raises(IngestionValidationError, match="datetime.date"):
        filings.fetch_filings("TCS", as_of_date=datetime(2026, 4, 2, 9, 0))


def test_all_api_v1_routes_fail_closed_401_without_credentials() -> None:
    from src.core.config import Settings
    from src.main import create_app

    class _RejectMissingBearer:
        async def verify(self, request):  # type: ignore[no-untyped-def]
            from src.core.security import AuthenticationRequiredError

            raise AuthenticationRequiredError("Missing Authorization Bearer header.")

    app = create_app(
        settings_override=Settings(AUTH_ENFORCEMENT_MODE="required"),
        auth_verifier=_RejectMissingBearer(),
    )
    paths = app.openapi()["paths"]
    assert len(paths) == 24

    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/ready").status_code == 200
        checked = 0
        for path, ops in paths.items():
            if not path.startswith("/api/v1/"):
                continue
            sample_path = path.replace("{audit_id}", "00000000-0000-0000-0000-000000000000").replace(
                "{portfolio_id}", "PORT_1"
            )
            for method in ops:
                res = client.request(method.upper(), sample_path, json={} if method.lower() == "post" else None)
                assert res.status_code == 401, f"{method.upper()} {sample_path} returned {res.status_code}"
                checked += 1
        assert checked == 22
