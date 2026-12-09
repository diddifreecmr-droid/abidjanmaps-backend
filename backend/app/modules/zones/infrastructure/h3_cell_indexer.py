import h3

from app.modules.zones.application.ports.cell_indexer import (
    CELL_RESOLUTION,
    MAX_CELLS_PER_ZONE,
    CellIndexer,
)
from app.modules.zones.domain.entities.zone import InvalidZoneError


class H3CellIndexer(CellIndexer):
    def cells_for_geometry(self, geometry: dict) -> list[str]:
        cells = set(h3.geo_to_cells(geometry, CELL_RESOLUTION))
        if not cells:
            # A zone smaller than one cell has no cell centre inside it: keep the cell of
            # its first vertex so that it is never empty.
            lng, lat = geometry["coordinates"][0][0][0]
            cells = {h3.latlng_to_cell(lat, lng, CELL_RESOLUTION)}
        if len(cells) > MAX_CELLS_PER_ZONE:
            raise InvalidZoneError(
                f"zone covers {len(cells)} cells at resolution {CELL_RESOLUTION} "
                f"(max {MAX_CELLS_PER_ZONE}); it is probably too large",
                "geometry",
            )
        return sorted(cells)
