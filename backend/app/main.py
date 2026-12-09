from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.bootstrap.api import router as api_router
from app.core.observability import setup_observability, shutdown_observability
from app.core.response_time import ResponseTimeMiddleware
from app.modules.routing.infrastructure.provider_factory import validate_provider_settings
from app.shared.configuration.settings import settings
from app.shared.presentation.exception_handlers import register_exception_handlers


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    shutdown_observability()


def create_app() -> FastAPI:
    validate_provider_settings()
    app = FastAPI(
        title="AbidjanMaps Routing Service",
        version="1.0.0",
        description="Backend V1 for route calculation, pricing, and coverage validation.",
        lifespan=lifespan,
    )
    setup_observability(
        app,
        service_name="abidjanmaps-backend",
        environment=settings.environment,
        version=settings.app_version,
        log_level=settings.log_level,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=(
            r"^https?://("
            r"localhost|"
            r"127\.0\.0\.1|"
            r"169\.58\.70\.37|"
            r"diddifree\.com|"
            r"([a-zA-Z0-9-]+\.)?vercel\.app|"
            r"www\.diddifree\.com|"
            r"192\.168\.\d{1,3}\.\d{1,3}|"
            r"10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
            r"172\.(1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3}"
            r")(:\d+)?$"
        ),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(ResponseTimeMiddleware)

    register_exception_handlers(app)
    app.include_router(api_router, prefix="/api/v1")

    return app


app = create_app()
