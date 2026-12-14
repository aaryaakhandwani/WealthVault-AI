from datetime import datetime, timezone

import anyio
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from src.core.config import Settings, get_settings
from src.db.session import check_database_health

router = APIRouter()


class HealthResponse(BaseModel):
    """Structured health check response model."""

    status: str = Field(..., description="Operational status of the service", examples=["ok"])
    environment: str = Field(..., description="Current deployment environment", examples=["development"])
    version: str = Field(..., description="Application semantic version", examples=["0.1.0"])
    timestamp: datetime = Field(..., description="UTC timestamp of the health check")


class ReadinessResponse(BaseModel):
    """Structured service readiness response verifying registered API routes and DB."""

    status: str = Field(..., examples=["ready"])
    environment: str
    version: str
    registered_routes: int
    database: str = Field(default="not_configured", examples=["ok", "not_configured", "unavailable"])
    timestamp: datetime


def get_app_settings(request: Request) -> Settings:
    """Return the Settings bound to the FastAPI app instance, falling back to cached defaults."""
    app_settings = getattr(getattr(request.app, "state", None), "settings", None)
    if isinstance(app_settings, Settings):
        return app_settings
    return get_settings()


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Service Health Check",
    description="Returns the current operational status, environment, and version of the API.",
    tags=["System"],
)
async def get_health(settings: Settings = Depends(get_app_settings)) -> HealthResponse:
    """Return application health information."""
    return HealthResponse(
        status="ok",
        environment=settings.ENVIRONMENT,
        version=settings.VERSION,
        timestamp=datetime.now(timezone.utc),
    )


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    responses={
        200: {"model": ReadinessResponse, "description": "Service and optional database ready."},
        503: {"model": ReadinessResponse, "description": "Configured database probe unavailable (degraded)."},
    },
    summary="Service Readiness Check",
    description="Confirms application routers and optional configured DB are ready to serve requests.",
    tags=["System"],
)
async def get_readiness(
    request: Request,
    settings: Settings = Depends(get_app_settings),
) -> JSONResponse:
    """Return readiness status, probing database connectivity when `db_engine` is configured."""
    route_count = len(getattr(request.app, "routes", ()))
    db_engine = getattr(request.app.state, "db_engine", None)
    db_status = "not_configured"
    is_ready = route_count > 0
    if db_engine is not None:
        db_ok, _ = await anyio.to_thread.run_sync(check_database_health, db_engine)
        db_status = "ok" if db_ok else "unavailable"
        if not db_ok:
            is_ready = False

    payload = ReadinessResponse(
        status="ready" if is_ready else "degraded",
        environment=settings.ENVIRONMENT,
        version=settings.VERSION,
        registered_routes=route_count,
        database=db_status,
        timestamp=datetime.now(timezone.utc),
    )
    return JSONResponse(
        status_code=200 if is_ready else 503,
        content=payload.model_dump(mode="json"),
    )
