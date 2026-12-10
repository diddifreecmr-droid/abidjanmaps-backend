"""geo activity: raw counts, hourly roll-up and the inbox (heatmap, ticket 368)

Revision ID: 20261210_0016
Revises: 20261210_0015
Create Date: 2026-12-10
"""

import sqlalchemy as sa
from alembic import op


revision = "20261210_0016"
down_revision = "20261210_0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "geo_activity_raw",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("producer", sa.String(20), nullable=False),
        sa.Column("subtype", sa.String(40), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("metric", sa.String(10), nullable=False),
        sa.Column("cell", sa.String(16), nullable=False),
        sa.Column("cell8", sa.String(16), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_seconds", sa.Integer(), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint(
            "producer", "subtype", "cell", "window_start", name="uq_geo_activity_raw_cell_window"
        ),
    )
    op.create_index("ix_geo_activity_raw_window", "geo_activity_raw", ["window_start"])
    op.create_index("ix_geo_activity_raw_cell8_window", "geo_activity_raw", ["cell8", "window_start"])

    op.create_table(
        "geo_activity_hourly",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("producer", sa.String(20), nullable=False),
        sa.Column("subtype", sa.String(40), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("cell", sa.String(16), nullable=False),
        sa.Column("hour_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("total", sa.BigInteger(), nullable=False),
        sa.Column("samples", sa.Integer(), nullable=False),
        sa.Column("peak", sa.Integer(), nullable=False),
        sa.UniqueConstraint(
            "producer", "subtype", "kind", "cell", "hour_start", name="uq_geo_activity_hourly"
        ),
    )
    op.create_index("ix_geo_activity_hourly_hour", "geo_activity_hourly", ["hour_start"])

    op.create_table(
        "inbox_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("consumer", sa.String(128), nullable=False),
        sa.Column("event_id", sa.String(64), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("consumer", "event_id", name="uq_inbox_consumer_event"),
    )
    op.create_index("ix_inbox_events_processed_at", "inbox_events", ["processed_at"])


def downgrade() -> None:
    op.drop_index("ix_inbox_events_processed_at", table_name="inbox_events")
    op.drop_table("inbox_events")
    op.drop_index("ix_geo_activity_hourly_hour", table_name="geo_activity_hourly")
    op.drop_table("geo_activity_hourly")
    op.drop_index("ix_geo_activity_raw_cell8_window", table_name="geo_activity_raw")
    op.drop_index("ix_geo_activity_raw_window", table_name="geo_activity_raw")
    op.drop_table("geo_activity_raw")
