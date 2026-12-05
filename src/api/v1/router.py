from fastapi import APIRouter

from src.api.v1.endpoints import audit, financial, health, liquidation, portfolio, recommendations, risk

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(audit.router)
api_router.include_router(liquidation.router)
api_router.include_router(financial.router)
api_router.include_router(portfolio.router)
api_router.include_router(recommendations.router)
api_router.include_router(risk.router)
