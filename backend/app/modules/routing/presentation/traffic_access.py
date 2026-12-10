"""Who may ask for the paid traffic time on POST /route (ticket 380).

`traffic=true` costs a Google call. TRAFFIC_TOKEN_MODE decides what happens to a caller
without a valid service token that has the route-reading scope:
  off      nothing is checked
  log      the call goes through, a warning `traffic.access outcome=would_refuse` is logged
  enforce  the call is refused with 401/403
A request without `traffic=true` is never checked.
"""

import logging
from typing import Annotated

from fastapi import Depends, Header, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.security import HTTPAuthorizationCredentials

from app.modules.integrations.presentation.auth import (
    decode_identity_service_token,
    service_bearer_scheme,
)
from app.modules.routing.presentation.schemas import RouteRequestSchema
from app.shared.configuration.settings import settings

TRAFFIC_SCOPE = "diddimap:routing:read"
logger = logging.getLogger("abidjanmaps.route")


def _refusal(status_code: int, code: str, message: str) -> HTTPException:
    headers = {"WWW-Authenticate": "Bearer"} if status_code == 401 else None
    return HTTPException(
        status_code=status_code, detail={"code": code, "message": message}, headers=headers
    )


async def check_traffic_access(
    payload: RouteRequestSchema,
    credentials: HTTPAuthorizationCredentials | None = Depends(service_bearer_scheme),
    x_client_id: Annotated[str | None, Header(alias="X-Client-ID")] = None,
) -> None:
    mode = settings.traffic_token_mode
    if not payload.traffic or mode == "off":
        return

    failure: HTTPException | None = None
    if credentials is None or x_client_id is None:
        failure = _refusal(
            401, "authentication_required", "A service token is required for traffic=true"
        )
    elif not settings.identity_jwks_url:
        failure = _refusal(401, "authentication_required", "Service tokens are not configured")
    else:
        try:
            client = await run_in_threadpool(
                decode_identity_service_token,
                credentials.credentials,
                x_client_id=x_client_id,
                required_scopes=frozenset({TRAFFIC_SCOPE}),
            )
        except HTTPException as exc:
            failure = exc
        else:
            logger.info("traffic.access outcome=allowed client=%s", client.client_id)
            return

    code = failure.detail.get("code") if isinstance(failure.detail, dict) else "unknown"
    if mode == "log":
        logger.warning(
            "traffic.access outcome=would_refuse reason=%s client=%s", code, x_client_id or "-"
        )
        return
    logger.warning("traffic.access outcome=refused reason=%s client=%s", code, x_client_id or "-")
    raise failure
