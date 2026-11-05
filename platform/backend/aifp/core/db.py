"""Database engine, ORM base and tenant transactions (ADR-002, ADR-003, 05 §2, 09 SC-08/SC-09).

Every request transaction that touches tenant tables runs inside :func:`tenant_transaction`, which
sets ``app.user_id`` and ``app.org_id`` transaction-locally. RLS policies read those settings and
fail closed when they are unset. ``app.org_id`` can be changed later in the same transaction with
:func:`set_org`, for example after creating an organization.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID

from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

BACKEND_ROOT = Path(__file__).resolve().parents[2]
ALEMBIC_INI = BACKEND_ROOT / "alembic.ini"


class Base(DeclarativeBase):
    """Declarative base for mapped tables. The schema itself is owned by Alembic revisions."""


def create_engine(url: SecretStr, *, pool_size: int, max_overflow: int) -> AsyncEngine:
    return create_async_engine(
        url.get_secret_value(),
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_pre_ping=True,
    )


def create_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


async def set_context(session: AsyncSession, *, user_id: UUID | None, org_id: UUID | None) -> None:
    await session.execute(
        text(
            "SELECT set_config('app.user_id', :user_id, true), "
            "set_config('app.org_id', :org_id, true)"
        ),
        {"user_id": str(user_id) if user_id else "", "org_id": str(org_id) if org_id else ""},
    )


async def set_org(session: AsyncSession, org_id: UUID | None) -> None:
    await session.execute(
        text("SELECT set_config('app.org_id', :org_id, true)"),
        {"org_id": str(org_id) if org_id else ""},
    )


async def set_platform_admin(session: AsyncSession) -> None:
    """Allow writes to platform registry rows for this transaction (0007 ``platform_admin_*``).

    Call only after checking ``users.is_platform_admin`` for the caller: RLS trusts this setting
    the way it trusts ``app.org_id``.
    """
    await session.execute(text("SELECT set_config('app.platform_admin', 'on', true)"))


@asynccontextmanager
async def tenant_transaction(
    session: AsyncSession, *, user_id: UUID | None, org_id: UUID | None = None
) -> AsyncIterator[AsyncSession]:
    """One transaction with the RLS context set; commits on success, rolls back on error."""
    async with session.begin():
        await set_context(session, user_id=user_id, org_id=org_id)
        yield session


async def project_org(session: AsyncSession, project_id: UUID) -> UUID | None:
    """Owning organization of a project, via ``aifp_project_org`` (0003). Not an access check."""
    result = await session.execute(text("SELECT aifp_project_org(:id)"), {"id": project_id})
    value = result.scalar_one_or_none()
    return value if isinstance(value, UUID) else None


def alembic_config(alembic_ini: Path = ALEMBIC_INI) -> Config:
    return Config(str(alembic_ini))


def expected_migration_heads(alembic_ini: Path = ALEMBIC_INI) -> frozenset[str]:
    """Head revision(s) of the migration scripts shipped with this build."""
    script = ScriptDirectory.from_config(alembic_config(alembic_ini))
    return frozenset(script.get_heads())
