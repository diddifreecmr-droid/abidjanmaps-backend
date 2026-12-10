from abc import ABC, abstractmethod


class CellCodec(ABC):
    """H3 operations the heatmap needs (kept behind a port: the domain stays pure)."""

    @abstractmethod
    def is_valid(self, cell: str, resolution: int) -> bool:
        raise NotImplementedError

    @abstractmethod
    def parent(self, cell: str, resolution: int) -> str:
        raise NotImplementedError

    @abstractmethod
    def center(self, cell: str) -> tuple[float, float]:
        """(lat, lng) of the cell centre."""
        raise NotImplementedError
