"""The shipped Abidjan zone file must be loadable by scripts.import_zones (ticket 384)."""

from pathlib import Path

import pytest

from app.modules.zones.infrastructure.h3_cell_indexer import H3CellIndexer
from scripts.import_zones import load_features

FILE = Path(__file__).resolve().parents[1] / "data" / "zones" / "abidjan_zones.geojson"

COMMUNES = {
    "abobo", "adjame", "attecoube", "cocody", "koumassi",
    "marcory", "plateau", "port-bouet", "treichville", "yopougon",
}
OUTER = {"anyama", "bingerville", "brofodoume", "songon"}


@pytest.fixture(scope="module")
def features() -> list[dict]:
    return load_features(FILE)


def test_file_has_the_14_zones(features):
    assert {f["slug"] for f in features} == {f"abidjan-{name}" for name in COMMUNES | OUTER}


def test_all_zones_are_at_the_same_level(features):
    assert {f["zone_type"] for f in features} == {"region"}
    assert all(f["services"] == ["all"] and f["active"] for f in features)


def test_names_keep_their_accents(features):
    names = {f["name"] for f in features}
    assert {"Adjamé", "Attécoubé", "Port-Bouët", "Brofodoumé"} <= names


def test_every_zone_has_h3_cells_inside_abidjan(features):
    indexer = H3CellIndexer()
    for feature in features:
        cells = indexer.cells_for_geometry(feature["geometry"])
        assert 50 < len(cells) < 100_000, feature["slug"]
