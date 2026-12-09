from datetime import datetime, timedelta, timezone

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from app.main import app
from app.modules.journeys.presentation.api import get_journey_service
from app.modules.users.infrastructure.security import identity_token_service
from app.shared.configuration.settings import settings
from tests.test_journeys import FakeJourneyService


client = TestClient(app)
PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
ISSUER = "diddifree-id"
SUBJECT = "0b1c2d3e-0000-4000-8000-000000000001"


class _FakeJwkClient:
    def get_signing_key_from_jwt(self, token: str):
        return type("Key", (), {"key": PRIVATE_KEY.public_key()})()


@pytest.fixture(autouse=True)
def identity_setup(monkeypatch):
    monkeypatch.setattr(settings, "identity_jwks_url", "https://identity.test/jwks.json")
    monkeypatch.setattr(settings, "identity_issuer", ISSUER)
    monkeypatch.setattr(identity_token_service, "_get_jwk_client", lambda url: _FakeJwkClient())
    app.dependency_overrides.clear()
    yield
    app.dependency_overrides.clear()


def _token(**overrides) -> str:
    now = datetime.now(timezone.utc)
    claims = {
        "sub": SUBJECT,
        "role": "admin",
        "status": "active",
        "iss": ISSUER,
        "iat": now,
        "exp": now + timedelta(minutes=10),
    }
    claims.update(overrides)
    claims = {key: value for key, value in claims.items() if value is not None}
    return jwt.encode(claims, PRIVATE_KEY, algorithm="RS256", headers={"kid": "k1"})


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class RecordingService(FakeJourneyService):
    review_args: dict | None = None

    async def review_insight(self, **kwargs):
        RecordingService.review_args = kwargs
        return await super().review_insight(**kwargs)


def test_identity_admin_token_reads_the_review_queue() -> None:
    app.dependency_overrides[get_journey_service] = lambda: FakeJourneyService()

    response = client.get("/api/v1/map-trace-insights/review-queue", headers=_auth(_token()))

    assert response.status_code == 200


def test_identity_admin_review_is_recorded_in_the_note_not_in_reviewed_by() -> None:
    RecordingService.review_args = None
    app.dependency_overrides[get_journey_service] = lambda: RecordingService()

    response = client.post(
        "/api/v1/map-trace-insights/3/validate",
        json={"note": "ok terrain"},
        headers=_auth(_token()),
    )

    assert response.status_code == 200
    args = RecordingService.review_args
    assert args["reviewed_by"] is None
    assert args["review_note"] == f"[reviewer: {SUBJECT}@identity.diddifree] ok terrain"


@pytest.mark.parametrize(
    "token",
    [
        _token(role="user"),
        _token(role="service", token_type="service"),
        _token(status="suspended"),
        _token(exp=datetime.now(timezone.utc) - timedelta(minutes=1)),
        _token(iss="someone-else"),
        _token(sub=None),
    ],
    ids=["user-role", "service-token", "inactive", "expired", "wrong-issuer", "no-sub"],
)
def test_identity_tokens_that_are_not_active_admins_are_refused(token: str) -> None:
    app.dependency_overrides[get_journey_service] = lambda: FakeJourneyService()

    response = client.get("/api/v1/map-trace-insights/review-queue", headers=_auth(token))

    assert response.status_code == 401


def test_identity_token_signed_with_another_key_is_refused() -> None:
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.now(timezone.utc)
    forged = jwt.encode(
        {"sub": SUBJECT, "role": "admin", "status": "active", "iss": ISSUER,
         "iat": now, "exp": now + timedelta(minutes=10)},
        other,
        algorithm="RS256",
    )
    app.dependency_overrides[get_journey_service] = lambda: FakeJourneyService()

    response = client.get("/api/v1/map-trace-insights/review-queue", headers=_auth(forged))

    assert response.status_code == 401


def test_identity_token_is_refused_when_no_jwks_url_is_configured(monkeypatch) -> None:
    monkeypatch.setattr(settings, "identity_jwks_url", None)
    app.dependency_overrides[get_journey_service] = lambda: FakeJourneyService()

    response = client.get("/api/v1/map-trace-insights/review-queue", headers=_auth(_token()))

    assert response.status_code == 401


def test_missing_token_is_refused() -> None:
    response = client.get("/api/v1/map-trace-insights/review-queue")

    assert response.status_code == 401
