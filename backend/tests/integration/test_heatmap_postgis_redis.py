"""Heatmap with a real PostGIS and a real Redis (RUN_POSTGIS_INTEGRATION=1, DATABASE_URL, REDIS_URL)."""

import asyncio
import json
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import h3
import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.modules.heatmap.application.ports.geo_activity_repository import HeatmapQuery
from app.modules.heatmap.application.use_cases.maintain import run_maintenance
from app.modules.heatmap.domain.entities.batch import ActivityItem, ValidBatch
from app.modules.heatmap.infrastructure.events.consumer import GeoActivityConsumer
from app.modules.heatmap.infrastructure.events.stream_worker import (
    GeoActivityStreamWorker,
    StreamSpec,
)
from app.modules.heatmap.infrastructure.h3_cell_codec import H3CellCodec
from app.modules.heatmap.infrastructure.persistence.repository import (
    SQLAlchemyGeoActivityRepository,
)
from scripts.fake_geo_producer import build_envelope

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_POSTGIS_INTEGRATION") != "1" or not os.getenv("REDIS_URL"),
    reason="Set RUN_POSTGIS_INTEGRATION=1, DATABASE_URL and REDIS_URL to test with real PostGIS and Redis",
)

CELL = h3.latlng_to_cell(5.3329, -4.02003, 9)
NEIGHBOUR = sorted(h3.grid_ring(CELL, 1))[0]
codec = H3CellCodec()


def item(cell, kind, count, subtype=None):
    metric = "counter" if kind == "demand" else "gauge"
    return ActivityItem(
        cell=cell, cell8=h3.cell_to_parent(cell, 8), kind=kind, metric=metric,
        subtype=subtype or ("ride_requested" if kind == "demand" else "driver_available"), count=count,
    )


def test_repository_with_real_postgis() -> None:
    asyncio.run(_repository())


async def _repository() -> None:
    engine = create_async_engine(os.environ["DATABASE_URL"])
    async with engine.connect() as connection:
        outer = await connection.begin()
        try:
            async with AsyncSession(
                bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
            ) as session:
                repo = SQLAlchemyGeoActivityRepository(session)
                now = datetime.now(UTC).replace(second=0, microsecond=0)
                w1, w2 = now - timedelta(minutes=2), now - timedelta(minutes=1)

                def batch(window, items, producer="diddigo"):
                    return ValidBatch(producer, window, 60, items, 0)

                created = await repo.add_batch(batch(w1, [item(CELL, "demand", 3), item(CELL, "supply", 4)]))
                assert created == 2
                # the same window again, other numbers: first one wins, nothing is added
                assert await repo.add_batch(batch(w1, [item(CELL, "demand", 99)])) == 0
                await repo.add_batch(batch(w2, [item(CELL, "demand", 2), item(CELL, "supply", 6),
                                               item(NEIGHBOUR, "demand", 5)]))
                await repo.add_batch(batch(w2, [item(CELL, "demand", 10)], producer="diddisend"))

                def query(**changes):
                    base = dict(producers=["diddigo", "diddisend", "diddifood"], kind=None, resolution=9,
                                start=now - timedelta(minutes=10), end=now, bucket=None, zone_id=None,
                                use_hourly=False)
                    base.update(changes)
                    return HeatmapQuery(**base)

                rows = {r.cell: r for r in await repo.aggregate(query(), max_rows=100)}
                # demand sums over windows and producers: 3 + 2 + 10; supply is the average of 4 and 6
                assert rows[CELL].demand == 15 and rows[CELL].supply == 5.0
                assert rows[NEIGHBOUR].demand == 5 and rows[NEIGHBOUR].supply is None

                only_go = {r.cell: r for r in await repo.aggregate(query(producers=["diddigo"]), max_rows=100)}
                assert only_go[CELL].demand == 5
                demand_only = await repo.aggregate(query(kind="demand"), max_rows=100)
                assert all(r.supply is None for r in demand_only)

                by_minute = await repo.aggregate(query(bucket="1m", producers=["diddigo"]), max_rows=100)
                assert sorted((r.bucket_start, r.cell, r.demand) for r in by_minute if r.cell == CELL) == [
                    (w1, CELL, 3), (w2, CELL, 2)]

                parent = h3.cell_to_parent(CELL, 8)
                res8 = {r.cell: r for r in await repo.aggregate(query(resolution=8), max_rows=100)}
                assert res8[parent].demand == 15 + (5 if h3.cell_to_parent(NEIGHBOUR, 8) == parent else 0)

                # zone filter: a zone that holds only CELL
                zone_id = (await session.execute(text(
                    "INSERT INTO zones (slug, name, type, services, geometry) VALUES "
                    "(:slug, 'z', 'region', ARRAY['all'], "
                    "ST_Multi(ST_GeomFromText('POLYGON((-4.1 5.2,-4.0 5.2,-4.0 5.4,-4.1 5.4,-4.1 5.2))', 4326))) "
                    "RETURNING id"), {"slug": f"hm-{uuid4().hex[:8]}"})).scalar_one()
                await session.execute(text("INSERT INTO zone_cells (zone_id, cell) VALUES (:z, :c)"),
                                      {"z": zone_id, "c": CELL})
                in_zone = await repo.aggregate(query(zone_id=zone_id), max_rows=100)
                assert [r.cell for r in in_zone] == [CELL]

                assert await repo.last_window(["diddigo"]) == w2

                # hourly roll-up, then read it back
                result = await run_maintenance(repo, now=now)
                assert result.rolled_up >= 3
                hour = now.replace(minute=0)
                hourly = await repo.aggregate(
                    query(resolution=8, use_hourly=True, start=hour - timedelta(hours=1), end=hour + timedelta(hours=2),
                          producers=["diddigo"]),
                    max_rows=100,
                )
                total = sum(r.demand for r in hourly if r.cell == parent)
                # CELL gives 3 + 2; NEIGHBOUR (5) only counts when it shares the res-8 parent
                assert total == 3 + 2 + (5 if h3.cell_to_parent(NEIGHBOUR, 8) == parent else 0)
                assert await repo.last_rolled_hour() is not None

                # purge: nothing is old yet; with a future cutoff everything goes
                counts = await repo.purge(raw_before=now - timedelta(days=14),
                                          hourly_before=now - timedelta(days=365),
                                          inbox_before=now - timedelta(days=14))
                assert counts["raw"] == 0
                counts = await repo.purge(raw_before=now + timedelta(days=1),
                                          hourly_before=now + timedelta(days=1),
                                          inbox_before=now + timedelta(days=1))
                assert counts["raw"] >= 5 and counts["hourly"] >= 3
        finally:
            await outer.rollback()
    await engine.dispose()


