from geoalchemy2 import Geography
from sqlalchemy import cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.map_data.application.ports.address_repository import AddressRepository
from app.modules.map_data.infrastructure.persistence.models import AddressORM


class SQLAlchemyAddressRepository(AddressRepository):
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def nearby(
        self, *, lat: float, lng: float, radius_m: float, limit: int
    ) -> list[tuple[AddressORM, float]]:
        point = func.ST_SetSRID(func.ST_MakePoint(lng, lat), 4326)
        # The degree box lets the GiST index do the first cut; the geography distance is exact.
        box_degrees = radius_m / 111_000 * 1.5
        distance = func.ST_Distance(cast(AddressORM.location, Geography), cast(point, Geography))
        result = await self.session.execute(
            select(AddressORM, distance.label("distance_m"))
            .where(func.ST_DWithin(AddressORM.location, point, box_degrees))
            .where(AddressORM.validation_status != "rejected")
            .where(distance <= radius_m)
            .order_by(distance, AddressORM.id)
            .limit(limit)
        )
        return [(row[0], float(row[1])) for row in result.all()]
