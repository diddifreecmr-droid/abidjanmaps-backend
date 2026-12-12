import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.routing.application.dto import RouteRequestDTO
from app.modules.routing.application.ports.toll_lookup import TollLookup
from app.modules.routing.application.use_cases.calculate_route import CalculateRoute
from app.modules.routing.application.use_cases.estimate_traffic import (
    NOT_REQUESTED,
    EstimateTraffic,
    TrafficResult,
)
from app.modules.routing.infrastructure.enrichment.toll_lookup import SQLAlchemyTollLookup
from app.modules.routing.infrastructure.google.routes_client import ProviderConfigurationError
from app.modules.routing.infrastructure.provider_factory import (
    UnknownProviderError,
    build_traffic_estimator,
    choose_traffic_provider,
)
from app.modules.routing.presentation.traffic_access import check_traffic_access
from app.modules.routing.presentation.use_case_factory import build_calculate_route
from app.modules.routing.presentation.schemas import (
    PriceSchema,
    RouteGeometrySchema,
    RouteRequestSchema,
    RouteResponseSchema,
    RouteSchema,
)

from app.shared.configuration.settings import settings
from app.shared.infrastructure.db import get_async_session

router = APIRouter(tags=["routing"])
logger = logging.getLogger("abidjanmaps.route")


def get_calculate_route_use_case(payload: RouteRequestSchema) -> CalculateRoute:
    return build_calculate_route(payload)


async def _traffic_result(payload: RouteRequestSchema, request_dto: RouteRequestDTO) -> TrafficResult:
    if not payload.traffic:
        return NOT_REQUESTED
    provider = choose_traffic_provider(payload.traffic_provider)
    try:
        estimator = build_traffic_estimator(provider)
    except UnknownProviderError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "unknown_provider", "message": str(exc)},
        ) from exc
    except ProviderConfigurationError as exc:
        logger.warning("traffic provider %s is not configured: %s", provider, exc)
        estimator = None
    return await EstimateTraffic(estimator).execute(request_dto)


def get_toll_lookup(session: AsyncSession = Depends(get_async_session)) -> TollLookup:
    return SQLAlchemyTollLookup(session)


async def _toll_info(lookup: TollLookup, route) -> tuple[bool | None, int | None]:
    """Toll is read from the roads table, which only matches the OSRM geometry."""
    if route.provider != "osrm":
        return None, None
    try:
        present = await asyncio.wait_for(lookup.is_toll_on_route(route.geometry), timeout=2.0)
    except Exception:  # the quote must not fail because of the toll lookup
        logger.exception("toll lookup failed")
        return None, None
    return present, settings.toll_amount_xof if present else 0


def _delay_ratio(traffic_duration_s: int | None, free_flow_duration_s: int | None) -> float | None:
    # Both times come from Google for the same route. The OSRM duration is NOT used: it is
    # about 35% optimistic, which made every ratio look like a jam (ticket 484).
    if traffic_duration_s is None or not free_flow_duration_s or free_flow_duration_s <= 0:
        return None
    return round(traffic_duration_s / free_flow_duration_s, 2)


@router.post(
    "/route",
    response_model=RouteResponseSchema,
    dependencies=[Depends(check_traffic_access)],
)
async def calculate_route(
    payload: RouteRequestSchema,
    use_case: CalculateRoute = Depends(get_calculate_route_use_case),
    toll_lookup: TollLookup = Depends(get_toll_lookup),
) -> RouteResponseSchema:
    request_dto = RouteRequestDTO(
        start_lat=payload.start.lat,
        start_lng=payload.start.lng,
        end_lat=payload.end.lat,
        end_lng=payload.end.lng,
        profile=payload.profile,
    )
    route, price = await use_case.execute(request_dto)
    # Asked only after the route succeeded: no Google call for an out-of-coverage quote.
    traffic = await _traffic_result(payload, request_dto)
    toll_present, toll_amount_xof = await _toll_info(toll_lookup, route)
    return RouteResponseSchema(
        status="ok",
        route=RouteSchema(
            geometry=RouteGeometrySchema(**route.geometry),
            distance_m=route.distance_m,
            duration_s=route.duration_s,
        ),
        price=PriceSchema(amount=price.amount, currency=price.currency),
        traffic_duration_s=traffic.duration_s,
        traffic_free_flow_duration_s=traffic.free_flow_duration_s,
        traffic_source=traffic.source,
        traffic_reason=traffic.reason,
        traffic_measured_at=traffic.measured_at,
        traffic_delay_ratio=_delay_ratio(traffic.duration_s, traffic.free_flow_duration_s),
        toll_present=toll_present,
        toll_amount_xof=toll_amount_xof,
        traffic_status=traffic.status,
        provider=route.provider,
    )
