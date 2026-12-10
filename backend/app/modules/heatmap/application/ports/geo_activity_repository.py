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
