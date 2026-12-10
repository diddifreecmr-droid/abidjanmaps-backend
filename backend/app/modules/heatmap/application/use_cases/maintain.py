from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.modules.heatmap.application.ports.geo_activity_repository import GeoActivityRepository

RAW_DAYS = 14
HOURLY_DAYS = 365
INBOX_DAYS = 14
ROLLUP_HOURS_BACK = 3  # late batches (up to 1 hour old) still land in a rolled-up hour


@dataclass(frozen=True)
class MaintenanceResult:
    rolled_up: int
    purged: dict[str, int]


async def run_maintenance(
    repository: GeoActivityRepository, *, now: datetime | None = None
) -> MaintenanceResult:
    now = now or datetime.now(UTC)
    current_hour = now.replace(minute=0, second=0, microsecond=0)
    start = current_hour - timedelta(hours=ROLLUP_HOURS_BACK)
    last = await repository.last_rolled_hour()
    if last is not None and last < start:
        # the worker was stopped for a while: catch up, but never beyond the raw retention
        start = max(last, now - timedelta(days=RAW_DAYS)).replace(minute=0, second=0, microsecond=0)
    rolled = await repository.rollup_hours(start, current_hour + timedelta(hours=1))
    purged = await repository.purge(
        raw_before=now - timedelta(days=RAW_DAYS),
        hourly_before=now - timedelta(days=HOURLY_DAYS),
        inbox_before=now - timedelta(days=INBOX_DAYS),
    )
    return MaintenanceResult(rolled_up=rolled, purged=purged)
