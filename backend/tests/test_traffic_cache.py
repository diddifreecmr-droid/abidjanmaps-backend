from datetime import datetime, timezone
import asyncio

import pytest

from app.modules.routing.application.ports.traffic_estimator import (
    TrafficEstimate,
    TrafficEstimator,
    TrafficUnavailable,
)
from app.modules.routing.domain.entities.coordinate import Coordinate
from app.modules.routing.infrastructure import traffic_cache
from app.modules.routing.infrastructure.google.traffic_estimator import GoogleTrafficEstimator
from app.modules.routing.infrastructure.provider_factory import build_traffic_estimator
from app.modules.routing.infrastructure.traffic_cache import (
    CachedTrafficEstimator,
    TtlCache,
    with_cache,
)
from app.shared.configuration.settings import settings

A = Coordinate(lat=5.3329, lng=-4.02003)
A_NEAR = Coordinate(lat=5.33292, lng=-4.02001)  # a few metres away: same H3 cell
B = Coordinate(lat=5.33892, lng=-3.97754)
FAR = Coordinate(lat=5.40, lng=-3.90)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class CountingEstimator(TrafficEstimator):
    def __init__(self, duration_s: int | None = 600, delay: float = 0.0) -> None:
        self.duration_s = duration_s
        self.delay = delay
        self.calls = 0

    async def estimate(self, start, end, profile):
        self.calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        return None if self.duration_s is None else TrafficEstimate(duration_s=self.duration_s)


def _cached(inner, clock=None, max_entries=100, ttl=300.0, negative=30.0) -> CachedTrafficEstimator:
    return CachedTrafficEstimator(
        inner,
        provider="google",
        cache=TtlCache(max_entries, clock or Clock()),
        resolution=9,
        ttl_s=ttl,
        negative_ttl_s=negative,
    )


class QuotaEstimator(TrafficEstimator):
    def __init__(self) -> None:
        self.calls = 0

    async def estimate(self, start, end, profile):
        self.calls += 1
        return TrafficUnavailable(reason="quota")


def test_a_refusal_keeps_its_reason_in_the_short_negative_cache() -> None:
    clock, inner = Clock(), QuotaEstimator()
    cached = _cached(inner, clock, ttl=300, negative=30)

    async def run():
        first = await cached.estimate(A, B, "car")
        clock.now += 10
        second = await cached.estimate(A, B, "car")  # inside 30 s: no new Google call
        clock.now += 30
        await cached.estimate(A, B, "car")  # negative entry expired: asks again
        return first, second

    first, second = asyncio.run(run())

    assert first == second == TrafficUnavailable(reason="quota")
    assert inner.calls == 2


class StampingEstimator(TrafficEstimator):
    """Gives every real call its own measured_at, like the Google estimator does."""

    def __init__(self) -> None:
        self.calls = 0

    async def estimate(self, start, end, profile):
        self.calls += 1
        return TrafficEstimate(
            duration_s=600,
            source="google",
            measured_at=datetime(2026, 12, 11, 12, 0, self.calls, tzinfo=timezone.utc),
        )


def test_measured_at_stays_the_time_of_the_google_call_inside_the_cache() -> None:
    clock, inner = Clock(), StampingEstimator()
    cached = _cached(inner, clock, ttl=300)

    async def run():
        first = await cached.estimate(A, B, "car")
        clock.now += 200
        second = await cached.estimate(A, B, "car")  # cache read: same stamp
        clock.now += 200  # 400 s after the first call: expired
        third = await cached.estimate(A, B, "car")  # new Google call: new stamp
        return first, second, third

    first, second, third = asyncio.run(run())

    assert second.measured_at == first.measured_at
    assert third.measured_at > first.measured_at
    assert inner.calls == 2


def test_same_cells_reuse_one_google_call() -> None:
    inner = CountingEstimator(600)
    cached = _cached(inner)

    async def run():
        return [
            await cached.estimate(A, B, "car"),
            await cached.estimate(A_NEAR, B, "car"),  # a few metres away: same cells
        ]

    first, second = asyncio.run(run())

    assert first == second == TrafficEstimate(duration_s=600)
    assert inner.calls == 1


def test_other_cells_or_profile_are_other_entries() -> None:
    inner = CountingEstimator()
    cached = _cached(inner)

    async def run():
        await cached.estimate(A, B, "car")
        await cached.estimate(FAR, B, "car")
        await cached.estimate(A, B, "truck")

    asyncio.run(run())

    assert inner.calls == 3


