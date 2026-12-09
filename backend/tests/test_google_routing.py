import asyncio
import logging

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.modules.routing.application.services.route_enrichment_models import RouteEnrichmentDetail
from app.modules.routing.application.services.route_scoring import RouteLocalFactors
from app.modules.routing.domain.entities.coordinate import Coordinate
from app.modules.routing.domain.entities.route import Route
from app.modules.routing.infrastructure.google import routes_client as routes_client_module
from app.modules.routing.infrastructure.google.routes_client import GoogleRoutesClient
from app.modules.routing.infrastructure.google.routing_engine import GoogleRoutingEngine
from app.modules.routing.infrastructure.provider_factory import ROUTING_ENGINES
from app.modules.routing.presentation.proposal_api import get_route_enrichment_service
from app.shared.configuration.settings import settings
from app.shared.domain.exceptions import (
    InvalidProfileError,
    InvalidRoutingResponseError,
    NoRouteFoundError,
    RoutingEngineUnavailableError,
    RoutingTimeoutError,
)

client = TestClient(app)
REAL_ASYNC_CLIENT = httpx.AsyncClient
START = Coordinate(lat=5.3329, lng=-4.02003)
END = Coordinate(lat=5.33892, lng=-3.97754)
KEY = "test-key-should-never-be-logged"
LINE = {"type": "LineString", "coordinates": [[-4.02, 5.33], [-3.99, 5.335], [-3.97, 5.34]]}
GOOGLE_BODY = {
    "routes": [
        {"duration": "420s", "distanceMeters": 5200, "polyline": {"geoJsonLinestring": LINE}},
        {"duration": "500s", "distanceMeters": 5900, "polyline": {"geoJsonLinestring": LINE}},
    ]
}
BODY = {
    "start": {"lat": 5.3329, "lng": -4.02003},
    "end": {"lat": 5.33892, "lng": -3.97754},
    "profile": "car",
}


def _engine(monkeypatch, handler) -> GoogleRoutingEngine:
    def make_client(**kwargs):
        return REAL_ASYNC_CLIENT(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(routes_client_module.httpx, "AsyncClient", make_client)
    return GoogleRoutingEngine(GoogleRoutesClient(api_key=KEY, base_url="https://routes.test", timeout_s=1))


# ---- Google engine ---------------------------------------------------------------------


def test_google_route_is_pure_google_and_asks_for_geojson(monkeypatch) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=GOOGLE_BODY)

    route = asyncio.run(_engine(monkeypatch, handler).calculate_route(START, END, "car"))

    assert route == Route(geometry=LINE, distance_m=5200, duration_s=420, provider="google")
    request = seen[0]
    assert request.headers["X-Goog-FieldMask"] == "routes.duration,routes.distanceMeters,routes.polyline.geoJsonLinestring"
    assert request.headers["X-Goog-Api-Key"] == KEY and KEY not in str(request.url)
    sent = request.read().decode()
    assert '"GEO_JSON_LINESTRING"' in sent and '"TRAFFIC_UNAWARE"' in sent and '"DRIVE"' in sent
    assert "computeAlternativeRoutes" not in sent


def test_google_alternatives(monkeypatch) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=GOOGLE_BODY)

    routes = asyncio.run(_engine(monkeypatch, handler).calculate_routes(START, END, "car", max_alternatives=1))

    assert [route.distance_m for route in routes] == [5200]
    assert '"computeAlternativeRoutes":true' in seen[0].read().decode().replace(" ", "")


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (httpx.Response(429), RoutingEngineUnavailableError),
        (httpx.Response(403), RoutingEngineUnavailableError),
        (httpx.Response(503), RoutingEngineUnavailableError),
        (httpx.Response(400), InvalidRoutingResponseError),
        (httpx.Response(200, text="nope"), InvalidRoutingResponseError),
        (httpx.Response(200, json={"routes": [{"duration": "1s", "distanceMeters": 1}]}), InvalidRoutingResponseError),
        (httpx.Response(200, json={"routes": []}), NoRouteFoundError),
    ],
)
def test_google_errors_become_the_routing_errors_no_silent_switch(monkeypatch, caplog, response, error) -> None:
    engine = _engine(monkeypatch, lambda request: response)

    with caplog.at_level(logging.INFO, logger="abidjanmaps.google"), pytest.raises(error):
        asyncio.run(engine.calculate_route(START, END, "car"))

    assert "routing.google.call" in caplog.text and KEY not in caplog.text


def test_google_timeout(monkeypatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(RoutingTimeoutError):
        asyncio.run(_engine(monkeypatch, handler).calculate_route(START, END, "car"))


def test_motorcycle_is_refused_not_replaced_by_a_car_route(monkeypatch) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=GOOGLE_BODY)

    with pytest.raises(InvalidProfileError, match="motorcycle"):
        asyncio.run(_engine(monkeypatch, handler).calculate_route(START, END, "motorcycle"))
    assert calls == []


