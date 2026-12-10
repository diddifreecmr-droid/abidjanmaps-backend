import asyncio
import functools
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import h3
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.modules.heatmap.application.ports.geo_activity_repository import (
    GeoActivityRepository,
    HeatmapRow,
)
from app.modules.heatmap.application.use_cases.maintain import run_maintenance
from app.modules.heatmap.application.use_cases.query_heatmap import HeatmapQueryError, QueryHeatmap
from app.modules.heatmap.infrastructure.h3_cell_codec import H3CellCodec
from app.modules.heatmap.presentation import api as heatmap_api
from app.modules.heatmap.presentation.dependencies import get_query_heatmap, require_heatmap_reader
from app.shared.configuration.settings import settings

def aio(test):
    """Run an async test with asyncio.run (the repo does not use pytest-asyncio auto mode)."""

    @functools.wraps(test)
    def runner(*args, **kwargs):
        return asyncio.run(test(*args, **kwargs))

    return runner


NOW = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
C1 = h3.latlng_to_cell(5.3329, -4.02003, 9)
C2 = sorted(h3.grid_ring(C1, 1))[0]  # a neighbour: same res-7 parent as C1
FAR = h3.latlng_to_cell(5.60, -3.80, 9)


class FakeRepo(GeoActivityRepository):
    def __init__(self, rows=None):
        self.rows = rows or []
        self.queries = []
        self.calls = []

    async def add_batch(self, batch):
        raise NotImplementedError

    async def aggregate(self, query, *, max_rows):
        self.queries.append(query)
        return self.rows

    async def last_window(self, producers):
        return NOW - timedelta(minutes=1)

    async def zone_window_totals(self, zone_ids, producers, start, end):
        return []

    async def zone_cells(self, zone_ids):
        return {z: [] for z in zone_ids}

    async def hourly_totals(self, cells, hours, producers):
        return []

    async def last_window_end(self, producers):
        return NOW

    async def last_rolled_hour(self):
        return self.last_rolled

    last_rolled = None

    async def rollup_hours(self, start, end):
        self.calls.append(("rollup", start, end))
        return 7

    async def purge(self, *, raw_before, hourly_before, inbox_before):
        self.calls.append(("purge", raw_before, hourly_before, inbox_before))
        return {"raw": 1, "hourly": 2, "inbox": 3}


def use_case(rows=None):
    repo = FakeRepo(rows)
    return QueryHeatmap(repo, H3CellCodec()), repo


async def run(case, **kwargs):
    return await case.execute(now=NOW, **kwargs)


@aio
async def test_defaults_ask_the_last_five_minutes_of_all_three_producers():
    case, repo = use_case([HeatmapRow(None, C1, 4, 2.0)])

    result = await run(case)

    query = repo.queries[0]
    assert query.producers == ["diddigo", "diddisend", "diddifood"]
    assert query.end - query.start == timedelta(minutes=5) and query.use_hourly is False
    assert [(i.cell, i.demand, i.supply) for i in result.items] == [(C1, 4, 2.0)]
    assert result.as_of == NOW - timedelta(minutes=1) and result.truncated is False


@aio
async def test_a_service_name_maps_to_its_producer():
    case, repo = use_case()
    await run(case, service="send")
    await run(case, service="diddifood")

    assert [q.producers for q in repo.queries] == [["diddisend"], ["diddifood"]]


@aio
async def test_resolution_7_merges_neighbour_cells():
    case, _ = use_case([HeatmapRow(None, C1, 4, 2.0), HeatmapRow(None, C2, 1, 3.0)])

    result = await run(case, resolution=7)

    assert len(result.items) == 1
    assert result.items[0].cell == h3.cell_to_parent(C1, 7)
    assert result.items[0].demand == 5 and result.items[0].supply == 5.0


@aio
async def test_bbox_keeps_only_cells_whose_centre_is_inside():
    case, _ = use_case([HeatmapRow(None, C1, 4, None), HeatmapRow(None, FAR, 9, None)])

    result = await run(case, bbox=(-4.1, 5.2, -3.9, 5.4))

    assert [i.cell for i in result.items] == [C1]


@aio
async def test_result_is_sorted_by_demand_and_capped_with_a_truncated_flag():
    case, _ = use_case([HeatmapRow(None, C1, 1, None), HeatmapRow(None, C2, 9, None), HeatmapRow(None, FAR, 5, None)])

    result = await run(case, limit=2)

    assert [i.demand for i in result.items] == [9, 5] and result.truncated is True


@aio
async def test_old_ranges_read_the_hourly_roll_up_with_hour_buckets():
    case, repo = use_case()

    await run(case, resolution=8, start=NOW - timedelta(days=20), end=NOW - timedelta(days=19))

    assert repo.queries[0].use_hourly is True and repo.queries[0].bucket == "1h"


