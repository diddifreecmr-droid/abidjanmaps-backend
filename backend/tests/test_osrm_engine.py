import asyncio
import inspect

import httpx
import pytest

from app.modules.routing.application.ports.routing_engine import RoutingEngine
from app.modules.routing.domain.entities.coordinate import Coordinate
from app.modules.routing.infrastructure.osrm import engine as engine_module
from app.modules.routing.infrastructure.osrm.engine import OSRMRoutingEngine
from app.shared.configuration.settings import settings
from app.shared.domain.exceptions import (
    RoutingEngineUnavailableError,
    RoutingTimeoutError,
)

REAL_ASYNC_CLIENT = httpx.AsyncClient
START = Coordinate(lat=5.3329, lng=-4.02003)
END = Coordinate(lat=5.33892, lng=-3.97754)
OSRM_BODY = {
    "routes": [
        {
            "geometry": {"type": "LineString", "coordinates": [[-4.0, 5.3], [-3.9, 5.4]]},
            "distance": 1450,
            "duration": 360,
        },
        {
            "geometry": {"type": "LineString", "coordinates": [[-4.0, 5.3], [-3.95, 5.35]]},
            "distance": 1600,
            "duration": 400,
        },
    ]
}


def _use_transport(monkeypatch: pytest.MonkeyPatch, handler) -> None:
    def make_client(**kwargs):
        return REAL_ASYNC_CLIENT(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(engine_module.httpx, "AsyncClient", make_client)
    monkeypatch.setattr(settings, "osrm_base_url", "http://osrm:5000")
    monkeypatch.setattr(settings, "osrm_username", None)
    monkeypatch.setattr(settings, "osrm_password", None)


def test_osrm_engine_parses_valid_response(monkeypatch: pytest.MonkeyPatch) -> None:
    _use_transport(monkeypatch, lambda request: httpx.Response(200, json=OSRM_BODY))

    route = asyncio.run(OSRMRoutingEngine().calculate_route(START, END, profile="car"))

    assert route.distance_m == 1450
    assert route.duration_s == 360
    assert route.geometry["type"] == "LineString"


def test_osrm_engine_returns_alternatives(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=OSRM_BODY)

    _use_transport(monkeypatch, handler)

    routes = asyncio.run(OSRMRoutingEngine().calculate_routes(START, END, "car", max_alternatives=2))

    assert [route.distance_m for route in routes] == [1450, 1600]
    assert seen[0].url.params["alternatives"] == "true"


def test_osrm_timeout_and_server_error_keep_their_error_types(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    _use_transport(monkeypatch, timeout)
    with pytest.raises(RoutingTimeoutError):
        asyncio.run(OSRMRoutingEngine().calculate_route(START, END, profile="car"))

    _use_transport(monkeypatch, lambda request: httpx.Response(503))
    with pytest.raises(RoutingEngineUnavailableError):
        asyncio.run(OSRMRoutingEngine().calculate_route(START, END, profile="car"))


def test_routing_calls_are_async_and_never_block_the_event_loop() -> None:
    for method in ("calculate_route", "calculate_routes"):
        assert inspect.iscoroutinefunction(getattr(RoutingEngine, method))
        assert inspect.iscoroutinefunction(getattr(OSRMRoutingEngine, method))
    assert "httpx.get(" not in inspect.getsource(engine_module)
