"""Audit log retention (09 SC-43; P8 slice 14; migration 0034): entries past the retention
period are exported and removed per chain, oldest first and only as a prefix (an entry written
late by a long transaction stops the run, so no chain gets a hole); the chain's base moves to the
last entry removed and every chain still verifies; the export holds the entries with their hashes
and the ``audit.prune`` record names it and its sha256; nothing younger than 30 days is removed,
whatever the setting, and the trigger refuses it too. Real PostgreSQL and the local object store.
"""

from __future__ import annotations

import gzip
import hashlib
import json
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.objectstore import LocalObjectStore
from aifp.iam import audit_chain, audit_retention
from tests.integration.conftest import owner_sql
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    app_sessions,
    system_sessions,
)

NIL = audit_chain.NIL
YEAR = timedelta(days=365)


async def entry(owner_url: str, org: UUID | None, days_ago: int, n: int) -> None:
    await owner_sql(
        owner_url,
        "INSERT INTO audit_logs (organization_id, actor_type, action, details, created_at) "
        "VALUES (:o, 'system', 'test.retention', CAST(:d AS jsonb), "
        "now() - make_interval(days => :days))",
        {"o": org, "d": json.dumps({"n": n}), "days": days_ago},
    )


async def prune(
    sessions: async_sessionmaker[AsyncSession], store: LocalObjectStore, tmp: Path, keep: timedelta
) -> int:
    async with sessions() as s, s.begin():
        return await audit_retention.prune_due(s, store, retention=keep, workdir=tmp)


async def test_old_audit_entries_are_exported_and_removed_as_a_prefix(
    db_urls: tuple[str, str],
    system_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    tmp_path: Path,
) -> None:
    owner_url = db_urls[1]
    store = LocalObjectStore(tmp_path / "objects")
    org = UUID(str(uuid4()))
    await owner_sql(
        owner_url,
        "INSERT INTO organizations (id, name, slug) VALUES (:o, 'Kept Co', 'kept-co')",
        {"o": org},
    )
    # The organization's chain: three old entries, a recent one, then an old one written late
    # (a long transaction); the nil chain: two old entries and a recent one.
    for n, days in enumerate([400, 390, 380, 0, 500]):
        await entry(owner_url, org, days, n)
    for n, days in enumerate([450, 420, 1]):
        await entry(owner_url, None, days, n)
    [third] = await owner_sql(
        owner_url,
        "SELECT encode(hash, 'hex') AS hash FROM audit_logs WHERE chain_key = :k AND chain_seq = 3",
        {"k": org},
    )

    assert await prune(system_sessions, store, tmp_path, YEAR) == 5  # 3 + 2

    # The organization's chain lost exactly its prefix; its base is the last entry removed.
    left = await owner_sql(
        owner_url,
        "SELECT chain_seq, action FROM audit_logs WHERE chain_key = :k ORDER BY chain_seq",
        {"k": org},
    )
    assert [(r.chain_seq, r.action) for r in left] == [
        (4, "test.retention"), (5, "test.retention"), (6, "audit.prune")
    ]  # fmt: skip
    [head] = await owner_sql(
        owner_url,
        "SELECT base_seq, encode(base_hash, 'hex') AS base_hash FROM audit_chain_heads "
        "WHERE chain_key = :k",
        {"k": org},
    )
    assert (head.base_seq, head.base_hash) == (3, third.hash)

    # The export holds them with their hashes; the prune record names it and its digest.
    key = audit_retention.export_key(org, 1, 3)
    stored = (tmp_path / "objects" / key).read_bytes()
    lines = [json.loads(x) for x in gzip.decompress(stored).decode().splitlines()]
    assert [x["chain_seq"] for x in lines] == [1, 2, 3]
    assert lines[2]["hash"] == third.hash
    assert [x["details"]["n"] for x in lines] == [0, 1, 2]
    [record] = await owner_sql(
        owner_url,
        "SELECT organization_id, details FROM audit_logs WHERE action = 'audit.prune' "
        "AND chain_key = :k",
        {"k": org},
    )
    assert record.organization_id == org
    assert (record.details["from_seq"], record.details["to_seq"]) == (1, 3)
    assert record.details["object_key"] == key
    assert record.details["sha256"] == hashlib.sha256(stored).hexdigest()
    assert (tmp_path / "objects" / audit_retention.export_key(NIL, 1, 2)).exists()

    # Every chain still verifies, the pruned ones from their base.
    async with system_sessions() as s, s.begin():
        reports = {r.chain_key: r for r in await audit_chain.verify_all(s)}
    assert all(r.intact for r in reports.values()), {
        k: [(b.chain_seq, b.problem) for b in r.breaks] for k, r in reports.items()
    }
    assert (reports[org].entries, reports[NIL].entries) == (3, 2)  # nil: the recent + its prune

    # Nothing more: the recent entry stops each chain, and the floor holds whatever the setting.
    assert await prune(system_sessions, store, tmp_path, YEAR) == 0
    assert await prune(system_sessions, store, tmp_path, timedelta(days=1)) == 0

    async def delete_recent() -> None:
        async with system_sessions() as s, s.begin():
            await s.execute(text("SELECT set_config('aifp.audit_retention', 'on', true)"))
            await s.execute(
                text("DELETE FROM audit_logs WHERE chain_key = :k AND chain_seq = 4"), {"k": org}
            )

    with pytest.raises(DBAPIError, match="append-only"):  # the trigger's own 30-day floor
        await delete_recent()
