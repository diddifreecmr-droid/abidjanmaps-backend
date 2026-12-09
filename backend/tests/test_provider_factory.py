import pytest

from app.main import create_app
from app.modules.routing.infrastructure.osrm.engine import OSRMRoutingEngine
from app.modules.routing.infrastructure.provider_factory import (
    UnknownProviderError,
    build_routing_engine,
    build_traffic_estimator,
    validate_provider_settings,
)
from app.shared.configuration.settings import settings


def test_default_routing_engine_is_osrm() -> None:
    assert isinstance(build_routing_engine(), OSRMRoutingEngine)
    assert isinstance(build_routing_engine("OSRM"), OSRMRoutingEngine)


def test_routing_engine_follows_the_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "routing_provider", "osrm")
    assert isinstance(build_routing_engine(), OSRMRoutingEngine)


def test_unknown_routing_provider_is_refused_with_the_known_names() -> None:
    with pytest.raises(UnknownProviderError, match="osrm"):
        build_routing_engine("mapquest")


def test_default_traffic_provider_gives_no_estimator() -> None:
    assert build_traffic_estimator() is None
    assert build_traffic_estimator("none") is None


def test_unknown_traffic_provider_is_refused() -> None:
    with pytest.raises(UnknownProviderError, match="none"):
        build_traffic_estimator("waze")


def test_startup_fails_on_an_unknown_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "routing_provider", "typo")
    with pytest.raises(UnknownProviderError):
        validate_provider_settings()
    with pytest.raises(UnknownProviderError):
        create_app()


def test_provider_override_is_off_by_default() -> None:
    assert settings.allow_provider_override is False
