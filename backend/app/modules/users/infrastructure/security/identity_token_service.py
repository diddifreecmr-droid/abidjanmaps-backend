from dataclasses import dataclass

import jwt
from jwt.exceptions import PyJWKClientConnectionError, PyJWKClientError

from app.shared.configuration.settings import settings
from app.shared.infrastructure.jwks_client import CorrelatedJWKClient


IDENTITY_ADMIN_ROLE = "admin"
_REQUIRED_CLAIMS = ["exp", "iat", "sub", "iss", "role"]

_jwk_client: CorrelatedJWKClient | None = None
_jwk_client_url: str | None = None


@dataclass(frozen=True)
class IdentityAdminClaims:
    subject: str


def _get_jwk_client(jwks_url: str) -> CorrelatedJWKClient:
    # One client per URL so the key cache is reused between requests.
    global _jwk_client, _jwk_client_url
    if _jwk_client is None or _jwk_client_url != jwks_url:
        _jwk_client = CorrelatedJWKClient(jwks_url, cache_keys=True, lifespan=3600)
        _jwk_client_url = jwks_url
    return _jwk_client


def decode_identity_admin_token(token: str) -> IdentityAdminClaims | None:
    """Return the claims of an active DiddiFreeID admin user token, else None.

    DiddiFreeID user tokens carry no `aud`, so none is required. Service tokens
    (`token_type=service`) are never accepted here.
    """
    jwks_url = settings.identity_jwks_url
    if not jwks_url:
        return None
    try:
        signing_key = _get_jwk_client(jwks_url).get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            issuer=settings.identity_issuer,
            options={"require": _REQUIRED_CLAIMS, "verify_aud": False},
        )
    except (PyJWKClientConnectionError, PyJWKClientError, jwt.InvalidTokenError):
        return None

    if claims.get("token_type") == "service":
        return None
    if claims.get("role") != IDENTITY_ADMIN_ROLE or claims.get("status") != "active":
        return None
    return IdentityAdminClaims(subject=str(claims["sub"]))
