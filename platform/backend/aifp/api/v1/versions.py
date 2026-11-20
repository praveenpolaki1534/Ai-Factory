"""Versions and checkpoints, read-only (13 §2.16). ``project:view``; ``compare`` needs
``project:view_code`` because it names files.

- ``GET /versions``: the project's checkpoints, newest first, with the gates they passed.
  ``is_current`` marks the checkpoint the project points at (what an export without a
  ``version_id`` takes).
- ``GET /versions/{version_id}``: one checkpoint.
- ``GET /versions/compare?from=&to=``: what changed between two checkpoints: totals and the
  changed files with their line counts, no hunks (``/files/diff`` has those, per file). ``from``
  and ``to`` are version ids or refs of the file endpoints' grammar (``v3``, ``head``,
  ``run:2``, ``empty`` for ``from``, …). Served where the file endpoints are
  (``AIFP_API_WORKSPACE_ACCESS``). ``memory`` says how the project memory differs (14 §11):
  entries added, removed or changed in content, each with both sides' text (cut at
  ``MEMORY_TEXT`` characters). A side's memory is known for ``v<n>`` (what the checkpoint
  kept), ``head`` (the memory now) and ``empty`` (none); for any other ref ``memory`` is null.

- ``POST /versions`` (``project:edit_code``) → ``202``: a manual checkpoint of ``main``,
  ``{label, description}``.
- ``POST /versions/{version_id}/restore`` (``project:restore``, maintainers) → ``202``: ``main``
  gets a new commit with that version's files, after a ``pre_restore`` checkpoint of the current
  state.

Both answer ``409 run_already_active`` while a run is active; the worker does the git work
(:mod:`aifp.orchestrator.versions`) and the result arrives as ``project.checkpoint_created`` (or
``project.checkpoint_failed``) and in ``GET /versions``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from aifp.api.deps import DbDep, MetaDep, PrincipalDep
from aifp.api.idempotency import IdempotencyKeyHeader, replayed
from aifp.api.v1.files import _VERSION, RefOut, _open
from aifp.context import memory
from aifp.context.memory import MemoryComparison, ProjectMemory
from aifp.core.db import tenant_transaction
from aifp.core.errors import not_found
from aifp.iam import idempotency
from aifp.orchestrator import versions
from aifp.projects.service import load_access

router = APIRouter(tags=["versions"])
compare_router = APIRouter(tags=["versions"])

VersionKind = Literal["baseline", "integration", "run_final", "manual", "pre_restore"]
MEMORY_TEXT = 4000  # characters of each side's text in a memory change
MEMORY_CHANGES = 200
RefOrId = Annotated[str, Query(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9:_.-]+$")]

_COLUMNS = (
    "v.id, v.version_no, v.kind, v.label, v.description, v.git_ref, v.commit_sha, v.run_id, "
    "r.run_no, v.parent_version_id, v.stats, v.gate_summary, v.created_by, v.created_at, "
    "(p.current_version_id = v.id) AS is_current"
)
_FROM = (
    "FROM project_versions v JOIN projects p ON p.id = v.project_id "
    "LEFT JOIN execution_runs r ON r.id = v.run_id WHERE v.project_id = :p"
)


class VersionOut(BaseModel):
    id: UUID
    version_no: int
    kind: VersionKind
    label: str | None
    description: str | None
    git_ref: str
    commit_sha: str
    run_id: UUID | None
    run_no: int | None
    parent_version_id: UUID | None
    is_current: bool
    stats: dict[str, Any]
    gate_summary: dict[str, Any]
    created_by: UUID | None
    created_at: datetime


class VersionListOut(BaseModel):
    items: list[VersionOut]


class CompareFileOut(BaseModel):
    path: str
    status: Literal["added", "modified", "deleted"]
    additions: int | None  # null for a binary file
    deletions: int | None


class CompareStats(BaseModel):
    files_changed: int
    insertions: int
    deletions: int


class MemoryEntryOut(BaseModel):
    id: UUID
    version: int
    content: str
    content_truncated: bool


class MemoryChangeOut(BaseModel):
    kind: str
    scope_key: str
    status: Literal["added", "removed", "changed"]
    before: MemoryEntryOut | None
    after: MemoryEntryOut | None


class MemoryCompareOut(BaseModel):
    added: int
    removed: int
    changed: int
    unchanged: int
    changes: list[MemoryChangeOut]
    truncated: bool  # more than MEMORY_CHANGES changes; the counts are complete


class VersionCompareOut(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    from_: RefOut = Field(alias="from")
    to: RefOut
    stats: CompareStats
    files: list[CompareFileOut]
    truncated: bool
    memory: MemoryCompareOut | None  # null when either side's memory is not known


class CheckpointIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)


class VersionQueuedOut(BaseModel):
    status: Literal["queued"] = "queued"
    restoring_version_no: int | None = None  # a restore: the version whose files come back


def _out(row: Any) -> VersionOut:
    return VersionOut(
        id=row.id,
        version_no=row.version_no,
        kind=row.kind,
        label=row.label,
        description=row.description,
        git_ref=row.git_ref,
        commit_sha=row.commit_sha.strip(),
        run_id=row.run_id,
        run_no=row.run_no,
        parent_version_id=row.parent_version_id,
        is_current=bool(row.is_current),
        stats=row.stats or {},
        gate_summary=row.gate_summary or {},
        created_by=row.created_by,
        created_at=row.created_at,
    )


@router.get("/projects/{project_id}/versions", response_model=VersionListOut)
async def list_versions(
    project_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> VersionListOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        await load_access(db, user_id=principal.user_id, project_id=project_id)
        rows = await db.execute(
            text(f"SELECT {_COLUMNS} {_FROM} ORDER BY v.version_no DESC LIMIT :limit"),
            {"p": project_id, "limit": limit},
        )
        return VersionListOut(items=[_out(row) for row in rows])


@compare_router.get(
    "/projects/{project_id}/versions/compare",
    response_model=VersionCompareOut,
    response_model_by_alias=True,
)
async def compare_versions(
    project_id: UUID,
    request: Request,
    db: DbDep,
    principal: PrincipalDep,
    to: RefOrId,
    from_: Annotated[
        str, Query(alias="from", min_length=1, max_length=64, pattern=r"^[A-Za-z0-9:_.-]+$")
    ],
) -> VersionCompareOut:
    refs: list[str] = []
    memory_out: MemoryCompareOut | None = None
    async with tenant_transaction(db, user_id=principal.user_id):
        await load_access(db, user_id=principal.user_id, project_id=project_id)
        for value in (to, from_):
            refs.append(await _ref(db, project_id, value))
        after, before = [await _memory_at(db, project_id, ref) for ref in refs]
        if before is not None and after is not None:
            memory_out = _memory_out(await memory.compare(db, project_id, before, after))
    repo, [new, old] = await _open(request, db, principal.user_id, project_id, *refs)
    found, _ = await repo.read("status", target=new, base_target=old, stats=True)
    return VersionCompareOut(
        from_=RefOut(ref=refs[1], commit_sha=found["base_commit"]),
        to=RefOut(ref=refs[0], commit_sha=found["commit"]),
        stats=CompareStats(**found["stats"]),
        files=[CompareFileOut(**item) for item in found["items"]],
        truncated=found["truncated"],
        memory=memory_out,
    )


async def _memory_at(db: DbDep, project_id: UUID, ref: str) -> dict[str, str] | None:
    """The memory snapshot a ref stands for, when one is known."""
    if ref == "head":
        return await memory.snapshot(db, project_id)
    if ref == "empty":
        return {}
    version = _VERSION.fullmatch(ref)
    if version is None:
        return None
    stored = await db.scalar(
        text(
            "SELECT memory_snapshot FROM project_versions WHERE project_id = :p AND version_no = :n"
        ),
        {"p": project_id, "n": int(version.group(1))},
    )
    return {str(k): str(v) for k, v in stored.items()} if isinstance(stored, dict) else None


def _entry(row: ProjectMemory | None) -> MemoryEntryOut | None:
    if row is None:
        return None
    return MemoryEntryOut(
        id=row.id,
        version=row.version,
        content=row.content[:MEMORY_TEXT],
        content_truncated=len(row.content) > MEMORY_TEXT,
    )


def _memory_out(found: MemoryComparison) -> MemoryCompareOut:
    statuses = [c.status for c in found.changes]
    return MemoryCompareOut(
        added=statuses.count("added"),
        removed=statuses.count("removed"),
        changed=statuses.count("changed"),
        unchanged=found.unchanged,
        changes=[
            MemoryChangeOut(
                kind=c.kind,
                scope_key=c.scope_key,
                status=c.status,
                before=_entry(c.before),
                after=_entry(c.after),
            )
            for c in found.changes[:MEMORY_CHANGES]
        ],
        truncated=len(found.changes) > MEMORY_CHANGES,
    )


async def _ref(db: DbDep, project_id: UUID, value: str) -> str:
    """A version id becomes its ``v<n>`` ref; anything else is a ref already."""
    try:
        version_id = UUID(value)
    except ValueError:
        return value
    number = await db.scalar(
        text("SELECT version_no FROM project_versions WHERE project_id = :p AND id = :id"),
        {"p": project_id, "id": version_id},
    )
    if number is None:
        raise not_found()
    return f"v{number}"


@router.get("/projects/{project_id}/versions/{version_id}", response_model=VersionOut)
async def get_version(
    project_id: UUID, version_id: UUID, db: DbDep, principal: PrincipalDep
) -> VersionOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        await load_access(db, user_id=principal.user_id, project_id=project_id)
        row = (
            await db.execute(
                text(f"SELECT {_COLUMNS} {_FROM} AND v.id = :id"),
                {"p": project_id, "id": version_id},
            )
        ).one_or_none()
    if row is None:
        raise not_found()
    return _out(row)


@router.post(
    "/projects/{project_id}/versions",
    response_model=VersionQueuedOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_checkpoint(
    project_id: UUID,
    body: CheckpointIn,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
    idempotency_key: IdempotencyKeyHeader = None,
) -> VersionQueuedOut | JSONResponse:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        held = await idempotency.claim(
            db,
            user_id=principal.user_id,
            organization_id=access.project.organization_id,
            key=idempotency_key,
            method_path=f"POST /api/v1/projects/{project_id}/versions",
            body=body.model_dump_json().encode(),
        )
        if isinstance(held, idempotency.Stored):
            return replayed(held)
        await versions.request_checkpoint(
            db,
            access,
            user_id=principal.user_id,
            label=body.label.strip(),
            description=body.description,
            meta=meta,
        )
        out = VersionQueuedOut()
        await idempotency.store(db, held, status=202, body=out.model_dump(mode="json"))
    return out


@router.post(
    "/projects/{project_id}/versions/{version_id}/restore",
    response_model=VersionQueuedOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def restore_version(
    project_id: UUID,
    version_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
    idempotency_key: IdempotencyKeyHeader = None,
) -> VersionQueuedOut | JSONResponse:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        held = await idempotency.claim(
            db,
            user_id=principal.user_id,
            organization_id=access.project.organization_id,
            key=idempotency_key,
            method_path=f"POST /api/v1/projects/{project_id}/versions/{version_id}/restore",
        )
        if isinstance(held, idempotency.Stored):
            return replayed(held)
        number = await versions.request_restore(
            db, access, user_id=principal.user_id, version_id=version_id, meta=meta
        )
        out = VersionQueuedOut(restoring_version_no=number)
        await idempotency.store(db, held, status=202, body=out.model_dump(mode="json"))
    return out
