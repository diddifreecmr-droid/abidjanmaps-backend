import ast
from pathlib import Path

import pytest

from app.modules.heatmap.infrastructure.persistence.models import (
    GeoActivityHourlyORM,
    GeoActivityRawORM,
    InboxEventORM,
)
from app.modules.journeys.infrastructure.persistence.models import (
    JourneyAnalysisORM,
    JourneyORM,
    JourneyPositionORM,
    MapTraceInsightORM,
)
from app.modules.local_enrichment.infrastructure.persistence.models import (
    RouteReportHistoryORM,
    RouteReportORM,
)
from app.modules.map_data.infrastructure.persistence.models import (
    AddressORM,
    PlaceHistoryORM,
    PlaceORM,
    RoadHistoryORM,
    RoadORM,
)
from app.modules.users.infrastructure.persistence.models import UserORM
from app.modules.zones.infrastructure.persistence.models import (
    ZoneCellORM,
    ZoneHistoryORM,
    ZoneORM,
)
from app.shared.infrastructure.persistence.base import Base


APP_ROOT = Path(__file__).resolve().parents[1] / "app"
BACKEND_ROOT = Path(__file__).resolve().parents[1]


def test_module_owned_models_share_one_metadata_registry() -> None:
    assert set(Base.metadata.tables) == {
        "addresses",
        "geo_activity_hourly",
        "geo_activity_raw",
        "inbox_events",
        "journey_positions",
        "journey_analyses",
        "journeys",
        "map_trace_insights",
        "place_history",
        "places",
        "road_history",
        "roads",
        "route_report_history",
        "route_reports",
        "users",
        "zone_cells",
        "zone_history",
        "zones",
    }


def test_orm_models_are_owned_by_their_business_modules() -> None:
    map_data_models = (RoadORM, PlaceORM, RoadHistoryORM, PlaceHistoryORM, AddressORM)
    assert all(model.__module__.startswith("app.modules.map_data.") for model in map_data_models)
    assert RouteReportORM.__module__.startswith("app.modules.local_enrichment.")
    assert RouteReportHistoryORM.__module__.startswith("app.modules.local_enrichment.")
    assert UserORM.__module__.startswith("app.modules.users.")
    assert all(
        model.__module__.startswith("app.modules.zones.")
        for model in (ZoneORM, ZoneHistoryORM, ZoneCellORM)
    )
    assert JourneyORM.__module__.startswith("app.modules.journeys.")
    assert JourneyPositionORM.__module__.startswith("app.modules.journeys.")
    assert JourneyAnalysisORM.__module__.startswith("app.modules.journeys.")
    assert MapTraceInsightORM.__module__.startswith("app.modules.journeys.")
    assert all(
        model.__module__.startswith("app.modules.heatmap.")
        for model in (GeoActivityRawORM, GeoActivityHourlyORM, InboxEventORM)
    )


def test_legacy_horizontal_architecture_is_absent() -> None:
    legacy_directories = ("application", "domain", "infrastructure", "presentation")
    assert all(not (APP_ROOT / directory).exists() for directory in legacy_directories)


def test_canonical_code_does_not_import_legacy_packages() -> None:
    forbidden_imports = (
        "app.application",
        "app.domain",
        "app.infrastructure",
        "app.presentation",
    )
    canonical_roots = (APP_ROOT / "bootstrap", APP_ROOT / "modules", APP_ROOT / "shared")
    source = "\n".join(
        path.read_text(encoding="utf-8")
        for root in canonical_roots
        for path in root.rglob("*.py")
    )
    assert not any(forbidden in source for forbidden in forbidden_imports)


def test_search_indexes_migration_keeps_trigram_and_spatial_indexes() -> None:
    migration = (
        BACKEND_ROOT
        / "alembic"
        / "versions"
        / "20260825_0011_search_trigram_indexes.py"
    )
    source = migration.read_text(encoding="utf-8")

    assert "CREATE EXTENSION IF NOT EXISTS pg_trgm" in source
    for index_name in (
        "ix_places_name_trgm",
        "ix_places_vernacular_name_trgm",
        "ix_places_category_trgm",
        "ix_roads_name_trgm",
    ):
        assert index_name in source
    assert source.count('postgresql_using="gin"') == 4
    assert source.count('"gin_trgm_ops"') == 4

    for index_name in (
        "ix_places_location_gist",
        "ix_roads_geom_gist",
        "ix_route_reports_geometry_gist",
    ):
        assert index_name in source
    assert source.count('postgresql_using="gist"') == 3


# --- Architecture guard (standard section 9, ticket 157) ---
# Static checks: they read files only, no Postgres, Redis or network.
# Known violations live in tests/architecture_baseline.txt (one "rule file" per line).
# A new violation fails the test. A baseline line that is no longer a violation fails it too.

BASELINE_FILE = Path(__file__).resolve().parent / "architecture_baseline.txt"
MAX_FILE_LINES = 800
FRAMEWORK_ROOTS = {
    "fastapi",
    "starlette",
    "sqlalchemy",
    "geoalchemy2",
    "asyncpg",
    "redis",
    "httpx",
    "requests",
    "pydantic_settings",
}
SETTINGS_MODULE = "app.shared.configuration"


def _layer(path: Path) -> tuple[str | None, str | None]:
    """Return (module name or None for shared, layer name) for a file under app/."""
    parts = path.relative_to(APP_ROOT).parts
    if len(parts) >= 3 and parts[0] == "modules":
        return parts[1], parts[2]
    if len(parts) >= 2 and parts[0] == "shared":
        return None, parts[1]
    return None, None


def _imports(source: str) -> list[str]:
    names: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.append(node.module)
    return names


def collect_violations() -> set[str]:
    violations: set[str] = set()
    for path in sorted(APP_ROOT.rglob("*.py")):
        rel = path.relative_to(BACKEND_ROOT).as_posix()
        module, layer = _layer(path)
        source = path.read_text(encoding="utf-8")
        if len(source.splitlines()) > MAX_FILE_LINES:
            violations.add(f"file-over-800-lines {rel}")
        for name in _imports(source):
            parts = name.split(".")
            if layer in {"domain", "application"} and (
                parts[0] in FRAMEWORK_ROOTS or name.startswith(SETTINGS_MODULE)
            ):
                violations.add(f"domain-application-imports-framework-or-settings {rel}")
            if layer == "application" and "infrastructure" in parts:
                violations.add(f"application-imports-infrastructure {rel}")
            if (
                layer == "presentation"
                and module is not None
                and len(parts) >= 4
                and parts[:2] == ["app", "modules"]
                and parts[2] != module
                and parts[3] == "infrastructure"
            ):
                violations.add(f"presentation-imports-other-module-infrastructure {rel}")
    return violations


def _read_baseline() -> set[str]:
    lines = BASELINE_FILE.read_text(encoding="utf-8").splitlines()
    return {line.strip() for line in lines if line.strip() and not line.startswith("#")}


@pytest.mark.unit
def test_no_new_architecture_violation() -> None:
    new = collect_violations() - _read_baseline()
    assert not new, "New violations (fix the code, do not grow the baseline):\n" + "\n".join(
        sorted(new)
    )


@pytest.mark.unit
def test_architecture_baseline_has_no_stale_line() -> None:
    stale = _read_baseline() - collect_violations()
    assert not stale, "No longer violations, remove from architecture_baseline.txt:\n" + "\n".join(
        sorted(stale)
    )
