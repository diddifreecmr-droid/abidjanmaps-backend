from abc import ABC, abstractmethod

from app.modules.zones.domain.entities.zone import Zone


class ZoneRepository(ABC):
    @abstractmethod
    async def create(self, zone: Zone, cells: list[str], changed_by: str | None) -> Zone:
        """Store the zone and its H3 cells. Raises ZoneAlreadyExistsError on a duplicate slug
        and InvalidZoneError when the geometry is not valid."""

    @abstractmethod
    async def get(self, zone_id: int) -> Zone | None: ...

    @abstractmethod
    async def get_by_slug(self, slug: str) -> Zone | None: ...

    @abstractmethod
    async def list_zones(
        self,
        *,
        zone_type: str | None,
        service: str | None,
        active: bool | None,
        with_geometry: bool,
    ) -> list[Zone]: ...

    @abstractmethod
    async def update(
        self,
        zone_id: int,
        changes: dict,
        cells: list[str] | None,
        changed_by: str | None,
        note: str | None,
    ) -> Zone | None:
        """Apply `changes` (already normalised). `cells` is given when the geometry changed.
        The version goes up when geometry, type or services change."""

    @abstractmethod
    async def lookup(
        self,
        points: list[tuple[float, float]],
        *,
        service: str | None,
        types: list[str] | None,
    ) -> list[list[Zone]]:
        """For each (lat, lng), the active zones that cover it (without geometry)."""

    @abstractmethod
    async def history(self, zone_id: int) -> list[dict]: ...
