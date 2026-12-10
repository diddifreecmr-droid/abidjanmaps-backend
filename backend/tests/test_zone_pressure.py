"""Zone pressure (ticket 369): the use case with a fake repository, then the two endpoints."""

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
    HourlyTotal,
    ZoneWindowTotal,
)
from app.modules.heatmap.application.use_cases import compute_pressure as module
from app.modules.heatmap.application.use_cases.compute_pressure import (
    ComputePressure,
    PressureQueryError,
)
from app.modules.heatmap.infrastructure.h3_cell_codec import H3CellCodec
from app.modules.heatmap.presentation.dependencies import (
    get_compute_pressure,
    require_pressure_reader,
)
from app.modules.zones.domain.entities.zone import ZoneNotFoundError
from app.modules.zones.presentation.dependencies import get_zone_service


def aio(test):
    @functools.wraps(test)
    def runner(*args, **kwargs):
        return asyncio.run(test(*args, **kwargs))

    return runner


NOW = datetime(2026, 12, 10, 12, 0, 30, tzinfo=UTC)
CELL = h3.latlng_to_cell(5.3329, -4.02003, 9)
PARENT = h3.cell_to_parent(CELL, 8)


def minute(ago):
    return (NOW - timedelta(minutes=ago)).replace(second=0, microsecond=0)


class FakeRepo(GeoActivityRepository):
    def __init__(self, totals=(), hourly=(), last_end=None, cells=None):
        self.totals, self.hourly = list(totals), list(hourly)
        self.last_end = last_end if last_end is not None else minute(1) + timedelta(seconds=60)
        self.cells = cells if cells is not None else {1: [CELL]}
        self.calls = []

    async def zone_window_totals(self, zone_ids, producers, start, end):
        self.calls.append(("totals", zone_ids, producers, start, end))
        return [t for t in self.totals if t.zone_id in zone_ids and start <= t.window_start < end]

    async def zone_cells(self, zone_ids):
        self.calls.append(("cells", zone_ids))
        return {z: self.cells.get(z, []) for z in zone_ids}

    async def hourly_totals(self, cells, hours, producers):
        self.calls.append(("hourly", cells, hours, producers))
        return [h for h in self.hourly if h.cell in cells and h.hour_start in hours]

    async def last_window_end(self, producers):
        return self.last_end

    async def add_batch(self, batch): ...
    async def aggregate(self, query, *, max_rows): ...
    async def last_window(self, producers): ...
    async def last_rolled_hour(self): ...
    async def rollup_hours(self, start, end): ...
    async def purge(self, **kwargs): ...


@pytest.fixture(autouse=True)
def fresh_cache():
    module._WEIGHT_CACHE.clear()


def t(zone, ago, kind, total):
    return ZoneWindowTotal(zone, minute(ago), kind, total)


def compute(repo, zones=((1, 1),), **kwargs):
    return asyncio.run(ComputePressure(repo, H3CellCodec()).execute(list(zones), now=NOW, **kwargs))


def steady_traffic():
    """Every one of the last 10 minutes: 2 requests and 4 units available."""
    return [t(1, ago, kind, total) for ago in range(1, 11) for kind, total in (("demand", 2), ("supply", 4))]


def test_demand_is_the_sum_of_the_window_and_supply_is_the_newest_gauge():
    repo = FakeRepo(steady_traffic() + [t(1, 1, "supply", 0)])
    # newest minute has supply 0 in this variant: replace, do not add
    repo.totals = [x for x in repo.totals if not (x.kind == "supply" and x.window_start == minute(1))]
    repo.totals.append(t(1, 1, "supply", 8))

    result = compute(repo)[1]

    assert result.demand == 10 and result.supply == 8  # 5 minutes x 2, latest gauge 8
    assert result.ratio == 1.25 and result.supply_zero is False
    assert result.window_minutes == 5 and result.samples == 5


def test_supply_zero_gives_a_null_ratio_never_infinity():
    repo = FakeRepo([t(1, ago, "demand", 3) for ago in range(1, 6)])

    result = compute(repo)[1]

    assert result.demand == 15 and result.supply == 0
    assert result.ratio is None and result.supply_zero is True and result.ratio_smoothed is None


def test_ratio_smoothed_is_the_mean_of_the_last_five_one_minute_steps():
    repo = FakeRepo(steady_traffic())

    result = compute(repo)[1]

    assert result.ratio == 2.5  # 10 requests / 4 units
    assert result.ratio_smoothed == 2.5  # constant traffic: every step gives the same ratio


def test_a_spike_pulls_the_smoothed_ratio_below_the_raw_ratio():
    totals = [t(1, ago, kind, total) for ago in range(2, 8) for kind, total in (("demand", 1), ("supply", 5))]
    totals += [t(1, 1, "demand", 30), t(1, 1, "supply", 5)]
    result = compute(FakeRepo(totals))[1]

    assert result.ratio is not None and result.ratio_smoothed is not None
    assert result.ratio_smoothed < result.ratio


