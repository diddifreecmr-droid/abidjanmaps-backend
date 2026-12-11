from abc import ABC, abstractmethod
from dataclasses import dataclass

from app.modules.routing.domain.entities.coordinate import Coordinate


@dataclass(frozen=True)
class TrafficEstimate:
    """Duration of a trip with traffic taken into account, in seconds."""

    duration_s: int
    # Same route, same call, without traffic (Google staticDuration). None when not given.
    free_flow_duration_s: int | None = None


class TrafficEstimator(ABC):
    @abstractmethod
    async def estimate(self, start: Coordinate, end: Coordinate, profile: str) -> TrafficEstimate | None:
        """Return the traffic-aware duration, or None when it cannot be given.

        Async on purpose (standard section 9.17): adapters call the network."""
        raise NotImplementedError
