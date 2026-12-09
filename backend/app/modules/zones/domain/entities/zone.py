"""A zone: a named area of the map (service area, no-go area, region...).

DiddiMap is the source of truth for zones (human decision 2026-12-09). Other modules
read them here. Pure code: no database, no framework.
"""

import math
import re
from dataclasses import dataclass, field
from datetime import datetime

ZONE_TYPES = frozenset({"service_area", "no_go", "region"})
ZONE_SERVICES = frozenset({"diddigo", "diddisend", "diddifood", "all"})
ALL_SERVICES = "all"
SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")

# Cote d'Ivoire with a margin: lng_min, lat_min, lng_max, lat_max. A zone outside is a typo.
BOUNDS = (-9.0, 4.0, -2.0, 11.0)
MAX_VERTICES = 20_000
MAX_LOOKUP_POINTS = 100


class ZoneError(ValueError):
    """Base of the zone errors. `field` names the input that is wrong."""

    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


class InvalidZoneError(ZoneError):
    pass


class ZoneNotFoundError(ZoneError):
    pass


class ZoneAlreadyExistsError(ZoneError):
    pass


@dataclass(frozen=True, kw_only=True)
class Zone:
    slug: str
    name: str
    type: str
    services: list[str]
    geometry: dict | None  # MultiPolygon GeoJSON; None when a list is read without geometry
    active: bool = True
    id: int | None = None
    version: int = 1
    cell_count: int = 0
    created_by: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    metadata: dict = field(default_factory=dict)


def normalize_slug(value: str) -> str:
    slug = (value or "").strip().lower()
    if not SLUG_PATTERN.fullmatch(slug):
        raise InvalidZoneError(
            "slug must be 2-63 characters: lower case letters, digits and hyphens", "slug"
        )
    return slug


def normalize_name(value: str) -> str:
    name = (value or "").strip()
    if not name or len(name) > 120:
        raise InvalidZoneError("name is required (at most 120 characters)", "name")
    return name


def normalize_type(value: str) -> str:
    zone_type = (value or "").strip().lower()
    if zone_type not in ZONE_TYPES:
        raise InvalidZoneError(f"type must be one of: {', '.join(sorted(ZONE_TYPES))}", "type")
    return zone_type


def normalize_services(values: list[str]) -> list[str]:
    services = sorted({(item or "").strip().lower() for item in values})
    if not services:
        raise InvalidZoneError("services must not be empty (use 'all' for every service)", "services")
    unknown = [item for item in services if item not in ZONE_SERVICES]
    if unknown:
        raise InvalidZoneError(
            f"unknown service {unknown}; known: {', '.join(sorted(ZONE_SERVICES))}", "services"
        )
    return [ALL_SERVICES] if ALL_SERVICES in services else services


def _position(value: object, where: str) -> tuple[float, float]:
    if not isinstance(value, (list, tuple)) or len(value) < 2:
        raise InvalidZoneError(f"{where}: a position must be [lng, lat]", "geometry")
    lng, lat = value[0], value[1]
    if isinstance(lng, bool) or isinstance(lat, bool) or not all(
        isinstance(item, (int, float)) and math.isfinite(item) for item in (lng, lat)
    ):
        raise InvalidZoneError(f"{where}: coordinates must be finite numbers", "geometry")
    lng_min, lat_min, lng_max, lat_max = BOUNDS
    if not (lng_min <= lng <= lng_max and lat_min <= lat <= lat_max):
        raise InvalidZoneError(
            f"{where}: position [{lng}, {lat}] is outside the allowed box "
            f"(lng {lng_min}..{lng_max}, lat {lat_min}..{lat_max}); longitude comes first",
            "geometry",
        )
    return float(lng), float(lat)


def _ring(value: object, where: str) -> list[list[float]]:
    if not isinstance(value, (list, tuple)) or len(value) < 4:
        raise InvalidZoneError(f"{where}: a ring needs at least 4 positions", "geometry")
    ring = [list(_position(item, f"{where}[{index}]")) for index, item in enumerate(value)]
    if ring[0] != ring[-1]:
        raise InvalidZoneError(f"{where}: a ring must be closed (first = last position)", "geometry")
    return ring


def normalize_geometry(geometry: object) -> dict:
    """Return a clean MultiPolygon GeoJSON dict or raise InvalidZoneError.

    Shape and bounds are checked here; self-intersections are checked by PostGIS.
    """
    if not isinstance(geometry, dict):
        raise InvalidZoneError("geometry must be a GeoJSON object", "geometry")
    kind = geometry.get("type")
    coordinates = geometry.get("coordinates")
    if kind == "Polygon":
        polygons = [coordinates]
    elif kind == "MultiPolygon":
        polygons = coordinates
    else:
        raise InvalidZoneError("geometry type must be Polygon or MultiPolygon", "geometry")
    if not isinstance(polygons, (list, tuple)) or not polygons:
        raise InvalidZoneError("geometry has no polygon", "geometry")

    clean: list[list[list[list[float]]]] = []
    vertices = 0
    for p_index, polygon in enumerate(polygons):
        if not isinstance(polygon, (list, tuple)) or not polygon:
            raise InvalidZoneError(f"polygon {p_index} has no ring", "geometry")
        rings = [_ring(ring, f"polygon {p_index} ring {r_index}") for r_index, ring in enumerate(polygon)]
        vertices += sum(len(ring) for ring in rings)
        clean.append(rings)
    if vertices > MAX_VERTICES:
        raise InvalidZoneError(f"geometry has too many vertices (max {MAX_VERTICES})", "geometry")
    return {"type": "MultiPolygon", "coordinates": clean}


def validate_lookup_point(lat: float, lng: float) -> None:
    lng_min, lat_min, lng_max, lat_max = (-180.0, -90.0, 180.0, 90.0)
    if not (lat_min <= lat <= lat_max and lng_min <= lng <= lng_max):
        raise InvalidZoneError("lat must be -90..90 and lng -180..180", "points")
