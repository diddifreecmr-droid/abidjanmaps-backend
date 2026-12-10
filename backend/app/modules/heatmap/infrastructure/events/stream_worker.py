"""Reads the geo activity streams with consumer groups (standard 5, rule 13; ticket 368).

One asyncio task per producer. `redis-cache` can evict a stream with its groups, so groups are
created with MKSTREAM at start and again on NOGROUP (`geo_activity.stream_lost`).
An entry whose handling raised is left pending and retried by XAUTOCLAIM; after MAX_ATTEMPTS
deliveries (or at once for a bad batch) it is copied to the dead-letter stream and acknowledged.
"""

import asyncio
import logging
import time
from dataclasses import dataclass

from redis.asyncio import Redis
from redis.exceptions import ResponseError

from app.modules.heatmap.infrastructure.events.consumer import GeoActivityConsumer

logger = logging.getLogger("abidjanmaps.geo_activity")

MAX_ATTEMPTS = 5
DEAD_LETTER_MAXLEN = 2000


@dataclass(frozen=True)
class StreamSpec:
    producer: str
    stream: str
    group: str
    dead_letter: str


class GeoActivityStreamWorker:
    def __init__(
        self,
        redis: Redis,
        consumers: dict[str, GeoActivityConsumer],
        specs: list[StreamSpec],
        *,
        consumer_name: str,
        batch_size: int = 100,
        block_ms: int = 5000,
        reclaim_idle_ms: int = 30_000,
        reclaim_every_s: float = 15.0,
    ) -> None:
        self.redis = redis
        self.consumers = consumers
        self.specs = {spec.producer: spec for spec in specs}
        self.consumer_name = consumer_name
        self.batch_size = batch_size
        self.block_ms = block_ms
        self.reclaim_idle_ms = reclaim_idle_ms
        self.reclaim_every_s = reclaim_every_s
        self.stop = asyncio.Event()
        self.last_ok = time.monotonic()  # liveness: last time Redis answered

    async def ensure_group(self, spec: StreamSpec) -> None:
        try:
            await self.redis.xgroup_create(spec.stream, spec.group, id="0", mkstream=True)
            logger.info("geo_activity.group_created stream=%s group=%s", spec.stream, spec.group)
        except ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    async def ensure_groups(self) -> None:
        for spec in self.specs.values():
            await self.ensure_group(spec)

    async def run(self) -> None:
        await self.ensure_groups()
        tasks = [asyncio.create_task(self._run_stream(spec)) for spec in self.specs.values()]
        await self.stop.wait()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _run_stream(self, spec: StreamSpec) -> None:
        next_reclaim = time.monotonic()
        while not self.stop.is_set():
            try:
                if time.monotonic() >= next_reclaim:
                    await self.reclaim(spec)
                    next_reclaim = time.monotonic() + self.reclaim_every_s
                await self.read_once(spec)
                self.last_ok = time.monotonic()
            except asyncio.CancelledError:
                raise
            except ResponseError as exc:
                if "NOGROUP" in str(exc):
                    logger.warning(
                        "geo_activity.stream_lost stream=%s group=%s: recreating", spec.stream, spec.group
                    )
                    await self.ensure_group(spec)
                else:
                    logger.error("geo_activity.redis_error stream=%s detail=%s", spec.stream, exc)
                    await asyncio.sleep(2)
            except Exception as exc:  # noqa: BLE001 - the loop must survive Redis or DB hiccups
                logger.error(
                    "geo_activity.read_failed stream=%s detail=%s", spec.stream, type(exc).__name__
                )
                await asyncio.sleep(2)

    async def read_once(self, spec: StreamSpec) -> int:
        response = await self.redis.xreadgroup(
            spec.group,
            self.consumer_name,
            {spec.stream: ">"},
            count=self.batch_size,
            block=self.block_ms,
        )
        handled = 0
        for _stream, entries in response or []:
            for entry_id, fields in entries:
                await self._handle(spec, entry_id, fields, attempt=1)
                handled += 1
        return handled

    async def reclaim(self, spec: StreamSpec) -> int:
        """Retry entries that stayed pending too long; dead-letter the ones tried too often."""
        result = await self.redis.xautoclaim(
            spec.stream,
            spec.group,
            self.consumer_name,
            min_idle_time=self.reclaim_idle_ms,
            start_id="0-0",
            count=self.batch_size,
        )
        entries = result[1] if result else []
        if not entries:
            return 0
        pending = await self.redis.xpending_range(
            spec.stream, spec.group, min=entries[0][0], max=entries[-1][0], count=len(entries)
        )
        deliveries = {item["message_id"]: item["times_delivered"] for item in pending}
        for entry_id, fields in entries:
            await self._handle(spec, entry_id, fields, attempt=deliveries.get(entry_id, 1))
        return len(entries)

    async def _handle(self, spec: StreamSpec, entry_id: str, fields: dict, *, attempt: int) -> None:
        consumer = self.consumers[spec.producer]
        try:
            outcome, reason = await consumer.handle_entry(fields, attempt=attempt)
        except Exception as exc:  # noqa: BLE001 - transient failure: leave pending, retry later
            logger.error(
                "geo_activity.batch_failed stream=%s id=%s attempt=%d detail=%s",
                spec.stream,
                entry_id,
                attempt,
                type(exc).__name__,
            )
            if attempt >= MAX_ATTEMPTS:
                await self._dead_letter(spec, entry_id, fields, f"failed_{attempt}_times")
            return
        if outcome in ("invalid", "rejected"):
            await self._dead_letter(spec, entry_id, fields, reason)
        else:
            await self.redis.xack(spec.stream, spec.group, entry_id)

    async def _dead_letter(self, spec: StreamSpec, entry_id: str, fields: dict, reason: str) -> None:
        await self.redis.xadd(
            spec.dead_letter,
            {
                "payload": fields.get("payload", ""),
                "source_stream": spec.stream,
                "source_id": entry_id,
                "reason": reason,
            },
            maxlen=DEAD_LETTER_MAXLEN,
            approximate=True,
        )
        await self.redis.xack(spec.stream, spec.group, entry_id)
        logger.warning(
            "geo_activity.dead_lettered stream=%s id=%s reason=%s", spec.stream, entry_id, reason
        )
