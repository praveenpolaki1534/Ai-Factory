"""The application: settings, logging, middleware, ``GET /health``, ``GET /ready`` and the router of
every module.

Modules are discovered: the ``router`` of each ``app/modules/<name>/router.py`` is included under
``/api/v1``, so adding a module never means editing this file.

- ``/health``: the process answers (liveness); ``/ready``: it can reach the database (readiness,
  for a load balancer or an orchestrator).
- Every response carries a request id and security headers; every request is logged once.
- Migrations are not run here: ``alembic upgrade head`` is a release step (docker-compose
  ``migrate``), so several API processes never race each other.
- With ``FRONTEND_DIST`` set, the built web app is served too (end-to-end tests in ``e2e/`` and
  demo recordings); production leaves it unset and serves the web app with nginx.
"""

from __future__ import annotations

import importlib
import logging
import pkgutil
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

import app.modules
from app.core.config import settings
from app.core.deps import DbSession
from app.core.logs import configure_logging
from app.core.middleware import RequestContextMiddleware, SecurityHeadersMiddleware

API_PREFIX = "/api/v1"
configure_logging(settings.LOG_LEVEL, settings.LOG_FORMAT)
log = logging.getLogger(__name__)


def include_module_routers(application: FastAPI) -> list[str]:
    included: list[str] = []
    for info in sorted(pkgutil.iter_modules(app.modules.__path__), key=lambda m: m.name):
        if not info.ispkg:
            continue
        name = f"app.modules.{info.name}.router"
        try:
            module = importlib.import_module(name)
        except ModuleNotFoundError as exc:
            if exc.name == name:  # a module without routes
                continue
            raise
        router = getattr(module, "router", None)
        if isinstance(router, APIRouter):
            application.include_router(router, prefix=API_PREFIX)
            included.append(info.name)
    log.info("modules with routes: %s", ", ".join(included) or "none")
    return included


def mount_frontend(application: FastAPI, directory: str) -> bool:
    """Serve the built web app from ``directory``: its files as they are, and ``index.html`` for
    every other path that is not the API's, so the web app's own routes open directly."""
    root = Path(directory).resolve()
    index = root / "index.html"
    if not index.is_file():
        log.warning("FRONTEND_DIST=%s has no index.html: the web app is not served", directory)
        return False

    @application.get("/{path:path}", include_in_schema=False)
    def web_app(path: str) -> FileResponse:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(status_code=404)
        file = (root / path).resolve()
        if path and file.is_file() and file.is_relative_to(root):
            return FileResponse(file)
        return FileResponse(index)

    log.info("serving the web app from %s", root)
    return True


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    from app.modules.users.service import seed_admin

    seed_admin()
    yield


def create_app() -> FastAPI:
    production = settings.is_production
    application = FastAPI(
        title=settings.APP_NAME,
        version="0.1.0",
        openapi_url=f"{API_PREFIX}/openapi.json",
        # The interactive docs are for development; production publishes no API explorer.
        docs_url=None if production else "/docs",
        redoc_url=None,
        lifespan=lifespan,
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        # X-Requested-With: the CSRF header of the refresh cookie's routes (app/modules/auth).
        allow_headers=["Authorization", "Content-Type", "X-Request-ID", "X-Requested-With"],
        expose_headers=["X-Request-ID"],
    )
    application.add_middleware(SecurityHeadersMiddleware, hsts=production)
    application.add_middleware(RequestContextMiddleware)

    @application.get("/health", tags=["health"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @application.get("/ready", tags=["health"], response_model=None)
    def ready(db: DbSession) -> dict[str, str] | JSONResponse:
        try:
            db.execute(text("SELECT 1"))
        except SQLAlchemyError:
            log.warning("not ready: the database is unreachable", exc_info=True)
            return JSONResponse({"status": "unavailable", "database": "unreachable"}, status_code=503)
        return {"status": "ok", "database": "ok"}

    include_module_routers(application)
    if settings.FRONTEND_DIST:
        mount_frontend(application, settings.FRONTEND_DIST)  # last: every other route first
    return application


app = create_app()
