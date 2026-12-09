from fastapi import APIRouter, Depends, HTTPException, Query

from app.modules.users.domain.entities.user import User
from app.modules.users.presentation.dependencies import require_admin_or_identity_admin
from app.modules.zones.application.use_cases.manage_zones import ZoneService
from app.modules.zones.domain.entities.zone import (
    InvalidZoneError,
    Zone,
    ZoneAlreadyExistsError,
    ZoneError,
    ZoneNotFoundError,
)
from app.modules.zones.presentation.dependencies import get_zone_service, require_zones_reader
from app.modules.zones.presentation.schemas import (
    ZoneCreateSchema,
    ZoneLookupItemSchema,
    ZoneLookupRequestSchema,
    ZoneLookupResponseSchema,
    ZonePatchSchema,
    ZoneReadSchema,
    ZoneSummarySchema,
)

router = APIRouter(tags=["zones"])


def _http_error(exc: ZoneError) -> HTTPException:
    if isinstance(exc, ZoneNotFoundError):
        status, code = 404, "zone_not_found"
    elif isinstance(exc, ZoneAlreadyExistsError):
        status, code = 409, "zone_already_exists"
    else:
        status, code = 422, "invalid_zone"
    detail = {"code": code, "message": str(exc)}
    if exc.field:
        detail["field"] = exc.field
    return HTTPException(status_code=status, detail=detail)


def _read(zone: Zone) -> ZoneReadSchema:
    return ZoneReadSchema(
        id=zone.id,
        slug=zone.slug,
        name=zone.name,
        type=zone.type,
        services=zone.services,
        active=zone.active,
        version=zone.version,
        cell_count=zone.cell_count,
        created_by=zone.created_by,
        created_at=zone.created_at,
        updated_at=zone.updated_at,
        geometry=zone.geometry,
    )


def _summary(zone: Zone) -> ZoneSummarySchema:
    return ZoneSummarySchema(
        id=zone.id,
        slug=zone.slug,
        name=zone.name,
        type=zone.type,
        services=zone.services,
        version=zone.version,
    )


@router.get("/zones", response_model=list[ZoneReadSchema])
async def list_zones(
    type: str | None = Query(default=None, max_length=30),
    service: str | None = Query(default=None, max_length=20),
    active: bool | None = Query(default=True, description="true, false, or omit the filter with active="),
    include_geometry: bool = False,
    _: object = Depends(require_zones_reader),
    service_: ZoneService = Depends(get_zone_service),
) -> list[ZoneReadSchema]:
    try:
        zones = await service_.list_zones(
            zone_type=type, service=service, active=active, with_geometry=include_geometry
        )
    except ZoneError as exc:
        raise _http_error(exc) from exc
    return [_read(zone) for zone in zones]


@router.get("/zones/lookup", response_model=ZoneLookupItemSchema)
async def lookup_zone_for_point(
    lat: float,
    lng: float,
    service: str | None = Query(default=None, max_length=20),
    type: str | None = Query(default=None, max_length=30),
    _: object = Depends(require_zones_reader),
    service_: ZoneService = Depends(get_zone_service),
) -> ZoneLookupItemSchema:
    try:
        answers = await service_.lookup(
            [(lat, lng)], service=service, types=[type] if type else None
        )
    except ZoneError as exc:
        raise _http_error(exc) from exc
    return ZoneLookupItemSchema(lat=lat, lng=lng, zones=[_summary(zone) for zone in answers[0]])


@router.post("/zones/lookup", response_model=ZoneLookupResponseSchema)
async def lookup_zones_for_points(
    payload: ZoneLookupRequestSchema,
    _: object = Depends(require_zones_reader),
    service_: ZoneService = Depends(get_zone_service),
) -> ZoneLookupResponseSchema:
    points = [(point.lat, point.lng) for point in payload.points]
    try:
        answers = await service_.lookup(points, service=payload.service, types=payload.types)
    except ZoneError as exc:
        raise _http_error(exc) from exc
    return ZoneLookupResponseSchema(
        results=[
            ZoneLookupItemSchema(lat=lat, lng=lng, zones=[_summary(zone) for zone in zones])
            for (lat, lng), zones in zip(points, answers, strict=True)
        ]
    )


@router.get("/zones/{zone_id}", response_model=ZoneReadSchema)
async def get_zone(
    zone_id: int,
    _: object = Depends(require_zones_reader),
    service_: ZoneService = Depends(get_zone_service),
) -> ZoneReadSchema:
    try:
        return _read(await service_.get(zone_id))
    except ZoneError as exc:
        raise _http_error(exc) from exc


@router.post("/zones", response_model=ZoneReadSchema, status_code=201)
async def create_zone(
    payload: ZoneCreateSchema,
    admin: User = Depends(require_admin_or_identity_admin),
    service_: ZoneService = Depends(get_zone_service),
) -> ZoneReadSchema:
    try:
        zone = await service_.create(
            slug=payload.slug,
            name=payload.name,
            zone_type=payload.type,
            services=payload.services,
            geometry=payload.geometry,
            active=payload.active,
            created_by=admin.email,
        )
    except ZoneError as exc:
        raise _http_error(exc) from exc
    return _read(zone)


@router.patch("/zones/{zone_id}", response_model=ZoneReadSchema)
async def update_zone(
    zone_id: int,
    payload: ZonePatchSchema,
    admin: User = Depends(require_admin_or_identity_admin),
    service_: ZoneService = Depends(get_zone_service),
) -> ZoneReadSchema:
    changes = payload.model_dump(exclude_unset=True, exclude={"note"})
    try:
        zone = await service_.update(zone_id, changes, changed_by=admin.email, note=payload.note)
    except InvalidZoneError as exc:
        raise _http_error(exc) from exc
    except ZoneError as exc:
        raise _http_error(exc) from exc
    return _read(zone)


@router.get("/zones/{zone_id}/history")
async def zone_history(
    zone_id: int,
    _: User = Depends(require_admin_or_identity_admin),
    service_: ZoneService = Depends(get_zone_service),
) -> list[dict]:
    try:
        return await service_.history(zone_id)
    except ZoneError as exc:
        raise _http_error(exc) from exc
