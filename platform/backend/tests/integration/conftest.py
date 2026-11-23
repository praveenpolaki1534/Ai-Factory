"""Integration fixtures: a migrated database, per-test cleanup and API users (11 §2)."""

from __future__ import annotations

import functools
import os
import tempfile
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import pytest
from alembic import command
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from aifp.core.db import alembic_config
from aifp.core.settings import LogFormat, Settings
from aifp.gates.audit import false_passes
from aifp.main_api import create_app

ORIGIN = "http://testserver"
PASSWORD = "violet-harbour-quantum-77"
SESSION_SECRET = "integration-test-session-secret-0123456789"


def _urls() -> tuple[str, str]:
    app_url = os.environ.get("AIFP_TEST_DATABASE_URL")
    owner_url = os.environ.get("AIFP_TEST_DATABASE_MIGRATION_URL")
    if not app_url or not owner_url:
        reason = "AIFP_TEST_DATABASE_URL and AIFP_TEST_DATABASE_MIGRATION_URL are not set"
        if os.environ.get("AIFP_REQUIRE_INTEGRATION") == "1":
            pytest.fail(reason)
        pytest.skip(reason)
    return app_url, owner_url


@pytest.fixture(scope="session")
def db_urls() -> tuple[str, str]:
    """Migrate once per session from base, so the schema always matches the current revisions."""
    app_url, owner_url = _urls()
    cfg = alembic_config()
    cfg.attributes["database_url"] = owner_url
    cfg.attributes["skip_logging_setup"] = True
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    return app_url, owner_url


# Roots of all test data; CASCADE reaches the tables that reference them.
_TRUNCATE = (
    "users",
    "organizations",
    "jobs",
    "audit_logs",
    "audit_chain_heads",
    "idempotency_keys",
    "model_providers",
    "maintenance_watermarks",
    # Kept across organizations: a check a test ran today would stop the next test's daily run.
    "integrity_checks",
)


@functools.cache
def _head() -> str | None:
    return ScriptDirectory.from_config(alembic_config()).get_current_head()


async def _false_passes() -> list[str]:
    """SM-07 on what one test left (P8 slice 5): every gate ``pass`` and passed test run it
    recorded has its evidence (:mod:`aifp.gates.audit`). Run before the cleanup, since the
    database is emptied after every test; skipped without the system role (the audit reads every
    organisation) or when a migrations test left the schema below head."""
    url = os.environ.get("AIFP_TEST_DATABASE_SYSTEM_URL")
    if not url:
        return []
    engine = create_async_engine(url)
    try:
        async with AsyncSession(engine) as session, session.begin():
            revision = await session.scalar(
                text(
                    "SELECT version_num FROM alembic_version "
                    "WHERE to_regclass('public.alembic_version') IS NOT NULL"
                )
            )
            if revision != _head():
                return []
            return [
                f"{f.kind} {f.what} {f.id}: {f.rule} ({f.detail})"
                for f in await false_passes(session)
            ]
    finally:
        await engine.dispose()


@pytest.fixture(autouse=True)
async def clean_database(
    db_urls: tuple[str, str], request: pytest.FixtureRequest
) -> AsyncIterator[None]:
    yield
    forged = request.node.get_closest_marker("forges_passes") is not None
    found = [] if forged else await _false_passes()
    engine = create_async_engine(db_urls[1])
    try:
        async with engine.begin() as conn:
            # Only tables present at the current revision (the migrations test moves it).
            existing = (
                await conn.execute(
                    text(
                        "SELECT t FROM unnest(CAST(:tables AS text[])) AS t "
                        "WHERE to_regclass('public.' || t) IS NOT NULL"
                    ),
                    {"tables": list(_TRUNCATE)},
                )
            ).scalars()
            tables = ", ".join(existing)
            if tables:
                await conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    finally:
        await engine.dispose()
    if found:
        pytest.fail("passes recorded without their evidence (SM-07): " + "; ".join(found))


