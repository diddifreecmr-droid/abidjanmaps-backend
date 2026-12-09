from abc import ABC, abstractmethod

from app.modules.routing.domain.entities.coordinate import Coordinate
from app.modules.routing.domain.entities.route import Route


class RoutingEngine(ABC):
    """Async on purpose (standard section 9.17): adapters call the network."""

    @abstractmethod
    async def calculate_route(
        self,
        start: Coordinate,
        end: Coordinate,
        profile: str,
    ) -> Route:
        raise NotImplementedError

    @abstractmethod
    async def calculate_routes(
        self,
        start: Coordinate,
        end: Coordinate,
        profile: str,
        max_alternatives: int = 3,
    ) -> list[Route]:
        raise NotImplementedError
