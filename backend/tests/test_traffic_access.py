"""traffic=true needs a service token with the route-reading scope (ticket 380)."""

import logging
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.main import app
from app.modules.routing.application.use_cases.calculate_route import CalculateRoute
from app.modules.routing.presentation import traffic_access
from app.modules.routing.presentation.route_api import get_calculate_route_use_case
from app.shared.configuration.settings import settings
from tests.test_traffic import BODY, FakeCoverage, FakeEngine, FakePricing

client = TestClient(app)
TRAFFIC = {**BODY, "traffic": True}
AUTH = {"Authorization": "Bearer abc", "X-Client-ID": "diddigo-staging"}


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    app.dependency_overrides[get_calculate_route_use_case] = lambda: CalculateRoute(
        routing_engine=FakeEngine(), pricing_service=FakePricing(), coverage_service=FakeCoverage()
    )
    monkeypatch.setattr(settings, "traffic_provider", "none")
    monkeypatch.setattr(settings, "identity_jwks_url", "https://auth.example/jwks.json")
    yield
    app.dependency_overrides.clear()


def _decoder(monkeypatch, *, error: HTTPException | None = None, seen: list | None = None):
    def fake(token, *, x_client_id, required_scopes, expected_service_name=None):
        if seen is not None:
            seen.append((token, x_client_id, required_scopes))
        if error:
            raise error
        return SimpleNamespace(client_id=x_client_id)

    monkeypatch.setattr(traffic_access, "decode_identity_service_token", fake)


def _mode(monkeypatch, mode):
    monkeypatch.setattr(settings, "traffic_token_mode", mode)


def test_without_traffic_nothing_is_checked_even_when_enforced(monkeypatch):
    _mode(monkeypatch, "enforce")

    assert client.post("/api/v1/route", json=BODY).status_code == 200
    assert client.post("/api/v1/route", json={**BODY, "traffic": False}).status_code == 200


def test_enforce_refuses_traffic_without_a_token(monkeypatch):
    _mode(monkeypatch, "enforce")

    response = client.post("/api/v1/route", json=TRAFFIC)

    assert response.status_code == 401
    assert response.json()["code"] == "authentication_required"


def test_enforce_refuses_a_token_without_the_client_id(monkeypatch):
    _mode(monkeypatch, "enforce")
    _decoder(monkeypatch)

    response = client.post("/api/v1/route", json=TRAFFIC, headers={"Authorization": "Bearer abc"})

    assert response.status_code == 401


def test_enforce_refuses_a_token_with_the_wrong_scope(monkeypatch):
    _mode(monkeypatch, "enforce")
    _decoder(
        monkeypatch,
        error=HTTPException(
            status_code=403,
            detail={"code": "service_scope_invalid", "message": "Service token scope is insufficient"},
        ),
    )

    response = client.post("/api/v1/route", json=TRAFFIC, headers=AUTH)

    assert response.status_code == 403
    assert response.json()["code"] == "service_scope_invalid"


def test_enforce_accepts_a_good_token_and_asks_the_route_reading_scope(monkeypatch):
    _mode(monkeypatch, "enforce")
    seen: list = []
    _decoder(monkeypatch, seen=seen)

    response = client.post("/api/v1/route", json=TRAFFIC, headers=AUTH)

    assert response.status_code == 200
    assert seen == [("abc", "diddigo-staging", frozenset({"diddimap:routing:read"}))]


def test_enforce_without_jwks_configured_refuses(monkeypatch):
    _mode(monkeypatch, "enforce")
    monkeypatch.setattr(settings, "identity_jwks_url", None)

    assert client.post("/api/v1/route", json=TRAFFIC, headers=AUTH).status_code == 401


def test_log_mode_lets_the_call_through_and_warns(monkeypatch, caplog):
    _mode(monkeypatch, "log")

    with caplog.at_level(logging.INFO, logger="abidjanmaps.route"):
        response = client.post("/api/v1/route", json=TRAFFIC)

    assert response.status_code == 200
    assert "traffic.access outcome=would_refuse reason=authentication_required" in caplog.text


def test_log_mode_logs_an_allowed_client(monkeypatch, caplog):
    _mode(monkeypatch, "log")
    _decoder(monkeypatch)

    with caplog.at_level(logging.INFO, logger="abidjanmaps.route"):
        assert client.post("/api/v1/route", json=TRAFFIC, headers=AUTH).status_code == 200

    assert "traffic.access outcome=allowed client=diddigo-staging" in caplog.text


def test_off_mode_checks_nothing(monkeypatch, caplog):
    _mode(monkeypatch, "off")

    with caplog.at_level(logging.INFO, logger="abidjanmaps.route"):
        assert client.post("/api/v1/route", json=TRAFFIC).status_code == 200

    assert "traffic.access" not in caplog.text


def test_default_mode_is_log_and_a_bad_value_is_refused():
    assert type(settings).model_fields["traffic_token_mode"].default == "log"
    with pytest.raises(ValueError):
        type(settings)(traffic_token_mode="sometimes")
