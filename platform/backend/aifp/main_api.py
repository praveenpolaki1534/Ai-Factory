"""FastAPI application factory for the ``api`` service (03 §5).

Run with: ``uvicorn aifp.main_api:create_app --factory``.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI

from aifp import __version__
from aifp.agents.session_status import StatusCache
from aifp.api import health
from aifp.api.errors import register_error_handlers
from aifp.api.middleware import RequestContextMiddleware
from aifp.api.v1 import (
    admin,
    agents,
    auth,
    brand,
    budgets,
    changes,
    demos,
    documents,
    events,
    exports,
    files,
    inbox,
    integrations,
    invitations,
    knowledge,
    logs,
    migrations,
    orgs,
    playbooks,
    plugins,
    preview,
    preview_access,
    projects,
    providers,
    quality,
    registry,
    reports,
    requirements,
    run_views,
    runs,
    scope,
    scorecard,
    sources,
    sprints,
    terminal,
    tokens,
    transformation,
    usage,
    versions,
)
from aifp.core.db import create_engine, create_sessionmaker, expected_migration_heads
from aifp.core.logging import configure_logging, get_logger
from aifp.core.mailer import create_mailer
from aifp.core.objectstore import S3ObjectStore, create_object_store
from aifp.core.ratelimit import TokenBucketLimiter
from aifp.core.readiness import (
    ReadinessCheck,
    database_check,
    migrations_check,
    object_store_check,
)
from aifp.core.sealing import Sealer, SealingError, sealer_from_settings
from aifp.core.settings import Settings, get_settings, unknown_env_keys
from aifp.events.broker import EventBroker, asyncpg_dsn
from aifp.llm.service import EndpointPolicy
from aifp.sandbox.tty import RunnerTty
from aifp.workspace.remote import WorkerReads
from aifp.workspace.service import WorkspaceService

log = get_logger(__name__)

API_PREFIX = "/api/v1"
MIN_SESSION_SECRET_LENGTH = 32
# 13 §1.9-style limit for provider calls made on a user's behalf; tests poll the worker this long.
CREDENTIAL_TESTS_PER_MIN_PER_ORG = 10
BRANCH_LISTS_PER_MIN_PER_USER = 20
WEBHOOK_CALLS_PER_MIN_PER_PROJECT = 120
CREDENTIAL_TEST_WAIT_S = 20.0
# Reset, verification and invitation emails per recipient per hour (mailbox-flooding guard).
MAILS_PER_HOUR_PER_RECIPIENT = 5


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
    sealer = _sealer(settings)
    engine = create_engine(
        settings.database_url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
    )
    object_store = create_object_store(settings)
    broker = EventBroker(asyncpg_dsn(settings.database_url.get_secret_value()))
    if readiness_checks is None:
        readiness_checks = {
            "database": database_check(engine),
            "migrations": migrations_check(engine, expected_migration_heads()),
            "object_store": object_store_check(object_store),
        }

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        log.info("api.startup", version=__version__, env=settings.env.value)
        if isinstance(object_store, S3ObjectStore) and settings.is_dev_like:
            await object_store.ensure_bucket()  # local/ci MinIO; real buckets are provisioned
        await broker.start()
        try:
            yield
        finally:
            await broker.stop()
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
    app.state.object_store = object_store
    app.state.workspace = (
        WorkspaceService(settings.workspace_root) if settings.api_reads_workspaces else None
    )
    app.state.workspace_reads = (
        WorkerReads(app.state.sessionmaker) if settings.api_workspace_mode == "worker" else None
    )
    # The providers page shows the Claude session's sign-in where this host offers sessions.
    session_token = settings.claude_session_token
    app.state.session_status = (
        StatusCache(session_token.get_secret_value() if session_token else None)
        if settings.agent_backend == "claude_session"
        else None
    )
    app.state.terminal_tickets = terminal.Tickets()
    # 13 §4: the shell runs on the sandbox-runner; without one there is no terminal.
    app.state.terminal_backend = _terminal_backend(settings)
    app.state.event_broker = broker
    app.state.sse_streams = {}
    app.state.auth_limiter = TokenBucketLimiter(settings.rate_limit_login_per_min, per_seconds=60)
    app.state.upload_limiter = TokenBucketLimiter(
        settings.rate_limit_uploads_per_hour, per_seconds=3600
    )
    # 17 §4 (E6): listing a repository's branches calls the Git host's API for the person.
    app.state.branch_limiter = TokenBucketLimiter(BRANCH_LISTS_PER_MIN_PER_USER, per_seconds=60)
    # 17 §6 (E9): webhook calls per project (a tool calls once per change; one pull is queued).
    app.state.webhook_limiter = TokenBucketLimiter(
        WEBHOOK_CALLS_PER_MIN_PER_PROJECT, per_seconds=60
    )
    app.state.sealer = sealer
    app.state.endpoint_policy = EndpointPolicy(allow_private=settings.allow_private_provider_urls)
    app.state.credential_test_limiter = TokenBucketLimiter(
        CREDENTIAL_TESTS_PER_MIN_PER_ORG, per_seconds=60
    )
    app.state.credential_test_wait_s = CREDENTIAL_TEST_WAIT_S
    app.state.mailer = create_mailer(settings)
    app.state.mail_tasks = set()
    app.state.mail_limiter = TokenBucketLimiter(MAILS_PER_HOUR_PER_RECIPIENT, per_seconds=3600)

    app.add_middleware(RequestContextMiddleware)
    register_error_handlers(app)
    app.include_router(health.router)
    if settings.api_serves_preview_routes:
        # 08 §D3: the gateway asks the api only where there is no sandbox-runner.
        app.include_router(preview_access.internal_router)

    v1 = APIRouter(prefix=API_PREFIX)
    v1.include_router(tokens.router)
    v1.include_router(auth.router)
    v1.include_router(orgs.router)
    v1.include_router(playbooks.router)
    v1.include_router(plugins.router)
    v1.include_router(plugins.callback_router)  # P10 slice 27
    v1.include_router(integrations.router)  # 17 §6: project-management tools
    v1.include_router(invitations.router)
    v1.include_router(projects.router)
    v1.include_router(documents.router)
    v1.include_router(events.router)
    v1.include_router(providers.router)  # before registry: /models/providers is a literal path
    v1.include_router(registry.router)
    v1.include_router(admin.router)
    v1.include_router(budgets.router)
    v1.include_router(usage.router)
    v1.include_router(runs.router)
    v1.include_router(run_views.router)
    v1.include_router(quality.router)
    v1.include_router(agents.router)
    v1.include_router(exports.router)
    if settings.api_workspace_mode != "none":
        # 13 §2.15: read by the api itself (development and CI) or through a worker.
        v1.include_router(files.router)
        # Before versions.router: /versions/compare is a literal path.
        v1.include_router(versions.compare_router)
    v1.include_router(versions.router)
    v1.include_router(logs.router)
    v1.include_router(sources.router)
    if settings.sandbox_backend == "runner" and settings.sandbox_egress:
        v1.include_router(sources.git_router)  # 09 SC-30: clones run only in import sandboxes
    v1.include_router(reports.router)
    v1.include_router(migrations.router)
    v1.include_router(preview.router)
    if app.state.terminal_backend is not None:
        v1.include_router(terminal.router)
    if settings.preview_signing_key is not None:  # 09 SC-35: no key, no exchange URLs
        v1.include_router(preview_access.router)
    v1.include_router(inbox.router)
    v1.include_router(requirements.router)
    v1.include_router(requirements.views_router)
    v1.include_router(scope.router)
    v1.include_router(sprints.router)
    v1.include_router(demos.router)
    v1.include_router(brand.router)
    v1.include_router(changes.router)
    v1.include_router(scorecard.router)
    v1.include_router(knowledge.router)
    v1.include_router(transformation.router)
    app.include_router(v1)
    return app


def _terminal_backend(settings: Settings) -> RunnerTty | None:
    if not settings.sandbox_runner_url or settings.sandbox_runner_key is None:
        return None
    key_id, _, secret = settings.sandbox_runner_key.get_secret_value().partition(":")
    return RunnerTty(settings.sandbox_runner_url, key_id=key_id, secret=secret)


def _sealer(settings: Settings) -> Sealer | None:
    """The api seals with the KEK public key and must never hold a private key (09 SC-14)."""
    if settings.master_key is not None or settings.master_key_previous is not None:
        if not settings.is_dev_like:
            msg = (
                "AIFP_MASTER_KEY must not be configured for the api: only the worker unseals "
                "(09 SC-14). Give the api AIFP_MASTER_PUBLIC_KEY only."
            )
            raise RuntimeError(msg)
        log.warning(
            "settings.api_has_private_kek", hint="only the worker should get AIFP_MASTER_KEY"
        )
    try:
        sealer = sealer_from_settings(settings)
    except SealingError as exc:
        msg = f"AIFP_MASTER_PUBLIC_KEY is unusable: {exc}"
        raise RuntimeError(msg) from exc
    if sealer is None:
        if not settings.is_dev_like:
            msg = "AIFP_MASTER_PUBLIC_KEY (or AIFP_MASTER_PUBLIC_KEY_FILE) is required"
            raise RuntimeError(msg)
        log.warning("settings.credential_sealing_disabled", missing="AIFP_MASTER_PUBLIC_KEY")
    return sealer
