from datetime import datetime

from pydantic import BaseModel, Field, model_validator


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


class BaselineSchema(BaseModel):
    demand_per_hour: float
    supply: float | None
    weeks: int


class ZonePressureSchema(BaseModel):
    zone_id: int
    slug: str
    name: str
    window_minutes: int
    demand: int
    supply: int
    ratio: float | None
    supply_zero: bool
    ratio_smoothed: float | None
    baseline: BaselineSchema | None
    vs_baseline: float | None
    samples: int
    confidence: str
    as_of: datetime | None
    stale: bool


class PressurePointSchema(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)


class PressureLookupRequestSchema(BaseModel):
    zone_ids: list[int] | None = Field(default=None, max_length=100)
    points: list[PressurePointSchema] | None = Field(default=None, max_length=100)
    service: str | None = Field(default=None, max_length=20)
    window_minutes: int = Field(default=5, ge=1, le=60)

    @model_validator(mode="after")
    def _one_kind_of_input(self):
        if bool(self.zone_ids) == bool(self.points):
            raise ValueError("give zone_ids or points (one of them, not empty)")
        return self


class PressureLookupItemSchema(BaseModel):
    zone_id: int | None = None
    lat: float | None = None
    lng: float | None = None
    found: bool
    zones: list[ZonePressureSchema]


class PressureLookupResponseSchema(BaseModel):
    status: str = "ok"
    results: list[PressureLookupItemSchema]
