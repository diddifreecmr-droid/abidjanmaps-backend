"""Import address points (house number + street) from an OSM .pbf file (ticket 386).

Usage (from backend/, same as the other scripts):
    python -m scripts.import_osm_addresses /data/osrm/ivory-coast-latest.osm.pbf --dry-run
    python -m scripts.import_osm_addresses /data/osrm/ivory-coast-latest.osm.pbf

Keeps the nodes that have `addr:housenumber` AND `addr:street`, inside the bounding box
(default: around Abidjan). Safe to run again: a point already stored (same OSM type and id)
is skipped, nothing is updated. Ways and relations are not read (about 600 in Abidjan).
"""

import argparse
import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from sqlalchemy.dialects.postgresql import insert

DEFAULT_BBOX = "-4.40,5.15,-3.70,5.75"  # lng_min,lat_min,lng_max,lat_max
BATCH_SIZE = 2000


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Import OSM address points")
    parser.add_argument("pbf", type=Path)
    parser.add_argument("--bbox", default=DEFAULT_BBOX, help="lng_min,lat_min,lng_max,lat_max")
    parser.add_argument("--dry-run", action="store_true", help="read the file, write nothing")
    return parser.parse_args()


def parse_bbox(text: str) -> tuple[float, float, float, float]:
    try:
        lng_min, lat_min, lng_max, lat_max = (float(part) for part in text.split(","))
    except ValueError as exc:
        raise SystemExit("--bbox must be lng_min,lat_min,lng_max,lat_max") from exc
    if lng_min >= lng_max or lat_min >= lat_max:
        raise SystemExit("--bbox: min must be lower than max")
    return lng_min, lat_min, lng_max, lat_max


def clean(value: str | None, size: int) -> str | None:
    value = (value or "").strip()
    return value[:size] if value else None


def address_row(tags: dict[str, str], lng: float, lat: float, osm_id: int) -> dict[str, Any] | None:
    """One row for the addresses table, or None when the point is not a usable address."""
    number = clean(tags.get("addr:housenumber"), 40)
    street = clean(tags.get("addr:street"), 255)
    if number is None or street is None:
        return None
    return {
        "house_number": number,
        "street": street,
        "suburb": clean(tags.get("addr:suburb"), 120),
        "city": clean(tags.get("addr:city"), 120),
        "postcode": clean(tags.get("addr:postcode"), 20),
        "location": f"SRID=4326;POINT({lng} {lat})",
        "source": clean(tags.get("source"), 80),
        "source_date": clean(tags.get("source:date"), 20),
        "osm_type": "node",
        "osm_id": osm_id,
        "validation_status": "validated",
        "extra_metadata": {"source": "osm", "import_actor": "osm-address-import"},
    }


def read_addresses(pbf: Path, bbox: tuple[float, float, float, float]) -> Iterator[dict[str, Any]]:
    import osmium
    from osmium.filter import KeyFilter
    from osmium.osm import NODE

    lng_min, lat_min, lng_max, lat_max = bbox
    processor = osmium.FileProcessor(str(pbf), NODE).with_filter(KeyFilter("addr:housenumber"))
    for node in processor:
        location = node.location
        if not (lng_min <= location.lon <= lng_max and lat_min <= location.lat <= lat_max):
            continue
        row = address_row({tag.k: tag.v for tag in node.tags}, location.lon, location.lat, node.id)
        if row is not None:
            yield row


async def _store(rows: Iterator[dict[str, Any]]) -> tuple[int, int]:
    from app.modules.map_data.infrastructure.persistence.models import AddressORM
    from app.shared.infrastructure.db import async_session_factory

    read = 0
    created = 0
    async with async_session_factory() as session:
        batch: list[dict[str, Any]] = []

        async def flush() -> int:
            if not batch:
                return 0
            statement = insert(AddressORM).values(batch).on_conflict_do_nothing(
                constraint="uq_addresses_osm"
            )
            result = await session.execute(statement)
            await session.commit()
            batch.clear()
            return result.rowcount or 0

        for row in rows:
            read += 1
            batch.append(row)
            if len(batch) >= BATCH_SIZE:
                created += await flush()
        created += await flush()
    return read, created


def main() -> None:
    args = _arguments()
    bbox = parse_bbox(args.bbox)
    if not args.pbf.is_file():
        raise SystemExit(f"File not found: {args.pbf}")
    rows = read_addresses(args.pbf, bbox)
    if args.dry_run:
        count = sum(1 for _ in rows)
        print(f"Dry run: {count} address point(s) found, nothing was written.")
        return
    read, created = asyncio.run(_store(rows))
    print(f"read {read} address point(s), created {created}, skipped {read - created} already stored")


if __name__ == "__main__":
    main()
