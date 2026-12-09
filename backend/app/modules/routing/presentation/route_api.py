from fastapi import APIRouter, Depends

from app.modules.routing.application.dto import RouteRequestDTO
from app.modules.routing.application.use_cases.calculate_route import CalculateRoute
from app.modules.routing.infrastructure.coverage.bounding_box_coverage import BoundingBoxCoverageService
from app.modules.routing.infrastructure.pricing.default_pricing_service import DefaultPricingService
from app.modules.routing.infrastructure.provider_factory import build_routing_engine
from app.modules.routing.presentation.schemas import (
    PriceSchema,
    RouteGeometrySchema,
    RouteRequestSchema,
    RouteResponseSchema,
    RouteSchema,
)

router = APIRouter(tags=["routing"])


def get_calculate_route_use_case() -> CalculateRoute:
    return CalculateRoute(
        routing_engine=build_routing_engine(),
        pricing_service=DefaultPricingService(),
        coverage_service=BoundingBoxCoverageService(),
    )


@router.post("/route", response_model=RouteResponseSchema)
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
    return RouteResponseSchema(
        status="ok",
        route=RouteSchema(
            geometry=RouteGeometrySchema(**route.geometry),
            distance_m=route.distance_m,
            duration_s=route.duration_s,
        ),
        price=PriceSchema(amount=price.amount, currency=price.currency),
    )