# ---- provider choice through the real dependency (no override of the use case) ------------


class FakeEngine:
    def __init__(self, provider: str) -> None:
        self.provider = provider

    async def calculate_route(self, start, end, profile) -> Route:
        return Route(geometry=LINE, distance_m=1450, duration_s=360, provider=self.provider)

    async def calculate_routes(self, start, end, profile, max_alternatives=3) -> list[Route]:
        return [
            Route(geometry=LINE, distance_m=1450, duration_s=360, provider=self.provider),
            Route(geometry=LINE, distance_m=1600, duration_s=420, provider=self.provider),
        ]


class FakeEnrichment:
    def __init__(self) -> None:
        self.calls = 0

    async def build_detail_from_route_geometry(self, geometry, vehicle):
        self.calls += 1
        return RouteEnrichmentDetail(factors=RouteLocalFactors())


@pytest.fixture
def providers(monkeypatch):
    monkeypatch.setitem(ROUTING_ENGINES, "osrm", lambda: FakeEngine("osrm"))
    monkeypatch.setitem(ROUTING_ENGINES, "google", lambda: FakeEngine("google"))
    monkeypatch.setattr(settings, "routing_provider", "osrm")
    monkeypatch.setattr(settings, "allow_provider_override", False)
    enrichment = FakeEnrichment()
    app.dependency_overrides[get_route_enrichment_service] = lambda: enrichment
    yield enrichment
    app.dependency_overrides.clear()


def test_default_provider_is_osrm(providers) -> None:
    assert client.post("/api/v1/route", json=BODY).json()["provider"] == "osrm"


def test_settings_choose_google(providers, monkeypatch) -> None:
    monkeypatch.setattr(settings, "routing_provider", "google")

    body = client.post("/api/v1/route", json=BODY).json()

    assert body["provider"] == "google"
    assert body["route"]["distance_m"] == 1450


def test_request_provider_counts_only_when_override_is_allowed(providers, monkeypatch) -> None:
    ignored = client.post("/api/v1/route", json={**BODY, "routing_provider": "google"}).json()
    assert ignored["provider"] == "osrm"

    monkeypatch.setattr(settings, "allow_provider_override", True)
    used = client.post("/api/v1/route", json={**BODY, "routing_provider": "Google"}).json()
    assert used["provider"] == "google"

    unknown = client.post("/api/v1/route", json={**BODY, "routing_provider": "mapquest"})
    assert (unknown.status_code, unknown.json()["code"]) == (422, "unknown_provider")


def test_google_without_a_key_is_a_503_not_a_silent_osrm_route(providers, monkeypatch) -> None:
    from app.modules.routing.infrastructure.provider_factory import build_routing_engine  # noqa: F401

    monkeypatch.undo()  # drop the fake registry entries, keep the real "google" factory
    monkeypatch.setattr(settings, "routing_provider", "google")
    monkeypatch.setattr(settings, "google_maps_api_key", None)

    response = client.post("/api/v1/route", json=BODY)

    assert response.status_code == 503
    assert response.json()["code"] == "routing_engine_unavailable"


def test_proposals_with_osrm_are_enriched_as_before(providers) -> None:
    body = client.post("/api/v1/routes/proposals", json=BODY).json()

    assert body["provider"] == "osrm" and body["enrichment_status"] == "applied"
    assert providers.calls == 2
    assert body["proposals"][0]["enrichment"] is not None
    assert body["proposals"][0]["score_breakdown"]["vehicle_constraints"]["eligible"] is True


@pytest.mark.parametrize("path", ["/api/v1/routes/proposals", "/api/v1/routes/proposals/detail"])
def test_proposals_with_google_skip_enrichment_and_say_so(providers, monkeypatch, path) -> None:
    monkeypatch.setattr(settings, "routing_provider", "google")

    body = client.post(path, json={**BODY, "vehicle_width_m": 2.0}).json()

    assert body["provider"] == "google" and body["enrichment_status"] == "skipped"
    assert providers.calls == 0  # the OSM roads table is not used for Google geometry
    proposal = body["proposals"][0]
    assert proposal["enrichment"] is None
    constraints = proposal["score_breakdown"]["vehicle_constraints"]
    assert constraints["eligible"] is None and constraints["width_m"] == 2.0  # unknown, not claimed
    assert [item["rank"] for item in body["proposals"]] == [1, 2]


def test_openapi_changes_are_only_additions() -> None:
    schemas = app.openapi()["components"]["schemas"]

    assert "routing_provider" in schemas["RouteRequestSchema"]["properties"]
    assert "provider" in schemas["RouteResponseSchema"]["properties"]
    assert {"provider", "enrichment_status"} <= set(schemas["RouteProposalResponseSchema"]["properties"])
