"""Organization playbooks (FR-PLG-05, E10.7; P10 slice 3; migration 0036).

An organization adds its own instructions for one agent role (its conventions, its review
checklist). They are untrusted input that would become instructions to an agent, so:

1. **Scanned on write** with the platform's injection scanner (09 SC-38, the CLI scanner's rules),
   strictly: an example in a code block is not excused, since a playbook is read as instructions
   as a whole. A critical finding makes the version ``blocked``, and it can never be activated;
   otherwise it is ``scanned``.
2. **Activated by a person** (``org:manage_settings``), as a separate step. A version with
   warnings needs them acknowledged. Activating retires the version that was active for the same
   ``(role, name)``; one can also be retired outright. Every step is audited.
3. **Given to the role's agents** in the organization (:func:`active_for`,
   :func:`context_items`): each active playbook is an L2 context item after the platform's L1
   playbook, which states the platform rules take precedence. The context builder keeps it within
   L2's budget and records it if dropped. The ``orchestrator`` role's playbooks reach the planner
   and run triage (P10 slice 11), the other roles' the agent runtime.

Versions are never edited: a change is a new version, scanned again.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.context.builder import ContextItem
from aifp.core.errors import ProblemCode, conflict, field_error, not_found, problem
from aifp.core.ids import uuid7
from aifp.iam import audit
from aifp.iam.audit import RequestMeta
from aifp.iam.policy import OrgPermission
from aifp.iam.service import now_utc, require_org
from aifp.security.injection_scan import scan_text

MAX_CHARS = 8000
_COLUMNS = (
    "id, role, name, version, content, encode(content_sha256, 'hex') AS sha256, status, scan, "
    "created_by, created_at, activated_by, activated_at, retired_at"
)


@dataclass(frozen=True, slots=True)
class OrgPlaybook:
    id: UUID
    role: str
    name: str
    version: int
    content: str
    sha256: str
    status: str
    scan: dict[str, Any]
    created_by: UUID | None
    created_at: datetime
    activated_by: UUID | None
    activated_at: datetime | None
    retired_at: datetime | None


def _row(row: Any) -> OrgPlaybook:
    return OrgPlaybook(**{k: getattr(row, k) for k in OrgPlaybook.__slots__})


async def _get(session: AsyncSession, org_id: UUID, playbook_id: UUID) -> OrgPlaybook:
    row = (
        await session.execute(
            text(
                f"SELECT {_COLUMNS} FROM org_playbooks "  # noqa: S608 - constants only
                "WHERE organization_id = :o AND id = :id FOR UPDATE"
            ),
            {"o": org_id, "id": playbook_id},
        )
    ).one_or_none()
    if row is None:
        raise not_found()
    return _row(row)


async def list_playbooks(
    session: AsyncSession, *, user_id: UUID, org_id: UUID, role: str | None = None
) -> list[OrgPlaybook]:
    await require_org(session, user_id, org_id, OrgPermission.VIEW)
    rows = await session.execute(
        text(
            f"SELECT {_COLUMNS} FROM org_playbooks WHERE organization_id = :o "  # noqa: S608
            "AND (CAST(:r AS text) IS NULL OR role = :r) ORDER BY role, name, version DESC"
        ),
        {"o": org_id, "r": role},
    )
    return [_row(r) for r in rows]


async def create(
    session: AsyncSession,
    *,
    user_id: UUID,
    org_id: UUID,
    role: str,
    name: str,
    content: str,
    meta: RequestMeta,
) -> OrgPlaybook:
    """Scan and store a new version of ``(role, name)``."""
    await require_org(session, user_id, org_id, OrgPermission.MANAGE_SETTINGS)
    known = await session.scalar(
        text("SELECT 1 FROM agent_definitions WHERE organization_id IS NULL AND role = :r LIMIT 1"),
        {"r": role},
    )
    if not known:
        raise field_error("role", "Not an agent role of the platform", "unknown_role")
    body = content.replace("\r\n", "\n").strip()
    if not body or len(body) > MAX_CHARS:
        raise field_error("content", f"1 to {MAX_CHARS} characters", "length")
    result = scan_text(body, strict=True)
    scan = {
        "verdict": result.verdict,
        "findings": [f.as_json() for f in result.findings],
        "scanned_at": now_utc().isoformat(),
    }
    status = "blocked" if result.verdict == "critical" else "scanned"
    version = int(
        await session.scalar(
            text(
                "SELECT COALESCE(max(version), 0) + 1 FROM org_playbooks "
                "WHERE organization_id = :o AND role = :r AND name = :n"
            ),
            {"o": org_id, "r": role, "n": name},
        )
        or 1
    )
    playbook_id = uuid7()
    await session.execute(
        text(
            "INSERT INTO org_playbooks (id, organization_id, role, name, version, content, "
            "content_sha256, status, scan, created_by) VALUES (:id, :o, :r, :n, :v, :c, :sha, "
            ":s, CAST(:scan AS jsonb), :u)"
        ),
        {
            "id": playbook_id,
            "o": org_id,
            "r": role,
            "n": name,
            "v": version,
            "c": body,
            "sha": hashlib.sha256(body.encode("utf-8")).digest(),
            "s": status,
            "scan": json.dumps(scan),
            "u": user_id,
        },
    )
    await audit.record(
        session,
        action="org.playbook_create",
        meta=meta,
        actor_id=user_id,
        organization_id=org_id,
        target_type="org_playbook",
        target_id=playbook_id,
        details={
            "role": role,
            "name": name,
            "version": version,
            "verdict": result.verdict,
            "findings": len(result.findings),
            "status": status,
        },
    )
    return await _get(session, org_id, playbook_id)


async def activate(
    session: AsyncSession,
    *,
    user_id: UUID,
    org_id: UUID,
    playbook_id: UUID,
    acknowledge_warnings: bool,
    meta: RequestMeta,
) -> OrgPlaybook:
    await require_org(session, user_id, org_id, OrgPermission.MANAGE_SETTINGS)
    playbook = await _get(session, org_id, playbook_id)
    if playbook.status == "blocked":
        raise conflict(
            "The scan found prompt injection in this version; it cannot be activated",
            ProblemCode.INVALID_STATE_TRANSITION,
        )
    if playbook.status == "active":
        return playbook
    if playbook.status == "retired":
        raise conflict("A retired version cannot be activated again; write a new version")
    if playbook.scan.get("verdict") == "warning" and not acknowledge_warnings:
        raise problem(
            ProblemCode.VALIDATION_FAILED,
            422,
            "The scan found warnings: review them and activate with acknowledge_warnings",
        )
    replaced = await session.scalar(
        text(
            "UPDATE org_playbooks SET status = 'retired', retired_at = now() "
            "WHERE organization_id = :o AND role = :r AND name = :n AND status = 'active' "
            "RETURNING version"
        ),
        {"o": org_id, "r": playbook.role, "n": playbook.name},
    )
    await session.execute(
        text(
            "UPDATE org_playbooks SET status = 'active', activated_by = :u, activated_at = now() "
            "WHERE id = :id"
        ),
        {"u": user_id, "id": playbook_id},
    )
    await audit.record(
        session,
        action="org.playbook_activate",
        meta=meta,
        actor_id=user_id,
        organization_id=org_id,
        target_type="org_playbook",
        target_id=playbook_id,
        details={
            "role": playbook.role,
            "name": playbook.name,
            "version": playbook.version,
            "replaced_version": replaced,
            "warnings_acknowledged": playbook.scan.get("verdict") == "warning",
        },
    )
    return await _get(session, org_id, playbook_id)


async def retire(
    session: AsyncSession, *, user_id: UUID, org_id: UUID, playbook_id: UUID, meta: RequestMeta
) -> OrgPlaybook:
    await require_org(session, user_id, org_id, OrgPermission.MANAGE_SETTINGS)
    playbook = await _get(session, org_id, playbook_id)
    if playbook.status != "retired":
        await session.execute(
            text("UPDATE org_playbooks SET status = 'retired', retired_at = now() WHERE id = :id"),
            {"id": playbook_id},
        )
        await audit.record(
            session,
            action="org.playbook_retire",
            meta=meta,
            actor_id=user_id,
            organization_id=org_id,
            target_type="org_playbook",
            target_id=playbook_id,
            details={"role": playbook.role, "name": playbook.name, "version": playbook.version},
        )
    return await _get(session, org_id, playbook_id)


async def active_for(session: AsyncSession, org_id: UUID, role: str) -> list[OrgPlaybook]:
    """What the role's agents in the organization are given (a tenant session)."""
    rows = await session.execute(
        text(
            f"SELECT {_COLUMNS} FROM org_playbooks WHERE organization_id = :o "  # noqa: S608
            "AND role = :r AND status = 'active' ORDER BY name"
        ),
        {"o": org_id, "r": role},
    )
    return [_row(r) for r in rows]


def context_items(playbooks: list[OrgPlaybook]) -> list[ContextItem]:
    """The active playbooks as L2 context items, kept ahead of most project memory."""
    return [
        ContextItem.of(
            "L2",
            f"org_playbook:{p.name}",
            context_text(p),
            source_ref=f"org_playbook/{p.id}@v{p.version}",
            priority=0.95,
        )
        for p in playbooks
    ]


def context_text(playbook: OrgPlaybook) -> str:
    """How an active playbook reads in an agent's context."""
    return (
        f"## Organization playbook: {playbook.name} (v{playbook.version})\n"
        "Written by your organization for this role. Follow it where it does not conflict with "
        "the platform rules above, which take precedence.\n\n"
        f"{playbook.content}\n"
    )
