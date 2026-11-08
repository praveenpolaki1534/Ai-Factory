"""Run timeline, task diff and task artifacts (13 §2.10-2.11). Read-only.

- **Timeline** ``GET /runs/{run_id}/timeline`` (``project:view``): the run's events in the order
  they happened, without ``log.*`` lines, in pages (``limit`` ≤ 500, ``next_cursor``). Filters
  ``task_id`` and ``type`` (a prefix such as ``task.`` or ``approval.requested``). Items have the
  SSE envelope's fields (13 §3.2) plus the event ``id``.
- **Task diff** ``GET /tasks/{task_id}/diff`` (``project:view_code``): the changes of the task's
  landed attempt (attempt base → attempt commit, as stored when it landed, 08 §A14) in the 13 §2.15
  format: ``stats``, ``files`` with hunks (``format=structured``, the default) or ``patch``
  (``format=unified``); ``path`` keeps one file. ``source`` is ``landed_attempt``, or ``none`` when
  nothing landed yet. The stored diff is at most 64 KiB; beyond it ``truncated`` is true. A
  running attempt's live worktree diff is not served: the api has no access to the workspaces
  (12 §3), and it arrives with the file endpoints of 13 §2.15.
- **Artifacts** ``GET /tasks/{task_id}/artifacts`` lists the task's artifacts (``type`` filter,
  newest first, no content). ``GET …/artifacts/{artifact_id}`` returns one with its ``content``
  when stored inline, else ``302`` to a short-lived download URL (or the bytes from a local store),
  as an attachment with ``nosniff``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request, status
from fastapi.responses import FileResponse, RedirectResponse, Response
from pydantic import BaseModel
from sqlalchemy import text

from aifp.api.deps import DbDep, PrincipalDep, SettingsDep
from aifp.api.v1.schemas import Page
from aifp.core.db import tenant_transaction
from aifp.core.errors import ProblemCode, not_found, problem
from aifp.core.objectstore import ObjectStore, content_disposition
from aifp.core.pagination import decode_cursor, encode_cursor, invalid_cursor
from aifp.iam.policy import ProjectPermission
from aifp.orchestrator import service
from aifp.projects.service import load_access, require
from aifp.workspace import patches

router = APIRouter(tags=["runs"])

ArtifactType = Annotated[str, Query(pattern=r"^[a-z_]{1,40}$")]


class TimelineEvent(BaseModel):
    id: int
    type: str
    ts: datetime
    run_id: UUID | None
    task_id: UUID | None
    data: dict[str, Any]


class DiffLine(BaseModel):
    op: Literal["+", "-", " "]
    text: str


class DiffHunk(BaseModel):
    old_start: int
    old_lines: int
    new_start: int
    new_lines: int
    lines: list[DiffLine]


class DiffFile(BaseModel):
    path: str
    status: Literal["added", "deleted", "renamed", "modified"]
    old_path: str | None
    additions: int
    deletions: int
    binary: bool
    hunks: list[DiffHunk]


class DiffStats(BaseModel):
    files_changed: int
    insertions: int
    deletions: int


class TaskDiffOut(BaseModel):
    task_id: UUID
    source: Literal["landed_attempt", "none"]
    agent_execution_id: UUID | None
    base_commit: str | None
    attempt_commit: str | None
    merged_commit: str | None
    format: Literal["structured", "unified"]
    stats: DiffStats
    files: list[DiffFile]
    patch: str | None
    truncated: bool


class ArtifactOut(BaseModel):
    id: UUID
    task_id: UUID | None
    agent_execution_id: UUID | None
    type: str
    name: str
    media_type: str
    revision: int
    size_bytes: int
    sha256: str
    stored: Literal["inline", "object"]
    metadata: dict[str, Any]
    created_at: datetime


class ArtifactContentOut(ArtifactOut):
    content: str | None


async def _view(db: DbDep, user_id: UUID, project_id: UUID, permission: ProjectPermission) -> None:
    require(await load_access(db, user_id=user_id, project_id=project_id), permission)


@router.get("/projects/{project_id}/runs/{run_id}/timeline", response_model=Page[TimelineEvent])
async def run_timeline(
    project_id: UUID,
    run_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    task_id: UUID | None = None,
    type: Annotated[str | None, Query(pattern=r"^[a-z_.]{1,60}$")] = None,
    cursor: Annotated[str | None, Query(max_length=1024)] = None,
    limit: int = Query(default=100, ge=1, le=500),
) -> Page[TimelineEvent]:
    after = 0
    if cursor is not None:
        value = decode_cursor(cursor).get("after")
        if not isinstance(value, int) or value < 0:
            raise invalid_cursor()
        after = value
    async with tenant_transaction(db, user_id=principal.user_id):
        await _view(db, principal.user_id, project_id, ProjectPermission.VIEW)
        await service.get_run(db, project_id, run_id)
        rows = (
            await db.execute(
                text(
                    "SELECT id, type, run_id, task_id, payload, created_at FROM run_events "
                    "WHERE project_id = :p AND run_id = :r AND id > :after "
                    "AND NOT starts_with(type, 'log.') "
                    "AND (CAST(:task AS uuid) IS NULL OR task_id = CAST(:task AS uuid)) "
                    "AND (CAST(:type AS text) IS NULL OR starts_with(type, CAST(:type AS text))) "
                    "ORDER BY id LIMIT :n"
                ),
                {
                    "p": project_id,
                    "r": run_id,
                    "after": after,
                    "task": task_id,
                    "type": type,
                    "n": limit + 1,
                },
            )
        ).all()
    more = len(rows) > limit
    rows = rows[:limit]
    items = [
        TimelineEvent(
            id=row.id,
            type=row.type,
            ts=row.created_at,
            run_id=row.run_id,
            task_id=row.task_id,
            data=row.payload,
        )
        for row in rows
    ]
    return Page(items=items, next_cursor=encode_cursor({"after": rows[-1].id}) if more else None)


def _diff_files(diff: patches.Diff) -> list[DiffFile]:
    return [
        DiffFile(
            path=f.path,
            status=f.status,
            old_path=f.old_path,
            additions=f.additions,
            deletions=f.deletions,
            binary=f.binary,
            hunks=[
                DiffHunk(
                    old_start=h.old_start,
                    old_lines=h.old_lines,
                    new_start=h.new_start,
                    new_lines=h.new_lines,
                    lines=[DiffLine(op=line.op, text=line.text) for line in h.lines],
                )
                for h in f.hunks
            ],
        )
        for f in diff.files
    ]


@router.get("/projects/{project_id}/tasks/{task_id}/diff", response_model=TaskDiffOut)
async def task_diff(
    project_id: UUID,
    task_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    format: Literal["structured", "unified"] = "structured",
    path: Annotated[str | None, Query(min_length=1, max_length=1024)] = None,
) -> TaskDiffOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        await _view(db, principal.user_id, project_id, ProjectPermission.VIEW_CODE)
        task = await service.get_task(db, project_id, task_id)
        row = (
            await db.execute(
                text(
                    "SELECT a.inline_content, a.metadata, a.agent_execution_id, "
                    "e.attempt_commit FROM task_artifacts a "
                    "LEFT JOIN agent_executions e ON e.id = a.agent_execution_id "
                    "WHERE a.task_id = :t AND a.type = 'diff' "
                    "ORDER BY a.created_at DESC, a.id DESC LIMIT 1"
                ),
                {"t": task.id},
            )
        ).one_or_none()
    landed = row is not None or task.status == "completed"
    body = (row.inline_content or "") if row is not None else ""
    cut = row is not None and (row.inline_content is None or bool(row.metadata.get("truncated")))
    parsed = patches.parse(body, path=path, cut=cut)
    unified = format == "unified"
    return TaskDiffOut(
        task_id=task.id,
        source="landed_attempt" if landed else "none",
        agent_execution_id=row.agent_execution_id if row is not None else None,
        base_commit=task.base_commit if landed else None,
        attempt_commit=row.attempt_commit if row is not None else None,
        merged_commit=task.merged_commit,
        format=format,
        stats=DiffStats(
            files_changed=parsed.files_changed,
            insertions=parsed.insertions,
            deletions=parsed.deletions,
        ),
        files=[] if unified else _diff_files(parsed),
        patch=_unified(body, path) if unified else None,
        truncated=parsed.truncated,
    )


def _unified(body: str, path: str | None) -> str:
    """The stored patch, or only the sections of ``path``."""
    if path is None:
        return body
    sections = body.split("\ndiff --git ")
    keep = []
    for i, section in enumerate(sections):
        text_ = section if i == 0 else "diff --git " + section
        if patches.parse(text_, path=path).files:
            keep.append(text_)
    return "\n".join(keep)


_ARTIFACT_COLUMNS = (
    "id, task_id, agent_execution_id, type, name, media_type, revision, size_bytes, sha256, "
    "metadata, created_at, object_key, (inline_content IS NOT NULL) AS inline"
)


def _artifact(row: Any) -> dict[str, Any]:
    return {
        "id": row.id,
        "task_id": row.task_id,
        "agent_execution_id": row.agent_execution_id,
        "type": row.type,
        "name": row.name,
        "media_type": row.media_type,
        "revision": row.revision,
        "size_bytes": row.size_bytes,
        "sha256": bytes(row.sha256).hex(),
        "stored": "inline" if row.inline else "object",
        "metadata": row.metadata or {},
        "created_at": row.created_at,
    }


@router.get("/projects/{project_id}/tasks/{task_id}/artifacts", response_model=Page[ArtifactOut])
async def list_task_artifacts(
    project_id: UUID,
    task_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    type: ArtifactType | None = None,
    limit: int = Query(default=100, ge=1, le=200),
) -> Page[ArtifactOut]:
    async with tenant_transaction(db, user_id=principal.user_id):
        await _view(db, principal.user_id, project_id, ProjectPermission.VIEW)
        task = await service.get_task(db, project_id, task_id)
        rows = await db.execute(
            text(
                f"SELECT {_ARTIFACT_COLUMNS} FROM task_artifacts "  # noqa: S608 - fixed columns
                "WHERE task_id = :t AND (CAST(:type AS text) IS NULL OR type = :type) "
                "ORDER BY created_at DESC, id DESC LIMIT :n"
            ),
            {"t": task.id, "type": type, "n": limit},
        )
        return Page(items=[ArtifactOut(**_artifact(r)) for r in rows])


@router.get(
    "/projects/{project_id}/tasks/{task_id}/artifacts/{artifact_id}",
    response_model=ArtifactContentOut,
    responses={status.HTTP_302_FOUND: {"description": "Download of an artifact not stored inline"}},
)
async def get_task_artifact(
    project_id: UUID,
    task_id: UUID,
    artifact_id: UUID,
    request: Request,
    db: DbDep,
    settings: SettingsDep,
    principal: PrincipalDep,
) -> ArtifactContentOut | Response:
    async with tenant_transaction(db, user_id=principal.user_id):
        await _view(db, principal.user_id, project_id, ProjectPermission.VIEW)
        task = await service.get_task(db, project_id, task_id)
        row = (
            await db.execute(
                text(
                    f"SELECT {_ARTIFACT_COLUMNS}, inline_content FROM task_artifacts "  # noqa: S608
                    "WHERE id = :a AND task_id = :t"
                ),
                {"a": artifact_id, "t": task.id},
            )
        ).one_or_none()
    if row is None:
        raise not_found()
    if row.inline:
        return ArtifactContentOut(**_artifact(row), content=row.inline_content)
    store: ObjectStore = request.app.state.object_store
    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    url = await store.presigned_download_url(
        row.object_key,
        filename=row.name,
        content_type=row.media_type,
        ttl_s=min(settings.signed_url_ttl_s, 300),
    )
    if url is not None:
        return RedirectResponse(url, status_code=status.HTTP_302_FOUND, headers=headers)
    local = store.local_path(row.object_key)
    if local is None or not local.is_file():
        raise problem(ProblemCode.SERVICE_UNAVAILABLE, 503, "The stored artifact is unavailable")
    return FileResponse(
        local,
        media_type="application/octet-stream",
        headers={**headers, "Content-Disposition": content_disposition(row.name)},
    )
