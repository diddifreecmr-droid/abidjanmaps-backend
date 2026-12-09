import json

from sqlalchemy import delete, func, insert, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.zones.application.ports.zone_repository import ZoneRepository
from app.modules.zones.domain.entities.zone import (
    InvalidZoneError,
    Zone,
    ZoneAlreadyExistsError,
)
from app.modules.zones.infrastructure.persistence.models import (
    ZoneCellORM,
    ZoneHistoryORM,
    ZoneORM,
)

_VERSIONED = {"geometry", "type", "services"}


def _geometry_expr(geometry: dict):
    return func.ST_SetSRID(func.ST_GeomFromGeoJSON(json.dumps(geometry)), 4326)


class SQLAlchemyZoneRepository(ZoneRepository):
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # -- reading ----------------------------------------------------------------------

    def _to_zone(self, orm: ZoneORM, geometry: str | None, cell_count: int = 0) -> Zone:
        return Zone(
            id=orm.id,
            slug=orm.slug,
            name=orm.name,
            type=orm.type,
            services=list(orm.services),
            geometry=json.loads(geometry) if geometry else None,
            active=orm.active,
            version=orm.version,
            cell_count=cell_count,
            created_by=orm.created_by,
            created_at=orm.created_at,
            updated_at=orm.updated_at,
        )

    async def _cell_count(self, zone_id: int) -> int:
        return int(
            await self.session.scalar(
                select(func.count()).select_from(ZoneCellORM).where(ZoneCellORM.zone_id == zone_id)
            )
            or 0
        )

    async def get(self, zone_id: int) -> Zone | None:
        row = (
            await self.session.execute(
                select(ZoneORM, func.ST_AsGeoJSON(ZoneORM.geometry)).where(ZoneORM.id == zone_id)
            )
        ).first()
        if row is None:
            return None
        return self._to_zone(row[0], row[1], await self._cell_count(zone_id))

    async def get_by_slug(self, slug: str) -> Zone | None:
        orm = await self.session.scalar(select(ZoneORM).where(ZoneORM.slug == slug))
        return None if orm is None else self._to_zone(orm, None)

    async def list_zones(
        self,
        *,
        zone_type: str | None,
        service: str | None,
        active: bool | None,
        with_geometry: bool,
    ) -> list[Zone]:
        statement = (
            select(ZoneORM, func.ST_AsGeoJSON(ZoneORM.geometry)) if with_geometry else select(ZoneORM)
        )
        statement = statement.order_by(ZoneORM.id)
        if zone_type:
            statement = statement.where(ZoneORM.type == zone_type)
        if active is not None:
            statement = statement.where(ZoneORM.active.is_(active))
        if service:
            statement = statement.where(self._service_filter(service))
        if with_geometry:
            rows = (await self.session.execute(statement)).all()
            return [self._to_zone(row[0], row[1]) for row in rows]
        return [self._to_zone(orm, None) for orm in (await self.session.scalars(statement)).all()]

    @staticmethod
    def _service_filter(service: str):
        return or_(ZoneORM.services.contains(["all"]), ZoneORM.services.contains([service]))

    async def lookup(
        self,
        points: list[tuple[float, float]],
        *,
        service: str | None,
        types: list[str] | None,
    ) -> list[list[Zone]]:
        answers: list[list[Zone]] = []
        for lat, lng in points:
            point = func.ST_SetSRID(func.ST_MakePoint(lng, lat), 4326)
            statement = (
                select(ZoneORM)
                .where(ZoneORM.active.is_(True), func.ST_Covers(ZoneORM.geometry, point))
                .order_by(ZoneORM.id)
            )
            if service:
                statement = statement.where(self._service_filter(service))
            if types:
                statement = statement.where(ZoneORM.type.in_(types))
            found = (await self.session.scalars(statement)).all()
            answers.append([self._to_zone(orm, None) for orm in found])
        return answers

    async def history(self, zone_id: int) -> list[dict]:
        rows = (
            await self.session.scalars(
                select(ZoneHistoryORM)
                .where(ZoneHistoryORM.zone_id == zone_id)
                .order_by(ZoneHistoryORM.id.desc())
            )
        ).all()
        return [
            {
                "id": item.id,
                "zone_id": item.zone_id,
                "action": item.action,
                "field_name": item.field_name,
                "old_value": item.old_value,
                "new_value": item.new_value,
                "changed_by": item.changed_by,
                "note": item.note,
                "created_at": item.created_at,
            }
            for item in rows
        ]

    # -- writing ----------------------------------------------------------------------

    async def _check_geometry(self, geometry: dict) -> None:
        expr = _geometry_expr(geometry)
        valid, reason = (await self.session.execute(select(func.ST_IsValid(expr), func.ST_IsValidReason(expr)))).one()
        if not valid:
            raise InvalidZoneError(f"geometry is not valid: {reason}", "geometry")

    async def _replace_cells(self, zone_id: int, cells: list[str]) -> None:
        await self.session.execute(delete(ZoneCellORM).where(ZoneCellORM.zone_id == zone_id))
        for start in range(0, len(cells), 5000):
            chunk = cells[start : start + 5000]
            await self.session.execute(
                insert(ZoneCellORM), [{"zone_id": zone_id, "cell": cell} for cell in chunk]
            )

    async def create(self, zone: Zone, cells: list[str], changed_by: str | None) -> Zone:
        await self._check_geometry(zone.geometry)
        orm = ZoneORM(
            slug=zone.slug,
            name=zone.name,
            type=zone.type,
            services=zone.services,
            geometry=_geometry_expr(zone.geometry),
            active=zone.active,
            version=1,
            created_by=zone.created_by or changed_by,
        )
        self.session.add(orm)
        try:
            await self.session.flush()
        except IntegrityError as exc:
            await self.session.rollback()
            raise ZoneAlreadyExistsError(f"slug {zone.slug!r} is already used", "slug") from exc
        await self._replace_cells(orm.id, cells)
        self.session.add(
            ZoneHistoryORM(
                zone_id=orm.id,
                action="created",
                new_value={"slug": zone.slug, "type": zone.type, "services": zone.services, "cells": len(cells)},
                changed_by=changed_by,
            )
        )
        await self.session.commit()
        await self.session.refresh(orm)
        return self._to_zone(orm, json.dumps(zone.geometry), len(cells))

    async def update(
        self,
        zone_id: int,
        changes: dict,
        cells: list[str] | None,
        changed_by: str | None,
        note: str | None,
    ) -> Zone | None:
        orm = await self.session.get(ZoneORM, zone_id)
        if orm is None:
            return None
        if "geometry" in changes:
            await self._check_geometry(changes["geometry"])
        versioned_change = False
        for name, new in changes.items():
            if name == "geometry":
                old = await self.session.scalar(select(func.ST_AsGeoJSON(ZoneORM.geometry)).where(ZoneORM.id == zone_id))
                orm.geometry = _geometry_expr(new)
                old_value, new_value = json.loads(old), new
            else:
                old_value, new_value = getattr(orm, name), new
                setattr(orm, name, new)
            if old_value == new_value:
                continue
            if name in _VERSIONED:
                versioned_change = True
            self.session.add(
                ZoneHistoryORM(
                    zone_id=zone_id,
                    action="updated",
                    field_name=name,
                    old_value={"value": old_value},
                    new_value={"value": new_value},
                    changed_by=changed_by,
                    note=note,
                )
            )
        if versioned_change:
            orm.version = orm.version + 1
        if cells is not None:
            await self._replace_cells(zone_id, cells)
        await self.session.commit()
        return await self.get(zone_id)
