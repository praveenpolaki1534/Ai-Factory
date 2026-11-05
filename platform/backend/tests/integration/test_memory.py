"""Project memory (14 §2.1, 05 §4.5): versioning, append-only grants and tenant isolation."""

from __future__ import annotations

from collections.abc import AsyncIterator
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from aifp.context import memory
from aifp.context.memory import MemoryKind
from aifp.core.db import create_sessionmaker, tenant_transaction
from tests.integration.conftest import Users


@pytest.fixture
async def sessions(db_urls: tuple[str, str]) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(db_urls[0])
    try:
        yield create_sessionmaker(engine)
    finally:
        await engine.dispose()


async def project_of(users: Users, email: str) -> tuple[UUID, UUID]:
    user = await users.register(email, "Memory Co")
    response = await user.post("/api/v1/projects", json={"name": "Shop", "mode": "build"})
    assert response.status_code == 201, response.text
    return user.org_id, UUID(response.json()["id"])


async def test_put_appends_versions_and_flips_current(
    users: Users, sessions: async_sessionmaker[AsyncSession]
) -> None:
    org, project = await project_of(users, "mem@memory.test")
    async with sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        first = await memory.put(
            s,
            organization_id=org,
            project_id=project,
            kind=MemoryKind.MODULE_SUMMARY,
            scope_key="backend/app/orders",
            content="Orders: create and cancel.",
            owner_role="documentation",
            source_refs=[{"path": "backend/app/orders.py", "sha": "3f9c1e2"}],
        )
        same = await memory.put(
            s,
            organization_id=org,
            project_id=project,
            kind=MemoryKind.MODULE_SUMMARY,
            scope_key="backend/app/orders",
            content="Orders: create and cancel.",
            source_refs=[{"path": "backend/app/orders.py", "sha": "3f9c1e2"}],
        )
        assert same.id == first.id  # identical content and refs: no new version
        second = await memory.put(
            s,
            organization_id=org,
            project_id=project,
            kind=MemoryKind.MODULE_SUMMARY,
            scope_key="backend/app/orders",
            content="Orders: create, cancel and refund.",
            source_refs=[{"path": "backend/app/orders.py", "sha": "a11b2c3"}],
        )
        assert (second.version, second.supersedes_id, second.is_current) == (2, first.id, True)
        assert second.content_tokens > 0
        assert len(second.content_sha256) == 32

    async with sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        current = await memory.current(s, project, MemoryKind.MODULE_SUMMARY, "backend/app/orders")
        assert current is not None
        assert current.id == second.id
        history = await memory.history(s, project, MemoryKind.MODULE_SUMMARY, "backend/app/orders")
        assert [(h.version, h.is_current) for h in history] == [(2, True), (1, False)]
        await memory.put(
            s,
            organization_id=org,
            project_id=project,
            kind=MemoryKind.PROJECT_SUMMARY,
            content="A shop.",
        )
        kinds = await memory.current_of_kinds(
            s, project, [MemoryKind.PROJECT_SUMMARY, MemoryKind.MODULE_SUMMARY]
        )
        assert [k.kind for k in kinds] == ["module_summary", "project_summary"]


async def test_memory_is_append_only_for_the_app_role(
    users: Users, sessions: async_sessionmaker[AsyncSession]
) -> None:
    org, project = await project_of(users, "ro@memory.test")
    async with sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        entry = await memory.put(
            s,
            organization_id=org,
            project_id=project,
            kind=MemoryKind.DECISION,
            scope_key="D-0001",
            content="Use PostgreSQL.",
        )
    for statement in (
        "UPDATE project_memory SET content = 'Use MySQL.' WHERE id = :id",
        "DELETE FROM project_memory WHERE id = :id",
    ):
        async with sessions() as s:
            with pytest.raises(DBAPIError, match="permission denied"):
                async with tenant_transaction(s, user_id=None, org_id=org):
                    await s.execute(text(statement), {"id": entry.id})


async def test_memory_is_isolated_between_organizations(
    users: Users, sessions: async_sessionmaker[AsyncSession]
) -> None:
    org_a, project_a = await project_of(users, "a@memory.test")
    org_b, _ = await project_of(users, "b@memory.test")
    async with sessions() as s, tenant_transaction(s, user_id=None, org_id=org_a):
        await memory.put(
            s,
            organization_id=org_a,
            project_id=project_a,
            kind=MemoryKind.CONVENTION,
            content="Repository pattern.",
        )
    async with sessions() as s, tenant_transaction(s, user_id=None, org_id=org_b):
        assert await memory.current(s, project_a, MemoryKind.CONVENTION) is None
        with pytest.raises(DBAPIError):  # RLS WITH CHECK: cannot write into another org
            await memory.put(
                s,
                organization_id=org_a,
                project_id=project_a,
                kind=MemoryKind.GLOSSARY,
                content="SKU: stock keeping unit.",
            )
