"""Stream worker and consumer, with a fake Redis (no network)."""

import asyncio
import json
import logging

import pytest
from redis.exceptions import ResponseError

from app.modules.heatmap.infrastructure.events.consumer import GeoActivityConsumer
from app.modules.heatmap.infrastructure.events.stream_worker import (
    MAX_ATTEMPTS,
    GeoActivityStreamWorker,
    StreamSpec,
)
from app.modules.heatmap.infrastructure.h3_cell_codec import H3CellCodec

SPEC = StreamSpec("diddigo", "diddigo.geoactivity.v1", "diddimap-diddigo-v1", "diddimap.diddigo-dead-letter.v1")


def run(coro):
    return asyncio.run(coro)


class FakeRedis:
    def __init__(self):
        self.groups = []
        self.acked = []
        self.dead = []
        self.to_read = []
        self.to_reclaim = []
        self.deliveries = {}
        self.group_error = None
        self.claimed = []
        self.read_error = None

    async def xgroup_create(self, stream, group, id="0", mkstream=False):
        if self.group_error:
            raise self.group_error
        self.groups.append((stream, group, id, mkstream))

    async def xreadgroup(self, group, consumer, streams, count=None, block=None):
        await asyncio.sleep(0)  # a real blocking read yields to the event loop
        if self.read_error:
            error, self.read_error = self.read_error, None
            raise error
        entries, self.to_read = self.to_read, []
        return [(SPEC.stream, entries)] if entries else []

    async def xautoclaim(self, stream, group, consumer, min_idle_time, start_id, count):
        self.claimed, self.to_reclaim = self.to_reclaim, []
        return ["0-0", self.claimed, []]

    async def xpending_range(self, stream, group, min, max, count):
        return [{"message_id": i, "times_delivered": self.deliveries.get(i, 1)} for i, _ in self.claimed]

    async def xack(self, stream, group, entry_id):
        self.acked.append(entry_id)

    async def xadd(self, stream, fields, maxlen=None, approximate=None):
        self.dead.append((stream, fields, maxlen))
        return "1-0"


class FakeConsumer:
    def __init__(self, outcome=("processed", "ok"), error=None):
        self.outcome, self.error, self.seen = outcome, error, []

    async def handle_entry(self, fields, *, attempt=1):
        self.seen.append((fields, attempt))
        if self.error:
            raise self.error
        return self.outcome


def worker(redis, consumer):
    return GeoActivityStreamWorker(redis, {"diddigo": consumer}, [SPEC], consumer_name="test-1")


def test_groups_are_created_with_mkstream_and_an_existing_group_is_fine():
    redis = FakeRedis()
    run(worker(redis, FakeConsumer()).ensure_groups())
    assert redis.groups == [(SPEC.stream, SPEC.group, "0", True)]

    redis.group_error = ResponseError("BUSYGROUP Consumer Group name already exists")
    run(worker(redis, FakeConsumer()).ensure_groups())  # no error

    redis.group_error = ResponseError("WRONGPASS something else")
    with pytest.raises(ResponseError):
        run(worker(redis, FakeConsumer()).ensure_groups())


@pytest.mark.parametrize("outcome", ["processed", "duplicate", "ignored"])
def test_a_handled_entry_is_acknowledged(outcome):
    redis = FakeRedis()
    redis.to_read = [("1-1", {"payload": "{}"})]

    run(worker(redis, FakeConsumer((outcome, "x"))).read_once(SPEC))

    assert redis.acked == ["1-1"] and redis.dead == []


@pytest.mark.parametrize(("outcome", "reason"), [("rejected", "resolution must be 9"), ("invalid", "bad_envelope")])
def test_a_bad_entry_goes_to_the_dead_letter_stream_and_is_acknowledged(outcome, reason):
    redis = FakeRedis()
    redis.to_read = [("1-1", {"payload": "raw-text"})]

    run(worker(redis, FakeConsumer((outcome, reason))).read_once(SPEC))

    stream, fields, maxlen = redis.dead[0]
    assert stream == SPEC.dead_letter and maxlen == 2000
    assert fields["payload"] == "raw-text" and fields["reason"] == reason
    assert fields["source_stream"] == SPEC.stream and fields["source_id"] == "1-1"
    assert redis.acked == ["1-1"]


def test_a_transient_failure_leaves_the_entry_pending():
    redis = FakeRedis()
    redis.to_read = [("1-1", {"payload": "{}"})]

    run(worker(redis, FakeConsumer(error=RuntimeError("db down"))).read_once(SPEC))

    assert redis.acked == [] and redis.dead == []


def test_reclaimed_entries_are_retried_with_their_delivery_count_then_dead_lettered():
    redis = FakeRedis()
    redis.to_reclaim = [("1-1", {"payload": "a"}), ("1-2", {"payload": "b"})]
    redis.deliveries = {"1-1": 2, "1-2": MAX_ATTEMPTS}
    consumer = FakeConsumer(error=RuntimeError("db down"))

    run(worker(redis, consumer).reclaim(SPEC))

    assert [attempt for _, attempt in consumer.seen] == [2, MAX_ATTEMPTS]
    assert [d[1]["source_id"] for d in redis.dead] == ["1-2"]
    assert redis.dead[0][1]["reason"] == f"failed_{MAX_ATTEMPTS}_times" and redis.acked == ["1-2"]


def test_a_lost_stream_recreates_the_group_and_is_logged(caplog):
    redis = FakeRedis()
    redis.read_error = ResponseError("NOGROUP No such key or consumer group")
    w = worker(redis, FakeConsumer())

    async def go():
        task = asyncio.create_task(w._run_stream(SPEC))
        await asyncio.sleep(0.05)
        w.stop.set()
        await asyncio.wait_for(task, 1)

    with caplog.at_level(logging.WARNING, logger="abidjanmaps.geo_activity"):
        run(go())

    assert "geo_activity.stream_lost" in caplog.text
    assert (SPEC.stream, SPEC.group, "0", True) in redis.groups


# ---- consumer branches that stop before the database ---------------------------------------


def never_session():
    raise AssertionError("the database must not be used for this entry")


def consumer():
    return GeoActivityConsumer(
        producer="diddigo", group=SPEC.group, session_factory=never_session, codec=H3CellCodec()
    )


def envelope(**changes):
    base = {
        "event_id": "e1", "event_type": "geo.activity.batch_reported", "schema_version": 1,
        "producer": "diddigo", "aggregate_type": "geo_activity", "aggregate_id": "diddigo:x",
        "occurred_at": "2026-12-10T12:00:00Z", "data": {},
    }
    base.update(changes)
    return {"payload": json.dumps(base)}


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"payload": "not json"}, ("invalid", "bad_envelope")),
        ({}, ("invalid", "bad_envelope")),
        ({"payload": json.dumps({"event_type": "x"})}, ("invalid", "bad_envelope")),
        ({"payload": json.dumps([1])}, ("invalid", "bad_envelope")),
        (envelope(event_type="something.else"), ("ignored", "unknown_event_type")),
        (envelope(schema_version=2), ("rejected", "unsupported_schema_version")),
        (envelope(producer="diddisend"), ("rejected", "producer_mismatch")),
    ],
)
def test_consumer_decides_before_touching_the_database(fields, expected):
    assert run(consumer().handle_entry(fields)) == expected
