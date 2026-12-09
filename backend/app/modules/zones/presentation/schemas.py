from datetime import datetime

from pydantic import BaseModel, Field


class ZoneCreateSchema(BaseModel):
    slug: str = Field(..., max_length=63)
    name: str = Field(..., max_length=120)
    type: str = Field(..., max_length=30, description="service_area | no_go | region")
    services: list[str] = Field(default_factory=lambda: ["all"], description="diddigo, diddisend, diddifood or all")
    geometry: dict = Field(..., description="GeoJSON Polygon or MultiPolygon, positions as [lng, lat]")
    active: bool = True


class ZonePatchSchema(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    type: str | None = Field(default=None, max_length=30)
    services: list[str] | None = None
    geometry: dict | None = None
    active: bool | None = None
    note: str | None = Field(default=None, max_length=500)


class ZoneReadSchema(BaseModel):
    id: int
    slug: str
    name: str
    type: str
    services: list[str]
    active: bool
    version: int
    cell_count: int = 0
    created_by: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    geometry: dict | None = None


class ZoneSummarySchema(BaseModel):
    id: int
    slug: str
    name: str
    type: str
    services: list[str]
    version: int


class LookupPointSchema(BaseModel):
    lat: float
    lng: float


class ZoneLookupRequestSchema(BaseModel):
    points: list[LookupPointSchema] = Field(..., min_length=1, max_length=100)
    service: str | None = Field(default=None, max_length=20)
    types: list[str] | None = None


class ZoneLookupItemSchema(BaseModel):
    lat: float
    lng: float
    zones: list[ZoneSummarySchema]


class ZoneLookupResponseSchema(BaseModel):
    results: list[ZoneLookupItemSchema]
