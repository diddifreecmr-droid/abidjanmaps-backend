"""GET /geocoding/reverse: what is around a point (ticket 385).

Kept in its own file so the geocoding search contract (geocoding_api.py) is not touched.
The router is mounted by places_api.py, so the app wiring does not change.
"""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.map_data.infrastructure.persistence.place_repository import (
    SQLAlchemyPlaceRepository,
)
from app.modules.map_data.infrastructure.persistence.road_repository import (
    SQLAlchemyRoadRepository,
)
from app.modules.map_data.presentation.places_api import _place_location
from app.modules.map_data.presentation.roads_api import _road_geometry
from app.modules.zones.application.use_cases.manage_zones import ZoneService
from app.modules.zones.domain.entities.zone import ZoneError
from app.modules.zones.presentation.dependencies import get_zone_service
from app.shared.infrastructure.db import get_async_session

router = APIRouter(tags=["geocoding"])

# Only zones of this type are shown publicly (names of areas). no_go and service_area stay private.
PUBLIC_ZONE_TYPES = ["region"]


@router.get("/geocoding/reverse")
async def reverse_geocoding(
    lat: float = Query(ge=-90, le=90),
    lng: float = Query(ge=-180, le=180),
    radius_m: float = Query(default=100, gt=0, le=500),
    limit: int = Query(default=3, ge=1, le=10),
    session: AsyncSession = Depends(get_async_session),
    zone_service: ZoneService = Depends(get_zone_service),
) -> dict:
    places = await SQLAlchemyPlaceRepository(session).nearby(
        lat=lat, lng=lng, radius_m=radius_m, limit=limit
    )
    roads = await SQLAlchemyRoadRepository(session).nearby(
        lat=lat, lng=lng, radius_m=radius_m, limit=1
    )

    place_items = []
    for place, distance in places:
        location = await _place_location(place, session)
        if location is None:
            continue
        place_items.append(
            {
                "id": place.id,
                "name": place.name,
                "category": place.category,
                "location": location,
                "distance_m": round(distance, 1),
                "validation_status": place.validation_status,
            }
        )

    road_item = None
    if roads:
        road, distance = roads[0]
        road_item = {
            "id": road.id,
            "name": road.name,
            "distance_m": round(distance, 1),
            "geometry": await _road_geometry(road, session),
        }

    try:
        zones = (await zone_service.lookup([(lat, lng)], types=PUBLIC_ZONE_TYPES))[0]
    except ZoneError:
        zones = []

    return {
        "status": "ok",
        "query": {"lat": lat, "lng": lng, "radius_m": radius_m},
        "places": place_items,
        "road": road_item,
        "zones": [{"slug": zone.slug, "name": zone.name, "type": zone.type} for zone in zones],
    }
