import asyncio
import os
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.modules.zones.application.use_cases.manage_zones import ZoneService
from app.modules.zones.domain.entities.zone import InvalidZoneError, ZoneAlreadyExistsError
from app.modules.zones.infrastructure.h3_cell_indexer import H3CellIndexer
from app.modules.zones.infrastructure.persistence.models import ZoneCellORM, ZoneHistoryORM
from app.modules.zones.infrastructure.persistence.zone_repository import (
    SQLAlchemyZoneRepository,
)

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_POSTGIS_INTEGRATION") != "1",
    reason="Set RUN_POSTGIS_INTEGRATION=1 to test the real PostGIS database",
)


def _square(lng: float, lat: float, size: float = 0.01) -> dict:
    ring = [[lng, lat], [lng + size, lat], [lng + size, lat + size], [lng, lat + size], [lng, lat]]
    return {"type": "Polygon", "coordinates": [ring]}


def test_zones_with_real_postgis() -> None:
    asyncio.run(_run())


async def _run() -> None:
    tag = uuid4().hex[:8]
    engine = create_async_engine(os.environ["DATABASE_URL"])
    async with engine.connect() as connection:
        outer = await connection.begin()
        try:
            async with AsyncSession(
                bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
            ) as session:
                service = ZoneService(SQLAlchemyZoneRepository(session), H3CellIndexer())

                plateau = await service.create(
                    slug=f"plateau-{tag}", name="Plateau", zone_type="service_area",
                    services=["diddigo"], geometry=_square(-4.03, 5.31), created_by="test",
                )
                everywhere = await service.create(
                    slug=f"region-{tag}", name="Region", zone_type="region",
                    services=["all"], geometry=_square(-4.04, 5.30, 0.03), created_by="test",
                )
                nogo = await service.create(
                    slug=f"nogo-{tag}", name="No go", zone_type="no_go", services=["diddisend"],
                    geometry=_square(-4.03, 5.31, 0.004), created_by="test", active=False,
                )
                assert plateau.cell_count > 5 and plateau.version == 1

                # lookup: inside both, only the region, nowhere
                inside, edge, outside = await service.lookup(
                    [(5.315, -4.025), (5.325, -4.035), (6.5, -3.0)]
                )
                assert {z.slug for z in inside} == {plateau.slug, everywhere.slug}
                assert {z.slug for z in edge} == {everywhere.slug}
                assert outside == []
                # inactive zones never answer a lookup
                assert nogo.slug not in {z.slug for z in inside}

                # service and type filters ("all" matches every service)
                diddisend = (await service.lookup([(5.315, -4.025)], service="diddisend"))[0]
                assert {z.slug for z in diddisend} == {everywhere.slug}
                diddigo = (await service.lookup([(5.315, -4.025)], service="diddigo"))[0]
                assert {z.slug for z in diddigo} == {plateau.slug, everywhere.slug}
                typed = (await service.lookup([(5.315, -4.025)], types=["region"]))[0]
                assert {z.slug for z in typed} == {everywhere.slug}

                # list: no geometry by default, geometry on request, inactive hidden
                listed = await service.list_zones()
                assert {z.slug for z in listed} >= {plateau.slug, everywhere.slug}
                assert all(z.geometry is None for z in listed)
                assert nogo.slug not in {z.slug for z in listed}
                with_geometry = await service.list_zones(zone_type="region", with_geometry=True)
                assert with_geometry[0].geometry["type"] == "MultiPolygon"

                # moving a zone rebuilds the cells and bumps the version
                before = await session.scalar(
                    select(func.count()).select_from(ZoneCellORM).where(ZoneCellORM.zone_id == plateau.id)
                )
                moved = await service.update(
                    plateau.id, {"geometry": _square(-3.90, 5.40, 0.02)}, changed_by="test", note="moved"
                )
                after = await session.scalar(
                    select(func.count()).select_from(ZoneCellORM).where(ZoneCellORM.zone_id == plateau.id)
                )
                assert moved.version == 2 and moved.cell_count == after and after != before
                assert (await service.lookup([(5.315, -4.025)]))[0][0].slug == everywhere.slug
                assert (await service.lookup([(5.41, -3.89)]))[0][0].slug == plateau.slug
                # sending the same values again (idempotent import) changes nothing
                same = await service.update(
                    plateau.id, {"geometry": _square(-3.90, 5.40, 0.02), "type": "service_area"}, changed_by="test"
                )
                assert same.version == 2
                # a rename alone does not bump the version
                renamed = await service.update(plateau.id, {"name": "Plateau 2"}, changed_by="test")
                assert renamed.version == 2 and renamed.name == "Plateau 2"

                history = await service.history(plateau.id)
                assert {item["action"] for item in history} == {"created", "updated"}
                assert {item["field_name"] for item in history} >= {"geometry", "name"}
                assert await session.scalar(
                    select(func.count()).select_from(ZoneHistoryORM).where(ZoneHistoryORM.zone_id == plateau.id)
                ) == len(history)

                # deactivate
                await service.update(everywhere.id, {"active": False}, changed_by="test")
                assert everywhere.slug not in {z.slug for z in await service.list_zones()}

                # a bow-tie polygon is shaped fine but not valid: PostGIS says why
                bowtie = {"type": "Polygon", "coordinates": [[[-4.0, 5.3], [-3.99, 5.31], [-3.99, 5.3], [-4.0, 5.31], [-4.0, 5.3]]]}
                with pytest.raises(InvalidZoneError, match="Self-intersection"):
                    await service.create(
                        slug=f"bowtie-{tag}", name="Bad", zone_type="no_go", services=["all"], geometry=bowtie
                    )
                with pytest.raises(ZoneAlreadyExistsError):
                    await service.create(
                        slug=plateau.slug, name="Dup", zone_type="region", services=["all"],
                        geometry=_square(-4.0, 5.0),
                    )
        finally:
            await outer.rollback()
    await engine.dispose()
