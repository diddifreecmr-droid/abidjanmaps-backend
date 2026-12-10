import logging

from fastapi import APIRouter, Depends, HTTPException

from app.modules.routing.application.dto import RouteRequestDTO
from app.modules.routing.application.use_cases.calculate_route import CalculateRoute
from app.modules.routing.application.use_cases.estimate_traffic import (
    NOT_REQUESTED,
    EstimateTraffic,
    TrafficResult,
)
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


def _delay_ratio(traffic_duration_s: int | None, duration_s: int) -> float | None:
    if traffic_duration_s is None or duration_s <= 0:
        return None
    return round(traffic_duration_s / duration_s, 2)


@router.post(
    "/route",
    response_model=RouteResponseSchema,
    dependencies=[Depends(check_traffic_access)],
)
async def calculate_route(
    payload: RouteRequestSchema,
    use_case: CalculateRoute = Depends(get_calculate_route_use_case),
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
    return RouteResponseSchema(
        status="ok",
        route=RouteSchema(
            geometry=RouteGeometrySchema(**route.geometry),
            distance_m=route.distance_m,
            duration_s=route.duration_s,
        ),
        price=PriceSchema(amount=price.amount, currency=price.currency),
        traffic_duration_s=traffic.duration_s,
        traffic_delay_ratio=_delay_ratio(traffic.duration_s, route.duration_s),
        traffic_status=traffic.status,
        provider=route.provider,
    )
