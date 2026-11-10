"""The requirements store (05 §4.3, 13 §2.14, 14 §6): the unified specification as rows.

- **Keys** are stable and project-local: ``REQ-0001`` for functional and non-functional
  requirements and constraints, ``US-0001`` for user stories, ``AC-0003.2`` for the second
  acceptance criterion of ``US-0003`` or ``REQ-0003`` (``AC-0001`` when it has no parent). A
  project-level advisory lock makes allocation safe under concurrency; keys are never reused.
- **Writers:** agents and the platform (``created_by`` ``agent``/``system``) through
  :func:`create` and :func:`add_link`; people through the API (``user``).
- **User edits** change ``title``, ``description``, ``priority`` and ``req_status``
  (``confirmed``/``rejected``), or resolve a conflict by keeping one requirement of its group.
  Every edit increments ``version`` and is audited. ``impl_status`` is never writable here: only
  the final validation sets it (08 §B4).
- **Links** (``requirement_links``) are the traceability matrix: ``derived_from`` a document
  chunk, ``implemented_by`` a task or file, ``verified_by`` a test or gate, and the relations
  between requirements.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.errors import conflict, field_error, not_found
from aifp.core.ids import uuid7
from aifp.events.service import emit
from aifp.iam import audit
from aifp.iam.audit import RequestMeta
from aifp.iam.policy import ProjectPermission
from aifp.projects.service import ProjectAccess, require

Kind = Literal["functional", "non_functional", "constraint", "user_story", "acceptance_criterion"]
Priority = Literal["must", "should", "could", "wont"]
Creator = Literal["agent", "user", "system"]
KINDS: tuple[str, ...] = (
    "functional",
    "non_functional",
    "constraint",
    "user_story",
    "acceptance_criterion",
)
REQ_STATUSES = ("draft", "confirmed", "conflicting", "duplicate", "rejected", "superseded")
IMPL_STATUSES = ("implemented", "partial", "not_implemented", "blocked", "needs_human_input")
PRIORITIES = ("must", "should", "could", "wont")
RELATIONS = (
    "derived_from",
    "implemented_by",
    "verified_by",
    "conflicts_with",
    "duplicates",
    "supersedes",
    "depends_on",
)
TARGET_KINDS = (
    "task",
    "file",
    "symbol",
    "test",
    "gate",
    "endpoint",
    "document_chunk",
    "requirement",
)
USER_STATUSES = frozenset({"confirmed", "rejected"})
_NUMBER = re.compile(r"^(?:REQ|US)-([0-9]{3,5})$")
_COLUMNS = (
    "id, project_id, req_key, kind, parent_id, title, description, priority, module_key, "
    "req_status, impl_status, impl_evidence, source_refs, conflict_group_id, ambiguity_notes, "
    "version, created_by, created_at, updated_at"
)


@dataclass(frozen=True, slots=True)
class Requirement:
    id: UUID
    project_id: UUID
    req_key: str
    kind: str
    parent_id: UUID | None
    title: str
    description: str
    priority: str
    module_key: str | None
    req_status: str
    impl_status: str
    impl_evidence: dict[str, Any]
    source_refs: list[dict[str, Any]]
    conflict_group_id: UUID | None
    ambiguity_notes: str | None
    version: int
    created_by: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class Link:
    id: UUID
    relation: str
    target_kind: str
    target_id: UUID | None
    target_ref: str | None
    confidence: float | None
    created_by: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Detail:
    requirement: Requirement
    children: list[Requirement]
    links: list[Link]


def _req(row: Any) -> Requirement:
    return Requirement(*row)


async def _lock(session: AsyncSession, project_id: UUID) -> None:
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"requirements:{project_id}"},
    )


async def _next_key(
    session: AsyncSession, project_id: UUID, kind: str, parent: Requirement | None
) -> str:
    if kind == "acceptance_criterion" and parent is not None:
        number = _NUMBER.match(parent.req_key)
        if number is not None:
            base = f"AC-{number.group(1)}"
            count = await session.scalar(
                text(
                    "SELECT count(*) FROM project_requirements "
                    "WHERE project_id = :p AND req_key LIKE :like"
                ),
                {"p": project_id, "like": f"{base}.%"},
            )
            return f"{base}.{int(count or 0) + 1}"
    prefix = {"user_story": "US", "acceptance_criterion": "AC"}.get(kind, "REQ")
    highest = await session.scalar(
        text(
            "SELECT max(CAST(substring(req_key from '^[A-Z]+-([0-9]+)$') AS integer)) "
            "FROM project_requirements WHERE project_id = :p AND req_key ~ :pattern"
        ),
        {"p": project_id, "pattern": f"^{prefix}-[0-9]+$"},
    )
    return f"{prefix}-{int(highest or 0) + 1:04d}"


async def _get(session: AsyncSession, project_id: UUID, requirement_id: UUID) -> Requirement:
    row = (
        await session.execute(
            text(
                f"SELECT {_COLUMNS} FROM project_requirements "  # noqa: S608 - fixed columns
                "WHERE id = :id AND project_id = :p"
            ),
            {"id": requirement_id, "p": project_id},
        )
    ).one_or_none()
    if row is None:
        raise not_found()
    return _req(row)


async def create(
    session: AsyncSession,
    *,
    organization_id: UUID,
    project_id: UUID,
    kind: str,
    title: str,
    description: str,
    priority: str = "should",
    parent_id: UUID | None = None,
    created_by: Creator = "agent",
    source_refs: list[dict[str, Any]] | None = None,
    module_key: str | None = None,
    ambiguity_notes: str | None = None,
    agent_execution_id: UUID | None = None,
) -> Requirement:
    """Insert a requirement with the next key of its kind (no permission check: callers own it)."""
    await _lock(session, project_id)
    parent = await _get(session, project_id, parent_id) if parent_id is not None else None
    if parent is not None and parent.kind == "acceptance_criterion":
        raise field_error("parent_id", "an acceptance criterion cannot have children")
    key = await _next_key(session, project_id, kind, parent)
    requirement_id = uuid7()
    await session.execute(
        text(
            "INSERT INTO project_requirements (id, organization_id, project_id, req_key, kind, "
            "parent_id, title, description, priority, module_key, source_refs, ambiguity_notes, "
            "created_by, created_by_agent_execution_id) VALUES (:id, :o, :p, :key, :kind, "
            ":parent, :title, :description, :priority, :module, CAST(:refs AS jsonb), :notes, "
            ":by, :execution)"
        ),
        {
            "id": requirement_id,
            "o": organization_id,
            "p": project_id,
            "key": key,
            "kind": kind,
            "parent": parent_id,
            "title": title,
            "description": description,
            "priority": priority,
            "module": module_key,
            "refs": json.dumps(source_refs or []),
            "notes": ambiguity_notes,
            "by": created_by,
            "execution": agent_execution_id,
        },
    )
    for ref in source_refs or []:
        if ref.get("chunk_id"):
            await add_link(
                session,
                organization_id=organization_id,
                project_id=project_id,
                requirement_id=requirement_id,
                relation="derived_from",
                target_kind="document_chunk",
                target_id=UUID(str(ref["chunk_id"])),
                created_by=created_by,
                agent_execution_id=agent_execution_id,
            )
    await emit(
        session,
        organization_id=organization_id,
        project_id=project_id,
        type="requirement.created",
        data={"requirement_id": str(requirement_id), "req_key": key, "kind": kind},
    )
    return await _get(session, project_id, requirement_id)


async def add_link(
    session: AsyncSession,
    *,
    organization_id: UUID,
    project_id: UUID,
    requirement_id: UUID,
    relation: str,
    target_kind: str,
    target_id: UUID | None = None,
    target_ref: str | None = None,
    confidence: float | None = None,
    created_by: Creator = "agent",
    agent_execution_id: UUID | None = None,
) -> UUID:
    """Add a traceability link; the same link is not stored twice."""
    existing = await session.scalar(
        text(
            "SELECT id FROM requirement_links WHERE requirement_id = :r AND relation = :rel "
            "AND target_kind = :kind AND target_id IS NOT DISTINCT FROM :tid "
            "AND target_ref IS NOT DISTINCT FROM :ref"
        ),
        {
            "r": requirement_id,
            "rel": relation,
            "kind": target_kind,
            "tid": target_id,
            "ref": target_ref,
        },
    )
    if existing is not None:
        return UUID(str(existing))
    link_id = uuid7()
    await session.execute(
        text(
            "INSERT INTO requirement_links (id, organization_id, project_id, requirement_id, "
            "relation, target_kind, target_id, target_ref, confidence, created_by, "
            "agent_execution_id) VALUES (:id, :o, :p, :r, :rel, :kind, :tid, :ref, :conf, :by, :e)"
        ),
        {
            "id": link_id,
            "o": organization_id,
            "p": project_id,
            "r": requirement_id,
            "rel": relation,
            "kind": target_kind,
            "tid": target_id,
            "ref": target_ref,
            "conf": confidence,
            "by": created_by,
            "e": agent_execution_id,
        },
    )
    return link_id


async def list_requirements(
    session: AsyncSession,
    access: ProjectAccess,
    *,
    kinds: list[str] | None = None,
    req_statuses: list[str] | None = None,
    impl_statuses: list[str] | None = None,
    priorities: list[str] | None = None,
    module_key: str | None = None,
    q: str | None = None,
    after: str | None = None,
    limit: int = 50,
) -> tuple[list[Requirement], str | None]:
    """A page ordered by key, and the key to continue after."""
    require(access, ProjectPermission.VIEW)
    rows = (
        await session.execute(
            text(
                f"SELECT {_COLUMNS} FROM project_requirements WHERE project_id = :p "  # noqa: S608
                "AND (:no_kinds OR kind = ANY(CAST(:kinds AS text[]))) "
                "AND (:no_rs OR req_status = ANY(CAST(:rs AS text[]))) "
                "AND (:no_im OR impl_status = ANY(CAST(:im AS text[]))) "
                "AND (:no_pr OR priority = ANY(CAST(:pr AS text[]))) "
                "AND (CAST(:module AS text) IS NULL OR module_key = :module) "
                "AND (CAST(:q AS text) IS NULL OR title ILIKE :like OR description ILIKE :like "
                "     OR req_key ILIKE :like) "
                "AND (CAST(:after AS text) IS NULL OR req_key > :after) "
                "ORDER BY req_key LIMIT :n"
            ),
            {
                "p": access.project.id,
                "kinds": kinds or [],
                "no_kinds": not (kinds or []),
                "rs": req_statuses or [],
                "no_rs": not (req_statuses or []),
                "im": impl_statuses or [],
                "no_im": not (impl_statuses or []),
                "pr": priorities or [],
                "no_pr": not (priorities or []),
                "module": module_key,
                "q": q,
                "like": f"%{_like(q)}%" if q else None,
                "after": after,
                "n": limit + 1,
            },
        )
    ).all()
    items = [_req(r) for r in rows[:limit]]
    return items, (items[-1].req_key if len(rows) > limit and items else None)


def _like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def get_detail(session: AsyncSession, access: ProjectAccess, requirement_id: UUID) -> Detail:
    require(access, ProjectPermission.VIEW)
    requirement = await _get(session, access.project.id, requirement_id)
    children = (
        await session.execute(
            text(
                f"SELECT {_COLUMNS} FROM project_requirements "  # noqa: S608 - fixed columns
                "WHERE parent_id = :id ORDER BY req_key"
            ),
            {"id": requirement_id},
        )
    ).all()
    links = (
        await session.execute(
            text(
                "SELECT id, relation, target_kind, target_id, target_ref, confidence, created_by, "
                "created_at FROM requirement_links WHERE requirement_id = :id "
                "ORDER BY relation, created_at, id"
            ),
            {"id": requirement_id},
        )
    ).all()
    return Detail(
        requirement,
        [_req(r) for r in children],
        [
            Link(
                r[0], r[1], r[2], r[3], r[4], float(r[5]) if r[5] is not None else None, r[6], r[7]
            )
            for r in links
        ],
    )


async def update(
    session: AsyncSession,
    access: ProjectAccess,
    *,
    requirement_id: UUID,
    user_id: UUID,
    changes: dict[str, Any],
    meta: RequestMeta,
) -> Requirement:
    """A user's edit. ``changes``: title, description, priority, req_status, keep (bool)."""
    require(access, ProjectPermission.MANAGE_SOURCES)
    project = access.project
    await _lock(session, project.id)
    current = await _get(session, project.id, requirement_id)
    status = changes.get("req_status")
    if status is not None and status not in USER_STATUSES:
        raise field_error("req_status", "only confirmed or rejected can be set")
    fields = {
        k: changes[k]
        for k in ("title", "description", "priority", "req_status")
        if changes.get(k) is not None and changes[k] != getattr(current, k)
    }
    rejected: list[str] = []
    if changes.get("keep"):
        if current.conflict_group_id is None:
            raise conflict("This requirement is not part of a conflict")
        fields["req_status"] = "confirmed"
        rows = await session.execute(
            text(
                "UPDATE project_requirements SET req_status = 'rejected', version = version + 1 "
                "WHERE project_id = :p AND conflict_group_id = :g AND id <> :id "
                "AND req_status <> 'rejected' RETURNING req_key"
            ),
            {"p": project.id, "g": current.conflict_group_id, "id": requirement_id},
        )
        rejected = sorted(r[0] for r in rows)
    if not fields and not rejected:
        return current
    if fields:
        assignments = ", ".join(f"{name} = :{name}" for name in fields)
        await session.execute(
            text(
                f"UPDATE project_requirements SET {assignments}, version = version + 1 "  # noqa: S608
                "WHERE id = :id"
            ),
            {**fields, "id": requirement_id},
        )
    await audit.record(
        session,
        action="requirement.update",
        meta=meta,
        actor_id=user_id,
        organization_id=project.organization_id,
        project_id=project.id,
        target_type="requirement",
        target_id=requirement_id,
        details={
            "req_key": current.req_key,
            "changed": sorted(fields),
            **({"rejected": rejected} if rejected else {}),
        },
    )
    await emit(
        session,
        organization_id=project.organization_id,
        project_id=project.id,
        type="requirement.updated",
        data={
            "requirement_id": str(requirement_id),
            "req_key": current.req_key,
            "changed": sorted(fields),
            "rejected": rejected,
        },
    )
    return await _get(session, project.id, requirement_id)


async def create_by_user(
    session: AsyncSession,
    access: ProjectAccess,
    *,
    user_id: UUID,
    kind: str,
    title: str,
    description: str,
    priority: str,
    parent_id: UUID | None,
    meta: RequestMeta,
) -> Requirement:
    require(access, ProjectPermission.MANAGE_SOURCES)
    project = access.project
    requirement = await create(
        session,
        organization_id=project.organization_id,
        project_id=project.id,
        kind=kind,
        title=title,
        description=description,
        priority=priority,
        parent_id=parent_id,
        created_by="user",
    )
    await audit.record(
        session,
        action="requirement.create",
        meta=meta,
        actor_id=user_id,
        organization_id=project.organization_id,
        project_id=project.id,
        target_type="requirement",
        target_id=requirement.id,
        details={"req_key": requirement.req_key, "kind": kind},
    )
    return requirement
