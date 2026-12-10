import asyncio
import os

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.modules.map_data.infrastructure.persistence.models import RoadORM
from app.modules.routing.infrastructure.enrichment.toll_lookup import SQLAlchemyTollLookup

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_POSTGIS_INTEGRATION") != "1",
    reason="Set RUN_POSTGIS_INTEGRATION=1 to test the real PostGIS database",
)

ROUTE = {"type": "LineString", "coordinates": [[-4.0200, 5.3300], [-4.0100, 5.3300]]}
FAR_ROUTE = {"type": "LineString", "coordinates": [[-4.0200, 5.4000], [-4.0100, 5.4000]]}


def test_toll_lookup_with_real_postgis() -> None:
    asyncio.run(_run())


async def _run() -> None:
    engine = create_async_engine(os.environ["DATABASE_URL"])
    async with engine.connect() as connection:
        outer = await connection.begin()
        try:
            async with AsyncSession(
                bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
            ) as session:
                lookup = SQLAlchemyTollLookup(session)
                assert await lookup.is_toll_on_route(ROUTE) is False

                def road(name, flux, status, lat=5.3300):
                    return RoadORM(
                        name=name,
                        geom=f"SRID=4326;LINESTRING(-4.0150 {lat}, -4.0140 {lat})",
                        surface_state="paved",
                        seasonal_practicability="all_year",
                        type_flux=flux,
                        validation_status=status,
                    )

                session.add_all(
                    [
                        road("toll-proposed", "toll", "proposed"),
                        road("free-road", "free", "validated"),
                        road("toll-far", "toll", "validated", lat=5.3400),
                    ]
                )
                await session.flush()
                assert await lookup.is_toll_on_route(ROUTE) is False  # not validated / not toll / far

                session.add(road("toll-ok", "Toll", "validated"))
                await session.flush()
                assert await lookup.is_toll_on_route(ROUTE) is True
                assert await lookup.is_toll_on_route(FAR_ROUTE) is False
        finally:
            await outer.rollback()
