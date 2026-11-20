from fastapi import APIRouter
from fastapi.responses import PlainTextResponse

from app.infrastructure.observability.metrics import portal_metrics

router = APIRouter(tags=["operations"])


@router.get("/metrics", include_in_schema=False, response_class=PlainTextResponse)
async def metrics() -> PlainTextResponse:
    return PlainTextResponse(
        portal_metrics.render_prometheus(),
        media_type="text/plain; version=0.0.4",
        headers={"Cache-Control": "no-store"},
    )
