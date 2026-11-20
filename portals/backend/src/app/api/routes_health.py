from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse

from app.api.dependencies import SettingsDep
from app.common.api_errors import request_id_from_request
from app.infrastructure.db.readiness import evaluate_runtime_readiness
from app.infrastructure.observability.events import log_readiness_outcome
from app.infrastructure.observability.metrics import portal_metrics

router = APIRouter(tags=["health"])


@router.get("/health")
async def healthcheck(settings: SettingsDep) -> dict[str, str]:
    return {
        "status": "ok",
        "service": settings.app_name,
        "version": settings.app_version,
    }


@router.get("/health/readiness")
async def readiness(request: Request, settings: SettingsDep) -> JSONResponse:
    result = await evaluate_runtime_readiness(settings)
    portal_metrics.observe_readiness(result.checks)
    log_readiness_outcome(
        request_id=request_id_from_request(request),
        ready=result.ready,
        reason=result.reason,
    )
    return JSONResponse(
        status_code=(
            status.HTTP_200_OK
            if result.ready
            else status.HTTP_503_SERVICE_UNAVAILABLE
        ),
        content={
            "status": "ready" if result.ready else "not_ready",
            "service": settings.app_name,
            "version": settings.app_version,
            "reason": result.reason,
            "checks": result.checks,
        },
    )
