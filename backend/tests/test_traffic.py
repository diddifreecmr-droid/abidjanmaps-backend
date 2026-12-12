from datetime import datetime, timezone
import asyncio
import logging

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.modules.routing.application.ports.traffic_estimator import (
    TrafficEstimate,
    TrafficEstimator,
    TrafficUnavailable,
)
from app.modules.routing.application.use_cases.calculate_route import CalculateRoute
from app.modules.routing.domain.entities.coordinate import Coordinate
from app.modules.routing.domain.entities.price import Price
from app.modules.routing.domain.entities.route import Route
from app.modules.routing.infrastructure.google import routes_client as routes_client_module
from app.modules.routing.infrastructure.google.routes_client import (
    GoogleRoutesClient,
    ProviderConfigurationError,
)
from app.modules.routing.infrastructure.google.traffic_estimator import GoogleTrafficEstimator
from app.modules.routing.infrastructure.provider_factory import (
    TRAFFIC_ESTIMATORS,
    validate_provider_settings,
)
from app.modules.routing.presentation.route_api import get_calculate_route_use_case
from app.shared.configuration.settings import settings

client = TestClient(app)
REAL_ASYNC_CLIENT = httpx.AsyncClient
START = Coordinate(lat=5.3329, lng=-4.02003)
END = Coordinate(lat=5.33892, lng=-3.97754)
KEY = "test-key-should-never-be-logged"
BODY = {
    "start": {"lat": 5.3329, "lng": -4.02003},
    "end": {"lat": 5.33892, "lng": -3.97754},
    "profile": "car",
}


class FakeEngine:
    async def calculate_route(self, start, end, profile) -> Route:
        return Route(
            geometry={"type": "LineString", "coordinates": [[-4.02, 5.33], [-3.97, 5.34]]},
            distance_m=1450,
            duration_s=360,
        )


class FakePricing:
    def calculate_price(self, distance_m, duration_s, profile) -> Price:
        return Price(amount=1100)


class FakeCoverage:
    def is_covered(self, coordinate) -> bool:
        return True


class FixedEstimator(TrafficEstimator):
    def __init__(self, duration_s: int | None, free_flow_s: int | None = None) -> None:
        self.duration_s = duration_s
        self.free_flow_s = free_flow_s
        self.calls = 0

    async def estimate(self, start, end, profile):
        self.calls += 1
        if self.duration_s is None:
            return None
        return TrafficEstimate(
            duration_s=self.duration_s,
            free_flow_duration_s=self.free_flow_s,
            source="fake",
            measured_at=MEASURED_AT,
        )


