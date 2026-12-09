from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.routing.application.dto import RouteRequestDTO
from app.modules.routing.application.services.route_enrichment import RouteEnrichmentService
from app.modules.routing.application.services.route_enrichment_models import RouteEnrichmentDetail
from app.modules.routing.application.services.route_scoring import (
    RouteLocalFactors,
    RouteScoringService,
)
from app.modules.routing.application.use_cases.calculate_route import CalculateRoute
from app.modules.routing.infrastructure.enrichment.postgis_repository import (
    SQLAlchemyRouteEnrichmentRepository,
)
from app.modules.routing.presentation.schemas import (
    PriceSchema,
    RouteGeometrySchema,
    RouteProposalDetailResponseSchema,
    RouteProposalResponseSchema,
    RouteProposalSchema,
    RouteRequestSchema,
    RouteSchema,
)
from app.modules.routing.presentation.use_case_factory import build_calculate_route
from app.shared.domain.vehicle import build_vehicle_context
from app.shared.infrastructure.db import get_async_session

router = APIRouter(tags=["routing"])

# Road reports and scoring match the route geometry against the OSM roads table. Only the
# OSRM geometry is meant for that; other providers get no enrichment (said in the answer).
ENRICHED_PROVIDERS = {"osrm"}


def get_calculate_route_use_case(payload: RouteRequestSchema) -> CalculateRoute:
    return build_calculate_route(payload)


def get_route_enrichment_service(session: AsyncSession = Depends(get_async_session)) -> RouteEnrichmentService:
    return RouteEnrichmentService(SQLAlchemyRouteEnrichmentRepository(session))


def _score_breakdown(scored_item, payload: RouteRequestSchema, detail: RouteEnrichmentDetail | None) -> dict:
    breakdown = scored_item.breakdown
    if detail is None:
        # No enrichment: nothing is known about vehicle eligibility, so it is not claimed.
        vehicle_constraints = {
            "profile": payload.profile,
            "width_m": payload.vehicle_width_m,
            "weight_t": payload.vehicle_weight_t,
            "forbidden": None,
            "overweight": None,
            "too_wide": None,
            "eligible": None,
        }
    else:
        factors = detail.factors
        vehicle_constraints = {
            "profile": factors.requested_vehicle_profile,
            "width_m": factors.vehicle_width_m,
            "weight_t": factors.vehicle_weight_t,
            "forbidden": factors.vehicle_forbidden,
            "overweight": factors.vehicle_overweight,
            "too_wide": factors.vehicle_too_wide,
            "eligible": not any(
                (factors.vehicle_forbidden, factors.vehicle_overweight, factors.vehicle_too_wide)
            ),
        }
    return {
        "base": {
            "distance_component": breakdown.distance_component,
            "duration_component": breakdown.duration_component,
            "base_score": breakdown.base_score,
        },
        "penalties": {
            "blocked": breakdown.blocked_penalty,
            "degraded": breakdown.degraded_penalty,
            "flood": breakdown.flood_penalty,
            "control": breakdown.control_penalty,
            "unsafe_night": breakdown.unsafe_night_penalty,
            "narrow_width": breakdown.narrow_width_penalty,
            "toll": breakdown.toll_penalty,
            "seasonal": breakdown.seasonal_penalty,
            "vehicle": breakdown.vehicle_penalty,
        },
        "vehicle_constraints": vehicle_constraints,
        "total_score": breakdown.total_score,
    }


