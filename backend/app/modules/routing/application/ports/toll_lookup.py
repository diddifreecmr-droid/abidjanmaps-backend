from abc import ABC, abstractmethod


class TollLookup(ABC):
    @abstractmethod
    async def is_toll_on_route(self, route_geometry: dict) -> bool:
        """True when a validated toll road or toll report lies on the route."""
        raise NotImplementedError
