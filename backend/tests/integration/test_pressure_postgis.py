import asyncio
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import h3
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.modules.heatmap.application.use_cases.compute_pressure import ComputePressure
from app.modules.heatmap.infrastructure.h3_cell_codec import H3CellCodec
from app.modules.heatmap.infrastructure.persistence.repository import (
    SQLAlchemyGeoActivityRepository,
)

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_POSTGIS_INTEGRATION") != "1",
    reason="Set RUN_POSTGIS_INTEGRATION=1 to test the real PostGIS database",
)

CELL = h3.latlng_to_cell(5.3329, -4.02003, 9)
OUTSIDE = h3.latlng_to_cell(5.60, -3.80, 9)


def test_pressure_with_real_postgis() -> None:
    asyncio.run(_run())


async def _insert(session, producer, subtype, kind, cell, window, count):
    await session.execute(
        text(
            "INSERT INTO geo_activity_raw (producer, subtype, kind, metric, cell, cell8, window_start, "
            "window_seconds, count) VALUES (:p, :s, :k, :m, :c, :c8, :w, 60, :n)"
        ),
        {"p": producer, "s": subtype, "k": kind, "m": "counter" if kind == "demand" else "gauge",
         "c": cell, "c8": h3.cell_to_parent(cell, 8), "w": window, "n": count},
    )


async def _run() -> None:
    engine = create_async_engine(os.environ["DATABASE_URL"])
    async with engine.connect() as connection:
        outer = await connection.begin()
        try:
            async with AsyncSession(
                bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
            ) as session:
                zone_id = (await session.execute(text(
                    "INSERT INTO zones (slug, name, type, services, geometry) VALUES (:slug, 'z', 'region', "
                    "ARRAY['all'], ST_Multi(ST_GeomFromText('POLYGON((-4.1 5.2,-4.0 5.2,-4.0 5.4,-4.1 5.4,-4.1 5.2))', 4326))) "
                    "RETURNING id"), {"slug": f"pr-{uuid4().hex[:8]}"})).scalar_one()
                await session.execute(text("INSERT INTO zone_cells (zone_id, cell) VALUES (:z, :c)"),
                                      {"z": zone_id, "c": CELL})
                now = datetime.now(UTC)
                end = now.replace(second=0, microsecond=0)
                for ago in range(1, 11):
                    window = end - timedelta(minutes=ago)
                    await _insert(session, "diddigo", "ride_requested", "demand", CELL, window, 2)
                    await _insert(session, "diddisend", "parcel_requested", "demand", CELL, window, 1)
                    await _insert(session, "diddigo", "driver_available", "supply", CELL, window, 3)
                    await _insert(session, "diddisend", "courier_available", "supply", CELL, window, 1)
                    await _insert(session, "diddigo", "ride_requested", "demand", OUTSIDE, window, 50)

                # same weekday and hour, 1 and 2 weeks ago, rolled up: 120 and 60 requests, 4 units
                hour = now.replace(minute=0, second=0, microsecond=0)
                for weeks, total in ((1, 120), (2, 60)):
                    h = hour - timedelta(weeks=weeks)
                    for subtype, kind, value, samples in (
                        ("ride_requested", "demand", total, 60), ("driver_available", "supply", 180, 60)
                    ):
                        await session.execute(text(
                            "INSERT INTO geo_activity_hourly (producer, subtype, kind, cell, hour_start, total, samples, peak) "
                            "VALUES ('diddigo', :s, :k, :c, :h, :t, :n, 9)"),
                            {"s": subtype, "k": kind, "c": h3.cell_to_parent(CELL, 8), "h": h, "t": value, "n": samples})

                repo = SQLAlchemyGeoActivityRepository(session)
                compute = ComputePressure(repo, H3CellCodec())

                result = (await compute.execute([(zone_id, 1)], now=now))[zone_id]
                # per minute: 2 + 1 requests; 3 + 1 units. Only the zone's cell counts, not OUTSIDE.
                assert result.demand == 15 and result.supply == 4 and result.ratio == 3.75
                assert result.samples == 5 and result.confidence == "medium"
                assert result.ratio_smoothed == 3.75
                assert result.baseline is not None and result.baseline.weeks == 2
                assert result.baseline.demand_per_hour > 0 and result.vs_baseline is not None
                # the data was written seconds ago and the newest window ended at the last full minute
                assert result.stale is False

                only_go = (await compute.execute([(zone_id, 1)], service="go", now=now))[zone_id]
                assert only_go.demand == 10 and only_go.supply == 3

                later = (await compute.execute([(zone_id, 1)], now=now + timedelta(minutes=10)))[zone_id]
                assert later.stale is True and later.demand == 0

                assert await repo.zone_cells([zone_id]) == {zone_id: [CELL]}
                assert await repo.zone_window_totals([zone_id], ["diddifood"], end - timedelta(minutes=20), end) == []
        finally:
            await outer.rollback()
    await engine.dispose()
