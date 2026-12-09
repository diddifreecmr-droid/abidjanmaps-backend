import unicodedata

from sqlalchemy import ColumnElement, func


def contains_ignoring_accents(column: ColumnElement, query: str) -> ColumnElement[bool]:
    """`column` contains `query`, ignoring case and accents (lycee = Lycée).

    Matches the expression indexes `immutable_unaccent(lower(column))`
    created by migration 20261209_0013.
    """
    pattern = func.immutable_unaccent(func.lower(f"%{query}%"))
    return func.immutable_unaccent(func.lower(column)).like(pattern)


def fold(value: str) -> str:
    """Python-side equivalent: lower case, accents removed."""
    decomposed = unicodedata.normalize("NFD", value.lower())
    return "".join(char for char in decomposed if not unicodedata.combining(char))