def test_other_zones_and_old_windows_are_not_counted():
    repo = FakeRepo(steady_traffic() + [t(2, 1, "demand", 99), t(1, 30, "demand", 99)], cells={1: [CELL], 2: [CELL]})

    assert compute(repo)[1].demand == 10


def test_confidence_follows_samples_and_volume():
    low = compute(FakeRepo([t(1, 1, "demand", 1)]))[1]
    medium = compute(FakeRepo(steady_traffic()))[1]
    busy = [t(1, ago, kind, total) for ago in range(1, 11) for kind, total in (("demand", 6), ("supply", 4))]
    high = compute(FakeRepo(busy))[1]

    assert (low.confidence, medium.confidence, high.confidence) == ("low", "medium", "high")


def test_no_data_at_all_is_stale_and_low():
    repo = FakeRepo(last_end=None)
    repo.last_end = None

    result = compute(repo)[1]

    assert result.stale is True and result.confidence == "low" and result.as_of is None
    assert result.demand == 0 and result.supply_zero is True


def test_stale_is_true_when_the_newest_window_is_older_than_the_limit():
    fresh = compute(FakeRepo(steady_traffic(), last_end=NOW - timedelta(seconds=170)))[1]
    old = compute(FakeRepo(steady_traffic(), last_end=NOW - timedelta(seconds=181)))[1]

    assert fresh.stale is False and old.stale is True
    assert old.as_of == NOW - timedelta(seconds=181)


def test_the_stale_limit_can_be_changed():
    repo = FakeRepo(steady_traffic(), last_end=NOW - timedelta(seconds=100))

    result = asyncio.run(
        ComputePressure(repo, H3CellCodec(), stale_after_seconds=60).execute([(1, 1)], now=NOW)
    )

    assert result[1].stale is True


def test_baseline_is_the_same_hour_of_the_week_averaged_over_weeks_with_data():
    hour = NOW.replace(minute=0, second=0)
    week = lambda n: hour - timedelta(weeks=n)  # noqa: E731
    hourly = [
        HourlyTotal(PARENT, week(1), "demand", "ride_requested", 700, 60),
        HourlyTotal(PARENT, week(2), "demand", "ride_requested", 500, 60),
        HourlyTotal(PARENT, week(1), "supply", "driver_available", 240, 60),  # 4 units on average
        HourlyTotal(PARENT, hour - timedelta(days=3), "demand", "ride_requested", 9999, 60),  # not the same weekday
    ]
    repo = FakeRepo(steady_traffic(), hourly=hourly, cells={1: [CELL] * 1})

    result = compute(repo)[1]

    weights = module._WEIGHT_CACHE[(1, 1)]
    w = weights[PARENT]  # one child out of 7 lies in this zone
    assert w == pytest.approx(1 / 7)
    assert result.baseline.weeks == 2
    assert result.baseline.demand_per_hour == pytest.approx(round((700 + 500) * w / 2, 1), abs=0.1)
    assert result.baseline.supply == pytest.approx(round(4 * w / 2, 1), abs=0.1)
    # 10 requests in 5 minutes = 120 per hour, against the baseline per hour
    assert result.vs_baseline == pytest.approx(round(120 / result.baseline.demand_per_hour, 2), abs=0.01)
    asked = next(c for c in repo.calls if c[0] == "hourly")
    assert asked[2] == [hour - timedelta(weeks=n) for n in (1, 2, 3, 4)]


def test_without_history_baseline_and_vs_baseline_are_null():
    result = compute(FakeRepo(steady_traffic()))[1]

    assert result.baseline is None and result.vs_baseline is None


def test_weights_are_cached_per_zone_version():
    repo = FakeRepo(steady_traffic())
    compute(repo)
    compute(repo)
    assert [c for c in repo.calls if c[0] == "cells"] == [("cells", [1])]
    compute(repo, zones=((1, 2),))
    assert len([c for c in repo.calls if c[0] == "cells"]) == 2


def test_service_filter_and_defaults():
    repo = FakeRepo(steady_traffic())
    compute(repo)
    compute(repo, service="food", window_minutes=10)

    first, second = [c for c in repo.calls if c[0] == "totals"]
    assert first[2] == ["diddigo", "diddisend", "diddifood"] and second[2] == ["diddifood"]
    assert second[4] - second[3] == timedelta(minutes=14)  # 10 minutes + 4 smoothing steps


@pytest.mark.parametrize(
    ("kwargs", "field"),
    [({"window_minutes": 0}, "window_minutes"), ({"window_minutes": 61}, "window_minutes"), ({"service": "taxi"}, "service")],
)
def test_bad_parameters_are_refused(kwargs, field):
    with pytest.raises(PressureQueryError) as error:
        compute(FakeRepo(), **kwargs)
    assert error.value.field == field


