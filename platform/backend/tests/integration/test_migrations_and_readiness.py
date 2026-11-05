"""Migrations and readiness against real PostgreSQL 16 + pgvector (11 §2, 05 §7)."""

from __future__ import annotations

import asyncio

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from aifp.core.db import alembic_config
from aifp.main_api import create_app
from tests.helpers import make_client
from tests.integration.conftest import make_settings, owner_sql


async def _migrate(owner_url: str, action: str, target: str) -> None:
    cfg = alembic_config()
    cfg.attributes["database_url"] = owner_url
    cfg.attributes["skip_logging_setup"] = True
    await asyncio.to_thread(getattr(command, action), cfg, target)


async def _readyz(app_url: str) -> tuple[int, dict[str, object]]:
    app = create_app(make_settings(app_url))
    try:
        async with make_client(app) as client:
            response = await client.get("/readyz")
    finally:
        await app.state.engine.dispose()
    body: dict[str, object] = response.json()
    return response.status_code, body


async def test_full_downgrade_and_upgrade_cycle(db_urls: tuple[str, str]) -> None:
    app_url, owner_url = db_urls

    await _migrate(owner_url, "downgrade", "base")
    try:
        status, body = await _readyz(app_url)
        assert status == 503
        assert body["checks"] == {
            "database": {"status": "ok", "detail": None},
            "migrations": {"status": "fail", "detail": "schema not at expected migration head"},
            "object_store": {"status": "ok", "detail": None},
        }
        leftovers = await owner_sql(
            owner_url,
            "SELECT tablename FROM pg_tables "
            "WHERE schemaname = 'public' AND tablename <> 'alembic_version'",
        )
        assert leftovers == [], "downgrade must remove every table it created"
        functions = await owner_sql(
            owner_url,
            "SELECT proname FROM pg_proc WHERE proname LIKE 'aifp\\_%' OR proname IN "
            "('set_updated_at', 'notify_run_event', 'audit_logs_immutable')",
        )
        assert functions == [], "downgrade must remove every function it created"
    finally:
        # Always restore head, so one failed assertion cannot break the rest of the session.
        await _migrate(owner_url, "upgrade", "head")
    status, body = await _readyz(app_url)
    assert status == 200, body
    assert body["status"] == "ready"

    extensions = {r[0] for r in await owner_sql(owner_url, "SELECT extname FROM pg_extension")}
    assert {"citext", "pg_trgm", "vector"} <= extensions


async def test_runtime_role_has_dml_only(db_urls: tuple[str, str]) -> None:
    """aifp_app cannot run DDL or bypass RLS (09 T-D1, SC-09)."""
    engine = create_async_engine(db_urls[0])
    try:
        async with engine.connect() as conn:
            privileged = await conn.execute(
                text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user")
            )
            assert privileged.scalar_one() is False
            with pytest.raises(DBAPIError, match="permission denied"):
                await conn.execute(text("CREATE TABLE should_not_exist (id int)"))
    finally:
        await engine.dispose()
