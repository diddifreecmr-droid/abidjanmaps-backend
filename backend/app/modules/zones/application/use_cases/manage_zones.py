from app.modules.zones.application.ports.cell_indexer import CellIndexer
from app.modules.zones.application.ports.zone_repository import ZoneRepository
from app.modules.zones.domain.entities.zone import (
    MAX_LOOKUP_POINTS,
    InvalidZoneError,
    Zone,
    ZoneAlreadyExistsError,
    ZoneNotFoundError,
    normalize_geometry,
    normalize_name,
    normalize_services,
    normalize_slug,
    normalize_type,
    validate_lookup_point,
)


class ZoneService:
    def __init__(self, repository: ZoneRepository, cell_indexer: CellIndexer) -> None:
        self.repository = repository
        self.cell_indexer = cell_indexer

    async def create(
        self,
        *,
        slug: str,
        name: str,
        zone_type: str,
        services: list[str],
        geometry: dict,
        active: bool = True,
        created_by: str | None = None,
    ) -> Zone:
        zone = Zone(
            slug=normalize_slug(slug),
            name=normalize_name(name),
            type=normalize_type(zone_type),
            services=normalize_services(services),
            geometry=normalize_geometry(geometry),
            active=active,
            created_by=created_by,
        )
        if await self.repository.get_by_slug(zone.slug) is not None:
            raise ZoneAlreadyExistsError(f"slug {zone.slug!r} is already used", "slug")
        cells = self.cell_indexer.cells_for_geometry(zone.geometry)
        return await self.repository.create(zone, cells, created_by)

    async def update(
        self,
        zone_id: int,
        changes: dict,
        *,
        changed_by: str | None = None,
        note: str | None = None,
    ) -> Zone:
        clean: dict = {}
        if "name" in changes:
            clean["name"] = normalize_name(changes["name"])
        if "type" in changes:
            clean["type"] = normalize_type(changes["type"])
        if "services" in changes:
            clean["services"] = normalize_services(changes["services"])
        if "geometry" in changes:
            clean["geometry"] = normalize_geometry(changes["geometry"])
        if "active" in changes:
            clean["active"] = bool(changes["active"])
        if not clean:
            raise InvalidZoneError("nothing to change", None)
        cells = (
            self.cell_indexer.cells_for_geometry(clean["geometry"]) if "geometry" in clean else None
        )
        zone = await self.repository.update(zone_id, clean, cells, changed_by, note)
        if zone is None:
            raise ZoneNotFoundError("zone not found", "id")
        return zone

    async def get(self, zone_id: int) -> Zone:
        zone = await self.repository.get(zone_id)
        if zone is None:
            raise ZoneNotFoundError("zone not found", "id")
        return zone

    async def list_zones(
        self,
        *,
        zone_type: str | None = None,
        service: str | None = None,
        active: bool | None = True,
        with_geometry: bool = False,
    ) -> list[Zone]:
        return await self.repository.list_zones(
            zone_type=normalize_type(zone_type) if zone_type else None,
            service=service.strip().lower() if service else None,
            active=active,
            with_geometry=with_geometry,
        )

    async def lookup(
        self,
        points: list[tuple[float, float]],
        *,
        service: str | None = None,
        types: list[str] | None = None,
    ) -> list[list[Zone]]:
        if not points:
            raise InvalidZoneError("points must not be empty", "points")
        if len(points) > MAX_LOOKUP_POINTS:
            raise InvalidZoneError(f"at most {MAX_LOOKUP_POINTS} points per call", "points")
        for lat, lng in points:
            validate_lookup_point(lat, lng)
        return await self.repository.lookup(
            points,
            service=service.strip().lower() if service else None,
            types=[normalize_type(item) for item in types] if types else None,
        )

    async def history(self, zone_id: int) -> list[dict]:
        await self.get(zone_id)
        return await self.repository.history(zone_id)
