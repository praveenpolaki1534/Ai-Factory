"""Integration fixtures: a migrated database, per-test cleanup and API users (11 §2)."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

import httpx
import pytest
from alembic import command
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from aifp.core.db import alembic_config
from aifp.core.settings import LogFormat, Settings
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


@pytest.fixture(autouse=True)
async def clean_database(db_urls: tuple[str, str]) -> AsyncIterator[None]:
    yield
    engine = create_async_engine(db_urls[1])
    try:
        async with engine.begin() as conn:
            exists = await conn.scalar(text("SELECT to_regclass('public.users') IS NOT NULL"))
            if exists:
                await conn.execute(
                    text(
                        "TRUNCATE users, organizations, jobs, audit_logs, idempotency_keys "
                        "RESTART IDENTITY CASCADE"
                    )
                )
    finally:
        await engine.dispose()


async def owner_sql(owner_url: str, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    """Run setup/inspection SQL as aifp_owner (bypasses RLS). Never used by the code under test."""
    engine = create_async_engine(owner_url)
    try:
        async with engine.begin() as conn:
            result = await conn.execute(text(sql), params or {})
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def make_settings(app_url: str, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "database_url": SecretStr(app_url),
        "session_secret": SecretStr(SESSION_SECRET),
        "allow_signup": True,
        "cookie_secure": False,
        "app_base_url": ORIGIN,
        "rate_limit_login_per_min": 1000,
        "log_format": LogFormat.JSON,
        "log_level": "WARNING",
    }
    values.update(overrides)
    return Settings(**values)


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
