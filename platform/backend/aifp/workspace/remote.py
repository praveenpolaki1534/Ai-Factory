"""How the api reaches the read operations of ``aifp.workspace.views`` (13 §2.15, 12 §3).

- ``LocalReads``: the api reads the workspaces itself. Development and CI only.
- ``WorkerReads``: the production topology gives the api no workspace volume, so it asks a
  worker. The request is a ``workspace_reads`` row and a ``workspace_read`` job; the worker runs
  the operation and stores the answer in the row; the api polls the row, returns the answer and
  deletes it. The api never gets a path into the volume, only the result of a named operation
  on a project the caller was allowed to read.

The request wakes the workers (``notify_workers``) and ``workspace_read`` runs in the worker's
express slots, so it waits neither for the next queue poll nor behind long jobs. A raw file is
limited to ``MAX_REMOTE_BYTES`` because it travels through the database. A request the worker
does not answer within ``timeout_s`` is ``unavailable``.
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.db import tenant_transaction
from aifp.core.ids import uuid7
from aifp.jobs.queue import Job, enqueue, notify_workers
from aifp.jobs.worker import Handler, JobContext, PermanentJobError
from aifp.workspace import reader, views
from aifp.workspace.service import WorkspaceService
from aifp.workspace.views import ReadError, Result

log = structlog.get_logger(__name__)

READ_JOB = "workspace_read"
READ_PRIORITY = 90  # a person is waiting for the answer
MAX_REMOTE_BYTES = 8 * 1024 * 1024
STALE_S = 300  # rows nobody collected: removed with the project's next request
ABANDONED_S = 60  # a request older than this has no reader any more: the worker skips it


class Reads(Protocol):
    @property
    def max_raw_bytes(self) -> int: ...

    async def read(self, org: UUID, project: UUID, op: str, params: dict[str, Any]) -> Result: ...


@dataclass(frozen=True, slots=True)
class LocalReads:
    workspace: WorkspaceService
    max_raw_bytes: int = reader.MAX_RAW_BYTES

    async def read(self, org: UUID, project: UUID, op: str, params: dict[str, Any]) -> Result:
        return await views.read(self.workspace, org, project, op, params)


@dataclass(frozen=True, slots=True)
class WorkerReads:
    sessions: async_sessionmaker[AsyncSession]
    timeout_s: float = 20.0
    max_raw_bytes: int = MAX_REMOTE_BYTES

    async def read(self, org: UUID, project: UUID, op: str, params: dict[str, Any]) -> Result:
        read_id = uuid7()
        async with self.sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
            await s.execute(
                text(
                    "DELETE FROM workspace_reads WHERE project_id = :p "
                    "AND created_at < now() - make_interval(secs => :stale)"
                ),
                {"p": project, "stale": STALE_S},
            )
            await s.execute(
                text(
                    "INSERT INTO workspace_reads (id, organization_id, project_id, op, params) "
                    "VALUES (:id, :org, :p, :op, CAST(:params AS jsonb))"
                ),
                {"id": read_id, "org": org, "p": project, "op": op, "params": json.dumps(params)},
            )
            await enqueue(
                s,
                job_type=READ_JOB,
                payload={"read_id": str(read_id), "project_id": str(project)},
                organization_id=org,
                priority=READ_PRIORITY,
                max_attempts=1,
            )
            await notify_workers(s)
        deadline = time.monotonic() + self.timeout_s
        pause = 0.05
        while True:
            await asyncio.sleep(pause)
            pause = min(pause * 1.5, 0.25)
            expired = time.monotonic() >= deadline
            async with self.sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
                row = (
                    await s.execute(
                        text(
                            "DELETE FROM workspace_reads WHERE id = :id "
                            "AND (status <> 'queued' OR :expired) "
                            "RETURNING status, result, data, error"
                        ),
                        {"id": read_id, "expired": expired},
                    )
                ).one_or_none()
            if row is not None and row.status == "done":
                return row.result or {}, bytes(row.data) if row.data is not None else None
            if row is not None and row.status == "failed":
                raise ReadError(
                    row.error if row.error in {"not_found", "too_large"} else "unavailable"
                )
            if expired:
                log.warning("workspace_read.timeout", read_id=str(read_id), op=op)
                raise ReadError("unavailable")


async def workspace_read(job: Job, ctx: JobContext) -> None:
    """Run one requested read and store its answer in the request's row."""
    if job.organization_id is None:
        msg = "workspace_read jobs are organization-scoped"
        raise PermanentJobError(msg)
    org = job.organization_id
    read_id = UUID(str(job.payload["read_id"]))
    project = UUID(str(job.payload["project_id"]))
    workspace: WorkspaceService = ctx.services["workspace"]
    async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        row = (
            await s.execute(
                text(
                    "SELECT op, params, created_at < now() - make_interval(secs => :old) AS old "
                    "FROM workspace_reads WHERE id = :id AND project_id = :p "
                    "AND status = 'queued'"
                ),
                {"id": read_id, "p": project, "old": ABANDONED_S},
            )
        ).one_or_none()
        if row is not None and row.old:
            await s.execute(text("DELETE FROM workspace_reads WHERE id = :id"), {"id": read_id})
    if row is None or row.old:
        return  # the reader gave up, or the project is gone
    result: dict[str, Any] | None = None
    data: bytes | None = None
    error: str | None = None
    try:
        params = dict(row.params)
        if row.op == "blob":  # the answer travels through the database
            params["max_bytes"] = min(
                int(params.get("max_bytes") or 0) or MAX_REMOTE_BYTES, MAX_REMOTE_BYTES
            )
        result, data = await views.read(workspace, org, project, row.op, params)
    except ReadError as exc:
        error = exc.code
    except Exception:
        log.exception("workspace_read.failed", read_id=str(read_id), op=row.op)
        error = "unavailable"
    async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        await s.execute(
            text(
                "UPDATE workspace_reads SET status = :status, result = CAST(:result AS jsonb), "
                "data = :data, error = :error, completed_at = now() "
                "WHERE id = :id AND status = 'queued'"
            ),
            {
                "id": read_id,
                "status": "failed" if error else "done",
                "result": json.dumps(result) if result is not None else None,
                "data": data,
                "error": error,
            },
        )


HANDLERS: dict[str, Handler] = {READ_JOB: workspace_read}
