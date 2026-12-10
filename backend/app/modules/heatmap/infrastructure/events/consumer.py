"""Consumer of one producer's geo activity stream (standard 5.8, 9.15; adapted from the skeleton).

Reads one stream entry, dedupes on `event_id` through the inbox, stores the batch and the
inbox row in ONE transaction. Unknown event types are acknowledged and ignored.
Outcomes: processed, duplicate, ignored (acknowledge), invalid, rejected (dead-letter now:
retrying a bad contract is useless).
"""

import json
import logging
from collections.abc import Callable, Mapping
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.observability.async_context import processing_context
from app.modules.heatmap.application.ports.cell_codec import CellCodec
from app.modules.heatmap.application.use_cases.ingest_batch import IngestBatch
from app.modules.heatmap.domain.entities.batch import EVENT_TYPE, SCHEMA_VERSION, BatchRejected
from app.modules.heatmap.domain.entities.envelope import EventEnvelope
from app.modules.heatmap.infrastructure.persistence.models import InboxEventORM
from app.modules.heatmap.infrastructure.persistence.repository import (
    SQLAlchemyGeoActivityRepository,
)

logger = logging.getLogger("abidjanmaps.geo_activity")

Outcome = Literal["processed", "duplicate", "ignored", "invalid", "rejected"]


class GeoActivityConsumer:
    def __init__(
        self,
        *,
        producer: str,
        group: str,
        session_factory: Callable[[], AsyncSession],
        codec: CellCodec,
    ) -> None:
        self.producer = producer
        self.group = group
        self._session_factory = session_factory
        self._codec = codec

    async def handle_entry(self, fields: Mapping[str, str], *, attempt: int = 1) -> tuple[Outcome, str]:
        """Process one entry. Returns (outcome, reason). An exception means: retry later."""
        try:
            raw = json.loads(fields["payload"])
            envelope = EventEnvelope.from_dict(raw)
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning(
                "geo_activity.batch_rejected producer=%s reason=bad_envelope detail=%s",
                self.producer,
                type(exc).__name__,
            )
            return "invalid", "bad_envelope"
        carrier = {key: raw[key] for key in ("request_id", "traceparent") if key in raw}
        with processing_context(carrier, attempt=attempt):
            if envelope.event_type != EVENT_TYPE:
                return "ignored", "unknown_event_type"
            if envelope.schema_version != SCHEMA_VERSION:
                logger.warning(
                    "geo_activity.batch_rejected producer=%s reason=schema_version version=%s",
                    self.producer,
                    envelope.schema_version,
                )
                return "rejected", "unsupported_schema_version"
            if envelope.producer != self.producer:
                logger.warning(
                    "geo_activity.batch_rejected producer=%s reason=producer_mismatch claimed=%s",
                    self.producer,
                    envelope.producer,
                )
                return "rejected", "producer_mismatch"
            async with self._session_factory() as session:
                known = await session.scalar(
                    select(InboxEventORM.id).where(
                        InboxEventORM.consumer == self.group,
                        InboxEventORM.event_id == envelope.event_id,
                    )
                )
                if known is not None:
                    logger.info(
                        "geo_activity.batch_duplicate producer=%s event_id=%s",
                        self.producer,
                        envelope.event_id,
                    )
                    return "duplicate", "already_processed"
                use_case = IngestBatch(
                    SQLAlchemyGeoActivityRepository(session), self._codec, producer=self.producer
                )
                try:
                    counts = await use_case.execute(envelope.data)
                except BatchRejected as exc:
                    logger.warning(
                        "geo_activity.batch_rejected producer=%s event_id=%s reason=%s",
                        self.producer,
                        envelope.event_id,
                        exc.reason,
                    )
                    return "rejected", exc.reason
                session.add(InboxEventORM(consumer=self.group, event_id=envelope.event_id))
                await session.commit()
            if counts["dropped"]:
                logger.warning(
                    "geo_activity.item_dropped producer=%s event_id=%s dropped=%d",
                    self.producer,
                    envelope.event_id,
                    counts["dropped"],
                )
            logger.info(
                "geo_activity.batch_consumed producer=%s event_id=%s items=%d created=%d "
                "already_stored=%d dropped=%d",
                self.producer,
                envelope.event_id,
                counts["items"],
                counts["created"],
                counts["already_stored"],
                counts["dropped"],
            )
            return "processed", "ok"