async def _build_proposals(
    payload: RouteRequestSchema,
    enrichment_service: RouteEnrichmentService,
    use_case: CalculateRoute,
) -> tuple[list[RouteProposalSchema], str, str]:
    request_dto = RouteRequestDTO(
        start_lat=payload.start.lat,
        start_lng=payload.start.lng,
        end_lat=payload.end.lat,
        end_lng=payload.end.lng,
        profile=payload.profile,
    )
    proposals = await use_case.execute_with_alternatives(request_dto, max_alternatives=3)
    provider = proposals[0][0].provider
    enriched = provider in ENRICHED_PROVIDERS

    details: list[RouteEnrichmentDetail | None] = []
    factors: list[RouteLocalFactors] = []
    if enriched:
        vehicle = build_vehicle_context(
            payload.profile,
            width_m=payload.vehicle_width_m,
            weight_t=payload.vehicle_weight_t,
        )
        for route, _price in proposals:
            detail = await enrichment_service.build_detail_from_route_geometry(route.geometry, vehicle)
            details.append(detail)
            factors.append(detail.factors)
    else:
        details = [None] * len(proposals)
        factors = [RouteLocalFactors() for _ in proposals]

    scored = RouteScoringService().rank_routes([route for route, _ in proposals], factors=factors)
    price_by_route = {id(route): price for route, price in proposals}
    detail_by_route = {id(route): details[index] for index, (route, _price) in enumerate(proposals)}
    items = []
    for scored_item in scored:
        route = scored_item.route
        price = price_by_route[id(route)]
        detail = detail_by_route[id(route)]
        items.append(
            RouteProposalSchema(
                route=RouteSchema(
                    geometry=RouteGeometrySchema(**route.geometry),
                    distance_m=route.distance_m,
                    duration_s=route.duration_s,
                ),
                price=PriceSchema(amount=price.amount, currency=price.currency),
                score=scored_item.score,
                rank=scored_item.rank,
                score_breakdown=_score_breakdown(scored_item, payload, detail),
                enrichment=None if detail is None else _detail_to_dict(detail),
            )
        )
    return items, provider, "applied" if enriched else "skipped"


@router.post("/routes/proposals", response_model=RouteProposalResponseSchema)
async def calculate_route_proposals(
    payload: RouteRequestSchema,
    enrichment_service: RouteEnrichmentService = Depends(get_route_enrichment_service),
    use_case: CalculateRoute = Depends(get_calculate_route_use_case),
) -> RouteProposalResponseSchema:
    items, provider, enrichment_status = await _build_proposals(payload, enrichment_service, use_case)
    return RouteProposalResponseSchema(
        status="ok", proposals=items, provider=provider, enrichment_status=enrichment_status
    )


@router.post("/routes/proposals/detail", response_model=RouteProposalDetailResponseSchema)
async def calculate_route_proposals_detail(
    payload: RouteRequestSchema,
    enrichment_service: RouteEnrichmentService = Depends(get_route_enrichment_service),
    use_case: CalculateRoute = Depends(get_calculate_route_use_case),
) -> RouteProposalDetailResponseSchema:
    items, provider, enrichment_status = await _build_proposals(payload, enrichment_service, use_case)
    return RouteProposalDetailResponseSchema(
        status="ok", proposals=items, provider=provider, enrichment_status=enrichment_status
    )


def _detail_to_dict(detail: RouteEnrichmentDetail) -> dict:
    return {
        "factors": {
            "blocked": detail.factors.blocked,
            "degraded": detail.factors.degraded,
            "flood_risk": detail.factors.flood_risk,
            "control_point": detail.factors.control_point,
            "unsafe_night": detail.factors.unsafe_night,
            "narrow_width": detail.factors.narrow_width,
            "toll_present": detail.factors.toll_present,
            "requested_vehicle_profile": detail.factors.requested_vehicle_profile,
            "vehicle_width_m": detail.factors.vehicle_width_m,
            "vehicle_weight_t": detail.factors.vehicle_weight_t,
            "vehicle_forbidden": detail.factors.vehicle_forbidden,
            "vehicle_overweight": detail.factors.vehicle_overweight,
            "vehicle_too_wide": detail.factors.vehicle_too_wide,
            "seasonal_risk_multiplier": detail.factors.seasonal_risk_multiplier,
            "vehicle_profile_multiplier": detail.factors.vehicle_profile_multiplier,
        },
        "troncons": [
            {
                "road_id": troncon.road_id,
                "road_name": troncon.road_name,
                "validation_status": troncon.validation_status,
                "surface_state": troncon.surface_state,
                "seasonal_practicability": troncon.seasonal_practicability,
                "is_blocked": troncon.is_blocked,
                "point_controle": troncon.point_controle,
                "width_usable_m": troncon.width_usable_m,
                "tonnage_max_reel_t": troncon.tonnage_max_reel_t,
                "allowed_vehicle_profiles": troncon.allowed_vehicle_profiles,
                "securite_nuit": troncon.securite_nuit,
                "type_flux": troncon.type_flux,
            }
            for troncon in detail.troncons
        ],
        "reports": [
            {
                "id": report.id,
                "road_id": report.road_id,
                "report_type": report.report_type,
                "severity": report.severity,
                "message": report.message,
            }
            for report in detail.reports
        ],
    }
