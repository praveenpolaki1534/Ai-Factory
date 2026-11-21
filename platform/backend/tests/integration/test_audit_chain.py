"""The audit log's hash chain (09 SC-43 [P8], T-D3; P8 slice 12; migration 0032).

Real activity through the API (sign-ins with no organization, two organizations) and concurrent
writers in one organization chain without gaps; every chain verifies. Tampering at the database
(an entry edited, one deleted from the middle, one deleted from the end) is found where it was
done. An entry the organization purge anonymised still verifies by its links. The app role cannot
read or move the chain heads. Entries written before the migration are chained by it.
Real PostgreSQL."""

from __future__ import annotations

import asyncio
import json
from typing import Any
from uuid import UUID

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.db import alembic_config, tenant_transaction
from aifp.iam import audit, audit_chain
from aifp.iam.audit import RequestMeta
from tests.integration.conftest import Users, owner_sql
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    app_sessions,
    system_sessions,
)

NIL = audit_chain.NIL


async def reports(
    sessions: async_sessionmaker[AsyncSession],
) -> dict[UUID, audit_chain.ChainReport]:
    async with sessions() as s, s.begin():
        return {r.chain_key: r for r in await audit_chain.verify_all(s)}


def problems(report: audit_chain.ChainReport) -> list[tuple[int, str]]:
    return [(b.chain_seq, b.problem) for b in report.breaks]


async def test_the_audit_log_is_chained_and_tampering_shows(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    system_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
) -> None:
    owner_url = db_urls[1]
    first = await users.register("first@chain.test", "First Co")
    second = await users.register("second@chain.test", "Second Co")
    for user in (first, second):
        made = await user.post("/api/v1/projects", json={"name": "Shop", "mode": "build"})
        assert made.status_code == 201, made.text

    # Twenty writers in one organization at once: one chain, numbered 1..n without gaps.
    async def write(n: int) -> None:
        async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=first.org_id):
            await audit.record(s, action="test.concurrent", meta=RequestMeta(), actor_id="test",
                               actor_type="system", organization_id=first.org_id,
                               details={"n": n})  # fmt: skip

    await asyncio.gather(*(write(n) for n in range(20)))
    found = await reports(system_sessions)
    assert {first.org_id, second.org_id} <= set(found)
    assert all(r.intact for r in found.values()), {k: problems(r) for k, r in found.items()}
    chain = found[first.org_id]
    rows = await owner_sql(
        owner_url,
        "SELECT chain_seq FROM audit_logs WHERE chain_key = :k ORDER BY chain_seq",
        {"k": first.org_id},
    )
    assert [r.chain_seq for r in rows] == list(range(1, chain.entries + 1))
    assert chain.entries >= 22  # org.create, project.create and the twenty

    # The app role cannot read or move the heads; only the trigger does.
    for statement in ("SELECT * FROM audit_chain_heads",
                      "UPDATE audit_chain_heads SET seq = 0"):  # fmt: skip
        with pytest.raises(DBAPIError, match="permission denied"):
            async with app_sessions() as s, s.begin():
                await s.execute(text(statement))

    # Tampering by someone with the database owner's rights, found where it was done.
    async def tamper(sql: str, params: dict[str, Any]) -> None:
        await owner_sql(
            owner_url, "ALTER TABLE audit_logs DISABLE TRIGGER trg_audit_logs_immutable"
        )
        try:
            await owner_sql(owner_url, sql, params)
        finally:
            await owner_sql(
                owner_url, "ALTER TABLE audit_logs ENABLE TRIGGER trg_audit_logs_immutable"
            )

    key = {"k": first.org_id}
    [edited] = await owner_sql(
        owner_url, "SELECT details FROM audit_logs WHERE chain_key = :k AND chain_seq = 5", key
    )
    await tamper(
        "UPDATE audit_logs SET details = '{\"n\": 999}' WHERE chain_key = :k AND chain_seq = 5", key
    )
    assert problems((await reports(system_sessions))[first.org_id]) == [(5, "altered")]
    await tamper(
        "UPDATE audit_logs SET details = CAST(:d AS jsonb) WHERE chain_key = :k AND chain_seq = 5",
        {**key, "d": json.dumps(edited.details)},
    )
    assert (await reports(system_sessions))[first.org_id].intact  # put back exactly: intact

    await tamper("DELETE FROM audit_logs WHERE chain_key = :k AND chain_seq = 8", key)
    assert problems((await reports(system_sessions))[first.org_id]) == [
        (9, "missing"), (9, "broken_link")
    ]  # fmt: skip
    last = chain.entries
    await tamper(
        "DELETE FROM audit_logs WHERE chain_key = :k AND chain_seq = :s", {**key, "s": last}
    )
    assert problems((await reports(system_sessions))[first.org_id])[-1] == (last, "head_mismatch")
    assert (await reports(system_sessions))[second.org_id].intact  # the other chain is untouched

    # An entry anonymised by the purge's own update keeps its links and still verifies.
    async def anonymise(seq: int, change: str) -> None:
        async with system_sessions() as s, s.begin():
            await s.execute(text("SELECT set_config('aifp.audit_anonymise', 'on', true)"))
            await s.execute(
                text(
                    "UPDATE audit_logs SET organization_id = NULL, ip = NULL, user_agent = NULL, "
                    f"{change} WHERE chain_key = :k AND chain_seq = :s"
                ),
                {"k": second.org_id, "s": seq},
            )

    await anonymise(1, "details = '{\"anonymised\": true}'")
    other = (await reports(system_sessions))[second.org_id]
    assert (other.intact, other.anonymised) == (True, 1)
    with pytest.raises(DBAPIError, match="append-only"):  # ... but never the chain itself
        await anonymise(2, "chain_seq = 99")


def test_entries_written_before_the_chain_are_chained_by_the_migration(
    db_urls: tuple[str, str],
    system_url: str,
) -> None:
    owner_url = db_urls[1]
    cfg = alembic_config()
    cfg.attributes["database_url"] = owner_url
    cfg.attributes["skip_logging_setup"] = True
    command.downgrade(cfg, "0031_organization_purge")
    try:
        org = asyncio.run(
            owner_sql(
                owner_url,
                "INSERT INTO organizations (id, name, slug) VALUES (gen_random_uuid(), 'Old', "
                "'old-co') RETURNING id",
            )
        )[0].id
        for n, organization in enumerate([org, None, org, org, None]):
            asyncio.run(
                owner_sql(
                    owner_url,
                    "INSERT INTO audit_logs (organization_id, actor_type, action, details) "
                    "VALUES (:o, 'system', 'test.before_chain', CAST(:d AS jsonb))",
                    {"o": organization, "d": f'{{"n": {n}}}'},
                )
            )
    finally:
        command.upgrade(cfg, "head")

    async def check() -> dict[UUID, audit_chain.ChainReport]:
        from sqlalchemy.ext.asyncio import create_async_engine

        from aifp.core.db import create_sessionmaker

        engine = create_async_engine(system_url, pool_size=1, max_overflow=0)
        try:
            return await reports(create_sessionmaker(engine))
        finally:
            await engine.dispose()

    found = asyncio.run(check())
    assert (found[org].entries, found[org].intact) == (3, True)
    assert (found[NIL].entries, found[NIL].intact) == (2, True)
    heads = asyncio.run(
        owner_sql(owner_url, "SELECT chain_key, seq FROM audit_chain_heads ORDER BY seq")
    )
    assert sorted((r.chain_key, r.seq) for r in heads) == sorted([(NIL, 2), (org, 3)])
