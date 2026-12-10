from datetime import datetime

from pydantic import BaseModel


class HeatmapCellSchema(BaseModel):
    cell: str
    demand: int
    supply: float | None = None
    bucket_start: datetime | None = None


class HeatmapResponseSchema(BaseModel):
    status: str = "ok"
    resolution: int
    kind: str | None
    service: str | None
    start: datetime
    end: datetime
    bucket: str | None
    as_of: datetime | None
    truncated: bool
    count: int
    cells: list[HeatmapCellSchema]