def test_worker_end_to_end_with_real_redis_and_postgis() -> None:
    asyncio.run(_end_to_end())


async def _end_to_end() -> None:
    engine = create_async_engine(os.environ["DATABASE_URL"])
    factory = async_sessionmaker(engine, expire_on_commit=False)
    redis = Redis.from_url(os.environ["REDIS_URL"], decode_responses=True)
    tag = uuid4().hex[:8]
    spec = StreamSpec("diddigo", f"t{tag}.geoactivity.v1", f"t{tag}-group", f"t{tag}-dead-letter.v1")
    consumer = GeoActivityConsumer(producer="diddigo", group=spec.group, session_factory=factory, codec=codec)
    worker = GeoActivityStreamWorker(redis, {"diddigo": consumer}, [spec], consumer_name="t1", block_ms=200)
    cell = h3.latlng_to_cell(5.31, -4.0, 9)

    async def send(envelope, times=1):
        for _ in range(times):
            await redis.xadd(spec.stream, {"payload": json.dumps(envelope)}, maxlen=2000, approximate=True)

    async def rows():
        async with factory() as session:
            return (await session.execute(text(
                "SELECT subtype, count FROM geo_activity_raw WHERE cell = :c ORDER BY subtype"), {"c": cell})).all()

    try:
        await worker.ensure_groups()
        good = build_envelope("diddigo", cell, demand=3, supply=5)
        await send(good, times=2)  # the same event twice: counted once
        await send(build_envelope("diddigo", cell, 1, 1, bad="resolution"))
        partly_bad = build_envelope("diddigo", cell, 1, 1, bad="cell")  # one item dropped, batch kept
        await send(partly_bad)
        await send({"event_id": "x", "producer": "diddigo"})  # not an envelope at all

        for _ in range(4):
            await worker.read_once(spec)

        stored = await rows()
        # good batch: demand 3 + supply 5 stored once; partly_bad: its supply item (1) hits the same
        # window/cell/subtype as the good batch, so the first one wins and the count stays 5
        assert stored == [("driver_available", 5), ("ride_requested", 3)]
        dead = await redis.xrange(spec.dead_letter)
        reasons = sorted(fields["reason"] for _, fields in dead)
        assert reasons == ["bad_envelope", "resolution must be 9"]
        assert (await redis.xpending(spec.stream, spec.group))["pending"] == 0

        # Redis lost the stream and its groups (eviction): the worker recreates them and goes on
        await redis.delete(spec.stream)
        task = asyncio.create_task(worker._run_stream(spec))
        await asyncio.sleep(0.5)
        later = build_envelope("diddigo", NEIGHBOUR, demand=7, supply=0)
        await send(later)
        await asyncio.sleep(1.0)
        worker.stop.set()
        await asyncio.wait_for(task, 5)
        async with factory() as session:
            found = (await session.execute(text("SELECT count FROM geo_activity_raw WHERE cell = :c AND subtype = 'ride_requested'"),
                                           {"c": NEIGHBOUR})).scalars().all()
        assert found == [7]
    finally:
        async with factory() as session:
            await session.execute(text("DELETE FROM geo_activity_raw WHERE cell IN (:a, :b)"), {"a": cell, "b": NEIGHBOUR})
            await session.execute(text("DELETE FROM inbox_events WHERE consumer = :g"), {"g": spec.group})
            await session.commit()
        await redis.delete(spec.stream, spec.dead_letter)
        await redis.aclose()
        await engine.dispose()
