from fastapi import HTTPException

from app.modules.routing.application.use_cases.calculate_route import CalculateRoute
from app.modules.routing.infrastructure.coverage.bounding_box_coverage import (
    BoundingBoxCoverageService,
)
from app.modules.routing.infrastructure.google.routes_client import ProviderConfigurationError
from app.modules.routing.infrastructure.pricing.default_pricing_service import DefaultPricingService
from app.modules.routing.infrastructure.provider_factory import (
    UnknownProviderError,
    build_routing_engine,
    choose_routing_provider,
)
from app.modules.routing.presentation.schemas import RouteRequestSchema
from app.shared.domain.exceptions import RoutingEngineUnavailableError


def build_calculate_route(payload: RouteRequestSchema) -> CalculateRoute:
    """The routing engine comes from settings, or from the request when the override is allowed."""
    provider = choose_routing_provider(payload.routing_provider)
    try:
        engine = build_routing_engine(provider)
    except UnknownProviderError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "unknown_provider", "message": str(exc)},
        ) from exc
    except ProviderConfigurationError as exc:
        raise RoutingEngineUnavailableError(f"Routing provider {provider!r} is not configured") from exc
    return CalculateRoute(
        routing_engine=engine,
        pricing_service=DefaultPricingService(),
        coverage_service=BoundingBoxCoverageService(),
    )
