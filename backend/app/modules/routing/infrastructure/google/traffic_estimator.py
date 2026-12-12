import logging
import time
from datetime import datetime, timezone

from app.modules.routing.application.ports.traffic_estimator import (
    TrafficEstimate,
    TrafficEstimator,
    TrafficUnavailable,
)
from app.modules.routing.domain.entities.coordinate import Coordinate
from app.modules.routing.infrastructure.google.routes_client import (
    GoogleRoutesClient,
    GoogleRoutesError,
)

logger = logging.getLogger("abidjanmaps.google")

# Only profiles with a known Google travel mode. Motorcycle is NOT mapped: whether Google
# gives traffic-aware times for two-wheelers in Cote d'Ivoire is not verified, so it is
# "unavailable" instead of a guess.
_TRAVEL_MODES = {"car": "DRIVE", "truck": "DRIVE"}


class GoogleTrafficEstimator(TrafficEstimator):
    def __init__(self, client: GoogleRoutesClient) -> None:
        self._client = client

    async def estimate(
        self, start: Coordinate, end: Coordinate, profile: str
    ) -> TrafficEstimate | TrafficUnavailable | None:
        travel_mode = _TRAVEL_MODES.get(profile)
        if travel_mode is None:
            logger.info("traffic.google.call outcome=unsupported_profile profile=%s", profile)
            return TrafficUnavailable(reason="unsupported_profile")
        started = time.perf_counter()
        try:
            duration_s, free_flow_s = await self._client.traffic_durations(start, end, travel_mode)
        except GoogleRoutesError as exc:
            self._log(exc.reason, started)
            return TrafficUnavailable(reason=exc.reason)
        self._log("ok", started)
        return TrafficEstimate(
            duration_s=duration_s,
            free_flow_duration_s=free_flow_s,
            source="google",
            measured_at=datetime.now(timezone.utc),
        )

    @staticmethod
    def _log(outcome: str, started: float) -> None:
        level = logging.INFO if outcome == "ok" else logging.WARNING
        logger.log(
            level,
            "traffic.google.call outcome=%s duration_ms=%.1f",
            outcome,
            (time.perf_counter() - started) * 1000,
        )
