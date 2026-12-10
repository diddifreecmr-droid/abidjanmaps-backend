import json

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.local_enrichment.infrastructure.persistence.models import RouteReportORM
from app.modules.map_data.infrastructure.persistence.models import RoadORM
from app.modules.routing.application.ports.toll_lookup import TollLookup
from app.shared.configuration.settings import settings

TOLL_VALUES = ("toll", "peage")


class SQLAlchemyTollLookup(TollLookup):
    """Same matching as the route enrichment (validated roads, same tolerance), toll only."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def is_toll_on_route(self, route_geometry: dict) -> bool:
        route_geom = func.ST_GeomFromGeoJSON(json.dumps(route_geometry))
        tolerance = settings.enrichment_match_tolerance_m / 111_320.0
        road = await self.session.execute(
            select(RoadORM.id)
            .where(
                RoadORM.validation_status == "validated",
                func.lower(RoadORM.type_flux).in_(TOLL_VALUES),
                func.ST_DWithin(RoadORM.geom, route_geom, tolerance),
            )
            .limit(1)
        )
        if road.first() is not None:
            return True
        report = await self.session.execute(
            select(RouteReportORM.id)
            .where(
                RouteReportORM.validation_status == "validated",
                func.lower(RouteReportORM.report_type).in_(TOLL_VALUES),
                RouteReportORM.geometry.is_not(None),
                func.ST_DWithin(RouteReportORM.geometry, route_geom, tolerance),
            )
            .limit(1)
        )
        return report.first() is not None
