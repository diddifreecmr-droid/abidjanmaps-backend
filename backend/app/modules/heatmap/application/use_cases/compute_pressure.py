"""Neutral demand/supply pressure per zone (ticket 369). Never a price, never a multiplier.

Definitions (all per zone, over the cells of the zone, all subtypes, the chosen producers):
- window W minutes (default 5), ending at the last full minute (windows are aligned on the minute; the one in progress has not been sent yet).
- demand  = requests counted in the last W minutes.
- supply  = units available in the newest window of those W minutes (a gauge, not a sum).
- ratio   = demand / supply (null and supply_zero=true when supply is 0: never infinity).
- ratio_smoothed = mean of the ratio computed at the last 5 one-minute steps.
- baseline = same hour of the week, previous 4 weeks, from the hourly roll-up (res 8 cells, each
  weighted by the share of its 7 children that lie in the zone): demand per hour and supply.
  vs_baseline = demand rate now (per hour) / baseline demand per hour.
- samples = windows with data among the last W minutes; confidence from samples and demand.
- stale = the newest window stored is older than `stale_after_seconds` (default 180 s).
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.modules.heatmap.application.ports.cell_codec import CellCodec
from app.modules.heatmap.application.ports.geo_activity_repository import (
    GeoActivityRepository,
    HourlyTotal,
    ZoneWindowTotal,
)
from app.modules.heatmap.application.use_cases.query_heatmap import PRODUCERS, SERVICES

DEFAULT_WINDOW_MINUTES = 5
MAX_WINDOW_MINUTES = 60
SMOOTHING_STEPS = 5
BASELINE_WEEKS = 4
STALE_AFTER_SECONDS = 180
CHILDREN_PER_RES8_CELL = 7
LOW_MIN_DEMAND_PLUS_SUPPLY = 5
HIGH_MIN_DEMAND = 20
_WEIGHT_CACHE: dict[tuple[int, int], dict[str, float]] = {}  # (zone id, zone version) -> res-8 weights


class PressureQueryError(ValueError):
    def __init__(self, message: str, field: str) -> None:
        super().__init__(message)
        self.field = field


@dataclass(frozen=True)
class Baseline:
    demand_per_hour: float
    supply: float | None
    weeks: int


@dataclass(frozen=True)
class ZonePressure:
    zone_id: int
    window_minutes: int
    demand: int
    supply: int
    ratio: float | None
    supply_zero: bool
    ratio_smoothed: float | None
    baseline: Baseline | None
    vs_baseline: float | None
    samples: int
    confidence: str
    as_of: datetime | None
    stale: bool


class ComputePressure:
    def __init__(
        self,
        repository: GeoActivityRepository,
        codec: CellCodec,
        *,
        stale_after_seconds: int = STALE_AFTER_SECONDS,
    ) -> None:
        self.repository = repository
        self.codec = codec
        self.stale_after_seconds = stale_after_seconds

    async def execute(
        self,
        zones: list[tuple[int, int]],
        *,
        service: str | None = None,
        window_minutes: int = DEFAULT_WINDOW_MINUTES,
        now: datetime | None = None,
    ) -> dict[int, ZonePressure]:
        """`zones` = (zone id, zone version). Returns one ZonePressure per zone id."""
        if not 1 <= window_minutes <= MAX_WINDOW_MINUTES:
            raise PressureQueryError(f"window_minutes must be between 1 and {MAX_WINDOW_MINUTES}", "window_minutes")
        if service is not None and service not in SERVICES:
            raise PressureQueryError("service must be go, send, food (or diddigo, ...)", "service")
        now = now or datetime.now(UTC)
        producers = list(PRODUCERS) if service is None else [SERVICES[service]]
        zone_ids = sorted({zone_id for zone_id, _ in zones})
        if not zone_ids:
            return {}
        versions = dict(zones)

        end = now.replace(second=0, microsecond=0)
        series_start = end - timedelta(minutes=window_minutes + SMOOTHING_STEPS - 1)
        totals = await self.repository.zone_window_totals(zone_ids, producers, series_start, end)
        last_end = await self.repository.last_window_end(producers)
        stale = last_end is None or (now - last_end).total_seconds() > self.stale_after_seconds
        baselines = await self._baselines(zone_ids, versions, producers, now)

        by_zone: dict[int, list[ZoneWindowTotal]] = {zone_id: [] for zone_id in zone_ids}
        for total in totals:
            by_zone[total.zone_id].append(total)
        return {
            zone_id: self._pressure(
                zone_id, by_zone[zone_id], baselines.get(zone_id), window_minutes, end, last_end, stale
            )
            for zone_id in zone_ids
        }

    def _pressure(
        self,
        zone_id: int,
        totals: list[ZoneWindowTotal],
        baseline: Baseline | None,
        window_minutes: int,
        end_of_series: datetime,
        last_end: datetime | None,
        stale: bool,
    ) -> ZonePressure:
        demand_by_window: dict[datetime, int] = {}
        supply_by_window: dict[datetime, int] = {}
        for item in totals:
            target = demand_by_window if item.kind == "demand" else supply_by_window
            target[item.window_start] = target.get(item.window_start, 0) + item.total

        def at(step: int) -> tuple[int, int, int]:
            """(demand, supply, samples) for the window of W minutes that ends `step` minutes ago."""
            end = end_of_series - timedelta(minutes=step)
            start = end - timedelta(minutes=window_minutes)
            demand = sum(v for ws, v in demand_by_window.items() if start <= ws < end)
            supply_windows = sorted(ws for ws in supply_by_window if start <= ws < end)
            supply = supply_by_window[supply_windows[-1]] if supply_windows else 0
            samples = len({ws for ws in (*demand_by_window, *supply_by_window) if start <= ws < end})
            return demand, supply, samples

        demand, supply, samples = at(0)
        ratio = demand / supply if supply > 0 else None
        steps = []
        for step in range(SMOOTHING_STEPS):
            d, s, _ = at(step)
            if s > 0:
                steps.append(d / s)
        smoothed = round(sum(steps) / len(steps), 2) if steps else None
        vs_baseline = None
        if baseline is not None and baseline.demand_per_hour > 0:
            vs_baseline = round(demand * 60 / window_minutes / baseline.demand_per_hour, 2)
        return ZonePressure(
            zone_id=zone_id,
            window_minutes=window_minutes,
            demand=demand,
            supply=supply,
            ratio=None if ratio is None else round(ratio, 2),
            supply_zero=supply == 0,
            ratio_smoothed=smoothed,
            baseline=baseline,
            vs_baseline=vs_baseline,
            samples=samples,
            confidence=self._confidence(samples, demand, supply, window_minutes),
            as_of=last_end,
            stale=stale,
        )

    @staticmethod
    def _confidence(samples: int, demand: int, supply: int, window_minutes: int) -> str:
        if samples < max(2, window_minutes // 2) or demand + supply < LOW_MIN_DEMAND_PLUS_SUPPLY:
            return "low"
        if samples >= window_minutes and demand >= HIGH_MIN_DEMAND:
            return "high"
        return "medium"

    async def _weights(self, zone_ids: list[int], versions: dict[int, int]) -> dict[int, dict[str, float]]:
        missing = [z for z in zone_ids if (z, versions[z]) not in _WEIGHT_CACHE]
        if missing:
            if len(_WEIGHT_CACHE) > 500:
                _WEIGHT_CACHE.clear()
            for zone_id, cells in (await self.repository.zone_cells(missing)).items():
                counts: dict[str, int] = {}
                for cell in cells:
                    parent = self.codec.parent(cell, 8)
                    counts[parent] = counts.get(parent, 0) + 1
                _WEIGHT_CACHE[(zone_id, versions[zone_id])] = {
                    parent: min(1.0, n / CHILDREN_PER_RES8_CELL) for parent, n in counts.items()
                }
        return {z: _WEIGHT_CACHE[(z, versions[z])] for z in zone_ids}

    async def _baselines(
        self,
        zone_ids: list[int],
        versions: dict[int, int],
        producers: list[str],
        now: datetime,
    ) -> dict[int, Baseline]:
        weights = await self._weights(zone_ids, versions)
        hour = now.replace(minute=0, second=0, microsecond=0)
        hours = [hour - timedelta(weeks=week) for week in range(1, BASELINE_WEEKS + 1)]
        all_cells = sorted({cell for w in weights.values() for cell in w})
        rows = await self.repository.hourly_totals(all_cells, hours, producers)
        by_cell: dict[str, list[HourlyTotal]] = {}
        for row in rows:
            by_cell.setdefault(row.cell, []).append(row)
        result: dict[int, Baseline] = {}
        for zone_id, zone_weights in weights.items():
            demand_by_hour: dict[datetime, float] = {}
            supply_by_hour: dict[datetime, float] = {}
            seen_hours: set[datetime] = set()
            for cell, weight in zone_weights.items():
                for row in by_cell.get(cell, []):
                    seen_hours.add(row.hour_start)
                    if row.kind == "demand":
                        demand_by_hour[row.hour_start] = demand_by_hour.get(row.hour_start, 0.0) + row.total * weight
                    elif row.samples:
                        supply_by_hour[row.hour_start] = (
                            supply_by_hour.get(row.hour_start, 0.0) + row.total / row.samples * weight
                        )
            if not seen_hours:
                continue
            weeks = len(seen_hours)
            result[zone_id] = Baseline(
                demand_per_hour=round(sum(demand_by_hour.get(h, 0.0) for h in seen_hours) / weeks, 1),
                supply=round(sum(supply_by_hour.values()) / weeks, 1) if supply_by_hour else None,
                weeks=weeks,
            )
        return result