def test_no_zones_means_no_database_call():
    repo = FakeRepo()
    assert compute(repo, zones=()) == {}
    assert repo.calls == []


# ---- endpoints -------------------------------------------------------------------------------


class FakeZones:
    def __init__(self):
        self.zones = {
            1: SimpleNamespace(id=1, slug="abidjan-plateau", name="Plateau", type="region", version=1),
            2: SimpleNamespace(id=2, slug="no-go-lagoon", name="Lagoon", type="no_go", version=1),
        }

    async def get(self, zone_id):
        if zone_id not in self.zones:
            raise ZoneNotFoundError(f"zone {zone_id} not found")
        return self.zones[zone_id]

    async def lookup(self, points, **kwargs):
        return [[self.zones[1], self.zones[2]] if lat > 5 else [] for lat, _lng in points]


@pytest.fixture
def client():
    repo = FakeRepo(steady_traffic())
    app.dependency_overrides[get_compute_pressure] = lambda: _AtNow(repo)
    app.dependency_overrides[get_zone_service] = lambda: FakeZones()
    app.dependency_overrides[require_pressure_reader] = lambda: SimpleNamespace()
    yield TestClient(app)
    app.dependency_overrides.clear()


class _AtNow(ComputePressure):
    """The endpoint uses the real clock: pin it to the test data."""

    def __init__(self, repo):
        super().__init__(repo, H3CellCodec())

    async def execute(self, zones, **kwargs):
        return await super().execute(zones, now=NOW, **kwargs)


def test_get_zone_pressure(client):
    response = client.get("/api/v1/zones/1/pressure")

    assert response.status_code == 200
    body = response.json()
    assert body["zone_id"] == 1 and body["slug"] == "abidjan-plateau"
    assert (body["demand"], body["supply"], body["ratio"]) == (10, 4, 2.5)
    assert body["supply_zero"] is False and body["baseline"] is None and body["vs_baseline"] is None
    assert body["confidence"] in {"low", "medium", "high"} and "stale" in body and "as_of" in body
    assert response.headers["cache-control"] == "max-age=30"
    assert "price" not in body and "multiplier" not in body


def test_get_zone_pressure_unknown_zone_is_404(client):
    response = client.get("/api/v1/zones/99/pressure")

    assert response.status_code == 404 and response.json()["code"] == "zone_not_found"


@pytest.mark.parametrize("params", [{"window_minutes": 0}, {"window_minutes": 61}, {"service": "taxi"}])
def test_get_zone_pressure_bad_parameters(client, params):
    assert client.get("/api/v1/zones/1/pressure", params=params).status_code == 422


def test_post_lookup_by_zone_ids_reports_unknown_zones(client):
    response = client.post("/api/v1/pressure/lookup", json={"zone_ids": [1, 99], "window_minutes": 5})

    assert response.status_code == 200
    first, second = response.json()["results"]
    assert first["zone_id"] == 1 and first["found"] is True and first["zones"][0]["demand"] == 10
    assert second["zone_id"] == 99 and second["found"] is False and second["zones"] == []
    assert response.headers["cache-control"] == "max-age=30"


def test_post_lookup_by_points_skips_no_go_zones(client):
    response = client.post(
        "/api/v1/pressure/lookup",
        json={"points": [{"lat": 5.33, "lng": -4.02}, {"lat": 4.0, "lng": -4.02}]},
    )

    inside, outside = response.json()["results"]
    assert [z["slug"] for z in inside["zones"]] == ["abidjan-plateau"] and inside["lat"] == 5.33
    assert outside["found"] is False and outside["zones"] == []


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"zone_ids": [], "points": []},
        {"zone_ids": [1], "points": [{"lat": 5.3, "lng": -4.0}]},
        {"zone_ids": list(range(1, 102))},
        {"points": [{"lat": 91, "lng": 0}]},
        {"zone_ids": [1], "window_minutes": 0},
    ],
)
def test_post_lookup_refuses_bad_bodies(client, body):
    assert client.post("/api/v1/pressure/lookup", json=body).status_code == 422


def test_post_lookup_bad_service_is_422_with_a_code(client):
    response = client.post("/api/v1/pressure/lookup", json={"zone_ids": [1], "service": "taxi"})

    assert response.status_code == 422 and response.json()["code"] == "invalid_pressure_query"


def test_pressure_needs_authentication():
    app.dependency_overrides.clear()
    http = TestClient(app)

    assert http.get("/api/v1/zones/1/pressure").status_code == 401
    assert http.post("/api/v1/pressure/lookup", json={"zone_ids": [1]}).status_code == 401


def test_stale_limit_comes_from_the_setting(monkeypatch):
    from app.modules.heatmap.presentation.dependencies import get_compute_pressure
    from app.shared.configuration.settings import Settings, settings

    assert Settings().pressure_stale_seconds == 180
    monkeypatch.setattr(settings, "pressure_stale_seconds", 90)

    assert get_compute_pressure(session=None).stale_after_seconds == 90
