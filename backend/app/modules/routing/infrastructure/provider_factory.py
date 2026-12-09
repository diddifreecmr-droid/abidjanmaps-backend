"""Choose the routing engine and the traffic estimator from settings.

This is composition code: use cases receive the adapter, they never pick it.
A provider name that is not registered is a startup error, never a silent fallback.
"""

import logging
from collections.abc import Callable

from app.modules.routing.application.ports.routing_engine import RoutingEngine
from app.modules.routing.application.ports.traffic_estimator import TrafficEstimator
from app.modules.routing.infrastructure.google.routes_client import GoogleRoutesClient
from app.modules.routing.infrastructure.google.routing_engine import GoogleRoutingEngine
from app.modules.routing.infrastructure.google.traffic_estimator import GoogleTrafficEstimator
from app.modules.routing.infrastructure.osrm.engine import OSRMRoutingEngine
from app.modules.routing.infrastructure.traffic_cache import with_cache
from app.shared.configuration.settings import Settings, settings as default_settings


ROUTING_ENGINES: dict[str, Callable[[], RoutingEngine]] = {
    "osrm": OSRMRoutingEngine,
    "google": lambda: GoogleRoutingEngine(GoogleRoutesClient.from_settings()),
}

# `none` means: no traffic estimator, the traffic time is simply not given.
TRAFFIC_ESTIMATORS: dict[str, Callable[[], TrafficEstimator] | None] = {
    "none": None,
    "google": lambda: with_cache(GoogleTrafficEstimator(GoogleRoutesClient.from_settings()), "google"),
}


logger = logging.getLogger("abidjanmaps.providers")


class UnknownProviderError(ValueError):
    pass


def _unknown(kind: str, name: str, known: list[str]) -> UnknownProviderError:
    return UnknownProviderError(
        f"Unknown {kind} provider {name!r}. Known: {', '.join(sorted(known))}"
    )


def build_routing_engine(provider: str | None = None) -> RoutingEngine:
    name = (provider or default_settings.routing_provider).strip().lower()
    factory = ROUTING_ENGINES.get(name)
    if factory is None:
        raise _unknown("routing", name, list(ROUTING_ENGINES))
    return factory()


def build_traffic_estimator(provider: str | None = None) -> TrafficEstimator | None:
    name = (provider or default_settings.traffic_provider).strip().lower()
    if name not in TRAFFIC_ESTIMATORS:
        raise _unknown("traffic", name, list(TRAFFIC_ESTIMATORS))
    factory = TRAFFIC_ESTIMATORS[name]
    return factory() if factory is not None else None


def choose_routing_provider(requested: str | None, current: Settings | None = None) -> str:
    """The request value only counts when ALLOW_PROVIDER_OVERRIDE is on; else the settings win."""
    current = current or default_settings
    if requested and current.allow_provider_override:
        logger.info("routing provider=%s source=request", requested.strip().lower())
        return requested.strip().lower()
    if requested:
        logger.info("routing provider request value ignored (override not allowed)")
    return current.routing_provider


def choose_traffic_provider(requested: str | None, current: Settings | None = None) -> str:
    """The request value only counts when ALLOW_PROVIDER_OVERRIDE is on; else the settings win."""
    current = current or default_settings
    if requested and current.allow_provider_override:
        logger.info("traffic provider=%s source=request", requested.strip().lower())
        return requested.strip().lower()
    if requested:
        logger.info("traffic provider request value ignored (override not allowed)")
    logger.info("traffic provider=%s source=settings", current.traffic_provider)
    return current.traffic_provider


def validate_provider_settings(current: Settings | None = None) -> None:
    """Fail at startup if a configured provider is unknown."""
    current = current or default_settings
    build_routing_engine(current.routing_provider)
    build_traffic_estimator(current.traffic_provider)
