"""Audit chain anchors outside the database (09 SC-43; P10 slice 9; migration 0038).

The daily integrity task writes every chain's head to the object store and checks the chains
against the anchors of the last days:

- the first run writes today's anchor; a day later the chains are checked against it and a new
  anchor is written; an anchor is never overwritten;
- a chain rewritten as a whole together with its head (every hash recomputed, as a database
  owner could) still passes the hash chain check, but not the anchors (``anchor_mismatch``);
- a chain cut back to an earlier entry is ``truncated``; an anchor that is not valid JSON is
  ``anchor_unreadable``; a run without an object store skips the anchors;
- ``python -m aifp.manage audit-verify --anchors`` reports the same, read-only (P10 slice 12).

Real PostgreSQL and the local object store.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp import manage
from aifp.core.objectstore import LocalObjectStore
from aifp.iam import audit, audit_anchors, audit_chain
from aifp.iam.audit import RequestMeta
from aifp.orchestrator import integrity
from tests.integration.conftest import make_settings, owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)

REWRITE = """
DO $$
DECLARE r record; prev bytea := NULL;
BEGIN
  FOR r IN SELECT id FROM audit_logs WHERE chain_key = '{org}' ORDER BY chain_seq LOOP
    UPDATE audit_logs a SET prev_hash = prev,
      hash = sha256(COALESCE(prev, ''::bytea) || audit_entry_content(a))
      WHERE a.id = r.id RETURNING a.hash INTO prev;
  END LOOP;
  UPDATE audit_chain_heads SET hash = prev WHERE chain_key = '{org}';
END $$
"""


async def record(sessions: async_sessionmaker[AsyncSession], org: Any, n: int) -> None:
    async with sessions() as s, s.begin():
        for i in range(n):
            await audit.record(
                s, action="test.anchor", meta=RequestMeta(), actor_id="aifp.test",
                actor_type="system", organization_id=org, details={"i": i},
            )  # fmt: skip


async def anchors(
    sessions: async_sessionmaker[AsyncSession], store: LocalObjectStore
) -> integrity.IntegrityCheck:
    async with sessions() as s, s.begin():
        return await integrity.run_check(s, "audit_anchors", store)


async def as_owner(w: World, *statements: str, params: dict[str, Any] | None = None) -> None:
    """Statements a database owner runs with the audit triggers off."""
    await owner_sql(w.owner_url, "ALTER TABLE audit_logs DISABLE TRIGGER USER")
    try:
        for statement in statements:
            binds = params if params and ":o" in statement else {}
            await owner_sql(w.owner_url, statement, binds)
    finally:
        await owner_sql(w.owner_url, "ALTER TABLE audit_logs ENABLE TRIGGER USER")


async def test_a_chain_rewritten_with_its_head_is_found_by_the_anchors(
    world: World,  # noqa: F811
    system_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    tmp_path: Path,
    db_urls: tuple[str, str],
    system_url: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    w = world
    settings = make_settings(db_urls[0], database_system_url=SecretStr(system_url))
    store = LocalObjectStore(tmp_path / "objects")
    today = datetime.now(UTC).date()
    yesterday = today - timedelta(days=1)
    await record(system_sessions, w.org, 3)

    # Without an object store the anchors are skipped; with it, the first run writes today's.
    async with system_sessions() as s, s.begin():
        assert await integrity.run_due(s) == 2
    async with system_sessions() as s, s.begin():
        await s.execute(text("DELETE FROM integrity_checks"))
        assert await integrity.run_due(s, store) == 3
    first = await owner_sql(
        w.owner_url, "SELECT status, summary FROM integrity_checks WHERE kind = 'audit_anchors'"
    )
    assert first[0].status == "ok"
    assert first[0].summary["written"] == today.isoformat()
    assert first[0].summary["anchors"] == []
    today_path = tmp_path / "objects" / audit_anchors.anchor_key(today)
    written = today_path.read_bytes()
    head = await owner_sql(
        w.owner_url, "SELECT seq FROM audit_chain_heads WHERE chain_key = :o", {"o": w.org}
    )
    anchored_seq = int(head[0].seq)
    assert f'"{w.org}": {{"hash": ' in written.decode()

    # A day later: that anchor is yesterday's, the chain has grown, and the check passes.
    yesterday_path = tmp_path / "objects" / audit_anchors.anchor_key(yesterday)
    today_path.replace(yesterday_path)
    await record(system_sessions, w.org, 2)
    checked = await anchors(system_sessions, store)
    assert checked.status == "ok", checked.findings
    assert checked.summary["anchors"] == [yesterday.isoformat()]
    assert checked.summary["chains_checked"] >= 1
    assert checked.summary["days_without_anchor"] == audit_anchors.LOOKBACK_DAYS - 1
    assert checked.summary["written"] == today.isoformat()
    # The operator's command agrees, and writes nothing.
    capsys.readouterr()
    assert await manage._audit_verify(settings, anchors=True, store=store) == 0
    last = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert last["anchors"]["anchors"] == [today.isoformat(), yesterday.isoformat()]
    assert last["problems"] == []

    # Never overwritten: the next run leaves today's anchor as it is.
    before = today_path.read_bytes()
    again = await anchors(system_sessions, store)
    assert again.status == "ok"
    assert again.summary["written"] is None
    assert today_path.read_bytes() == before

    # The owner edits the first entry and recomputes every hash and the head.
    await as_owner(
        w,
        "UPDATE audit_logs SET details = '{\"forged\": true}' WHERE chain_key = :o "
        "AND chain_seq = 1",
        REWRITE.format(org=w.org),
        params={"o": w.org},
    )
    async with system_sessions() as s, s.begin():
        assert (await audit_chain.verify_chain(s, w.org)).intact  # the chain check is fooled
    found = await anchors(system_sessions, store)
    assert found.status == "findings"
    mismatched = {
        (f["anchor"], f["problem"]) for f in found.findings if f["chain_key"] == str(w.org)
    }
    assert mismatched == {
        (yesterday.isoformat(), "anchor_mismatch"), (today.isoformat(), "anchor_mismatch")
    }  # fmt: skip
    capsys.readouterr()
    assert await manage._audit_verify(settings, anchors=True, store=store) == 1
    out = capsys.readouterr().out.splitlines()
    assert json.loads(out[-2])["breaks"] == 0  # the hash chains alone see nothing
    assert {p["problem"] for p in json.loads(out[-1])["problems"]} == {"anchor_mismatch"}

    # The chain cut back to yesterday's anchored entry: today's anchor names an entry beyond it.
    await as_owner(
        w,
        "DELETE FROM audit_logs WHERE chain_key = :o AND chain_seq > :s",
        "UPDATE audit_chain_heads h SET seq = :s, hash = a.hash FROM audit_logs a "
        "WHERE h.chain_key = :o AND a.chain_key = :o AND a.chain_seq = :s",
        params={"o": w.org, "s": anchored_seq},
    )
    cut = await anchors(system_sessions, store)
    problems = {(f["anchor"], f["problem"]) for f in cut.findings if f["chain_key"] == str(w.org)}
    assert (today.isoformat(), "truncated") in problems

    # An anchor that is not valid is a finding of its own.
    (tmp_path / "objects" / audit_anchors.anchor_key(today - timedelta(days=2))).write_bytes(
        b"not json"
    )
    broken = await anchors(system_sessions, store)
    assert any(f["problem"] == "anchor_unreadable" for f in broken.findings)
