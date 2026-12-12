from dataclasses import dataclass
from datetime import datetime

from app.modules.routing.application.dto import RouteRequestDTO
from app.modules.routing.application.ports.traffic_estimator import TrafficEstimator, TrafficUnavailable
from app.modules.routing.domain.entities.coordinate import Coordinate


@dataclass(frozen=True)
class TrafficResult:
    duration_s: int | None
    status: str  # "ok" | "unavailable" | "not_requested"
    free_flow_duration_s: int | None = None
    source: str | None = None
    measured_at: datetime | None = None
    # Short word when status is "unavailable": quota, timeout, auth, ... (null if unknown)
    reason: str | None = None


NOT_REQUESTED = TrafficResult(duration_s=None, status="not_requested")


class EstimateTraffic:
    """Ask the traffic estimator. A failure never fails the quote: it is reported as unavailable."""

    def __init__(self, traffic_estimator: TrafficEstimator | None) -> None:
        self.traffic_estimator = traffic_estimator

    async def execute(self, request: RouteRequestDTO) -> TrafficResult:
        if self.traffic_estimator is None:
            return TrafficResult(duration_s=None, status="unavailable")
        start = Coordinate(lat=request.start_lat, lng=request.start_lng)
        end = Coordinate(lat=request.end_lat, lng=request.end_lng)
        try:
            estimate = await self.traffic_estimator.estimate(start, end, request.profile)
        except Exception:  # an estimator must never break the quote
            return TrafficResult(duration_s=None, status="unavailable")
        if isinstance(estimate, TrafficUnavailable):
            return TrafficResult(duration_s=None, status="unavailable", reason=estimate.reason)
        if estimate is None:
            return TrafficResult(duration_s=None, status="unavailable")
        return TrafficResult(
            duration_s=estimate.duration_s,
            status="ok",
            free_flow_duration_s=estimate.free_flow_duration_s,
            source=estimate.source,
            measured_at=estimate.measured_at,
        )