MEASURED_AT = datetime(2026, 12, 11, 12, 24, 11, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    app.dependency_overrides[get_calculate_route_use_case] = lambda: CalculateRoute(
        routing_engine=FakeEngine(), pricing_service=FakePricing(), coverage_service=FakeCoverage()
    )
    monkeypatch.setattr(settings, "traffic_provider", "none")
    monkeypatch.setattr(settings, "allow_provider_override", False)
    yield
    app.dependency_overrides.clear()


def _register(monkeypatch, name: str, estimator: TrafficEstimator) -> None:
    monkeypatch.setitem(TRAFFIC_ESTIMATORS, name, lambda: estimator)


def test_without_traffic_the_answer_is_the_same_plus_two_null_fields() -> None:
    response = client.post("/api/v1/route", json=BODY)

    body = response.json()
    assert response.status_code == 200
    assert body["route"]["duration_s"] == 360
    assert body["traffic_duration_s"] is None
    assert body["traffic_delay_ratio"] is None
    assert body["traffic_source"] is None and body["traffic_measured_at"] is None
    assert body["traffic_status"] == "not_requested"


def test_traffic_time_comes_next_to_the_normal_time(monkeypatch) -> None:
    estimator = FixedEstimator(540, free_flow_s=450)
    _register(monkeypatch, "fake", estimator)
    monkeypatch.setattr(settings, "traffic_provider", "fake")

    body = client.post("/api/v1/route", json={**BODY, "traffic": True}).json()

    assert body["route"]["duration_s"] == 360  # normal time untouched
    assert body["traffic_duration_s"] == 540
    assert body["traffic_free_flow_duration_s"] == 450
    assert body["traffic_delay_ratio"] == 1.2  # 540 / 450, Google vs Google, NOT 540 / 360
    assert body["traffic_source"] == "fake"
    assert body["traffic_measured_at"] == "2026-12-11T12:24:11Z"
    assert body["traffic_status"] == "ok"
    assert body["price"]["amount"] == 1100  # price logic untouched


def test_estimator_failure_does_not_fail_the_quote(monkeypatch) -> None:
    _register(monkeypatch, "fake", FixedEstimator(None))
    monkeypatch.setattr(settings, "traffic_provider", "fake")

    response = client.post("/api/v1/route", json={**BODY, "traffic": True})

    assert response.status_code == 200
    assert response.json()["traffic_duration_s"] is None
    assert response.json()["traffic_delay_ratio"] is None
    assert response.json()["traffic_status"] == "unavailable"


def test_traffic_asked_but_no_provider_configured_is_unavailable() -> None:
    body = client.post("/api/v1/route", json={**BODY, "traffic": True}).json()

    assert body["traffic_status"] == "unavailable"
    assert body["route"]["duration_s"] == 360


def test_request_provider_is_ignored_when_override_is_off(monkeypatch) -> None:
    other = FixedEstimator(700)
    _register(monkeypatch, "other", other)
    monkeypatch.setattr(settings, "traffic_provider", "none")

    body = client.post("/api/v1/route", json={**BODY, "traffic": True, "traffic_provider": "other"}).json()

    assert other.calls == 0
    assert body["traffic_status"] == "unavailable"


def test_request_provider_is_used_when_override_is_allowed(monkeypatch) -> None:
    other = FixedEstimator(700)
    _register(monkeypatch, "other", other)
    monkeypatch.setattr(settings, "allow_provider_override", True)

    body = client.post("/api/v1/route", json={**BODY, "traffic": True, "traffic_provider": "Other"}).json()

    assert other.calls == 1
    assert body["traffic_duration_s"] == 700


def test_unknown_request_provider_is_a_422_when_override_is_allowed(monkeypatch) -> None:
    monkeypatch.setattr(settings, "allow_provider_override", True)

    response = client.post("/api/v1/route", json={**BODY, "traffic": True, "traffic_provider": "waze"})

    assert response.status_code == 422
    assert response.json()["code"] == "unknown_provider"


def test_google_is_not_called_without_traffic(monkeypatch) -> None:
    estimator = FixedEstimator(1)
    _register(monkeypatch, "fake", estimator)
    monkeypatch.setattr(settings, "traffic_provider", "fake")

    client.post("/api/v1/route", json=BODY)

    assert estimator.calls == 0


# ---- Google client and estimator -----------------------------------------------------


def _google(monkeypatch, handler) -> GoogleTrafficEstimator:
    def make_client(**kwargs):
        return REAL_ASYNC_CLIENT(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(routes_client_module.httpx, "AsyncClient", make_client)
    return GoogleTrafficEstimator(
        GoogleRoutesClient(api_key=KEY, base_url="https://routes.test", timeout_s=1)
    )


class FailingEstimator(TrafficEstimator):
    async def estimate(self, start, end, profile):
        return TrafficUnavailable(reason="quota")


def test_unavailable_answer_says_why(monkeypatch) -> None:
    _register(monkeypatch, "fake", FailingEstimator())
    monkeypatch.setattr(settings, "traffic_provider", "fake")

    body = client.post("/api/v1/route", json={**BODY, "traffic": True}).json()

    assert body["traffic_status"] == "unavailable"
    assert body["traffic_reason"] == "quota"
    assert body["traffic_duration_s"] is None and body["traffic_measured_at"] is None


def test_reason_is_null_when_ok_or_not_requested(monkeypatch) -> None:
    _register(monkeypatch, "fake", FixedEstimator(540, free_flow_s=450))
    monkeypatch.setattr(settings, "traffic_provider", "fake")

    ok = client.post("/api/v1/route", json={**BODY, "traffic": True}).json()
    plain = client.post("/api/v1/route", json=BODY).json()

    assert ok["traffic_reason"] is None and plain["traffic_reason"] is None


def test_ratio_is_null_when_google_gives_no_free_flow_time(monkeypatch) -> None:
    _register(monkeypatch, "fake", FixedEstimator(540))  # no free-flow time
    monkeypatch.setattr(settings, "traffic_provider", "fake")

    body = client.post("/api/v1/route", json={**BODY, "traffic": True}).json()

    assert body["traffic_duration_s"] == 540
    assert body["traffic_free_flow_duration_s"] is None
    assert body["traffic_delay_ratio"] is None  # never falls back on the OSRM duration


def test_google_request_shape_and_duration_parsing(monkeypatch) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"routes": [{"duration": "480s", "staticDuration": "400s"}]})

    estimate = asyncio.run(_google(monkeypatch, handler).estimate(START, END, "car"))

    assert estimate.duration_s == 480 and estimate.free_flow_duration_s == 400
    assert estimate.source == "google"
    assert abs((datetime.now(timezone.utc) - estimate.measured_at).total_seconds()) < 5
    request = seen[0]
    assert str(request.url) == "https://routes.test/directions/v2:computeRoutes"
    assert request.headers["X-Goog-FieldMask"] == "routes.duration,routes.staticDuration"
    assert request.headers["X-Goog-Api-Key"] == KEY
    assert KEY not in str(request.url)
    sent = request.read().decode()
    assert '"TRAFFIC_AWARE"' in sent and '"DRIVE"' in sent


