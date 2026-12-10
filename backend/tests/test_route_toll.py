import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.modules.routing.application.ports.toll_lookup import TollLookup
from app.modules.routing.application.use_cases.calculate_route import CalculateRoute
from app.modules.routing.domain.entities.price import Price
from app.modules.routing.domain.entities.route import Route
from app.modules.routing.presentation.route_api import get_calculate_route_use_case, get_toll_lookup
from app.shared.configuration.settings import settings

client = TestClient(app)
BODY = {
    "start": {"lat": 5.3329, "lng": -4.02003},
    "end": {"lat": 5.33892, "lng": -3.97754},
    "profile": "car",
}


class Engine:
    def __init__(self, provider="osrm"):
        self.provider = provider

    async def calculate_route(self, start, end, profile) -> Route:
        return Route(
            geometry={"type": "LineString", "coordinates": [[-4.02, 5.33], [-3.97, 5.34]]},
            distance_m=1450,
            duration_s=360,
            provider=self.provider,
        )


class Pricing:
    def calculate_price(self, distance_m, duration_s, profile) -> Price:
        return Price(amount=1100)


class Coverage:
    def is_covered(self, coordinate) -> bool:
        return True


class Lookup(TollLookup):
    def __init__(self, answer=True, fail=False):
        self.answer, self.fail, self.calls = answer, fail, 0

    async def is_toll_on_route(self, route_geometry: dict) -> bool:
        self.calls += 1
        if self.fail:
            raise RuntimeError("database down")
        return self.answer


def _setup(lookup: Lookup, provider="osrm") -> None:
    app.dependency_overrides[get_calculate_route_use_case] = lambda: CalculateRoute(
        routing_engine=Engine(provider), pricing_service=Pricing(), coverage_service=Coverage()
    )
    app.dependency_overrides[get_toll_lookup] = lambda: lookup


@pytest.fixture(autouse=True)
def clean():
    yield
    app.dependency_overrides.clear()


def test_toll_on_the_route_gives_the_flat_amount_and_leaves_price_alone():
    _setup(Lookup(True))

    body = client.post("/api/v1/route", json=BODY).json()

    assert body["toll_present"] is True
    assert body["toll_amount_xof"] == 500
    assert body["price"]["amount"] == 1100


def test_no_toll_gives_zero():
    _setup(Lookup(False))

    body = client.post("/api/v1/route", json=BODY).json()

    assert body["toll_present"] is False
    assert body["toll_amount_xof"] == 0


def test_amount_comes_from_the_setting(monkeypatch):
    monkeypatch.setattr(settings, "toll_amount_xof", 750)
    _setup(Lookup(True))

    assert client.post("/api/v1/route", json=BODY).json()["toll_amount_xof"] == 750


def test_a_failing_lookup_does_not_fail_the_quote_and_says_unknown():
    _setup(Lookup(fail=True))

    response = client.post("/api/v1/route", json=BODY)

    assert response.status_code == 200
    assert response.json()["toll_present"] is None
    assert response.json()["toll_amount_xof"] is None
    assert response.json()["route"]["duration_s"] == 360


def test_google_geometry_is_not_matched_against_the_roads_table():
    lookup = Lookup(True)
    _setup(lookup, provider="google")

    body = client.post("/api/v1/route", json=BODY).json()

    assert lookup.calls == 0
    assert body["toll_present"] is None
