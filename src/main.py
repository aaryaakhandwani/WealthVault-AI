from contextlib import asynccontextmanager
import logging
import math
import re
import time
import uuid
from typing import Any, AsyncIterator, Optional

from fastapi import Depends, FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from opentelemetry import trace
from starlette.middleware.trustedhost import TrustedHostMiddleware

from src.api.openapi import OPENAPI_TAGS, install_openapi_customizations
from src.api.v1.endpoints.health import router as health_router
from src.api.v1.router import api_router
from src.core.config import Settings, get_settings
from src.core.logging_config import configure_logging
from src.core.security import AuthVerifier, OidcJwtAuthVerifier, get_current_principal
from src.db.session import create_db_engine, create_session_factory

_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
logger = logging.getLogger("wealthvault.api")


class _BodyTooLargeError(Exception):
    """Internal signal raised when streamed HTTP request body exceeds limit."""


def _resolve_request_id(request: Request) -> str:
    """Return existing request_id from request.state or derive/sanitize one cleanly."""
    existing = getattr(request.state, "request_id", None)
    if isinstance(existing, str) and existing:
        return existing
    incoming_id = request.headers.get("X-Request-ID", "").strip()
    request_id = incoming_id if _SAFE_REQUEST_ID_RE.match(incoming_id) else str(uuid.uuid4())
    request.state.request_id = request_id
    return request_id


def _security_headers(request_id: str, *, include_no_store: bool) -> dict[str, str]:
    """Build standard security, request correlation, and optional Cache-Control headers."""
    headers = {
        "X-Request-ID": request_id,
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
    }
    if include_no_store:
        headers["Cache-Control"] = "no-store"
    return headers


