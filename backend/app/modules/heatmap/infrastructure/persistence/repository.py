from datetime import datetime

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.heatmap.application.ports.geo_activity_repository import (
    GeoActivityRepository,
    HeatmapQuery,
    HeatmapRow,
    HourlyTotal,
    ZoneWindowTotal,
)
from app.modules.heatmap.domain.entities.batch import ValidBatch
from app.modules.heatmap.infrastructure.persistence.models import GeoActivityRawORM

# Whitelisted SQL pieces (never built from user text).
_RAW_BUCKET = {
    None: "NULL::timestamptz",
    "1m": "date_bin('1 minute', window_start, TIMESTAMPTZ '2000-01-01')",
    "5m": "date_bin('5 minutes', window_start, TIMESTAMPTZ '2000-01-01')",
    "1h": "date_trunc('hour', window_start)",
}


class SQLAlchemyGeoActivityRepository(GeoActivityRepository):
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add_batch(self, batch: ValidBatch) -> int:
        if not batch.items:
            return 0
        rows = [
            {
                "producer": batch.producer,
                "subtype": item.subtype,
                "kind": item.kind,
                "metric": item.metric,
                "cell": item.cell,
                "cell8": item.cell8,
                "window_start": batch.window_start,
                "window_seconds": batch.window_seconds,
                "count": item.count,
            }
            for item in batch.items
        ]
        statement = insert(GeoActivityRawORM).values(rows).on_conflict_do_nothing(
            constraint="uq_geo_activity_raw_cell_window"
        )
        result = await self.session.execute(statement)
        return result.rowcount or 0

    async def aggregate(self, query: HeatmapQuery, *, max_rows: int) -> list[HeatmapRow]:
        params: dict = {
            "producers": query.producers,
            "start": query.start,
            "end": query.end,
            "limit": max_rows,
        }
        if query.use_hourly:
            sql = self._hourly_sql(query)
        else:
            sql = self._raw_sql(query)
        if query.zone_id is not None:
            params["zone_id"] = query.zone_id
        result = await self.session.execute(text(sql), params)
        return [
            HeatmapRow(
                bucket_start=row.bucket,
                cell=row.cell,
                demand=int(row.demand or 0),
                supply=None if row.supply is None else float(row.supply),
            )
            for row in result
        ]

    @staticmethod
    def _raw_sql(query: HeatmapQuery) -> str:
        cell_column = "cell" if query.resolution == 9 else "cell8"
        zone = (
            " AND cell IN (SELECT cell FROM zone_cells WHERE zone_id = :zone_id)"
            if query.zone_id is not None
            else ""
        )
        kind = f" AND kind = '{query.kind}'" if query.kind in ("demand", "supply") else ""
        return f"""
            WITH per_window AS (
                SELECT {_RAW_BUCKET[query.bucket]} AS bucket, {cell_column} AS cell, window_start,
                       SUM(count) FILTER (WHERE kind = 'demand') AS demand,
                       SUM(count) FILTER (WHERE kind = 'supply') AS supply
                FROM geo_activity_raw
                WHERE window_start >= :start AND window_start < :end
                  AND producer = ANY(:producers){kind}{zone}
                GROUP BY 1, 2, window_start
            )
            SELECT bucket, cell, COALESCE(SUM(demand), 0) AS demand, AVG(supply) AS supply
            FROM per_window GROUP BY bucket, cell
            ORDER BY COALESCE(SUM(demand), 0) DESC, cell
            LIMIT :limit
        """

    @staticmethod
    def _hourly_sql(query: HeatmapQuery) -> str:
        kind = f" AND kind = '{query.kind}'" if query.kind in ("demand", "supply") else ""
        return f"""
            WITH per_subtype AS (
                SELECT hour_start AS bucket, cell, subtype, kind,
                       SUM(total) AS total, SUM(samples) AS samples
                FROM geo_activity_hourly
                WHERE hour_start >= :start AND hour_start < :end
                  AND producer = ANY(:producers){kind}
                GROUP BY hour_start, cell, subtype, kind
            )
            SELECT bucket, cell,
                   COALESCE(SUM(total) FILTER (WHERE kind = 'demand'), 0) AS demand,
                   SUM(total::float / NULLIF(samples, 0)) FILTER (WHERE kind = 'supply') AS supply
            FROM per_subtype GROUP BY bucket, cell
            ORDER BY COALESCE(SUM(total) FILTER (WHERE kind = 'demand'), 0) DESC, cell
            LIMIT :limit
        """

    async def last_window(self, producers: list[str]) -> datetime | None:
        result = await self.session.execute(
            text("SELECT max(window_start) FROM geo_activity_raw WHERE producer = ANY(:p)"),
            {"p": producers},
        )
        return result.scalar_one_or_none()

    async def zone_window_totals(
        self, zone_ids: list[int], producers: list[str], start: datetime, end: datetime
    ) -> list[ZoneWindowTotal]:
        result = await self.session.execute(
            text(
                """
                SELECT zc.zone_id, r.window_start, r.kind, SUM(r.count)::bigint AS total
                FROM geo_activity_raw r JOIN zone_cells zc ON zc.cell = r.cell
                WHERE zc.zone_id = ANY(:ids) AND r.producer = ANY(:producers)
                  AND r.window_start >= :start AND r.window_start < :end
                GROUP BY zc.zone_id, r.window_start, r.kind
                """
            ),
            {"ids": zone_ids, "producers": producers, "start": start, "end": end},
        )
        return [ZoneWindowTotal(row.zone_id, row.window_start, row.kind, int(row.total)) for row in result]

    async def zone_cells(self, zone_ids: list[int]) -> dict[int, list[str]]:
        result = await self.session.execute(
            text("SELECT zone_id, cell FROM zone_cells WHERE zone_id = ANY(:ids)"), {"ids": zone_ids}
        )
        cells: dict[int, list[str]] = {zone_id: [] for zone_id in zone_ids}
        for row in result:
            cells[row.zone_id].append(row.cell)
        return cells

    async def hourly_totals(
        self, cells: list[str], hours: list[datetime], producers: list[str]
    ) -> list[HourlyTotal]:
        if not cells or not hours:
            return []
        result = await self.session.execute(
            text(
                """
                SELECT cell, hour_start, kind, subtype, SUM(total)::bigint AS total,
                       SUM(samples)::int AS samples
                FROM geo_activity_hourly
                WHERE hour_start = ANY(:hours) AND cell = ANY(:cells) AND producer = ANY(:producers)
                GROUP BY cell, hour_start, kind, subtype
                """
            ),
            {"hours": hours, "cells": cells, "producers": producers},
        )
        return [
            HourlyTotal(row.cell, row.hour_start, row.kind, row.subtype, int(row.total), int(row.samples))
            for row in result
        ]

    async def last_window_end(self, producers: list[str]) -> datetime | None:
        result = await self.session.execute(
            text(
                """
                SELECT window_start + make_interval(secs => window_seconds)
                FROM geo_activity_raw WHERE producer = ANY(:p)
                ORDER BY window_start DESC LIMIT 1
                """
            ),
            {"p": producers},
        )
        return result.scalar_one_or_none()

    async def last_rolled_hour(self) -> datetime | None:
        result = await self.session.execute(text("SELECT max(hour_start) FROM geo_activity_hourly"))
        return result.scalar_one_or_none()

    async def rollup_hours(self, start: datetime, end: datetime) -> int:
        result = await self.session.execute(
            text(
                """
                INSERT INTO geo_activity_hourly
                    (producer, subtype, kind, cell, hour_start, total, samples, peak)
                SELECT producer, subtype, kind, cell8, date_trunc('hour', window_start),
                       SUM(value), COUNT(*), MAX(value)
                FROM (
                    SELECT producer, subtype, kind, cell8, window_start, SUM(count) AS value
                    FROM geo_activity_raw
                    WHERE window_start >= :start AND window_start < :end
                    GROUP BY producer, subtype, kind, cell8, window_start
                ) per_window
                GROUP BY producer, subtype, kind, cell8, date_trunc('hour', window_start)
                ON CONFLICT (producer, subtype, kind, cell, hour_start) DO UPDATE
                SET total = EXCLUDED.total, samples = EXCLUDED.samples, peak = EXCLUDED.peak
                """
            ),
            {"start": start, "end": end},
        )
        return result.rowcount or 0

    async def purge(
        self, *, raw_before: datetime, hourly_before: datetime, inbox_before: datetime
    ) -> dict[str, int]:
        counts: dict[str, int] = {}
        for name, sql, cutoff in (
            ("raw", "DELETE FROM geo_activity_raw WHERE window_start < :cutoff", raw_before),
            ("hourly", "DELETE FROM geo_activity_hourly WHERE hour_start < :cutoff", hourly_before),
            ("inbox", "DELETE FROM inbox_events WHERE processed_at < :cutoff", inbox_before),
        ):
            result = await self.session.execute(text(sql), {"cutoff": cutoff})
            counts[name] = result.rowcount or 0
        return counts
