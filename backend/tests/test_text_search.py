from sqlalchemy import column
from sqlalchemy.dialects import postgresql

from app.modules.map_data.infrastructure.persistence.text_search import (
    contains_ignoring_accents,
    fold,
)


def test_fold_removes_accents_and_case() -> None:
    assert fold("Lycée CLASSIQUE") == "lycee classique"
    assert fold("lycee") == fold("LYCÉE")
    assert fold("Adjamé") == "adjame"


def test_query_uses_the_indexed_expression() -> None:
    sql = str(
        contains_ignoring_accents(column("name"), "lycée").compile(dialect=postgresql.dialect())
    )

    assert sql.startswith("immutable_unaccent(lower(name)) LIKE immutable_unaccent(lower(")