@pytest.mark.parametrize(
    ("response", "reason"),
    [
        (httpx.Response(429), "quota"),
        (httpx.Response(403), "auth"),
        (httpx.Response(503), "server_error"),
        (httpx.Response(400), "bad_request"),
        (httpx.Response(200, json={"routes": []}), "invalid_response"),
        (httpx.Response(200, text="not json"), "invalid_response"),
    ],
)
def test_google_failures_give_no_estimate_and_a_logged_reason(
    monkeypatch, caplog, response, reason
) -> None:
    estimator = _google(monkeypatch, lambda request: response)

    with caplog.at_level(logging.INFO, logger="abidjanmaps.google"):
        assert asyncio.run(estimator.estimate(START, END, "car")) == TrafficUnavailable(reason)

    assert f"outcome={reason}" in caplog.text
    assert KEY not in caplog.text


def test_google_timeout_gives_no_estimate(monkeypatch, caplog) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with caplog.at_level(logging.INFO, logger="abidjanmaps.google"):
        assert asyncio.run(_google(monkeypatch, handler).estimate(START, END, "car")) == TrafficUnavailable("timeout")

    assert "outcome=timeout" in caplog.text


def test_motorcycle_is_unavailable_and_makes_no_call(monkeypatch) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"routes": [{"duration": "1s"}]})

    assert asyncio.run(_google(monkeypatch, handler).estimate(START, END, "motorcycle")) == TrafficUnavailable("unsupported_profile")
    assert calls == []


def test_google_without_a_key_is_a_configuration_error(monkeypatch) -> None:
    monkeypatch.setattr(settings, "google_maps_api_key", None)

    with pytest.raises(ProviderConfigurationError):
        GoogleRoutesClient.from_settings()
    monkeypatch.setattr(settings, "traffic_provider", "google")
    with pytest.raises(ProviderConfigurationError):
        validate_provider_settings()
