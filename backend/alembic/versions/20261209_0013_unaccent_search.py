"""accent-insensitive search indexes (unaccent)

Revision ID: 20261209_0013
Revises: 20260921_0012
Create Date: 2026-12-09
"""

from alembic import op


revision = "20261209_0013"
down_revision = "20260921_0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS unaccent")
    # unaccent() is only STABLE, so it cannot be used in an index. This wrapper
    # pins the dictionary and is declared IMMUTABLE (standard workaround).
    op.execute(
        """
        CREATE OR REPLACE FUNCTION immutable_unaccent(text)
        RETURNS text
        LANGUAGE sql
        IMMUTABLE
        PARALLEL SAFE
        STRICT
        AS $$ SELECT public.unaccent('public.unaccent'::regdictionary, $1) $$
        """
    )
    op.execute(
        "CREATE INDEX ix_places_name_unaccent_trgm ON places "
        "USING gin (immutable_unaccent(lower(name)) gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX ix_places_vernacular_name_unaccent_trgm ON places "
        "USING gin (immutable_unaccent(lower(vernacular_name)) gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX ix_roads_name_unaccent_trgm ON roads "
        "USING gin (immutable_unaccent(lower(name)) gin_trgm_ops)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_roads_name_unaccent_trgm")
    op.execute("DROP INDEX IF EXISTS ix_places_vernacular_name_unaccent_trgm")
    op.execute("DROP INDEX IF EXISTS ix_places_name_unaccent_trgm")
    op.execute("DROP FUNCTION IF EXISTS immutable_unaccent(text)")
