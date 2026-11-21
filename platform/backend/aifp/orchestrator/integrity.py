"""Scheduled integrity checks of a deployed platform (P8 slice 13; migration 0033).

Two checks the CLI could already run by hand, run by a worker maintenance task once a day so a
deployed platform is watched without anyone remembering to:

- ``audit_chain``: every audit hash chain verified (09 SC-43, :mod:`aifp.iam.audit_chain`);
- ``false_passes``: the false-pass audit (SM-07, :mod:`aifp.gates.audit`) over the gate results
  of the last ``WINDOW``, so each result is looked at on at least two days.

Each run is a row in ``integrity_checks`` with its status (``ok``, ``findings``, ``error``), a
summary and the first ``MAX_FINDINGS`` findings; findings and errors are logged at ``error``
(``integrity.findings``, ``integrity.error``), for the platform's alerting. A check that failed
to run records ``error`` and does not stop the other. Platform admins read the latest of each at
``GET /admin/integrity``. The task looks every hour and runs a check whose last run is a day old,
so a restarted worker does not repeat it; rows older than ``KEEP`` are removed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.ids import uuid7
from aifp.core.logging import get_logger
from aifp.gates.audit import false_pass_count, false_passes
from aifp.iam import audit_chain

log = get_logger(__name__)

KINDS = ("audit_chain", "false_passes")
EVERY = timedelta(hours=24)
WINDOW = timedelta(days=2)
KEEP = timedelta(days=90)
MAX_FINDINGS = 100
LOCK_KEY = 0x41494650_000B  # 'AIFP' + task id (aifp.jobs.worker)
INTERVAL_S = 3600.0


@dataclass(frozen=True, slots=True)
class IntegrityCheck:
    kind: str
    status: str
    summary: dict[str, Any]
    findings: list[dict[str, Any]]


async def _audit_chain(session: AsyncSession) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    reports = await audit_chain.verify_all(session)
    findings = [
        {
            "chain_key": str(b.chain_key),
            "chain_seq": b.chain_seq,
            "problem": b.problem,
            "detail": b.detail,
        }
        for r in reports
        for b in r.breaks
    ]
    summary = {
        "chains": len(reports),
        "entries": sum(r.entries for r in reports),
        "anonymised": sum(r.anonymised for r in reports),
        "breaks": len(findings),
        "broken_chains": sum(1 for r in reports if not r.intact),
    }
    return summary, findings


async def _false_passes(
    session: AsyncSession, started: datetime
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    since = started - WINDOW
    found = await false_passes(session, since)
    summary = {"false_passes": false_pass_count(found), "since": since.isoformat()}
    return summary, [f.as_dict() for f in found]


async def run_check(session: AsyncSession, kind: str) -> IntegrityCheck:
    """Run one check and record it (``aifp_system``; the caller's transaction)."""
    started = datetime.now(UTC)
    try:
        async with session.begin_nested():  # a failed check leaves the transaction usable
            if kind == "audit_chain":
                summary, findings = await _audit_chain(session)
            else:
                summary, findings = await _false_passes(session, started)
        status = "findings" if findings else "ok"
    except Exception as exc:
        summary, findings, status = {"error": type(exc).__name__}, [], "error"
        log.error("integrity.error", kind=kind, error_type=type(exc).__name__)
    summary = {**summary, "findings_total": len(findings)}
    kept = findings[:MAX_FINDINGS]
    await session.execute(
        text(
            "INSERT INTO integrity_checks (id, kind, status, summary, findings, started_at) "
            "VALUES (:id, :kind, :status, CAST(:summary AS jsonb), CAST(:findings AS jsonb), :at)"
        ),
        {
            "id": uuid7(),
            "kind": kind,
            "status": status,
            "summary": json.dumps(summary, default=str),
            "findings": json.dumps(kept, default=str),
            "at": started,
        },
    )
    if status == "findings":
        log.error("integrity.findings", kind=kind, count=len(findings), summary=summary)
    return IntegrityCheck(kind, status, summary, kept)


async def run_due(session: AsyncSession) -> int:
    """Worker maintenance: run each check whose last run is a day old. Returns how many ran."""
    ran = 0
    for kind in KINDS:
        stale = await session.scalar(
            text(
                "SELECT COALESCE(max(finished_at) < now() - make_interval(secs => :every), true) "
                "FROM integrity_checks WHERE kind = :kind"
            ),
            {"kind": kind, "every": EVERY.total_seconds()},
        )
        if stale:
            await run_check(session, kind)
            ran += 1
    await session.execute(
        text("DELETE FROM integrity_checks WHERE finished_at < now() - make_interval(secs => :k)"),
        {"k": KEEP.total_seconds()},
    )
    return ran
