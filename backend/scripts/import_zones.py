"""Load zones from a GeoJSON FeatureCollection.

Usage (from backend/, same as the other scripts):
    python -m scripts.import_zones zones.geojson --created-by ops@example.com --dry-run
    python -m scripts.import_zones zones.geojson --created-by ops@example.com

Each Feature needs `geometry` (Polygon or MultiPolygon, positions [lng, lat]) and
`properties`: `slug`, `name`, `type` (service_area | no_go | region), `services`
(list: diddigo, diddisend, diddifood or all; default ["all"]) and optional `active`.
A slug that already exists is updated, a new one is created. `--dry-run` only checks
the file (shape, bounds, H3 cells) and touches no database.
"""

import argparse
import asyncio
import json
from pathlib import Path

from app.modules.zones.application.use_cases.manage_zones import ZoneService
from app.modules.zones.domain.entities.zone import (
    ZoneError,
    normalize_geometry,
    normalize_name,
    normalize_services,
    normalize_slug,
    normalize_type,
)
from app.modules.zones.infrastructure.h3_cell_indexer import H3CellIndexer
from app.modules.zones.infrastructure.persistence.zone_repository import (
    SQLAlchemyZoneRepository,
)


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Import zones from a GeoJSON file")
    parser.add_argument("path", type=Path)
    parser.add_argument("--created-by", default="import_zones", help="who is recorded in the history")
    parser.add_argument("--dry-run", action="store_true", help="check the file only")
    return parser.parse_args()


def load_features(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("type") != "FeatureCollection" or not isinstance(data.get("features"), list):
        raise SystemExit("The file must be a GeoJSON FeatureCollection")
    features = []
    for index, feature in enumerate(data["features"]):
        properties = feature.get("properties") or {}
        try:
            features.append(
                {
                    "slug": normalize_slug(properties.get("slug", "")),
                    "name": normalize_name(properties.get("name", "")),
                    "zone_type": normalize_type(properties.get("type", "")),
                    "services": normalize_services(properties.get("services") or ["all"]),
                    "geometry": normalize_geometry(feature.get("geometry")),
                    "active": bool(properties.get("active", True)),
                }
            )
        except ZoneError as exc:
            raise SystemExit(f"Feature {index}: {exc} ({exc.field})") from exc
    slugs = [item["slug"] for item in features]
    duplicates = sorted({slug for slug in slugs if slugs.count(slug) > 1})
    if duplicates:
        raise SystemExit(f"Duplicate slugs in the file: {', '.join(duplicates)}")
    return features


async def _import(features: list[dict], created_by: str) -> None:
    from app.shared.infrastructure.db import async_session_factory

    async with async_session_factory() as session:
        repository = SQLAlchemyZoneRepository(session)
        service = ZoneService(repository, H3CellIndexer())
        for item in features:
            existing = await repository.get_by_slug(item["slug"])
            try:
                if existing is None:
                    zone = await service.create(created_by=created_by, **item)
                    print(f"created  {zone.slug} (id={zone.id}, cells={zone.cell_count})")
                else:
                    changes = {
                        "name": item["name"],
                        "type": item["zone_type"],
                        "services": item["services"],
                        "geometry": item["geometry"],
                        "active": item["active"],
                    }
                    zone = await service.update(
                        existing.id, changes, changed_by=created_by, note="import_zones"
                    )
                    print(f"updated  {zone.slug} (id={zone.id}, version={zone.version})")
            except ZoneError as exc:
                raise SystemExit(f"{item['slug']}: {exc} ({exc.field})") from exc


def main() -> None:
    args = _arguments()
    features = load_features(args.path)
    indexer = H3CellIndexer()
    for item in features:
        cells = len(indexer.cells_for_geometry(item["geometry"]))
        print(f"ok       {item['slug']} ({item['zone_type']}, {item['services']}, {cells} cells)")
    if args.dry_run:
        print(f"Dry run: {len(features)} zone(s) are valid, nothing was written.")
        return
    asyncio.run(_import(features, args.created_by))


if __name__ == "__main__":
    main()
