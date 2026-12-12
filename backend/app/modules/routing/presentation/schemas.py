from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.shared.domain.vehicle import normalize_vehicle_profile


class CoordinateSchema(BaseModel):
    lat: float = Field(..., ge=-90, le=90)
    lng: float = Field(..., ge=-180, le=180)


class RouteRequestSchema(BaseModel):
    start: CoordinateSchema
    end: CoordinateSchema
    profile: str = Field(default="car")
    vehicle_width_m: float | None = Field(default=None, gt=0, le=5)
    vehicle_weight_t: float | None = Field(default=None, gt=0, le=100)
    traffic: bool = False
    traffic_provider: str | None = Field(default=None, max_length=32)
    routing_provider: str | None = Field(default=None, max_length=32)

    @field_validator("profile")
    @classmethod
    def normalize_profile(cls, value: str) -> str:
        return normalize_vehicle_profile(value)


class RouteGeometrySchema(BaseModel):
    type: str
    coordinates: list[list[float]]


class RouteSchema(BaseModel):
    geometry: RouteGeometrySchema
    distance_m: int
    duration_s: int


class PriceSchema(BaseModel):
    amount: int
    currency: str = "XOF"


class RouteResponseSchema(BaseModel):
    status: str
    route: RouteSchema
    price: PriceSchema
    traffic_duration_s: int | None = None
    # Google time without traffic, same route as traffic_duration_s (not the OSRM duration)
    traffic_free_flow_duration_s: int | None = None
    # Who gave the traffic time ("google") and when the provider was called (UTC). Inside the
    # 300 s cache this stays the time of the original call. Null unless traffic_status is "ok".
    traffic_source: str | None = None
    traffic_measured_at: datetime | None = None
    # traffic_duration_s / traffic_free_flow_duration_s (Google vs Google), 2 decimals;
    # null unless traffic_status is "ok" and the free-flow time is known
    traffic_delay_ratio: float | None = None
    # toll on the route (OSRM geometry only): null = unknown, not "no toll". Not added to price.
    toll_present: bool | None = None
    toll_amount_xof: int | None = None
    # Why the traffic time is missing when traffic_status is "unavailable" (quota, timeout,
    # auth, server_error, network_error, bad_request, invalid_response, unsupported_profile).
    # Null when the status is ok or not_requested, or when the cause is not known.
    traffic_reason: str | None = None
    traffic_status: Literal["not_requested", "ok", "unavailable"] = "not_requested"
    provider: str = "osrm"


class RouteProposalSchema(BaseModel):
    route: RouteSchema
    price: PriceSchema
    score: float
    rank: int
    score_breakdown: dict
    enrichment: dict | None = None


class RouteProposalResponseSchema(BaseModel):
    status: str
    proposals: list[RouteProposalSchema]
    provider: str = "osrm"
    enrichment_status: Literal["applied", "skipped"] = "applied"


class RouteProposalDetailResponseSchema(RouteProposalResponseSchema):
    pass