def _sanitize_validation_payload(value: Any) -> Any:
    """Replace non-finite floats in Pydantic errors so Starlette JSON rendering returns 422 instead of 500."""
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {k: _sanitize_validation_payload(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize_validation_payload(item) for item in value]
    return value


def create_app(
    settings_override: Optional[Settings] = None,
    auth_verifier: Optional[AuthVerifier] = None,
    db_engine: Optional[object] = None,
) -> FastAPI:
    """Application factory for WealthVault-AI FastAPI backend."""
    settings = settings_override or get_settings()
    configure_logging(log_format=settings.LOG_FORMAT, log_level=settings.LOG_LEVEL)
    resolved_verifier = auth_verifier
    if resolved_verifier is None:
        oidc_fields = {
            "OIDC_ISSUER": settings.OIDC_ISSUER,
            "OIDC_AUDIENCE": settings.OIDC_AUDIENCE,
            "OIDC_JWKS_URL": settings.OIDC_JWKS_URL,
        }
        if any(oidc_fields.values()) and not all(oidc_fields.values()):
            missing = [k for k, v in oidc_fields.items() if not v]
            raise ValueError(
                f"Incomplete OIDC configuration: missing {missing}. Supply OIDC_ISSUER, "
                "OIDC_AUDIENCE, and OIDC_JWKS_URL together."
            )
    if (
        resolved_verifier is None
        and settings.OIDC_ISSUER
        and settings.OIDC_AUDIENCE
        and settings.OIDC_JWKS_URL
    ):
        resolved_verifier = OidcJwtAuthVerifier(
            issuer=settings.OIDC_ISSUER,
            audience=settings.OIDC_AUDIENCE,
            jwks_url=settings.OIDC_JWKS_URL,
            algorithms=settings.OIDC_ALGORITHMS,
            tenant_claim=settings.OIDC_TENANT_CLAIM,
            scope_claim=settings.OIDC_SCOPE_CLAIM,
            jwks_cache_ttl_seconds=settings.OIDC_JWKS_CACHE_TTL_SECONDS,
            leeway_seconds=settings.OIDC_CLOCK_SKEW_LEEWAY_SECONDS,
        )

    if settings.AUTH_ENFORCEMENT_MODE == "required" and resolved_verifier is None:
        raise ValueError(
            "AUTH_ENFORCEMENT_MODE='required' requires an explicit AuthVerifier instance "
            "or OIDC_ISSUER + OIDC_AUDIENCE + OIDC_JWKS_URL settings."
        )

    created_internal_engine = db_engine is None and settings.DATABASE_URL is not None
    resolved_engine = db_engine
    if created_internal_engine and settings.DATABASE_URL is not None:
        resolved_engine = create_db_engine(
            settings.DATABASE_URL,
            pool_size=settings.DATABASE_POOL_SIZE,
            max_overflow=settings.DATABASE_MAX_OVERFLOW,
            pool_recycle=settings.DATABASE_POOL_RECYCLE_SECONDS,
            pool_timeout=settings.DATABASE_POOL_TIMEOUT_SECONDS,
            connect_timeout_seconds=settings.DATABASE_CONNECT_TIMEOUT_SECONDS,
            statement_timeout_ms=settings.DATABASE_STATEMENT_TIMEOUT_MS,
            echo=settings.DATABASE_ECHO,
        )

    @asynccontextmanager
    async def lifespan(_fastapi_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if created_internal_engine and resolved_engine is not None:
                dispose_fn = getattr(resolved_engine, "dispose", None)
                if callable(dispose_fn):
                    dispose_fn()

    try:
        expose_docs = (
            settings.ENVIRONMENT != "production"
            or settings.EXPOSE_API_DOCS_IN_PRODUCTION
        )
        app = FastAPI(
            title=settings.PROJECT_NAME,
            version=settings.VERSION,
            debug=settings.DEBUG,
            openapi_tags=OPENAPI_TAGS,
            docs_url="/docs" if expose_docs else None,
            redoc_url="/redoc" if expose_docs else None,
            openapi_url="/openapi.json" if expose_docs else None,
            lifespan=lifespan,
        )
        app.state.settings = settings
        app.state.auth_enforcement_mode = settings.AUTH_ENFORCEMENT_MODE
        app.state.auth_verifier = resolved_verifier
        app.state.db_engine = resolved_engine
        app.state.db_session_factory = (
            create_session_factory(resolved_engine)  # type: ignore[arg-type]
            if resolved_engine is not None
            else None
        )
    except Exception:
        if created_internal_engine and resolved_engine is not None:
            dispose_fn = getattr(resolved_engine, "dispose", None)
            if callable(dispose_fn):
                dispose_fn()
        raise

    if settings.TRUSTED_HOSTS:
        app.add_middleware(
            TrustedHostMiddleware,
            allowed_hosts=list(settings.TRUSTED_HOSTS),
        )

    if settings.ALLOWED_ORIGINS:
        allow_credentials = (
            settings.CORS_ALLOW_CREDENTIALS
            and "*" not in settings.ALLOWED_ORIGINS
        )
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.ALLOWED_ORIGINS),
            allow_credentials=allow_credentials,
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["Content-Type", "Authorization", "X-Request-ID", "Idempotency-Key"],
            expose_headers=["X-Request-ID", "X-Audit-ID"],
        )

    @app.middleware("http")
    async def request_guard_and_headers(request: Request, call_next):  # type: ignore[no-untyped-def]
        start = time.perf_counter()
        request_id = _resolve_request_id(request)

        max_bytes = settings.MAX_REQUEST_BODY_BYTES
        content_length_raw = request.headers.get("Content-Length")
        if content_length_raw is not None:
            try:
                content_length = int(content_length_raw)
                if content_length < 0:
                    raise ValueError("negative")
            except ValueError:
                return JSONResponse(
                    status_code=400,
                    content={"detail": "Invalid Content-Length header.", "request_id": request_id},
                    headers=_security_headers(request_id, include_no_store=True),
                )
            if content_length > max_bytes:
                return JSONResponse(
                    status_code=413,
                    content={
                        "detail": f"Request payload exceeds {max_bytes} byte limit.",
                        "request_id": request_id,
                    },
                    headers=_security_headers(request_id, include_no_store=True),
                )

        received = 0
        original_receive = request._receive

        async def bounded_receive():  # type: ignore[no-untyped-def]
            nonlocal received
            message = await original_receive()
            if message.get("type") == "http.request":
                chunk = message.get("body", b"")
                received += len(chunk)
                if received > max_bytes:
                    raise _BodyTooLargeError()
            return message

        request._receive = bounded_receive

        try:
            with trace.get_tracer("wealthvault.api").start_as_current_span(
                f"HTTP {request.method}"
            ) as span:
                span.set_attribute("http.method", request.method)
                span.set_attribute("http.target", request.url.path)
                span.set_attribute("wealthvault.request_id", request_id)
                try:
                    response = await call_next(request)
                except _BodyTooLargeError:
                    response = JSONResponse(
                        status_code=413,
                        content={
                            "detail": f"Request payload exceeds {max_bytes} byte limit.",
                            "request_id": request_id,
                        },
                    )
                span.set_attribute("http.status_code", response.status_code)
                principal = getattr(request.state, "principal", None)
                tenant_id = getattr(principal, "tenant_id", None) if principal is not None else None
                if tenant_id:
                    span.set_attribute("wealthvault.tenant_id", str(tenant_id))
                audit_id = response.headers.get("X-Audit-ID")
                if audit_id:
                    span.set_attribute("wealthvault.audit_id", audit_id)
        except Exception:
            raise

        include_no_store = (
            response.status_code >= 400 or request.url.path.startswith(settings.API_V1_STR)
        )
        for header_name, header_val in _security_headers(
            request_id, include_no_store=include_no_store
        ).items():
            response.headers[header_name] = header_val

        duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
        principal = getattr(request.state, "principal", None)
        tenant_id = getattr(principal, "tenant_id", None) if principal is not None else None
        audit_id = response.headers.get("X-Audit-ID")
        logger.info(
            "http_request method=%s path=%s status=%s duration_ms=%s request_id=%s tenant_id=%s audit_id=%s",
            request.method,
            request.url.path,
            response.status_code,
            duration_ms,
            request_id,
            tenant_id or "-",
            audit_id or "-",
            extra={
                "method": request.method,
                "path": request.url.path,
                "status_code": response.status_code,
                "duration_ms": duration_ms,
                "request_id": request_id,
                "tenant_id": str(tenant_id) if tenant_id else "-",
                "audit_id": audit_id or "-",
            },
        )
        return response

    @app.exception_handler(RequestValidationError)
    async def sanitized_validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        request_id = _resolve_request_id(request)
        safe_errors = _sanitize_validation_payload(
            jsonable_encoder(
                exc.errors(),
                custom_encoder={float: lambda v: str(v) if not math.isfinite(v) else v},
            )
        )
        return JSONResponse(
            status_code=422,
            content={"detail": safe_errors},
            headers=_security_headers(request_id, include_no_store=True),
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        request_id = _resolve_request_id(request)
        logger.exception(
            "unhandled_exception type=%s path=%s request_id=%s",
            type(exc).__name__,
            request.url.path,
            request_id,
            extra={
                "path": request.url.path,
                "request_id": request_id,
                "error_type": type(exc).__name__,
            },
        )
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error.", "request_id": request_id},
            headers=_security_headers(request_id, include_no_store=True),
        )

    # Top-level health/readiness probes remain unauthenticated for infra probes: GET /health, GET /ready
    app.include_router(health_router)

    # Versioned API routes enforce AuthVerifier when AUTH_ENFORCEMENT_MODE='required'
    app.include_router(
        api_router,
        prefix=settings.API_V1_STR,
        dependencies=[Depends(get_current_principal)],
    )

    install_openapi_customizations(app, api_v1_prefix=settings.API_V1_STR)
    return app


app = create_app()
