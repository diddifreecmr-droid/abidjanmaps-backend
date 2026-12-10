import h3

from app.modules.heatmap.application.ports.cell_codec import CellCodec


class H3CellCodec(CellCodec):
    def is_valid(self, cell: str, resolution: int) -> bool:
        try:
            return h3.is_valid_cell(cell) and h3.get_resolution(cell) == resolution
        except (ValueError, TypeError):
            return False

    def parent(self, cell: str, resolution: int) -> str:
        return h3.cell_to_parent(cell, resolution)

    def center(self, cell: str) -> tuple[float, float]:
        return h3.cell_to_latlng(cell)