def test_entry_expires_after_the_ttl() -> None:
    clock, inner = Clock(), CountingEstimator()
    cached = _cached(inner, clock, ttl=300)

    async def run():
        await cached.estimate(A, B, "car")
        clock.now += 299
        await cached.estimate(A, B, "car")  # still fresh
        clock.now += 2
        await cached.estimate(A, B, "car")  # expired

    asyncio.run(run())

    assert inner.calls == 2


def test_a_failure_is_kept_only_for_the_short_negative_ttl() -> None:
    clock, inner = Clock(), CountingEstimator(duration_s=None)
    cached = _cached(inner, clock, ttl=300, negative=30)

    async def run():
        assert await cached.estimate(A, B, "car") is None
        clock.now += 10
        assert await cached.estimate(A, B, "car") is None  # not asked again: no hammering
        clock.now += 25
        await cached.estimate(A, B, "car")  # 35 s: asked again

    asyncio.run(run())

    assert inner.calls == 2


def test_identical_requests_at_the_same_time_share_one_call() -> None:
    inner = CountingEstimator(700, delay=0.05)
    cached = _cached(inner)

    async def run():
        return await asyncio.gather(*[cached.estimate(A, B, "car") for _ in range(8)])

    results = asyncio.run(run())

    assert inner.calls == 1
    assert all(result == TrafficEstimate(duration_s=700) for result in results)


def test_an_error_is_not_cached_and_reaches_every_waiter() -> None:
    class Boom(TrafficEstimator):
        calls = 0

        async def estimate(self, start, end, profile):
            Boom.calls += 1
            await asyncio.sleep(0.02)
            raise RuntimeError("estimator crashed")

    cached = _cached(Boom())

    async def run():
        return await asyncio.gather(
            cached.estimate(A, B, "car"), cached.estimate(A, B, "car"), return_exceptions=True
        )

    results = asyncio.run(run())

    assert all(isinstance(item, RuntimeError) for item in results)
    assert Boom.calls == 1
    asyncio.run(_expect_error(cached))
    assert Boom.calls == 2  # nothing was stored


async def _expect_error(cached) -> None:
    with pytest.raises(RuntimeError):
        await cached.estimate(A, B, "car")


def test_the_cache_is_bounded_and_drops_the_oldest() -> None:
    inner = CountingEstimator()
    cached = _cached(inner, max_entries=2)
    points = [Coordinate(lat=5.30 + i * 0.01, lng=-4.0) for i in range(3)]

    async def run():
        for point in points:
            await cached.estimate(point, B, "car")
        assert len(cached._cache) == 2
        await cached.estimate(points[2], B, "car")  # newest still cached
        await cached.estimate(points[0], B, "car")  # oldest was dropped

    asyncio.run(run())

    assert inner.calls == 4


def test_ttl_zero_turns_the_cache_off(monkeypatch) -> None:
    inner = CountingEstimator()
    monkeypatch.setattr(settings, "traffic_cache_ttl_seconds", 0)

    assert with_cache(inner, "google") is inner


def test_the_factory_wraps_google_with_the_shared_cache(monkeypatch) -> None:
    monkeypatch.setattr(settings, "google_maps_api_key", "key")
    monkeypatch.setattr(settings, "traffic_cache_ttl_seconds", 300)
    monkeypatch.setattr(traffic_cache, "_CACHE", None)

    first = build_traffic_estimator("google")
    second = build_traffic_estimator("google")

    assert isinstance(first, CachedTrafficEstimator)
    assert isinstance(first._inner, GoogleTrafficEstimator)
    assert first._cache is second._cache  # one cache for the process, not one per request

    monkeypatch.setattr(settings, "traffic_cache_ttl_seconds", 0)
    assert isinstance(build_traffic_estimator("google"), GoogleTrafficEstimator)


def test_hit_miss_and_coalesced_are_logged(caplog) -> None:
    import logging

    cached = _cached(CountingEstimator(delay=0.02))

    async def run():
        await asyncio.gather(cached.estimate(A, B, "car"), cached.estimate(A, B, "car"))
        await cached.estimate(A, B, "car")

    with caplog.at_level(logging.INFO, logger="abidjanmaps.traffic_cache"):
        asyncio.run(run())

    assert "outcome=miss" in caplog.text and "outcome=coalesced" in caplog.text and "outcome=hit" in caplog.text
