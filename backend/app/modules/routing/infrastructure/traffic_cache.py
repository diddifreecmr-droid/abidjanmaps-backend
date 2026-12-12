"""Small in-memory cache for traffic estimates (cost protection of the public /route).

In process, bounded, with a time to live, and single flight: identical requests made at the
same moment share one call to Google. No Redis is needed while the API runs one process.
"""

import asyncio
import logging
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable

import h3

from app.modules.routing.application.ports.traffic_estimator import (
    TrafficEstimate,
    TrafficEstimator,
    TrafficUnavailable,
)
from app.modules.routing.domain.entities.coordinate import Coordinate
from app.shared.configuration.settings import Settings, settings as default_settings

logger = logging.getLogger("abidjanmaps.traffic_cache")


class TtlCache:
    def __init__(self, max_entries: int, clock: Callable[[], float] = time.monotonic) -> None:
        self._max_entries = max_entries
        self._clock = clock
        self._data: OrderedDict[tuple, tuple[float, TrafficEstimate | TrafficUnavailable | None]] = OrderedDict()
        self._in_flight: dict[tuple, asyncio.Future] = {}

    def __len__(self) -> int:
        return len(self._data)

    def _fresh(self, key: tuple) -> tuple[bool, TrafficEstimate | TrafficUnavailable | None]:
        entry = self._data.get(key)
        if entry is None:
            return False, None
        expires_at, value = entry
        if self._clock() >= expires_at:
            del self._data[key]
            return False, None
        self._data.move_to_end(key)
        return True, value

    async def get_or_compute(
        self,
        key: tuple,
        compute: Callable[[], Awaitable[TrafficEstimate | TrafficUnavailable | None]],
        *,
        ttl_s: float,
        negative_ttl_s: float,
    ) -> tuple[TrafficEstimate | TrafficUnavailable | None, str]:
        """Return (value, outcome) with outcome hit, miss or coalesced."""
        found, value = self._fresh(key)
        if found:
            return value, "hit"
        pending = self._in_flight.get(key)
        if pending is not None:
            return await asyncio.shield(pending), "coalesced"

        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self._in_flight[key] = future
        try:
            value = await compute()
        except BaseException as exc:  # not cached; waiters get the same error
            future.set_exception(exc)
            future.exception()  # mark as retrieved when nobody waits
            raise
        else:
            future.set_result(value)
            ttl = ttl_s if isinstance(value, TrafficEstimate) else negative_ttl_s
            if ttl > 0:
                self._data[key] = (self._clock() + ttl, value)
                while len(self._data) > self._max_entries:
                    self._data.popitem(last=False)
            return value, "miss"
        finally:
            del self._in_flight[key]


class CachedTrafficEstimator(TrafficEstimator):
    def __init__(
        self,
        inner: TrafficEstimator,
        *,
        provider: str,
        cache: TtlCache,
        resolution: int,
        ttl_s: float,
        negative_ttl_s: float,
    ) -> None:
        self._inner = inner
        self._provider = provider
        self._cache = cache
        self._resolution = resolution
        self._ttl_s = ttl_s
        self._negative_ttl_s = negative_ttl_s

    async def estimate(self, start: Coordinate, end: Coordinate, profile: str) -> TrafficEstimate | TrafficUnavailable | None:
        key = (
            self._provider,
            profile,
            h3.latlng_to_cell(start.lat, start.lng, self._resolution),
            h3.latlng_to_cell(end.lat, end.lng, self._resolution),
        )
        value, outcome = await self._cache.get_or_compute(
            key,
            lambda: self._inner.estimate(start, end, profile),
            ttl_s=self._ttl_s,
            negative_ttl_s=self._negative_ttl_s,
        )
        logger.info("traffic.cache outcome=%s", outcome)
        return value


# One cache for the whole process, shared by the estimators the factory builds per request.
_CACHE: TtlCache | None = None


def shared_cache(current: Settings | None = None) -> TtlCache:
    global _CACHE
    if _CACHE is None:
        _CACHE = TtlCache((current or default_settings).traffic_cache_max_entries)
    return _CACHE


def with_cache(inner: TrafficEstimator, provider: str, current: Settings | None = None) -> TrafficEstimator:
    """Wrap an estimator with the shared cache, unless the TTL is 0 (cache off)."""
    current = current or default_settings
    if current.traffic_cache_ttl_seconds <= 0:
        return inner
    return CachedTrafficEstimator(
        inner,
        provider=provider,
        cache=shared_cache(current),
        resolution=current.traffic_cache_cell_resolution,
        ttl_s=current.traffic_cache_ttl_seconds,
        negative_ttl_s=current.traffic_cache_negative_ttl_seconds,
    )
