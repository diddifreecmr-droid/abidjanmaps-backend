"""Heatmap worker: `python -m app.worker.heatmap` (ticket 368).

Consumes the `<producer>.geoactivity.v1` streams, stores the counts, rolls them up by hour and
purges old rows. Stops cleanly on SIGTERM / SIGINT. Liveness: the file HEARTBEAT_FILE is
touched while Redis answers (compose healthcheck: `python -m app.worker.heatmap --check`).
"""

import asyncio
import logging
import os
import signal
import socket
import sys
import time
from pathlib import Path

from app.core.observability import setup_observability, shutdown_observability
from app.core.observability.async_context import execution_context
from app.modules.heatmap.application.use_cases.maintain import run_maintenance
from app.modules.heatmap.infrastructure.events.consumer import GeoActivityConsumer
from app.modules.heatmap.infrastructure.events.redis_client import create_redis
from app.modules.heatmap.infrastructure.events.stream_worker import (
    GeoActivityStreamWorker,
    StreamSpec,
)
from app.modules.heatmap.infrastructure.h3_cell_codec import H3CellCodec
from app.modules.heatmap.infrastructure.persistence.repository import (
    SQLAlchemyGeoActivityRepository,
)
from app.shared.configuration.settings import settings
from app.shared.infrastructure.db import async_session_factory

logger = logging.getLogger("abidjanmaps.geo_activity")
HEARTBEAT_FILE = Path(os.getenv("HEATMAP_HEARTBEAT_FILE", "/tmp/heatmap_worker_alive"))
HEARTBEAT_MAX_AGE_S = 60


def build_specs() -> list[StreamSpec]:
    producers = [p.strip() for p in settings.geoactivity_producers.split(",") if p.strip()]
    return [
        StreamSpec(
            producer=producer,
            stream=settings.geoactivity_stream_pattern.format(producer=producer),
            group=settings.geoactivity_group_pattern.format(producer=producer),
            dead_letter=settings.geoactivity_dead_letter_pattern.format(producer=producer),
        )
        for producer in producers
    ]


def build_worker(redis, specs: list[StreamSpec]) -> GeoActivityStreamWorker:
    codec = H3CellCodec()
    consumers = {
        spec.producer: GeoActivityConsumer(
            producer=spec.producer, group=spec.group, session_factory=async_session_factory, codec=codec
        )
        for spec in specs
    }
    return GeoActivityStreamWorker(
        redis,
        consumers,
        specs,
        consumer_name=f"{socket.gethostname()}-{os.getpid()}",
        batch_size=settings.geoactivity_batch_size,
        block_ms=settings.geoactivity_block_ms,
    )


async def _heartbeat(worker: GeoActivityStreamWorker) -> None:
    while not worker.stop.is_set():
        if time.monotonic() - worker.last_ok < HEARTBEAT_MAX_AGE_S:
            HEARTBEAT_FILE.touch()
        try:
            await asyncio.wait_for(worker.stop.wait(), timeout=10)  # wakes at once on shutdown
        except TimeoutError:
            pass


async def _maintenance(worker: GeoActivityStreamWorker) -> None:
    while not worker.stop.is_set():
        try:
            with execution_context("heatmap-maintenance"):
                async with async_session_factory() as session:
                    result = await run_maintenance(SQLAlchemyGeoActivityRepository(session))
                    await session.commit()
                logger.info(
                    "geo_activity.maintenance rolled_up=%d purged=%s", result.rolled_up, result.purged
                )
        except Exception as exc:  # noqa: BLE001 - maintenance must not stop the consumers
            logger.error("geo_activity.maintenance_failed detail=%s", type(exc).__name__)
        try:
            await asyncio.wait_for(worker.stop.wait(), timeout=settings.geoactivity_maintenance_seconds)
        except TimeoutError:
            pass


async def main() -> None:
    setup_observability(
        None,
        service_name="abidjanmaps-backend",
        environment=settings.environment,
        version=settings.app_version,
        component="worker",
        log_level=settings.log_level,
    )
    if not settings.geoactivity_redis_url:
        logger.error("DIDDI_MAP_GEOACTIVITY_REDIS_URL is empty: the heatmap worker cannot start")
        raise SystemExit(2)
    redis = create_redis(settings.geoactivity_redis_url)
    worker = build_worker(redis, build_specs())
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, worker.stop.set)
        except NotImplementedError:  # Windows
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(worker.stop.set))
    logger.info("geo_activity.worker_started streams=%s", [s.stream for s in build_specs()])
    try:
        with execution_context("heatmap-consume"):
            await asyncio.gather(worker.run(), _heartbeat(worker), _maintenance(worker))
    finally:
        await redis.aclose()
        shutdown_observability()
        logger.info("geo_activity.worker_stopped")


def check() -> int:
    """Healthcheck: 0 when the heartbeat file is fresh."""
    try:
        return 0 if time.time() - HEARTBEAT_FILE.stat().st_mtime < HEARTBEAT_MAX_AGE_S else 1
    except OSError:
        return 1


if __name__ == "__main__":
    if "--check" in sys.argv:
        raise SystemExit(check())
    asyncio.run(main())
