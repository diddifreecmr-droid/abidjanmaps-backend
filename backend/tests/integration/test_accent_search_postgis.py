import asyncio
import os
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.modules.map_data.domain.entities.place import Place
from app.modules.map_data.domain.entities.road import Road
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


def test_search_ignores_accents_and_case_on_places_and_roads() -> None:
    asyncio.run(_run())


async def _run() -> None:
    tag = uuid4().hex[:8]
    engine = create_async_engine(os.environ["DATABASE_URL"])
    async with engine.connect() as connection:
        outer = await connection.begin()
        try:
            async with AsyncSession(
                bind=connection,
                expire_on_commit=False,
                join_transaction_mode="create_savepoint",
            ) as session:
                places = SQLAlchemyPlaceRepository(session)
                roads = SQLAlchemyRoadRepository(session)
                location = {"type": "Point", "coordinates": [-4.0, 5.3]}
                accented = await places.create(
                    Place(name=f"Lycée Classique {tag}", category="school", location=location)
                )
                plain = await places.create(
                    Place(name=f"Lycee Moderne {tag}", category="school", location=location)
                )
                vernacular = await places.create(
                    Place(
                        name=f"Autre {tag}",
                        vernacular_name=f"Marché d'Adjamé {tag}",
                        category="market",
                        location=location,
                    )
                )
                road = await roads.create(
                    Road(
                        name=f"Boulevard de la République {tag}",
                        geometry={
                            "type": "LineString",
                            "coordinates": [[-4.02, 5.33], [-4.01, 5.34]],
                        },
                        surface_state="good",
                        seasonal_practicability="all_year",
                    )
                )

                for query in ("lycee classique", "lycée classique", "LYCÉE CLASSIQUE"):
                    assert accented.id in {p.id for p in await places.search(query)}, query
                for query in ("lycee moderne", "lycée moderne"):
                    assert plain.id in {p.id for p in await places.search(query)}, query
                # same results for both spellings
                a = {p.id for p in await places.search("lycee")}
                b = {p.id for p in await places.search("lycée")}
                assert a == b and {accented.id, plain.id} <= a
                # vernacular name
                assert vernacular.id in {p.id for p in await places.search("marche d'adjame")}
                # roads
                for query in ("republique", "république", "RÉPUBLIQUE"):
                    assert road.id in {r.id for r in await roads.search(query)}, query
        finally:
            await outer.rollback()
    await engine.dispose()
