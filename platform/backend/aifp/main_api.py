"""FastAPI application factory for the ``api`` service (03 §5).

Run with: ``uvicorn aifp.main_api:create_app --factory``.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI

from aifp import __version__
from aifp.api import health
from aifp.api.errors import register_error_handlers
from aifp.api.middleware import RequestContextMiddleware
from aifp.api.v1 import auth, orgs, projects
from aifp.core.db import create_engine, create_sessionmaker, expected_migration_heads
from aifp.core.logging import configure_logging, get_logger
from aifp.core.ratelimit import TokenBucketLimiter
from aifp.core.readiness import ReadinessCheck, database_check, migrations_check
from aifp.core.settings import Settings, get_settings, unknown_env_keys

log = get_logger(__name__)

API_PREFIX = "/api/v1"
MIN_SESSION_SECRET_LENGTH = 32


def create_app(
    settings: Settings | None = None,
    *,
    readiness_checks: Mapping[str, ReadinessCheck] | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_format)
    for key in unknown_env_keys(os.environ):
        log.warning("settings.unknown_env_key", key=key)

    if settings.database_url is None:
        msg = "AIFP_DATABASE_URL (or AIFP_DATABASE_URL_FILE) is required for the api"
        raise RuntimeError(msg)
    secret = settings.session_secret
    if secret is None or len(secret.get_secret_value()) < MIN_SESSION_SECRET_LENGTH:
        msg = (
            "AIFP_SESSION_SECRET (or AIFP_SESSION_SECRET_FILE) of at least "
            f"{MIN_SESSION_SECRET_LENGTH} characters is required"
        )
        raise RuntimeError(msg)
    engine = create_engine(
        settings.database_url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
    )
    if readiness_checks is None:
        readiness_checks = {
            "database": database_check(engine),
            "migrations": migrations_check(engine, expected_migration_heads()),
        }

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        log.info("api.startup", version=__version__, env=settings.env.value)
        try:
            yield
        finally:
            await engine.dispose()
            log.info("api.shutdown")

    app = FastAPI(
        title="AI Factory Platform API",
        version=__version__,
        lifespan=lifespan,
        openapi_url=f"{API_PREFIX}/openapi.json",
        docs_url=f"{API_PREFIX}/docs" if settings.is_dev_like else None,
        redoc_url=None,
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.sessionmaker = create_sessionmaker(engine)
    app.state.readiness_checks = readiness_checks
    app.state.auth_limiter = TokenBucketLimiter(settings.rate_limit_login_per_min, per_seconds=60)

    app.add_middleware(RequestContextMiddleware)
    register_error_handlers(app)
    app.include_router(health.router)

    v1 = APIRouter(prefix=API_PREFIX)
    v1.include_router(auth.router)
    v1.include_router(orgs.router)
    v1.include_router(projects.router)
    app.include_router(v1)
    return app
