from abc import ABC, abstractmethod


class AddressRepository(ABC):
    @abstractmethod
    async def nearby(
        self, *, lat: float, lng: float, radius_m: float, limit: int
    ) -> list[tuple[object, float]]:
        """Addresses within radius_m metres of the point, nearest first, with the distance in metres.

        Rejected addresses are left out.
        """
        raise NotImplementedError
