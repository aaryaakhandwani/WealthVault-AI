"""Shared OpenAPI schema metadata, error models, and header documentation for WealthVault-AI."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi
from pydantic import BaseModel, ConfigDict, Field


class ApiErrorResponse(BaseModel):
    """Standard JSON error payload returned by HTTP exception and middleware handlers."""

    model_config = ConfigDict(
        frozen=True,
        json_schema_extra={
            "example": {
                "detail": "Idempotency-Key 'rebal-2026-05-01' reused with mismatched request payload.",
                "request_id": "2c8a9f54-7b1e-4b64-8c28-1f92f64c271a",
            }
        },
    )

    detail: str = Field(..., description="Human-readable error reason.")
    request_id: Optional[str] = Field(
        default=None,
        description="Correlation ID (also returned in X-Request-ID) on middleware-generated errors.",
    )


OPENAPI_TAGS: list[dict[str, str]] = [
    {
        "name": "System",
        "description": "Unauthenticated liveness (`GET /health`) and database-probing readiness (`GET /ready`) endpoints.",
    },
    {
        "name": "Audit",
        "description": "Tenant-isolated audit ledger lookups, immutable PIT input snapshots, and churn state history.",
    },
    {
        "name": "Financial",
        "description": "Finance Engine V1 normalization, Core Ratios, Multi-Factor Equity Scoring, and 0-100 Financial Health Scoring.",
    },
    {
        "name": "Smart Liquidation",
        "description": "Deterministic Smart Liquidation Engine and Phase 2 alpha-band reachability diagnostics.",
    },
    {
        "name": "Portfolio",
        "description": "Portfolio valuation, construction, 12-layer MF evaluation, PROPOSAL_ONLY rebalance, and persisted snapshots.",
    },
    {
        "name": "Recommendations",
        "description": "Gold Quantitative Decision Engine v1.0 (Blocks 1-5) scoring caller-supplied forecasts.",
    },
    {
        "name": "Risk",
        "description": "Annualized volatility, Sharpe/Sortino, drawdown, historical VaR/CVaR, market regime, and stress testing.",
    },
]


PROTECTED_READ_RESPONSES: dict[int | str, dict[str, Any]] = {
    400: {"model": ApiErrorResponse, "description": "Invalid host header or request parameters."},
    401: {"model": ApiErrorResponse, "description": "Missing or invalid Bearer JWT (when AUTH_ENFORCEMENT_MODE='required')."},
    403: {"model": ApiErrorResponse, "description": "Missing required scope or tenant_id claim."},
    500: {"model": ApiErrorResponse, "description": "Unexpected internal error (sanitized; correlated via X-Request-ID)."},
    503: {"model": ApiErrorResponse, "description": "Auth provider (JWKS) or configured database unavailable."},
}

AUDITED_CALCULATION_RESPONSES: dict[int | str, dict[str, Any]] = {
    400: {"model": ApiErrorResponse, "description": "Invalid host header or malformed Content-Length header."},
    401: {"model": ApiErrorResponse, "description": "Missing or invalid Bearer JWT (when AUTH_ENFORCEMENT_MODE='required')."},
    403: {"model": ApiErrorResponse, "description": "Missing required scope or tenant_id claim."},
    409: {"model": ApiErrorResponse, "description": "Idempotency-Key reused with a different canonical request payload."},
    413: {"model": ApiErrorResponse, "description": "Request payload exceeds MAX_REQUEST_BODY_BYTES."},
    500: {"model": ApiErrorResponse, "description": "Unexpected internal error (sanitized; correlated via X-Request-ID)."},
    503: {"model": ApiErrorResponse, "description": "Auth provider (JWKS) or configured audit database unavailable."},
}

TENANT_WRITE_RESPONSES: dict[int | str, dict[str, Any]] = {
    400: {"model": ApiErrorResponse, "description": "Invalid host header or malformed Content-Length header."},
    401: {"model": ApiErrorResponse, "description": "Missing or invalid Bearer JWT (when AUTH_ENFORCEMENT_MODE='required')."},
    403: {"model": ApiErrorResponse, "description": "Authenticated principal missing required tenant_id claim."},
    409: {"model": ApiErrorResponse, "description": "Duplicate restatement conflict or constraint violation."},
    413: {"model": ApiErrorResponse, "description": "Request payload exceeds MAX_REQUEST_BODY_BYTES."},
    500: {"model": ApiErrorResponse, "description": "Unexpected internal error (sanitized; correlated via X-Request-ID)."},
    503: {"model": ApiErrorResponse, "description": "Database persistence is not configured or unavailable."},
}

TENANT_LIST_RESPONSES: dict[int | str, dict[str, Any]] = {
    400: {"model": ApiErrorResponse, "description": "Invalid host header or malformed query/path parameters."},
    401: {"model": ApiErrorResponse, "description": "Missing or invalid Bearer JWT (when AUTH_ENFORCEMENT_MODE='required')."},
    403: {"model": ApiErrorResponse, "description": "Authenticated principal missing required tenant_id claim."},
    500: {"model": ApiErrorResponse, "description": "Unexpected internal error (sanitized; correlated via X-Request-ID)."},
    503: {"model": ApiErrorResponse, "description": "Database persistence is not configured or unavailable."},
}

TENANT_READ_RESPONSES: dict[int | str, dict[str, Any]] = {
    400: {"model": ApiErrorResponse, "description": "Invalid host header or malformed query/path parameters."},
    401: {"model": ApiErrorResponse, "description": "Missing or invalid Bearer JWT (when AUTH_ENFORCEMENT_MODE='required')."},
    403: {"model": ApiErrorResponse, "description": "Authenticated principal missing required tenant_id claim."},
    404: {"model": ApiErrorResponse, "description": "Record not found inside caller tenant."},
    500: {"model": ApiErrorResponse, "description": "Unexpected internal error (sanitized; correlated via X-Request-ID)."},
    503: {"model": ApiErrorResponse, "description": "Database persistence is not configured or unavailable."},
}

_AUDITED_POST_PATHS: frozenset[str] = frozenset(
    {
        "/financial/analyze",
        "/financial/equity/score",
        "/financial/health-score",
        "/liquidation/plan",
        "/portfolio/analyze",
        "/portfolio/mutual-funds/evaluate",
        "/portfolio/rebalance-proposal",
        "/recommendations/gold",
        "/risk/metrics",
        "/risk/regime",
        "/risk/stress",
    }
)


def install_openapi_customizations(app: FastAPI, *, api_v1_prefix: str = "/api/v1") -> None:
    """Attach a deterministic OpenAPI enhancer documenting correlation & idempotency headers."""
    audited_paths = {f"{api_v1_prefix}{suffix}" for suffix in _AUDITED_POST_PATHS}

    def custom_openapi() -> dict[str, Any]:
        if app.openapi_schema is not None:
            return app.openapi_schema

        schema = get_openapi(
            title=app.title,
            version=app.version,
            description=(
                "WealthVault-AI Quantitative Financial Intelligence & Portfolio REST API. "
                "All endpoints enforce strict finite numerics (`extra='forbid'`), propagate "
                "`X-Request-ID`, and emit `X-Audit-ID` on audited calculation runs when "
                "`DATABASE_URL` is configured."
            ),
            tags=OPENAPI_TAGS,
            routes=app.routes,
        )

        x_request_id_param: dict[str, Any] = {
            "name": "X-Request-ID",
            "in": "header",
            "required": False,
            "description": (
                "Optional caller correlation ID (`^[A-Za-z0-9._-]{1,64}$`). "
                "Server generates a UUIDv4 when absent or invalid and echoes it on responses."
            ),
            "schema": {"type": "string", "maxLength": 64},
        }
        idempotency_param: dict[str, Any] = {
            "name": "Idempotency-Key",
            "in": "header",
            "required": False,
            "description": (
                "Optional idempotency key (1..128 chars) scoped by `(tenant_id, engine_name)`. "
                "Reusing the same key with an altered payload returns `409 Conflict`."
            ),
            "schema": {"type": "string", "minLength": 1, "maxLength": 128},
        }

        for path, path_item in schema.get("paths", {}).items():
            for method_name, operation in path_item.items():
                if method_name.lower() not in {"get", "post", "put", "patch", "delete"}:
                    continue
                params: list[dict[str, Any]] = list(operation.get("parameters", []))
                existing_headers = {
                    (p.get("name", "").lower(), p.get("in")) for p in params
                }
                if ("x-request-id", "header") not in existing_headers:
                    params.append(x_request_id_param)
                if path in audited_paths and method_name.lower() == "post":
                    if ("idempotency-key", "header") not in existing_headers:
                        params.append(idempotency_param)
                if params:
                    operation["parameters"] = params

                for code, response_spec in operation.get("responses", {}).items():
                    headers = dict(response_spec.get("headers", {}))
                    headers.setdefault(
                        "X-Request-ID",
                        {
                            "description": "Request correlation ID echoed or generated by API middleware.",
                            "schema": {"type": "string"},
                        },
                    )
                    if path in audited_paths and method_name.lower() == "post" and str(code) == "200":
                        headers.setdefault(
                            "X-Audit-ID",
                            {
                                "description": "Persisted audit UUID when database persistence is enabled.",
                                "schema": {"type": "string"},
                            },
                        )
                    response_spec["headers"] = headers

        app.openapi_schema = schema
        return schema

    app.openapi = custom_openapi  # type: ignore[method-assign]


__all__ = [
    "AUDITED_CALCULATION_RESPONSES",
    "ApiErrorResponse",
    "OPENAPI_TAGS",
    "PROTECTED_READ_RESPONSES",
    "TENANT_LIST_RESPONSES",
    "TENANT_READ_RESPONSES",
    "TENANT_WRITE_RESPONSES",
    "install_openapi_customizations",
]
