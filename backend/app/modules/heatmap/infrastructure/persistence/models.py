from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Index, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.infrastructure.persistence.base import Base


class GeoActivityRawORM(Base):
    """One count per producer, subtype, H3 res-9 cell and window. Kept 14 days."""

    __tablename__ = "geo_activity_raw"
    __table_args__ = (
        UniqueConstraint(
            "producer", "subtype", "cell", "window_start", name="uq_geo_activity_raw_cell_window"
        ),
        Index("ix_geo_activity_raw_window", "window_start"),
        Index("ix_geo_activity_raw_cell8_window", "cell8", "window_start"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    producer: Mapped[str] = mapped_column(String(20), nullable=False)
    subtype: Mapped[str] = mapped_column(String(40), nullable=False)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)  # demand | supply
    metric: Mapped[str] = mapped_column(String(10), nullable=False)  # counter | gauge
    cell: Mapped[str] = mapped_column(String(16), nullable=False)  # H3 res 9
    cell8: Mapped[str] = mapped_column(String(16), nullable=False)  # its res-8 parent
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    window_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    count: Mapped[int] = mapped_column(Integer, nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class GeoActivityHourlyORM(Base):
    """Roll-up by res-8 cell and hour. Kept 1 year. supply value = total / samples."""

    __tablename__ = "geo_activity_hourly"
    __table_args__ = (
        UniqueConstraint(
            "producer", "subtype", "kind", "cell", "hour_start", name="uq_geo_activity_hourly"
        ),
        Index("ix_geo_activity_hourly_hour", "hour_start"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    producer: Mapped[str] = mapped_column(String(20), nullable=False)
    subtype: Mapped[str] = mapped_column(String(40), nullable=False)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    cell: Mapped[str] = mapped_column(String(16), nullable=False)  # H3 res 8
    hour_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    total: Mapped[int] = mapped_column(BigInteger, nullable=False)
    samples: Mapped[int] = mapped_column(Integer, nullable=False)
    peak: Mapped[int] = mapped_column(Integer, nullable=False)


class InboxEventORM(Base):
    """Event ids already processed (standard 3.7, 5.8): unique (consumer, event_id)."""

    __tablename__ = "inbox_events"
    __table_args__ = (UniqueConstraint("consumer", "event_id", name="uq_inbox_consumer_event"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    consumer: Mapped[str] = mapped_column(String(128), nullable=False)
    event_id: Mapped[str] = mapped_column(String(64), nullable=False)
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
