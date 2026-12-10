from typing import Annotated

from fastapi import Depends, Header, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.heatmap.application.use_cases.compute_pressure import ComputePressure
from app.modules.heatmap.application.use_cases.query_heatmap import QueryHeatmap
from app.modules.heatmap.infrastructure.h3_cell_codec import H3CellCodec
from app.modules.heatmap.infrastructure.persistence.repository import (
    SQLAlchemyGeoActivityRepository,
)
from app.modules.integrations.presentation.auth import (
    decode_identity_service_token,
    service_bearer_scheme,
)
from app.modules.users.presentation.dependencies import require_admin_or_identity_admin
from app.shared.configuration.settings import settings
from app.shared.infrastructure.db import get_async_session

HEATMAP_READ_SCOPE = "diddimap:heatmap:read"
PRESSURE_READ_SCOPE = "diddimap:pressure:read"


def get_query_heatmap(session: AsyncSession = Depends(get_async_session)) -> QueryHeatmap:
    return QueryHeatmap(SQLAlchemyGeoActivityRepository(session), H3CellCodec())


def _reader(scope: str):
    async def dependency(
        credentials: HTTPAuthorizationCredentials | None = Depends(service_bearer_scheme),
        x_client_id: Annotated[str | None, Header(alias="X-Client-ID")] = None,
        session: AsyncSession = Depends(get_async_session),
    ) -> object:
        """Readable by a service token with `scope`, or by an admin."""
        if credentials is None:
            raise HTTPException(
                status_code=401,
                detail={"code": "authentication_required", "message": "Authentication required"},
                headers={"WWW-Authenticate": "Bearer"},
            )
        if x_client_id is not None and settings.identity_jwks_url:
            try:
                return await run_in_threadpool(
                    decode_identity_service_token,
                    credentials.credentials,
                    x_client_id=x_client_id,
                    required_scopes=frozenset({scope}),
                )
            except HTTPException:
                pass  # not a valid service token for this scope: try an admin token
        return await require_admin_or_identity_admin(credentials=credentials, session=session)

    return dependency


require_heatmap_reader = _reader(HEATMAP_READ_SCOPE)
require_pressure_reader = _reader(PRESSURE_READ_SCOPE)


def get_compute_pressure(session: AsyncSession = Depends(get_async_session)) -> ComputePressure:
    return ComputePressure(
        SQLAlchemyGeoActivityRepository(session),
        H3CellCodec(),
        stale_after_seconds=settings.pressure_stale_seconds,
    )
