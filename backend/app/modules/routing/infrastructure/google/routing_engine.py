import logging
import time

from app.modules.routing.application.ports.routing_engine import RoutingEngine
from app.modules.routing.domain.entities.coordinate import Coordinate
from app.modules.routing.domain.entities.route import Route
from app.modules.routing.infrastructure.google.routes_client import (
    GoogleRoutesClient,
    GoogleRoutesError,
)
from app.shared.domain.exceptions import (
    InvalidProfileError,
    InvalidRoutingResponseError,
    NoRouteFoundError,
    RoutingEngineUnavailableError,
    RoutingTimeoutError,
)

logger = logging.getLogger("abidjanmaps.google")

# Only profiles with a known Google travel mode. Motorcycle (TWO_WHEELER) is NOT mapped:
# whether Google offers it in Cote d'Ivoire is not verified, so it is refused, never
# silently replaced by a car route.
_TRAVEL_MODES = {"car": "DRIVE", "truck": "DRIVE"}

_UNAVAILABLE = {"network_error", "server_error", "quota", "auth"}


class GoogleRoutingEngine(RoutingEngine):
    """Pure Google route: geometry, distance and duration all come from Google."""

    def __init__(self, client: GoogleRoutesClient) -> None:
        self._client = client

    async def calculate_route(self, start: Coordinate, end: Coordinate, profile: str) -> Route:
        return (await self._routes(start, end, profile, alternatives=False))[0]

    async def calculate_routes(
        self, start: Coordinate, end: Coordinate, profile: str, max_alternatives: int = 3
    ) -> list[Route]:
        return (await self._routes(start, end, profile, alternatives=True))[:max_alternatives]

    async def _routes(
        self, start: Coordinate, end: Coordinate, profile: str, *, alternatives: bool
    ) -> list[Route]:
        travel_mode = _TRAVEL_MODES.get(profile)
        if travel_mode is None:
            raise InvalidProfileError(f"Profile {profile!r} is not supported by the google provider")
        started = time.perf_counter()
        try:
            found = await self._client.compute_routes(start, end, travel_mode, alternatives=alternatives)
        except GoogleRoutesError as exc:
            self._log(exc.reason, started)
            raise self._domain_error(exc.reason) from exc
        if not found:
            self._log("no_route", started)
            raise NoRouteFoundError("No route found")
        self._log("ok", started)
        return [
            Route(
                geometry=item.geometry,
                distance_m=item.distance_m,
                duration_s=item.duration_s,
                provider="google",
            )
            for item in found
        ]

    @staticmethod
    def _domain_error(reason: str) -> Exception:
        if reason == "timeout":
            return RoutingTimeoutError("Google timed out")
        if reason in _UNAVAILABLE:
            return RoutingEngineUnavailableError("Google routing unavailable")
        return InvalidRoutingResponseError("Invalid Google response")

    @staticmethod
    def _log(outcome: str, started: float) -> None:
        logger.log(
            logging.INFO if outcome == "ok" else logging.WARNING,
            "routing.google.call outcome=%s duration_ms=%.1f",
            outcome,
            (time.perf_counter() - started) * 1000,
        )
