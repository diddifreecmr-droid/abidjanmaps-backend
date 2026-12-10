"""GET /heatmap (cross-service demand and supply) and GET /health/ready (ticket 368)."""

import logging
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from redis.asyncio import Redis

from app.modules.heatmap.application.use_cases.query_heatmap import (
    DEFAULT_RANGE,
    HeatmapQueryError,
    QueryHeatmap,
)
from app.modules.heatmap.presentation.dependencies import get_query_heatmap, require_heatmap_reader
from app.modules.heatmap.presentation.pressure_api import router as pressure_router
from app.modules.heatmap.presentation.schemas import HeatmapCellSchema, HeatmapResponseSchema
from app.shared.configuration.settings import settings

router = APIRouter(tags=["heatmap"])
router.include_router(pressure_router)
logger = logging.getLogger("abidjanmaps.geo_activity")


def _parse_bbox(text: str | None) -> tuple[float, float, float, float] | None:
    if text is None:
        return None
    try:
        parts = [float(part) for part in text.split(",")]
    except ValueError:
        parts = []
    if len(parts) != 4:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "invalid_heatmap_query",
                "message": "bbox must be min_lng,min_lat,max_lng,max_lat",
                "field": "bbox",
            },
        )
    return parts[0], parts[1], parts[2], parts[3]


@router.get("/heatmap", response_model=HeatmapResponseSchema)
async def get_heatmap(
    service: str | None = Query(default=None, description="go, send, food (or diddigo, ...)"),
    kind: str | None = Query(default=None, description="demand or supply"),
    resolution: int = Query(default=9, description="H3 resolution: 7, 8 or 9"),
    from_: datetime | None = Query(default=None, alias="from"),
    to: datetime | None = Query(default=None),
    bucket: str | None = Query(default=None, description="1m, 5m or 1h"),
    zone_id: int | None = Query(default=None, ge=1),
    bbox: str | None = Query(default=None, description="min_lng,min_lat,max_lng,max_lat"),
    limit: int = Query(default=1000, ge=1, le=5000),
    _: object = Depends(require_heatmap_reader),
    use_case: QueryHeatmap = Depends(get_query_heatmap),
) -> HeatmapResponseSchema:
    box = _parse_bbox(bbox)
    now = datetime.now(UTC)
    end = (to or now).astimezone(UTC) if (to or now).tzinfo else (to or now).replace(tzinfo=UTC)
    start = (
        (from_.astimezone(UTC) if from_.tzinfo else from_.replace(tzinfo=UTC))
        if from_
        else end - DEFAULT_RANGE
    )
    try:
        result = await use_case.execute(
            service=service,
            kind=kind,
            resolution=resolution,
            start=start,
            end=end,
            bucket=bucket,
            zone_id=zone_id,
            bbox=box,
            limit=limit,
            now=now,
        )
    except HeatmapQueryError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_heatmap_query", "message": str(exc), "field": exc.field},
        ) from exc
    return HeatmapResponseSchema(
        resolution=resolution,
        kind=kind,
        service=service,
        start=start,
        end=end,
        bucket=bucket,
        as_of=result.as_of,
        truncated=result.truncated,
        count=len(result.items),
        cells=[
            HeatmapCellSchema(
                cell=item.cell, demand=item.demand, supply=item.supply, bucket_start=item.bucket_start
            )
            for item in result.items
        ],
    )


@router.get("/health/ready")
async def ready() -> JSONResponse:
    """Readiness: the shared Redis answers (when it is configured). The static /health is unchanged."""
    if not settings.geoactivity_redis_url:
        return JSONResponse({"status": "ok", "redis": "not_configured"})
    client = Redis.from_url(settings.geoactivity_redis_url, socket_connect_timeout=2, socket_timeout=2)
    try:
        await client.ping()
    except Exception as exc:  # noqa: BLE001 - any failure means not ready
        logger.warning("health.ready redis=down detail=%s", type(exc).__name__)
        return JSONResponse({"status": "unavailable", "redis": "down"}, status_code=503)
    finally:
        await client.aclose()
    return JSONResponse({"status": "ok", "redis": "ok"})
