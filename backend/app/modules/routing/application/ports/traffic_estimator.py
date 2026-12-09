from abc import ABC, abstractmethod
from dataclasses import dataclass

from app.modules.routing.domain.entities.coordinate import Coordinate


@dataclass(frozen=True)
class TrafficEstimate:
    """Duration of a trip with traffic taken into account, in seconds."""

    duration_s: int


class TrafficEstimator(ABC):
    @abstractmethod
    def estimate(self, start: Coordinate, end: Coordinate, profile: str) -> TrafficEstimate | None:
        """Return the traffic-aware duration, or None when it cannot be given."""
        raise NotImplementedError
