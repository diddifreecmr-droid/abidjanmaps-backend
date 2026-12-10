"""A batch of geo activity counts sent by DiddiGo, DiddiSend or DiddiFood (ticket 368).

Contract `geo.activity.batch_reported` v1. Pure: the checks that need H3 go through CellCodec.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from app.modules.heatmap.application.ports.cell_codec import CellCodec

EVENT_TYPE = "geo.activity.batch_reported"
SCHEMA_VERSION = 1
RESOLUTION = 9
MAX_ITEMS_PER_BATCH = 2000
MAX_COUNT = 1_000_000
MAX_FUTURE = timedelta(minutes=5)
MAX_AGE = timedelta(hours=1)
KINDS = {"demand": "counter", "supply": "gauge"}  # kind -> the only metric allowed for it


class BatchRejected(ValueError):
    """The whole batch is unusable (bad schema, wrong resolution, window out of range...)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class ActivityItem:
    cell: str
    cell8: str
    kind: str
    metric: str
    subtype: str
    count: int


@dataclass(frozen=True)
class ValidBatch:
    producer: str
    window_start: datetime
    window_seconds: int
    items: list[ActivityItem]
    dropped: int


def _parse_window_start(value: Any) -> datetime:
    if not isinstance(value, str):
        raise BatchRejected("window_start must be an ISO 8601 UTC string")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise BatchRejected("window_start is not a valid date") from exc
    if parsed.tzinfo is None:
        raise BatchRejected("window_start must carry a time zone (UTC)")
    return parsed.astimezone(UTC)


def validate_batch(
    data: Any, *, producer: str, now: datetime, codec: CellCodec
) -> ValidBatch:
    """Check one batch. A bad batch raises BatchRejected; a bad item is only dropped and counted."""
    if not isinstance(data, dict):
        raise BatchRejected("data must be an object")
    if data.get("resolution") != RESOLUTION:
        raise BatchRejected(f"resolution must be {RESOLUTION}")
    window_seconds = data.get("window_seconds")
    if not isinstance(window_seconds, int) or isinstance(window_seconds, bool):
        raise BatchRejected("window_seconds must be an integer")
    if not 10 <= window_seconds <= 3600:
        raise BatchRejected("window_seconds must be between 10 and 3600")
    window_start = _parse_window_start(data.get("window_start"))
    if int(window_start.timestamp()) % window_seconds != 0:
        raise BatchRejected("window_start is not aligned on window_seconds")
    if window_start > now + MAX_FUTURE:
        raise BatchRejected("window_start is more than 5 minutes in the future")
    if window_start < now - MAX_AGE:
        raise BatchRejected("window_start is more than 1 hour old")
    part, parts = data.get("part", 1), data.get("parts", 1)
    if not (isinstance(part, int) and isinstance(parts, int) and 1 <= part <= parts):
        raise BatchRejected("part and parts must be integers with 1 <= part <= parts")
    raw_items = data.get("items")
    if not isinstance(raw_items, list):
        raise BatchRejected("items must be a list")
    if len(raw_items) > MAX_ITEMS_PER_BATCH:
        raise BatchRejected(f"more than {MAX_ITEMS_PER_BATCH} items in one batch")

    items: list[ActivityItem] = []
    dropped = 0
    for raw in raw_items:
        item = _item(raw, codec)
        if item is None:
            dropped += 1
        else:
            items.append(item)
    return ValidBatch(producer, window_start, window_seconds, items, dropped)


def _item(raw: Any, codec: CellCodec) -> ActivityItem | None:
    if not isinstance(raw, dict):
        return None
    cell, kind, metric = raw.get("cell"), raw.get("kind"), raw.get("metric")
    subtype, count = raw.get("subtype"), raw.get("count")
    if not isinstance(cell, str) or not codec.is_valid(cell, RESOLUTION):
        return None
    if KINDS.get(kind) != metric:
        return None
    if not isinstance(subtype, str) or not 0 < len(subtype) <= 40:
        return None
    if not isinstance(count, int) or isinstance(count, bool) or not 0 <= count <= MAX_COUNT:
        return None
    if kind == "demand" and count == 0:
        return None  # cells with 0 demand are left out by contract
    return ActivityItem(
        cell=cell, cell8=codec.parent(cell, 8), kind=kind, metric=metric, subtype=subtype, count=count
    )
