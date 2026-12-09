"""zones, zone history and H3 cells (DiddiMap is the source of truth for zones)

Revision ID: 20261209_0014
Revises: 20261209_0013
Create Date: 2026-12-09
"""

import sqlalchemy as sa
from alembic import op
from geoalchemy2 import Geometry
from sqlalchemy.dialects import postgresql


revision = "20261209_0014"
down_revision = "20261209_0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "zones",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("slug", sa.String(63), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("type", sa.String(30), nullable=False),
        sa.Column(
            "services",
            postgresql.ARRAY(sa.String()),
            nullable=False,
            server_default=sa.text("ARRAY['all']::varchar[]"),
        ),
        sa.Column("geometry", Geometry("MULTIPOLYGON", srid=4326, spatial_index=False), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_by", sa.String(120), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("slug", name="uq_zones_slug"),
    )
    op.create_index("ix_zones_type", "zones", ["type"])
    op.create_index("ix_zones_geometry_gist", "zones", ["geometry"], postgresql_using="gist")

    op.create_table(
        "zone_history",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("zone_id", sa.Integer(), sa.ForeignKey("zones.id", ondelete="CASCADE"), nullable=False),
        sa.Column("action", sa.String(30), nullable=False),
        sa.Column("field_name", sa.String(80), nullable=True),
        sa.Column("old_value", postgresql.JSONB(), nullable=True),
        sa.Column("new_value", postgresql.JSONB(), nullable=True),
        sa.Column("changed_by", sa.String(120), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_zone_history_zone_id", "zone_history", ["zone_id"])

    op.create_table(
        "zone_cells",
        sa.Column("zone_id", sa.Integer(), sa.ForeignKey("zones.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("cell", sa.String(16), primary_key=True),
    )
    op.create_index("ix_zone_cells_cell", "zone_cells", ["cell"])


def downgrade() -> None:
    op.drop_index("ix_zone_cells_cell", table_name="zone_cells")
    op.drop_table("zone_cells")
    op.drop_index("ix_zone_history_zone_id", table_name="zone_history")
    op.drop_table("zone_history")
    op.drop_index("ix_zones_geometry_gist", table_name="zones")
    op.drop_index("ix_zones_type", table_name="zones")
    op.drop_table("zones")
