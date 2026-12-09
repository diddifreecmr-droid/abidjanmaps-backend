from typing import Annotated

from fastapi import Depends, Header, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.integrations.presentation.auth import (
    decode_identity_service_token,
    service_bearer_scheme,
)
from app.modules.users.presentation.dependencies import require_admin_or_identity_admin
from app.modules.zones.application.use_cases.manage_zones import ZoneService
from app.modules.zones.infrastructure.h3_cell_indexer import H3CellIndexer
from app.modules.zones.infrastructure.persistence.zone_repository import (
    SQLAlchemyZoneRepository,
)
from app.shared.configuration.settings import settings
from app.shared.infrastructure.db import get_async_session

ZONES_READ_SCOPE = "diddimap:zones:read"


def get_zone_service(session: AsyncSession = Depends(get_async_session)) -> ZoneService:
    return ZoneService(SQLAlchemyZoneRepository(session), H3CellIndexer())


async def require_zones_reader(
    credentials: HTTPAuthorizationCredentials | None = Depends(service_bearer_scheme),
    x_client_id: Annotated[str | None, Header(alias="X-Client-ID")] = None,
    session: AsyncSession = Depends(get_async_session),
) -> object:
    """Zones can be read by a service token with the zones scope, or by an admin."""
    if credentials is None:
        raise HTTPException(
            status_code=401,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if x_client_id is not None and settings.identity_jwks_url:
        try:
            return await run_in_threadpool(
                decode_identity_service_token,
                credentials.credentials,
                x_client_id=x_client_id,
                required_scopes=frozenset({ZONES_READ_SCOPE}),
            )
        except HTTPException:
            pass  # not a valid service token for this scope: try an admin token
    return await require_admin_or_identity_admin(credentials=credentials, session=session)
