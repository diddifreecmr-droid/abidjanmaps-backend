from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from app.modules.heatmap.application.ports.cell_codec import CellCodec
from app.modules.heatmap.application.ports.geo_activity_repository import GeoActivityRepository
from app.modules.heatmap.domain.entities.batch import BatchRejected, validate_batch


class IngestBatch:
    """Validate one batch and store its items (inside the caller's transaction)."""

    def __init__(
        self,
        repository: GeoActivityRepository,
        codec: CellCodec,
        *,
        producer: str,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.repository = repository
        self.codec = codec
        self.producer = producer
        self.clock = clock

    async def execute(self, data: Any) -> dict[str, int]:
        """Raises BatchRejected for a bad batch. Returns counts for the log line."""
        batch = validate_batch(data, producer=self.producer, now=self.clock(), codec=self.codec)
        created = await self.repository.add_batch(batch)
        return {
            "items": len(batch.items),
            "dropped": batch.dropped,
            "created": created,
            "already_stored": len(batch.items) - created,
        }


__all__ = ["BatchRejected", "IngestBatch"]
