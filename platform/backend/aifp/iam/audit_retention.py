"""Audit log retention (09 SC-43: kept a year, configurable, then exported and deleted; P8
slice 14; migration 0034).

A worker maintenance task (``prune_due``) removes, per hash chain, the entries older than the
retention period, oldest first:

1. the next run of entries from the chain's base, in ``chain_seq`` order, while each is older
   than the cutoff (a prefix: an entry written late by a long transaction stops the run, so the
   chain never gets a hole);
2. exported as gzip JSON lines, every column, to
   ``objects/{chain_key}/{nil}/audit/{first}-{last}.jsonl.gz``. The key is fixed by the range,
   so a run repeated after a failure writes the same file;
3. in the same transaction, deleted (the trigger allows it only with ``aifp.audit_retention`` set
   and only for entries older than 30 days), and the chain's head records the new base (the last
   entry removed and its hash), so the chain still verifies (:mod:`aifp.iam.audit_chain`);
4. recorded as ``audit.prune`` (the range, how many, the file and its sha256), in the
   organization's chain, or the nil chain when there is none.

The retention period is ``AIFP_AUDIT_RETENTION_DAYS`` (365; never below 30). The organization
purge removes a purged organization's exports with its objects.
"""

from __future__ import annotations

import gzip
import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.logging import get_logger
from aifp.core.objectstore import ObjectStore, project_key
from aifp.iam import audit
from aifp.iam.audit import RequestMeta
from aifp.iam.audit_chain import NIL

log = get_logger(__name__)

FLOOR = timedelta(days=30)  # the trigger refuses to delete anything younger
BATCH = 5000
MAX_PER_RUN = 20_000
LOCK_KEY = 0x41494650_000C  # 'AIFP' + task id (aifp.jobs.worker)
INTERVAL_S = 6 * 3600.0
_COLUMNS = (
    "id, chain_key, chain_seq, encode(prev_hash, 'hex') AS prev_hash, encode(hash, 'hex') AS hash, "
    "organization_id, project_id, actor_type, actor_id, action, target_type, target_id, outcome, "
    "ip::text AS ip, user_agent, request_id, details, created_at"
)


def export_key(chain_key: UUID, first: int, last: int) -> str:
    return project_key(chain_key, NIL, "audit", f"{first:012d}-{last:012d}.jsonl.gz")


def _line(row: Any) -> str:
    entry = {key: getattr(row, key) for key in row._fields}
    return json.dumps(entry, default=str, sort_keys=True)


async def _prune_chain(
    session: AsyncSession,
    store: ObjectStore,
    chain_key: UUID,
    cutoff: datetime,
    budget: int,
    workdir: Any,
) -> int:
    base = int(
        await session.scalar(
            text("SELECT base_seq FROM audit_chain_heads WHERE chain_key = :k FOR UPDATE"),
            {"k": chain_key},
        )
        or 0
    )
    rows = (
        await session.execute(
            text(
                f"SELECT {_COLUMNS} FROM audit_logs WHERE chain_key = :k AND chain_seq > :base "  # noqa: S608
                "ORDER BY chain_seq LIMIT :n"
            ),
            {"k": chain_key, "base": base, "n": min(BATCH, budget)},
        )
    ).all()
    run: list[Any] = []
    for row in rows:
        if row.chain_seq != base + len(run) + 1 or row.created_at >= cutoff:
            break  # a gap (verification reports it) or a younger entry: stop at the prefix
        run.append(row)
    if not run:
        return 0
    first, last = int(run[0].chain_seq), int(run[-1].chain_seq)
    key = export_key(chain_key, first, last)
    body = gzip.compress(("\n".join(_line(r) for r in run) + "\n").encode("utf-8"), mtime=0)
    digest = hashlib.sha256(body).hexdigest()
    path = workdir / f"{chain_key}-{first}.jsonl.gz"
    path.write_bytes(body)
    await store.put_file(key, path, content_type="application/gzip")
    path.unlink()

    await session.execute(text("SELECT set_config('aifp.audit_retention', 'on', true)"))
    await session.execute(
        text("DELETE FROM audit_logs WHERE chain_key = :k AND chain_seq BETWEEN :a AND :b"),
        {"k": chain_key, "a": first, "b": last},
    )
    await session.execute(
        text(
            "UPDATE audit_chain_heads SET base_seq = :b, base_hash = decode(:h, 'hex') "
            "WHERE chain_key = :k"
        ),
        {"k": chain_key, "b": last, "h": run[-1].hash},
    )
    await session.execute(text("SELECT set_config('aifp.audit_retention', 'off', true)"))
    org = await session.scalar(
        text("SELECT id FROM organizations WHERE id = :k AND :k <> :nil"),
        {"k": chain_key, "nil": NIL},
    )
    await audit.record(
        session,
        action="audit.prune",
        meta=RequestMeta(),
        actor_id="aifp.audit_retention",
        actor_type="system",
        organization_id=org,
        target_type="audit_chain",
        target_id=chain_key,
        details={
            "chain_key": str(chain_key),
            "from_seq": first,
            "to_seq": last,
            "entries": len(run),
            "object_key": key,
            "sha256": digest,
            "before": cutoff.isoformat(),
        },
    )
    log.info("audit.pruned", chain_key=str(chain_key), first=first, last=last, object_key=key)
    return len(run)


async def prune_due(
    session: AsyncSession, store: ObjectStore, *, retention: timedelta, workdir: Any
) -> int:
    """Worker maintenance (``aifp_system``): export and remove the audit entries past
    ``retention`` (never less than 30 days). Returns how many were removed."""
    cutoff = datetime.now(UTC) - max(retention, FLOOR)
    keys = [
        UUID(str(k))
        for (k,) in await session.execute(
            text(
                "SELECT h.chain_key FROM audit_chain_heads h WHERE EXISTS (SELECT 1 FROM "
                "audit_logs a WHERE a.chain_key = h.chain_key AND a.chain_seq = h.base_seq + 1 "
                "AND a.created_at < :cutoff) ORDER BY h.chain_key"
            ),
            {"cutoff": cutoff},
        )
    ]
    removed = 0
    for key in keys:
        while removed < MAX_PER_RUN:
            done = await _prune_chain(session, store, key, cutoff, MAX_PER_RUN - removed, workdir)
            removed += done
            if done == 0:
                break
    return removed
