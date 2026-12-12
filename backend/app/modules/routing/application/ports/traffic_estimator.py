from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime

from app.modules.routing.domain.entities.coordinate import Coordinate


@dataclass(frozen=True)
class TrafficEstimate:
    """Duration of a trip with traffic taken into account, in seconds."""

    duration_s: int
    # Same route, same call, without traffic (Google staticDuration). None when not given.
    free_flow_duration_s: int | None = None
    # Where the number comes from and WHEN it was measured: the time of the call to the
    # provider (UTC), kept inside the cached value, so a cache read does not renew it.
    source: str | None = None
    measured_at: datetime | None = None


@dataclass(frozen=True)
class TrafficUnavailable:
    """The provider could not give a time. `reason` is a short, safe word (no detail, no key)."""

    reason: str


class TrafficEstimator(ABC):
    @abstractmethod
    async def estimate(
        self, start: Coordinate, end: Coordinate, profile: str
    ) -> TrafficEstimate | TrafficUnavailable | None:
        """Return the traffic-aware duration, TrafficUnavailable(reason) or None when it cannot be given.

        Async on purpose (standard section 9.17): adapters call the network."""
        raise NotImplementedError
