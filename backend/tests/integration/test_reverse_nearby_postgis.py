import asyncio
import os

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.modules.map_data.infrastructure.persistence.models import PlaceORM, RoadORM
from app.modules.map_data.infrastructure.persistence.place_repository import (
    SQLAlchemyPlaceRepository,
)
from app.modules.map_data.infrastructure.persistence.road_repository import (
    SQLAlchemyRoadRepository,
)

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_POSTGIS_INTEGRATION") != "1",
    reason="Set RUN_POSTGIS_INTEGRATION=1 to test the real PostGIS database",
)


def test_nearby_places_and_roads_with_real_postgis() -> None:
    asyncio.run(_run())


async def _run() -> None:
    engine = create_async_engine(os.environ["DATABASE_URL"])
    async with engine.connect() as connection:
        outer = await connection.begin()
        try:
            async with AsyncSession(
                bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
            ) as session:
                places = SQLAlchemyPlaceRepository(session)
                roads = SQLAlchemyRoadRepository(session)
                # about 0 m, 111 m (0.001 deg of latitude), 1,110 m away, and one rejected at 5 m
                for name, lat, status in (
                    ("rev-here", 5.3300, "validated"),
                    ("rev-100m", 5.3310, "proposed"),
                    ("rev-far", 5.3400, "validated"),
                    ("rev-rejected", 5.33005, "rejected"),
                ):
                    session.add(
                        PlaceORM(
                            name=name,
                            category="market",
                            location=f"SRID=4326;POINT(-4.02 {lat})",
                            validation_status=status,
                        )
                    )
                await session.flush()
                found = await places.nearby(lat=5.33, lng=-4.02, radius_m=150, limit=10)
                names = [place.name for place, _ in found]
                assert names == ["rev-here", "rev-100m"]  # nearest first, rejected and far left out
                assert found[0][1] < 1 and 100 < found[1][1] < 125
                assert len(await places.nearby(lat=5.33, lng=-4.02, radius_m=150, limit=1)) == 1
                assert await places.nearby(lat=6.5, lng=-3.0, radius_m=500, limit=3) == []

                session.add(
                    RoadORM(
                        name="rev-road",
                        geom="SRID=4326;LINESTRING(-4.0205 5.3305, -4.0195 5.3305)",
                        surface_state="paved",
                        seasonal_practicability="all_year",
                    )
                )
                await session.flush()
                road = await roads.nearby(lat=5.33, lng=-4.02, radius_m=100, limit=1)
                assert road and road[0][0].name == "rev-road" and 50 < road[0][1] < 60
        finally:
            await outer.rollback()
    await engine.dispose()