async def owner_sql(owner_url: str, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    """Run setup/inspection SQL as aifp_owner (bypasses RLS). Never used by the code under test."""
    engine = create_async_engine(owner_url)
    try:
        async with engine.begin() as conn:
            result = await conn.execute(text(sql), params or {})
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


OBJECT_ROOT = Path(tempfile.gettempdir()) / "aifp-test-objects"


def make_settings(app_url: str, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "database_url": SecretStr(app_url),
        "session_secret": SecretStr(SESSION_SECRET),
        "allow_signup": True,
        "cookie_secure": False,
        "app_base_url": ORIGIN,
        "rate_limit_login_per_min": 1000,
        "object_store_local_root": str(OBJECT_ROOT),
        "log_format": LogFormat.JSON,
        "log_level": "WARNING",
    }
    values.update(overrides)
    return Settings(**values)


@pytest.fixture
def system_url(db_urls: tuple[str, str]) -> str:
    """aifp_system (BYPASSRLS) URL for job-queue tests."""
    url = os.environ.get("AIFP_TEST_DATABASE_SYSTEM_URL")
    if not url:
        reason = "AIFP_TEST_DATABASE_SYSTEM_URL is not set"
        if os.environ.get("AIFP_REQUIRE_INTEGRATION") == "1":
            pytest.fail(reason)
        pytest.skip(reason)
    return url


@dataclass
class ApiUser:
    """A browser-like client: cookie jar, Origin header and CSRF token on unsafe requests."""

    client: httpx.AsyncClient
    csrf: str = ""
    user: dict[str, Any] = field(default_factory=dict)
    org: dict[str, Any] = field(default_factory=dict)

    @property
    def id(self) -> UUID:
        return UUID(self.user["id"])

    @property
    def org_id(self) -> UUID:
        return UUID(self.org["id"])

    def _headers(self) -> dict[str, str]:
        return {"X-CSRF-Token": self.csrf} if self.csrf else {}

    async def get(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.client.get(url, **kwargs)

    async def post(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.client.post(
            url, headers={**self._headers(), **kwargs.pop("headers", {})}, **kwargs
        )

    async def patch(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.client.patch(
            url, headers={**self._headers(), **kwargs.pop("headers", {})}, **kwargs
        )

    async def put(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.client.put(
            url, headers={**self._headers(), **kwargs.pop("headers", {})}, **kwargs
        )

    async def delete(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.client.delete(
            url, headers={**self._headers(), **kwargs.pop("headers", {})}, **kwargs
        )


class Users:
    """Factory for independent signed-in users against one app instance."""

    def __init__(self, app: Any) -> None:
        self.app = app
        self.clients: list[httpx.AsyncClient] = []

    def client(self) -> httpx.AsyncClient:
        transport = httpx.ASGITransport(app=self.app, raise_app_exceptions=False)
        client = httpx.AsyncClient(transport=transport, base_url=ORIGIN, headers={"Origin": ORIGIN})
        self.clients.append(client)
        return client

    async def register(self, email: str, org_name: str | None = None) -> ApiUser:
        client = self.client()
        response = await client.post(
            "/api/v1/auth/register",
            json={
                "email": email,
                "password": PASSWORD,
                "display_name": email.split("@")[0],
                "organization_name": org_name,
            },
        )
        assert response.status_code == 201, response.text
        body = response.json()
        return ApiUser(
            client=client, csrf=body["csrf_token"], user=body["user"], org=body["organization"]
        )

    async def close(self) -> None:
        for client in self.clients:
            await client.aclose()


@pytest.fixture
async def users(db_urls: tuple[str, str]) -> AsyncIterator[Users]:
    app = create_app(make_settings(db_urls[0]))
    factory = Users(app)
    try:
        yield factory
    finally:
        await factory.close()
        await app.state.engine.dispose()


async def add_org_member(owner_url: str, org_id: UUID, user_id: UUID, role: str) -> None:
    """Test setup only: join a user to an org directly (invitations arrive in a later slice)."""
    await owner_sql(
        owner_url,
        "INSERT INTO organization_members (organization_id, user_id, role) VALUES (:o, :u, :r)",
        {"o": org_id, "u": user_id, "r": role},
    )
