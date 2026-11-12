"""Sandboxes, the commands run in them and their output (13 §2.19). Read-only.

- ``GET /sandboxes``, ``GET /sandboxes/{sandbox_id}`` (``project:view``): the environments gates
  and agents ran commands in.
- ``GET /execs``, ``GET /execs/{exec_id}`` (``project:view``): one record per command, with its
  exit code, duration and where it ran. ``runs/{run_id}/execs`` and ``tasks/{task_id}/execs`` are
  the same list, filtered.
- ``GET /execs/{exec_id}/log`` (``project:view_code``): the command's output as ``text/plain``,
  redacted. The whole output when it was archived (agents' ``exec`` tools), otherwise the stored
  tail (the last 4,000 characters); ``X-Log-Complete`` says which.
- ``GET /logs`` (``project:view_code``): the output of the most recent commands as lines, oldest
  first, for the log view.

**What the lines are.** Output is stored per command, not per line: there is no line timestamp
and no stdout/stderr split. A line's ``ts`` is its command's start, its ``stream`` is
``combined``, and ``seq`` is its position in the stored output. ``source`` is always ``sandbox``:
agent and run messages are in the transcript and the timeline. Live ``log.lines`` events are not
emitted yet, so the view shows a command's output once it has ended.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy import text

from aifp.api.deps import DbDep, PrincipalDep
from aifp.api.v1.schemas import Page
from aifp.core.db import tenant_transaction
from aifp.core.errors import not_found
from aifp.core.logging import redact_text
from aifp.core.objectstore import ObjectStore, ObjectStoreError
from aifp.core.pagination import DEFAULT_LIMIT, decode_cursor, encode_cursor, invalid_cursor
from aifp.iam.policy import ProjectPermission
from aifp.projects.service import load_access, require

router = APIRouter(tags=["logs"])

Limit = Annotated[int, Query(ge=1, le=200)]
SandboxKind = Literal["task", "gate", "preview", "analysis", "import"]
SandboxStatus = Literal["provisioning", "ready", "running", "stopped", "failed", "destroyed"]
ExecOrigin = Literal["agent_tool", "gate", "orchestrator", "preview", "import", "terminal"]
ExecStatus = Literal["running", "exited", "timed_out", "killed", "lost"]
MAX_LOG_BYTES = 1024 * 1024
MAX_LOG_LINES = 2000
LOG_EXECS = 200  # the most recent commands the log view reads


class SandboxOut(BaseModel):
    id: UUID
    kind: SandboxKind
    status: SandboxStatus
    image: str
    image_digest: str | None
    run_id: UUID | None
    task_id: UUID | None
    agent_execution_id: UUID | None
    cpu_limit: float
    memory_mb: int
    disk_mb: int
    pids_limit: int
    network: str
    services: list[Any]
    ports: list[Any]
    started_at: datetime | None
    stopped_at: datetime | None
    expires_at: datetime
    created_at: datetime


class ExecOut(BaseModel):
    id: UUID
    sandbox_id: UUID
    run_id: UUID | None
    task_id: UUID | None
    agent_execution_id: UUID | None
    origin: ExecOrigin
    gate_type: str | None
    gate_scope: str | None
    argv: list[str]
    cwd: str
    status: ExecStatus
    exit_code: int | None
    timed_out: bool
    oom_killed: bool
    duration_ms: int | None
    stdout_bytes: int | None
    stderr_bytes: int | None
    output_truncated: bool
    has_full_log: bool
    started_at: datetime
    ended_at: datetime | None


class ExecDetailOut(ExecOut):
    env_keys: list[str]
    egress_profile: str | None
    signal: str | None
    timeout_s: int
    reports: list[Any]
    gate_result_ids: list[UUID]


class LogLineOut(BaseModel):
    source: Literal["sandbox"]
    sandbox_id: UUID
    exec_id: UUID
    stream: Literal["combined"]
    seq: int
    text: str
    ts: datetime
    run_id: UUID | None
    task_id: UUID | None
    role: str | None
    origin: ExecOrigin
    gate_type: str | None


class LogPageOut(BaseModel):
    items: list[LogLineOut]
    truncated: bool  # older lines exist beyond the commands or the limit read


_SANDBOX = (
    "id, kind, status, image, image_digest, run_id, task_id, agent_execution_id, cpu_limit, "
    "memory_mb, disk_mb, pids_limit, network, services, ports, started_at, stopped_at, "
    "expires_at, created_at"
)
_EXEC = (
    "id, sandbox_id, run_id, task_id, agent_execution_id, origin, gate_type, gate_scope, argv, "
    "cwd, status, exit_code, timed_out, oom_killed, duration_ms, stdout_bytes, stderr_bytes, "
    "output_truncated, (log_ref IS NOT NULL) AS has_full_log, started_at, ended_at"
)


def _sandbox(row: Any) -> SandboxOut:
    fields = {name: getattr(row, name) for name in SandboxOut.model_fields}
    fields["cpu_limit"] = float(row.cpu_limit)
    return SandboxOut(**fields)


def _exec_fields(row: Any) -> dict[str, Any]:
    return {name: getattr(row, name) for name in ExecOut.model_fields}


async def _view(db: DbDep, user_id: UUID, project_id: UUID, permission: ProjectPermission) -> None:
    access = await load_access(db, user_id=user_id, project_id=project_id)
    require(access, permission)


@router.get("/projects/{project_id}/sandboxes", response_model=Page[SandboxOut])
async def list_sandboxes(
    project_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    status: SandboxStatus | None = None,
    kind: SandboxKind | None = None,
    limit: Limit = DEFAULT_LIMIT,
) -> Page[SandboxOut]:
    async with tenant_transaction(db, user_id=principal.user_id):
        await _view(db, principal.user_id, project_id, ProjectPermission.VIEW)
        rows = await db.execute(
            text(
                f"SELECT {_SANDBOX} FROM sandbox_environments WHERE project_id = :p "  # noqa: S608
                "AND (CAST(:status AS text) IS NULL OR status = :status) "
                "AND (CAST(:kind AS text) IS NULL OR kind = :kind) "
                "ORDER BY id DESC LIMIT :limit"
            ),
            {"p": project_id, "status": status, "kind": kind, "limit": limit},
        )
        return Page(items=[_sandbox(row) for row in rows])


@router.get("/projects/{project_id}/sandboxes/{sandbox_id}", response_model=SandboxOut)
async def get_sandbox(
    project_id: UUID, sandbox_id: UUID, db: DbDep, principal: PrincipalDep
) -> SandboxOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        await _view(db, principal.user_id, project_id, ProjectPermission.VIEW)
        row = (
            await db.execute(
                text(
                    f"SELECT {_SANDBOX} FROM sandbox_environments "  # noqa: S608
                    "WHERE project_id = :p AND id = :id"
                ),
                {"p": project_id, "id": sandbox_id},
            )
        ).one_or_none()
    if row is None:
        raise not_found()
    return _sandbox(row)


async def _execs(
    db: DbDep,
    user_id: UUID,
    project_id: UUID,
    *,
    limit: int,
    cursor: str | None,
    filters: dict[str, Any],
) -> Page[ExecOut]:
    before: UUID | None = None
    if cursor is not None:
        try:  # ids are UUIDv7, so they order commands by start time
            before = UUID(str(decode_cursor(cursor).get("before")))
        except ValueError as exc:
            raise invalid_cursor() from exc
    async with tenant_transaction(db, user_id=user_id):
        await _view(db, user_id, project_id, ProjectPermission.VIEW)
        rows = (
            await db.execute(
                text(
                    f"SELECT {_EXEC} FROM sandbox_execs WHERE project_id = :p "  # noqa: S608
                    "AND (CAST(:run AS uuid) IS NULL OR run_id = CAST(:run AS uuid)) "
                    "AND (CAST(:task AS uuid) IS NULL OR task_id = CAST(:task AS uuid)) "
                    "AND (CAST(:agent AS uuid) IS NULL "
                    "     OR agent_execution_id = CAST(:agent AS uuid)) "
                    "AND (CAST(:sandbox AS uuid) IS NULL OR sandbox_id = CAST(:sandbox AS uuid)) "
                    "AND (CAST(:gate AS text) IS NULL OR gate_type = :gate) "
                    "AND (CAST(:origin AS text) IS NULL OR origin = :origin) "
                    "AND (CAST(:status AS text) IS NULL OR status = :status) "
                    "AND (CAST(:before AS uuid) IS NULL OR id < CAST(:before AS uuid)) "
                    "ORDER BY id DESC LIMIT :limit"
                ),
                {
                    "p": project_id,
                    "run": filters.get("run_id"),
                    "task": filters.get("task_id"),
                    "agent": filters.get("agent_execution_id"),
                    "sandbox": filters.get("sandbox_id"),
                    "gate": filters.get("gate_type"),
                    "origin": filters.get("origin"),
                    "status": filters.get("status"),
                    "before": before,
                    "limit": limit + 1,
                },
            )
        ).all()
    more = len(rows) > limit
    rows = rows[:limit]
    return Page(
        items=[ExecOut(**_exec_fields(row)) for row in rows],
        next_cursor=encode_cursor({"before": str(rows[-1].id)}) if more else None,
    )


GateQuery = Annotated[str | None, Query(pattern=r"^[a-z_]{1,40}$")]


@router.get("/projects/{project_id}/execs", response_model=Page[ExecOut])
async def list_execs(
    project_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    run_id: UUID | None = None,
    task_id: UUID | None = None,
    agent_execution_id: UUID | None = None,
    gate_type: GateQuery = None,
    origin: ExecOrigin | None = None,
    status: ExecStatus | None = None,
    limit: Limit = DEFAULT_LIMIT,
    cursor: str | None = None,
) -> Page[ExecOut]:
    filters = {
        "run_id": run_id,
        "task_id": task_id,
        "agent_execution_id": agent_execution_id,
        "gate_type": gate_type,
        "origin": origin,
        "status": status,
    }
    return await _execs(
        db, principal.user_id, project_id, limit=limit, cursor=cursor, filters=filters
    )


@router.get("/projects/{project_id}/runs/{run_id}/execs", response_model=Page[ExecOut])
async def list_run_execs(
    project_id: UUID,
    run_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    limit: Limit = DEFAULT_LIMIT,
    cursor: str | None = None,
) -> Page[ExecOut]:
    return await _execs(
        db, principal.user_id, project_id, limit=limit, cursor=cursor, filters={"run_id": run_id}
    )


@router.get("/projects/{project_id}/tasks/{task_id}/execs", response_model=Page[ExecOut])
async def list_task_execs(
    project_id: UUID,
    task_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    limit: Limit = DEFAULT_LIMIT,
    cursor: str | None = None,
) -> Page[ExecOut]:
    return await _execs(
        db, principal.user_id, project_id, limit=limit, cursor=cursor, filters={"task_id": task_id}
    )


@router.get("/projects/{project_id}/sandboxes/{sandbox_id}/execs", response_model=Page[ExecOut])
async def list_sandbox_execs(
    project_id: UUID,
    sandbox_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    limit: Limit = DEFAULT_LIMIT,
    cursor: str | None = None,
) -> Page[ExecOut]:
    filters = {"sandbox_id": sandbox_id}
    return await _execs(
        db, principal.user_id, project_id, limit=limit, cursor=cursor, filters=filters
    )


@router.get("/projects/{project_id}/execs/{exec_id}", response_model=ExecDetailOut)
async def get_exec(
    project_id: UUID, exec_id: UUID, db: DbDep, principal: PrincipalDep
) -> ExecDetailOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        await _view(db, principal.user_id, project_id, ProjectPermission.VIEW)
        row = (
            await db.execute(
                text(
                    f"SELECT {_EXEC}, env_keys, egress_profile, signal, timeout_s, reports "  # noqa: S608
                    "FROM sandbox_execs WHERE project_id = :p AND id = :id"
                ),
                {"p": project_id, "id": exec_id},
            )
        ).one_or_none()
        if row is None:
            raise not_found()
        gates = await db.scalars(
            text(
                "SELECT id FROM quality_gate_results WHERE project_id = :p "
                "AND :id = ANY(evidence_exec_ids) ORDER BY created_at"
            ),
            {"p": project_id, "id": exec_id},
        )
        return ExecDetailOut(
            **_exec_fields(row),
            env_keys=list(row.env_keys or []),
            egress_profile=row.egress_profile,
            signal=row.signal,
            timeout_s=row.timeout_s,
            reports=list(row.reports or []),
            gate_result_ids=list(gates),
        )


@router.get("/projects/{project_id}/execs/{exec_id}/log", response_model=None)
async def get_exec_log(
    project_id: UUID, exec_id: UUID, request: Request, db: DbDep, principal: PrincipalDep
) -> Response:
    async with tenant_transaction(db, user_id=principal.user_id):
        await _view(db, principal.user_id, project_id, ProjectPermission.VIEW_CODE)
        row = (
            await db.execute(
                text(
                    "SELECT log_ref, output_excerpt, output_truncated FROM sandbox_execs "
                    "WHERE project_id = :p AND id = :id"
                ),
                {"p": project_id, "id": exec_id},
            )
        ).one_or_none()
    if row is None:
        raise not_found()
    body = row.output_excerpt or ""
    # The stored tail is everything only when the output was shorter than the tail.
    complete = not row.output_truncated and len(body) < 4000
    store: ObjectStore | None = getattr(request.app.state, "object_store", None)
    if row.log_ref is not None and store is not None:
        try:
            data, size = await store.read_range(str(row.log_ref), 0, MAX_LOG_BYTES)
        except (ObjectStoreError, OSError):
            pass  # the archive is gone or unreachable: the tail is still the truth
        else:
            body = data.decode("utf-8", "replace")
            complete = size <= MAX_LOG_BYTES and not row.output_truncated
    return Response(
        content=redact_text(body),
        media_type="text/plain; charset=utf-8",
        headers={
            "X-Log-Complete": "true" if complete else "false",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/projects/{project_id}/logs", response_model=LogPageOut)
async def list_logs(
    project_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    run_id: UUID | None = None,
    task_id: UUID | None = None,
    source: Literal["sandbox", "agent", "run"] | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LOG_LINES)] = 1000,
) -> LogPageOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        await _view(db, principal.user_id, project_id, ProjectPermission.VIEW_CODE)
        if source not in {None, "sandbox"}:
            return LogPageOut(items=[], truncated=False)  # not stored as log lines: see above
        rows = (
            await db.execute(
                text(
                    "SELECT e.id, e.sandbox_id, e.run_id, e.task_id, e.origin, e.gate_type, "
                    "e.started_at, e.output_excerpt, t.role "
                    "FROM sandbox_execs e LEFT JOIN execution_tasks t ON t.id = e.task_id "
                    "WHERE e.project_id = :p AND e.output_excerpt IS NOT NULL "
                    "AND e.output_excerpt <> '' "
                    "AND (CAST(:run AS uuid) IS NULL OR e.run_id = CAST(:run AS uuid)) "
                    "AND (CAST(:task AS uuid) IS NULL OR e.task_id = CAST(:task AS uuid)) "
                    "ORDER BY e.id DESC LIMIT :n"
                ),
                {"p": project_id, "run": run_id, "task": task_id, "n": LOG_EXECS + 1},
            )
        ).all()
    truncated = len(rows) > LOG_EXECS
    newest_first: list[list[LogLineOut]] = []
    taken = 0
    for row in rows[:LOG_EXECS]:
        if taken >= limit:
            truncated = True  # older commands were not read
            break
        lines = redact_text(row.output_excerpt).splitlines()
        if taken + len(lines) > limit:
            lines = lines[len(lines) - (limit - taken) :]  # keep the end of the output
            truncated = True
        newest_first.append(
            [
                LogLineOut(
                    source="sandbox",
                    sandbox_id=row.sandbox_id,
                    exec_id=row.id,
                    stream="combined",
                    seq=seq,
                    text=line,
                    ts=row.started_at,
                    run_id=row.run_id,
                    task_id=row.task_id,
                    role=row.role,
                    origin=row.origin,
                    gate_type=row.gate_type,
                )
                for seq, line in enumerate(lines)
            ]
        )
        taken += len(lines)
    return LogPageOut(
        items=[line for block in reversed(newest_first) for line in block], truncated=truncated
    )
