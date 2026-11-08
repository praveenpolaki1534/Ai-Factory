"""``index_codebase`` (05 job registry, queue ``indexing``): bring one ref's code index up to date.

Enqueued by :func:`request_update` after every merge into a run branch, and by symbol lookups
that find the ref's index missing or behind. One active job per ``(project, ref)``; a merge that
lands while one runs is picked up when the job re-checks the ref's head before it finishes, or
by the next request.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.logging import get_logger
from aifp.indexing import index
from aifp.jobs import queue
from aifp.jobs.queue import Job
from aifp.jobs.worker import Handler, JobContext
from aifp.workspace.service import WorkspaceService

log = get_logger(__name__)

INDEX_JOB = "index_codebase"


async def request_update(
    session: AsyncSession, *, organization_id: UUID, project_id: UUID, ref: str
) -> bool:
    """Queue an update of ``ref``'s index (no-op while one is queued or running)."""
    return await queue.enqueue(
        session,
        job_type=INDEX_JOB,
        payload={"project_id": str(project_id), "ref": ref},
        organization_id=organization_id,
        queue="indexing",
        dedupe_key=f"{project_id}:{ref}",
        priority=40,
    )


async def index_codebase(job: Job, ctx: JobContext) -> None:
    workspace = ctx.services.get("workspace")
    if not isinstance(workspace, WorkspaceService) or job.organization_id is None:
        msg = "index_codebase needs the workspace service and a tenant job"
        raise RuntimeError(msg)
    project_id = UUID(str(job.payload["project_id"]))
    ref = str(job.payload["ref"])
    result = await index.update(ctx.app_sessions, workspace, job.organization_id, project_id, ref)
    log.info(
        "indexing.job_done",
        job_id=job.id,
        project_id=str(project_id),
        ref=ref,
        mode=result.mode,
        head=result.head,
    )


HANDLERS: dict[str, Handler] = {INDEX_JOB: index_codebase}
