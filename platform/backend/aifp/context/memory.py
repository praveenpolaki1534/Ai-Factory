"""Versioned project memory (14 §2.1, 05 §4.5).

Each ``(project, kind, scope_key)`` has one current entry. :func:`put` appends version n+1, links it
to the previous one (``supersedes_id``) and flips the previous row's ``is_current`` in the same
transaction. Content is never changed in place. Writing content identical to the current version
(same text and source references) is a no-op, so repeated refreshes do not grow the history.

Each kind has a single writer role (14 §2.1); callers are internal services running in a tenant
transaction. There is no public memory API in P2.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Integer, LargeBinary, Text, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from aifp.core.db import Base
from aifp.core.ids import uuid7
from aifp.llm.tokens import DEFAULT_HEURISTIC, Heuristic


class MemoryKind(StrEnum):
    PROJECT_SUMMARY = "project_summary"
    ARCHITECTURE_SUMMARY = "architecture_summary"
    MODULE_SUMMARY = "module_summary"
    CONVENTION = "convention"
    DECISION = "decision"
    KNOWN_ISSUE = "known_issue"
    EXECUTION_SUMMARY = "execution_summary"
    TASK_STATUS = "task_status"
    AGENT_NOTE = "agent_note"
    GLOSSARY = "glossary"
    UNIFIED_SPEC = "unified_spec"
    LEARNING = "learning"  # a failure and what fixed it (aifp.context.learnings)


class ProjectMemory(Base):
    __tablename__ = "project_memory"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    organization_id: Mapped[UUID] = mapped_column()
    project_id: Mapped[UUID] = mapped_column()
    kind: Mapped[str] = mapped_column(Text)
    scope_key: Mapped[str] = mapped_column(Text, server_default="")
    owner_role: Mapped[str | None] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text)
    content_tokens: Mapped[int] = mapped_column(Integer)
    content_sha256: Mapped[bytes] = mapped_column(LargeBinary)
    source_refs: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default="[]")
    version: Mapped[int] = mapped_column(Integer)
    is_current: Mapped[bool] = mapped_column(server_default="true")
    checkpoint_id: Mapped[UUID | None] = mapped_column()  # FK project_versions (DB-enforced)
    supersedes_id: Mapped[UUID | None] = mapped_column(ForeignKey("project_memory.id"))
    created_by_agent_execution_id: Mapped[UUID | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default="now()")


def _sha(content: str) -> bytes:
    return hashlib.sha256(content.encode("utf-8")).digest()


async def current(
    session: AsyncSession, project_id: UUID, kind: MemoryKind, scope_key: str = ""
) -> ProjectMemory | None:
    entry: ProjectMemory | None = await session.scalar(
        select(ProjectMemory).where(
            ProjectMemory.project_id == project_id,
            ProjectMemory.kind == kind,
            ProjectMemory.scope_key == scope_key,
            ProjectMemory.is_current,
        )
    )
    return entry


async def current_of_kinds(
    session: AsyncSession, project_id: UUID, kinds: Iterable[MemoryKind]
) -> list[ProjectMemory]:
    """Current entries of several kinds, in a stable order (kind, scope_key)."""
    rows = await session.scalars(
        select(ProjectMemory)
        .where(
            ProjectMemory.project_id == project_id,
            ProjectMemory.kind.in_([k.value for k in kinds]),
            ProjectMemory.is_current,
        )
        .order_by(ProjectMemory.kind, ProjectMemory.scope_key)
    )
    return list(rows)


async def current_in(
    session: AsyncSession, project_id: UUID, kind: MemoryKind, scope_keys: Iterable[str]
) -> list[ProjectMemory]:
    """Current entries of one kind for the given scope keys, ordered by scope key."""
    keys = sorted(set(scope_keys))
    if not keys:
        return []
    rows = await session.scalars(
        select(ProjectMemory)
        .where(
            ProjectMemory.project_id == project_id,
            ProjectMemory.kind == kind.value,
            ProjectMemory.scope_key.in_(keys),
            ProjectMemory.is_current,
        )
        .order_by(ProjectMemory.scope_key)
    )
    return list(rows)


async def snapshot(session: AsyncSession, project_id: UUID) -> dict[str, str]:
    """``"<kind>:<scope_key>" → memory id`` of every current entry (14 §11), for checkpoints."""
    rows = await session.execute(
        select(ProjectMemory.kind, ProjectMemory.scope_key, ProjectMemory.id)
        .where(ProjectMemory.project_id == project_id, ProjectMemory.is_current)
        .order_by(ProjectMemory.kind, ProjectMemory.scope_key)
    )
    return {f"{kind}:{scope}": str(entry_id) for kind, scope, entry_id in rows}


async def history(
    session: AsyncSession, project_id: UUID, kind: MemoryKind, scope_key: str = ""
) -> list[ProjectMemory]:
    rows = await session.scalars(
        select(ProjectMemory)
        .where(
            ProjectMemory.project_id == project_id,
            ProjectMemory.kind == kind,
            ProjectMemory.scope_key == scope_key,
        )
        .order_by(ProjectMemory.version.desc())
    )
    return list(rows)


async def put(
    session: AsyncSession,
    *,
    organization_id: UUID,
    project_id: UUID,
    kind: MemoryKind,
    content: str,
    scope_key: str = "",
    owner_role: str | None = None,
    source_refs: Sequence[dict[str, Any]] = (),
    created_by_agent_execution_id: UUID | None = None,
    heuristic: Heuristic = DEFAULT_HEURISTIC,
) -> ProjectMemory:
    """Append a new version (or return the current one when nothing changed)."""
    digest = _sha(content)
    refs = [dict(ref) for ref in source_refs]
    previous: ProjectMemory | None = await session.scalar(
        select(ProjectMemory)
        .where(
            ProjectMemory.project_id == project_id,
            ProjectMemory.kind == kind,
            ProjectMemory.scope_key == scope_key,
            ProjectMemory.is_current,
        )
        .with_for_update()
    )
    if previous is not None and previous.content_sha256 == digest and previous.source_refs == refs:
        return previous
    if previous is not None:
        await session.execute(
            update(ProjectMemory).where(ProjectMemory.id == previous.id).values(is_current=False)
        )
    entry = ProjectMemory(
        id=uuid7(),
        organization_id=organization_id,
        project_id=project_id,
        kind=kind.value,
        scope_key=scope_key,
        owner_role=owner_role,
        content=content,
        content_tokens=heuristic.text_tokens(len(content)),
        content_sha256=digest,
        source_refs=refs,
        version=(previous.version + 1) if previous else 1,
        is_current=True,
        supersedes_id=previous.id if previous else None,
        created_by_agent_execution_id=created_by_agent_execution_id,
    )
    session.add(entry)
    await session.flush()
    return entry


async def restore(
    session: AsyncSession, project_id: UUID, snapshot_map: dict[str, str]
) -> dict[str, int]:
    """Bring the project's memory back to a checkpoint's ``snapshot`` (14 §11, FR-MEM-05).

    History is appended to, never rewritten, as for the files: an entry whose current version is
    not the snapshot's gets a **new** version with the snapshot's content (and owner and source
    references); an entry that did not exist at the checkpoint stops being current; one that
    matches is left alone. Returns how many entries were restored, retired and unchanged."""
    wanted: dict[tuple[str, str], UUID] = {}
    for name, ref in snapshot_map.items():
        kind, _, scope = name.partition(":")
        wanted[(kind, scope)] = UUID(str(ref))
    current = {
        (row.kind, row.scope_key): row
        for row in await session.scalars(
            select(ProjectMemory)
            .where(ProjectMemory.project_id == project_id, ProjectMemory.is_current)
            .with_for_update()
        )
    }
    counts = {"restored": 0, "retired": 0, "unchanged": 0}
    for pair, row in current.items():
        if pair not in wanted:
            await session.execute(
                update(ProjectMemory).where(ProjectMemory.id == row.id).values(is_current=False)
            )
            counts["retired"] += 1
    sources = {
        row.id: row
        for row in await session.scalars(
            select(ProjectMemory).where(
                ProjectMemory.project_id == project_id,
                ProjectMemory.id.in_(list(wanted.values())),
            )
        )
    }
    for (kind, scope), wanted_id in sorted(wanted.items()):
        now = current.get((kind, scope))
        if now is not None and now.id == wanted_id:
            counts["unchanged"] += 1
            continue
        source = sources.get(wanted_id)
        if source is None:  # the snapshot names an entry this project does not have
            continue
        if now is not None:
            await session.execute(
                update(ProjectMemory).where(ProjectMemory.id == now.id).values(is_current=False)
            )
        last = await session.scalar(
            select(ProjectMemory.version)
            .where(
                ProjectMemory.project_id == project_id,
                ProjectMemory.kind == kind,
                ProjectMemory.scope_key == scope,
            )
            .order_by(ProjectMemory.version.desc())
            .limit(1)
        )
        session.add(
            ProjectMemory(
                id=uuid7(),
                organization_id=source.organization_id,
                project_id=project_id,
                kind=kind,
                scope_key=scope,
                owner_role=source.owner_role,
                content=source.content,
                content_tokens=source.content_tokens,
                content_sha256=source.content_sha256,
                source_refs=list(source.source_refs or []),
                version=int(last or 0) + 1,
                is_current=True,
                supersedes_id=now.id if now is not None else None,
            )
        )
        await session.flush()
        counts["restored"] += 1
    return counts


@dataclass(frozen=True, slots=True)
class MemoryChange:
    """One entry that differs between two memory states (``before`` or ``after`` is None when
    the entry did not exist on that side)."""

    kind: str
    scope_key: str
    status: Literal["added", "removed", "changed"]
    before: ProjectMemory | None
    after: ProjectMemory | None


@dataclass(frozen=True, slots=True)
class MemoryComparison:
    changes: list[MemoryChange]
    unchanged: int


async def compare(
    session: AsyncSession, project_id: UUID, before: dict[str, str], after: dict[str, str]
) -> MemoryComparison:
    """What changed in the memory between two snapshots (``"<kind>:<scope_key>" → id``, as
    :func:`snapshot` and checkpoints keep them), by content: a restore writes a new version with
    the old text, and that is no change. Entries in key order."""
    ids = {UUID(str(v)) for v in (*before.values(), *after.values())}
    rows = {
        row.id: row
        for row in await session.scalars(
            select(ProjectMemory).where(
                ProjectMemory.project_id == project_id, ProjectMemory.id.in_(ids)
            )
        )
    }

    def entry(snapshot_map: dict[str, str], key: str) -> ProjectMemory | None:
        ref = snapshot_map.get(key)
        return rows.get(UUID(str(ref))) if ref is not None else None

    changes: list[MemoryChange] = []
    unchanged = 0
    for key in sorted(set(before) | set(after)):
        old, new = entry(before, key), entry(after, key)
        if old is None and new is None:
            continue
        kind, _, scope = key.partition(":")
        if old is None:
            changes.append(MemoryChange(kind, scope, "added", None, new))
        elif new is None:
            changes.append(MemoryChange(kind, scope, "removed", old, None))
        elif old.content_sha256 != new.content_sha256:
            changes.append(MemoryChange(kind, scope, "changed", old, new))
        else:
            unchanged += 1
    return MemoryComparison(changes, unchanged)
