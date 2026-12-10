from datetime import UTC, datetime, timedelta

import h3
import pytest

from app.modules.heatmap.domain.entities.batch import BatchRejected, validate_batch
from app.modules.heatmap.infrastructure.h3_cell_codec import H3CellCodec

NOW = datetime(2026, 12, 10, 12, 0, 30, tzinfo=UTC)
CELL = h3.latlng_to_cell(5.3329, -4.02003, 9)
OTHER = h3.latlng_to_cell(5.36, -3.99, 9)
codec = H3CellCodec()


def batch(**changes):
    data = {
        "window_start": "2026-12-10T12:00:00Z",
        "window_seconds": 60,
        "resolution": 9,
        "part": 1,
        "parts": 1,
        "items": [
            {"cell": CELL, "kind": "demand", "metric": "counter", "subtype": "ride_requested", "count": 3},
            {"cell": OTHER, "kind": "supply", "metric": "gauge", "subtype": "driver_available", "count": 5},
        ],
    }
    data.update(changes)
    return data


def check(data, now=NOW):
    return validate_batch(data, producer="diddigo", now=now, codec=codec)


def test_a_good_batch_is_accepted_with_the_res_8_parent():
    result = check(batch())

    assert result.producer == "diddigo" and result.dropped == 0
    assert result.window_start == datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    assert [(i.kind, i.count) for i in result.items] == [("demand", 3), ("supply", 5)]
    assert result.items[0].cell8 == h3.cell_to_parent(CELL, 8)


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"resolution": 8}, "resolution"),
        ({"resolution": "9"}, "resolution"),
        ({"window_seconds": 5}, "between 10 and 3600"),
        ({"window_seconds": "60"}, "integer"),
        ({"window_start": "2026-12-10T12:00:07Z"}, "aligned"),
        ({"window_start": "2026-12-10T12:00:00"}, "time zone"),
        ({"window_start": "yesterday"}, "valid date"),
        ({"window_start": None}, "ISO"),
        ({"window_start": "2026-12-10T12:10:00Z"}, "future"),
        ({"window_start": "2026-12-10T10:00:00Z"}, "old"),
        ({"part": 2, "parts": 1}, "part"),
        ({"items": "x"}, "list"),
        ({"items": [{}] * 2001}, "2000"),
    ],
)
def test_a_bad_batch_is_rejected(changes, reason):
    with pytest.raises(BatchRejected) as error:
        check(batch(**changes))
    assert reason in error.value.reason


def test_the_batch_must_be_an_object():
    with pytest.raises(BatchRejected):
        check([])


def test_the_window_edges_are_accepted():
    check(batch(window_start="2026-12-10T12:05:00Z"), now=NOW)  # exactly 5 minutes ahead is still allowed
    check(batch(window_start="2026-12-10T11:00:00Z"), now=NOW + timedelta(seconds=-30))


@pytest.mark.parametrize(
    "item",
    [
        {"cell": "zzz", "kind": "demand", "metric": "counter", "subtype": "x", "count": 1},
        {"cell": h3.latlng_to_cell(5.3, -4.0, 8), "kind": "demand", "metric": "counter", "subtype": "x", "count": 1},
        {"cell": CELL, "kind": "demand", "metric": "gauge", "subtype": "x", "count": 1},
        {"cell": CELL, "kind": "supply", "metric": "counter", "subtype": "x", "count": 1},
        {"cell": CELL, "kind": "other", "metric": "counter", "subtype": "x", "count": 1},
        {"cell": CELL, "kind": "demand", "metric": "counter", "subtype": "", "count": 1},
        {"cell": CELL, "kind": "demand", "metric": "counter", "subtype": "x" * 41, "count": 1},
        {"cell": CELL, "kind": "demand", "metric": "counter", "subtype": "x", "count": -1},
        {"cell": CELL, "kind": "demand", "metric": "counter", "subtype": "x", "count": 0},
        {"cell": CELL, "kind": "demand", "metric": "counter", "subtype": "x", "count": 1.5},
        {"cell": CELL, "kind": "demand", "metric": "counter", "subtype": "x", "count": True},
        {"cell": CELL, "kind": "demand", "metric": "counter", "subtype": "x", "count": 2_000_000},
        {"cell": CELL, "kind": "demand", "metric": "counter", "subtype": "x"},
        "not an object",
    ],
)
def test_a_bad_item_is_dropped_and_counted_not_the_batch(item):
    good = batch()["items"][0]

    result = check(batch(items=[good, item]))

    assert len(result.items) == 1 and result.dropped == 1


def test_supply_zero_is_kept_because_zero_cars_is_information():
    zero = {"cell": CELL, "kind": "supply", "metric": "gauge", "subtype": "driver_available", "count": 0}

    assert check(batch(items=[zero])).items[0].count == 0


def test_an_empty_batch_is_accepted():
    assert check(batch(items=[])).items == []
