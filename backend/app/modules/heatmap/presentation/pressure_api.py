"""Zone pressure: a neutral demand/supply signal for the modules' own surge rules (ticket 369).

Pull only. Never a price or a multiplier. Mounted by api.py (same router file as the heatmap).
"""

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from app.modules.heatmap.application.use_cases.compute_pressure import (
    ComputePressure,
    PressureQueryError,
    ZonePressure,
)
from app.modules.heatmap.presentation.dependencies import (
    get_compute_pressure,
    require_pressure_reader,
)
from app.modules.heatmap.presentation.schemas import (
    BaselineSchema,
    PressureLookupItemSchema,
    PressureLookupRequestSchema,
    PressureLookupResponseSchema,
    ZonePressureSchema,
)
from app.modules.zones.application.use_cases.manage_zones import ZoneService
from app.modules.zones.domain.entities.zone import Zone, ZoneError, ZoneNotFoundError
from app.modules.zones.presentation.dependencies import get_zone_service

router = APIRouter(tags=["pressure"])
CACHE_CONTROL = "max-age=30"


def _query_error(exc: PressureQueryError) -> HTTPException:
    return HTTPException(
        status_code=422,
        detail={"code": "invalid_pressure_query", "message": str(exc), "field": exc.field},
    )


def _schema(zone: Zone, pressure: ZonePressure) -> ZonePressureSchema:
    baseline = pressure.baseline
    return ZonePressureSchema(
        zone_id=zone.id,
        slug=zone.slug,
        name=zone.name,
        window_minutes=pressure.window_minutes,
        demand=pressure.demand,
        supply=pressure.supply,
        ratio=pressure.ratio,
        supply_zero=pressure.supply_zero,
        ratio_smoothed=pressure.ratio_smoothed,
        baseline=None
        if baseline is None
        else BaselineSchema(
            demand_per_hour=baseline.demand_per_hour, supply=baseline.supply, weeks=baseline.weeks
        ),
        vs_baseline=pressure.vs_baseline,
        samples=pressure.samples,
        confidence=pressure.confidence,
        as_of=pressure.as_of,
        stale=pressure.stale,
    )


@router.get("/zones/{zone_id}/pressure", response_model=ZonePressureSchema)
async def get_zone_pressure(
    zone_id: int,
    response: Response,
    service: str | None = Query(default=None, description="go, send, food"),
    window_minutes: int = Query(default=5, ge=1, le=60),
    _: object = Depends(require_pressure_reader),
    zones: ZoneService = Depends(get_zone_service),
    compute: ComputePressure = Depends(get_compute_pressure),
) -> ZonePressureSchema:
    try:
        zone = await zones.get(zone_id)
    except ZoneNotFoundError as exc:
        raise HTTPException(
            status_code=404, detail={"code": "zone_not_found", "message": str(exc)}
        ) from exc
    try:
        result = await compute.execute(
            [(zone.id, zone.version)], service=service, window_minutes=window_minutes
        )
    except PressureQueryError as exc:
        raise _query_error(exc) from exc
    response.headers["Cache-Control"] = CACHE_CONTROL
    return _schema(zone, result[zone.id])


@router.post("/pressure/lookup", response_model=PressureLookupResponseSchema)
async def lookup_pressure(
    payload: PressureLookupRequestSchema,
    response: Response,
    _: object = Depends(require_pressure_reader),
    zones: ZoneService = Depends(get_zone_service),
    compute: ComputePressure = Depends(get_compute_pressure),
) -> PressureLookupResponseSchema:
    items: list[tuple[PressureLookupItemSchema, list[Zone]]] = []
    if payload.zone_ids:
        for zone_id in payload.zone_ids:
            try:
                zone = await zones.get(zone_id)
                found = [zone]
            except ZoneNotFoundError:
                found = []
            items.append((PressureLookupItemSchema(zone_id=zone_id, found=bool(found), zones=[]), found))
    else:
        points = [(point.lat, point.lng) for point in payload.points or []]
        try:
            answers = await zones.lookup(points)
        except ZoneError as exc:
            raise HTTPException(
                status_code=422, detail={"code": "invalid_zone", "message": str(exc)}
            ) from exc
        for (lat, lng), containing in zip(points, answers, strict=True):
            usable = [zone for zone in containing if zone.type != "no_go"]
            items.append((PressureLookupItemSchema(lat=lat, lng=lng, found=bool(usable), zones=[]), usable))

    wanted = {(zone.id, zone.version): zone for _item, found in items for zone in found}
    try:
        pressures = await compute.execute(
            list(wanted), service=payload.service, window_minutes=payload.window_minutes
        )
    except PressureQueryError as exc:
        raise _query_error(exc) from exc
    for item, found in items:
        item.zones = [_schema(zone, pressures[zone.id]) for zone in found]
    response.headers["Cache-Control"] = CACHE_CONTROL
    return PressureLookupResponseSchema(results=[item for item, _ in items])
