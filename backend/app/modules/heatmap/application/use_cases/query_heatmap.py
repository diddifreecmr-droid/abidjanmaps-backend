from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.modules.heatmap.application.ports.cell_codec import CellCodec
from app.modules.heatmap.application.ports.geo_activity_repository import (
    GeoActivityRepository,
    HeatmapQuery,
)

PRODUCERS = ("diddigo", "diddisend", "diddifood")
SERVICES = {"go": "diddigo", "send": "diddisend", "food": "diddifood", **{p: p for p in PRODUCERS}}
RESOLUTIONS = (7, 8, 9)
BUCKETS = ("1m", "5m", "1h")
RAW_RETENTION = timedelta(days=14)
MAX_RANGE = timedelta(days=31)
DEFAULT_RANGE = timedelta(minutes=5)
MAX_RESULT_CELLS = 5000
MAX_SQL_ROWS = 200_000


class HeatmapQueryError(ValueError):
    def __init__(self, message: str, field: str) -> None:
        super().__init__(message)
        self.field = field


@dataclass(frozen=True)
class HeatmapItem:
    cell: str
    demand: int
    supply: float | None
    bucket_start: datetime | None


@dataclass(frozen=True)
class HeatmapResult:
    items: list[HeatmapItem]
    as_of: datetime | None
    truncated: bool


class QueryHeatmap:
    def __init__(self, repository: GeoActivityRepository, codec: CellCodec) -> None:
        self.repository = repository
        self.codec = codec

    async def execute(
        self,
        *,
        service: str | None = None,
        kind: str | None = None,
        resolution: int = 9,
        start: datetime | None = None,
        end: datetime | None = None,
        bucket: str | None = None,
        zone_id: int | None = None,
        bbox: tuple[float, float, float, float] | None = None,
        limit: int = MAX_RESULT_CELLS,
        now: datetime | None = None,
    ) -> HeatmapResult:
        now = now or datetime.now(UTC)
        producers = self._producers(service)
        if kind not in (None, "demand", "supply"):
            raise HeatmapQueryError("kind must be demand or supply", "kind")
        if resolution not in RESOLUTIONS:
            raise HeatmapQueryError("resolution must be 7, 8 or 9", "resolution")
        if bucket is not None and bucket not in BUCKETS:
            raise HeatmapQueryError("bucket must be 1m, 5m or 1h", "bucket")
        end = end or now
        start = start or end - DEFAULT_RANGE
        if start >= end:
            raise HeatmapQueryError("from must be before to", "from")
        if end - start > MAX_RANGE:
            raise HeatmapQueryError("the range is limited to 31 days", "from")
        if bbox is not None:
            min_lng, min_lat, max_lng, max_lat = bbox
            if not (min_lng < max_lng and min_lat < max_lat):
                raise HeatmapQueryError("bbox must be min_lng,min_lat,max_lng,max_lat", "bbox")
        limit = max(1, min(limit, MAX_RESULT_CELLS))

        use_hourly = start < now - RAW_RETENTION
        if use_hourly:
            if resolution == 9:
                raise HeatmapQueryError(
                    "data older than 14 days only exists at resolution 7 or 8", "resolution"
                )
            if zone_id is not None:
                raise HeatmapQueryError("zone_id needs data from the last 14 days", "zone_id")
            if bucket in ("1m", "5m"):
                raise HeatmapQueryError("data older than 14 days only has bucket 1h", "bucket")
            bucket = "1h"

        rows = await self.repository.aggregate(
            HeatmapQuery(
                producers=producers,
                kind=kind,
                resolution=resolution,
                start=start,
                end=end,
                bucket=bucket,
                zone_id=zone_id,
                use_hourly=use_hourly,
            ),
            max_rows=MAX_SQL_ROWS,
        )
        merged: dict[tuple[datetime | None, str], list] = {}
        for row in rows:
            cell = self.codec.parent(row.cell, 7) if resolution == 7 else row.cell
            slot = merged.setdefault((row.bucket_start, cell), [0, None])
            slot[0] += row.demand
            if row.supply is not None:
                slot[1] = (slot[1] or 0.0) + row.supply
        items = [
            HeatmapItem(
                cell=cell,
                demand=demand,
                supply=None if supply is None else round(supply, 1),
                bucket_start=bucket_start,
            )
            for (bucket_start, cell), (demand, supply) in merged.items()
        ]
        if bbox is not None:
            items = [item for item in items if self._inside(item.cell, bbox)]
        items.sort(key=lambda item: (-item.demand, -(item.supply or 0), item.cell))
        truncated = len(items) > limit or len(rows) >= MAX_SQL_ROWS
        as_of = await self.repository.last_window(producers)
        return HeatmapResult(items=items[:limit], as_of=as_of, truncated=truncated)

    def _inside(self, cell: str, bbox: tuple[float, float, float, float]) -> bool:
        lat, lng = self.codec.center(cell)
        return bbox[0] <= lng <= bbox[2] and bbox[1] <= lat <= bbox[3]

    @staticmethod
    def _producers(service: str | None) -> list[str]:
        if service is None:
            return list(PRODUCERS)
        if service not in SERVICES:
            raise HeatmapQueryError("service must be go, send, food (or diddigo, ...)", "service")
        return [SERVICES[service]]
