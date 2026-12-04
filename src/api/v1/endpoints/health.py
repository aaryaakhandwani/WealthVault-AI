from datetime import datetime, timezone
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from src.core.config import Settings, get_settings

router = APIRouter()


class HealthResponse(BaseModel):
    """Structured health check response model."""

    status: str = Field(..., description="Operational status of the service", examples=["ok"])
    environment: str = Field(..., description="Current deployment environment", examples=["development"])
    version: str = Field(..., description="Application semantic version", examples=["0.1.0"])
    timestamp: datetime = Field(..., description="UTC timestamp of the health check")


class ReadinessResponse(BaseModel):
    """Structured service readiness response verifying registered API routes."""

    status: str = Field(..., examples=["ready"])
    environment: str
    version: str
    registered_routes: int
    timestamp: datetime


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Service Health Check",
    description="Returns the current operational status, environment, and version of the API.",
    tags=["System"],
)
async def get_health(settings: Settings = Depends(get_settings)) -> HealthResponse:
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
    summary="Service Readiness Check",
    description="Confirms application routers are initialized and ready to serve requests.",
    tags=["System"],
)
async def get_readiness(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> ReadinessResponse:
    """Return application readiness details including active route count."""
    route_count = len(getattr(request.app, "routes", ()))
    return ReadinessResponse(
        status="ready" if route_count > 0 else "degraded",
        environment=settings.ENVIRONMENT,
        version=settings.VERSION,
        registered_routes=route_count,
        timestamp=datetime.now(timezone.utc),
    )
