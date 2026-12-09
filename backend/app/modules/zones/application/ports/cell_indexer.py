from abc import ABC, abstractmethod

# Resolution agreed for the whole product (heatmaps, producers): H3 resolution 9.
CELL_RESOLUTION = 9
MAX_CELLS_PER_ZONE = 100_000


class CellIndexer(ABC):
    @abstractmethod
    def cells_for_geometry(self, geometry: dict) -> list[str]:
        """H3 cells (resolution 9) covering a MultiPolygon. Never empty for a valid zone."""
