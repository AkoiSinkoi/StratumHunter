"""FastAPI application factory for Stratum Hunter."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import auth, galaxy, push, routing
from app.config import DEFAULT_JWT_SECRET, Settings
from app.db.repository import GalaxyRepository, PostgresRepository
from app.db.spansh_repository import SpanshGalaxyRepository
from app.services.inara import InaraClient
from app.services.protocols import InaraPushClient, SpanshRouteClient
from app.services.spansh import SpanshClient
from app.services.spansh_galaxy import SpanshGalaxyClient

logger = logging.getLogger(__name__)

VERSION = "0.2.0"


def create_app(
    *,
    settings: Settings | None = None,
    repository: GalaxyRepository | None = None,
    spansh_client: SpanshRouteClient | None = None,
    inara_client: InaraPushClient | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    if repository is None:
        if settings.galaxy_backend == "spansh":
            repository = SpanshGalaxyRepository(
                SpanshGalaxyClient(
                    base_url=settings.spansh_base_url,
                    timeout=settings.spansh_timeout_seconds,
                    max_result_bytes=settings.spansh_max_result_bytes,
                ),
                cache_ttl_seconds=settings.spansh_galaxy_cache_ttl_seconds,
            )
        else:
            repository = PostgresRepository(settings.database_url)
    spansh_client = spansh_client or SpanshClient(
        base_url=settings.spansh_base_url,
        timeout=settings.spansh_timeout_seconds,
        max_result_bytes=settings.spansh_max_result_bytes,
    )
    inara_client = inara_client or InaraClient(
        base_url=settings.inara_base_url,
        timeout=settings.inara_timeout_seconds,
        max_batch_size=settings.inara_max_batch_size,
        app_name=settings.inara_app_name,
        app_version=settings.inara_app_version,
        being_developed=settings.inara_being_developed,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if settings.jwt_secret == DEFAULT_JWT_SECRET:
            logger.warning(
                "STRATUM_JWT_SECRET is using the development default; "
                "set a strong secret before exposing the service"
            )
        try:
            yield
        finally:
            await repository.close()
            await spansh_client.close()
            await inara_client.close()

    app = FastAPI(
        title="Stratum Hunter API",
        version=VERSION,
        description=(
            "Galaxy search, Stratum candidate lookup and Spansh route proxy. "
            "Inara push is authenticated and does not persist credentials."
        ),
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.repository = repository
    app.state.galaxy_backend = settings.galaxy_backend
    app.state.spansh_client = spansh_client
    app.state.inara_client = inara_client

    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.cors_origins),
            allow_credentials=False,
            allow_methods=["GET", "POST"],
            allow_headers=["Authorization", "Content-Type"],
        )

    app.include_router(galaxy.router)
    app.include_router(routing.router)
    app.include_router(auth.router)
    app.include_router(push.router)

    @app.get("/health", tags=["meta"])
    async def health() -> dict[str, str]:
        return {
            "status": "ok",
            "version": VERSION,
            "galaxy_backend": settings.galaxy_backend,
        }

    @app.get("/", tags=["meta"])
    async def index() -> dict[str, object]:
        return {
            "name": "Stratum Hunter API",
            "version": VERSION,
            "endpoints": [
                "/systems",
                "/systems/{system_id64}",
                "/bodies",
                "/candidates",
                "/route",
                "/route/{job_id}",
                "/auth",
                "/push/inara",
                "/health",
            ],
        }

    return app


app = create_app()