@pytest.mark.parametrize(
    ("kwargs", "field"),
    [
        ({"kind": "price"}, "kind"),
        ({"resolution": 6}, "resolution"),
        ({"bucket": "1d"}, "bucket"),
        ({"service": "taxi"}, "service"),
        ({"start": NOW, "end": NOW}, "from"),
        ({"start": NOW - timedelta(days=40)}, "from"),
        ({"bbox": (1, 1, 0, 0)}, "bbox"),
        ({"resolution": 9, "start": NOW - timedelta(days=20), "end": NOW - timedelta(days=19)}, "resolution"),
        ({"resolution": 8, "zone_id": 1, "start": NOW - timedelta(days=20), "end": NOW - timedelta(days=19)}, "zone_id"),
        ({"resolution": 8, "bucket": "5m", "start": NOW - timedelta(days=20), "end": NOW - timedelta(days=19)}, "bucket"),
    ],
)
@aio
async def test_bad_parameters_are_refused(kwargs, field):
    case, _ = use_case()

    with pytest.raises(HeatmapQueryError) as error:
        await run(case, **kwargs)

    assert error.value.field == field


@aio
async def test_maintenance_rolls_up_recent_hours_and_purges_with_the_retentions():
    repo = FakeRepo()

    result = await run_maintenance(repo, now=NOW)

    assert result.rolled_up == 7 and result.purged == {"raw": 1, "hourly": 2, "inbox": 3}
    _, start, end = repo.calls[0]
    assert start == NOW - timedelta(hours=3) and end == NOW + timedelta(hours=1)
    _, raw_before, hourly_before, inbox_before = repo.calls[1]
    assert (NOW - raw_before, NOW - hourly_before, NOW - inbox_before) == (
        timedelta(days=14), timedelta(days=365), timedelta(days=14),
    )


@aio
async def test_maintenance_catches_up_after_a_long_stop_but_not_beyond_14_days():
    repo = FakeRepo()
    repo.last_rolled = NOW - timedelta(hours=30)
    await run_maintenance(repo, now=NOW)
    assert repo.calls[0][1] == NOW - timedelta(hours=30)

    repo = FakeRepo()
    repo.last_rolled = NOW - timedelta(days=60)
    await run_maintenance(repo, now=NOW)
    assert repo.calls[0][1] == NOW - timedelta(days=14)


# ---- API --------------------------------------------------------------------------------


@pytest.fixture
def client():
    repo = FakeRepo([HeatmapRow(None, C1, 4, 2.5)])
    app.dependency_overrides[get_query_heatmap] = lambda: QueryHeatmap(repo, H3CellCodec())
    app.dependency_overrides[require_heatmap_reader] = lambda: SimpleNamespace()
    yield TestClient(app), repo
    app.dependency_overrides.clear()


def test_heatmap_answers_cells_and_as_of(client):
    http, repo = client

    response = http.get("/api/v1/heatmap", params={"service": "go", "kind": "demand", "resolution": 9})

    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 1 and body["cells"][0] == {
        "cell": C1, "demand": 4, "supply": 2.5, "bucket_start": None,
    }
    assert body["as_of"] is not None and body["truncated"] is False
    assert repo.queries[0].producers == ["diddigo"] and repo.queries[0].kind == "demand"


def test_heatmap_passes_from_to_bucket_zone_and_bbox(client):
    http, repo = client

    response = http.get(
        "/api/v1/heatmap",
        params={
            "from": "2026-12-10T10:00:00Z", "to": "2026-12-10T11:00:00Z", "bucket": "5m",
            "zone_id": 4, "bbox": "-4.1,5.2,-3.9,5.4", "resolution": 8,
        },
    )

    assert response.status_code == 200
    query = repo.queries[0]
    assert (query.start.hour, query.end.hour, query.bucket, query.zone_id) == (10, 11, "5m", 4)
    assert query.resolution == 8


@pytest.mark.parametrize(
    "params", [{"bbox": "1,2,3"}, {"bbox": "a,b,c,d"}, {"kind": "price"}, {"resolution": 5}, {"service": "x"}]
)
def test_heatmap_refuses_bad_parameters_with_a_code_and_a_field(client, params):
    http, _ = client

    response = http.get("/api/v1/heatmap", params=params)

    assert response.status_code == 422
    assert response.json()["code"] == "invalid_heatmap_query"
    assert response.json()["field"] in {"bbox", "kind", "resolution", "service"}


def test_heatmap_limit_is_bounded(client):
    http, _ = client

    assert http.get("/api/v1/heatmap", params={"limit": 5001}).status_code == 422
    assert http.get("/api/v1/heatmap", params={"limit": 0}).status_code == 422


def test_heatmap_needs_authentication():
    app.dependency_overrides.clear()

    assert TestClient(app).get("/api/v1/heatmap").status_code == 401


def test_readiness_without_redis_configured_is_ok(monkeypatch):
    monkeypatch.setattr(settings, "geoactivity_redis_url", "")

    response = TestClient(app).get("/api/v1/health/ready")

    assert response.status_code == 200 and response.json()["redis"] == "not_configured"


def test_readiness_is_503_when_redis_is_down(monkeypatch):
    monkeypatch.setattr(settings, "geoactivity_redis_url", "redis://127.0.0.1:1/0")

    response = TestClient(app).get("/api/v1/health/ready")

    assert response.status_code == 503 and response.json()["redis"] == "down"


def test_the_redis_url_comes_from_the_documented_variable(monkeypatch):
    monkeypatch.setenv("DIDDI_MAP_GEOACTIVITY_REDIS_URL", "redis://diddimap:x@redis-cache:6379/0")

    assert type(settings)().geoactivity_redis_url == "redis://diddimap:x@redis-cache:6379/0"
    assert heatmap_api is not None
