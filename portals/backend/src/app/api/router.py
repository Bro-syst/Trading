from fastapi import APIRouter

from app.api.routes_health import router as health_router
from app.api.routes_metrics import router as metrics_router
from app.modules.admin.api.router import admin_api_router
from app.modules.client_iam.api.admin_router import admin_client_api_router
from app.modules.client_iam.api.router import client_api_router

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(health_router)
api_v1_router.include_router(metrics_router)

api_router = APIRouter()
api_router.include_router(api_v1_router)
api_router.include_router(admin_api_router)
api_router.include_router(admin_client_api_router)
api_router.include_router(client_api_router)
