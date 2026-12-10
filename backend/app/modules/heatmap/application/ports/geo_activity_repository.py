from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime

from app.modules.heatmap.domain.entities.batch import ValidBatch


@dataclass(frozen=True)
class HeatmapQuery:
    producers: list[str]
    kind: str | None  # demand | supply | None for both
    resolution: int  # 7, 8 or 9
    start: datetime
    end: datetime
    bucket: str | None  # 1m | 5m | 1h | None (whole range)
    zone_id: int | None
    use_hourly: bool  # read the hourly roll-up (old ranges) instead of the raw rows


@dataclass(frozen=True)
class HeatmapRow:
    bucket_start: datetime | None
    cell: str
    demand: int
    supply: float | None


@dataclass(frozen=True)
class ZoneWindowTotal:
    """Total of one kind for one zone in one window (all cells of the zone, all subtypes)."""

    zone_id: int
    window_start: datetime
    kind: str
    total: int


@dataclass(frozen=True)
class HourlyTotal:
    cell: str  # res 8
    hour_start: datetime
    kind: str
    subtype: str
    total: int
    samples: int


class GeoActivityRepository(ABC):
    @abstractmethod
    async def add_batch(self, batch: ValidBatch) -> int:
        """Store the items. A row already stored (same producer, subtype, cell, window) is kept as is.

        Returns the number of rows really created.
        """
        raise NotImplementedError

    @abstractmethod
    async def aggregate(self, query: HeatmapQuery, *, max_rows: int) -> list[HeatmapRow]:
        raise NotImplementedError

    @abstractmethod
    async def last_window(self, producers: list[str]) -> datetime | None:
        """Most recent window stored (for `as_of`)."""
        raise NotImplementedError

    @abstractmethod
    async def zone_window_totals(
        self, zone_ids: list[int], producers: list[str], start: datetime, end: datetime
    ) -> list[ZoneWindowTotal]:
        raise NotImplementedError

    @abstractmethod
    async def zone_cells(self, zone_ids: list[int]) -> dict[int, list[str]]:
        """Res-9 cells of each zone."""
        raise NotImplementedError

    @abstractmethod
    async def hourly_totals(
        self, cells: list[str], hours: list[datetime], producers: list[str]
    ) -> list[HourlyTotal]:
        raise NotImplementedError

    @abstractmethod
    async def last_window_end(self, producers: list[str]) -> datetime | None:
        """End (start + length) of the newest window stored."""
        raise NotImplementedError

    @abstractmethod
    async def last_rolled_hour(self) -> datetime | None:
        """Newest hour already in the hourly roll-up."""
        raise NotImplementedError

    @abstractmethod
    async def rollup_hours(self, start: datetime, end: datetime) -> int:
        raise NotImplementedError

    @abstractmethod
    async def purge(
        self, *, raw_before: datetime, hourly_before: datetime, inbox_before: datetime
    ) -> dict[str, int]:
        raise NotImplementedError
