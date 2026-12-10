"""addresses (house number + street points) for reverse geocoding

Revision ID: 20261210_0015
Revises: 20261209_0014
Create Date: 2026-12-10
"""

import sqlalchemy as sa
from alembic import op
from geoalchemy2 import Geometry
from sqlalchemy.dialects import postgresql


revision = "20261210_0015"
down_revision = "20261209_0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "addresses",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("house_number", sa.String(40), nullable=False),
        sa.Column("street", sa.String(255), nullable=False),
        sa.Column("suburb", sa.String(120), nullable=True),
        sa.Column("city", sa.String(120), nullable=True),
        sa.Column("postcode", sa.String(20), nullable=True),
        sa.Column("location", Geometry("POINT", srid=4326, spatial_index=False), nullable=False),
        sa.Column("source", sa.String(80), nullable=True),
        sa.Column("source_date", sa.String(20), nullable=True),
        sa.Column("osm_type", sa.String(10), nullable=True),
        sa.Column("osm_id", sa.BigInteger(), nullable=True),
        sa.Column("validation_status", sa.String(20), nullable=False, server_default="validated"),
        sa.Column(
            "extra_metadata",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("osm_type", "osm_id", name="uq_addresses_osm"),
    )
    op.create_index("ix_addresses_location_gist", "addresses", ["location"], postgresql_using="gist")
    op.create_index("ix_addresses_street", "addresses", ["street"])


def downgrade() -> None:
    op.drop_index("ix_addresses_street", table_name="addresses")
    op.drop_index("ix_addresses_location_gist", table_name="addresses")
    op.drop_table("addresses")
