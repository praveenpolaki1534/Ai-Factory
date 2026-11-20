"""The purge of deleted projects (05 §11 step 3, E9.8, P9 slice 2).

A deleted project can be restored for ``RESTORE_WINDOW`` (7 days, 13 §2.5). After that it is
purged, so nothing of it stays behind:

1. ``queue_due`` (a worker maintenance task, hourly) queues one ``purge_project`` job per project
   whose window has passed (``maintenance`` queue, one job per project at a time).
2. ``purge_project`` (``aifp_system``) checks again that the project is still deleted and past its
   window, then removes, in this order, so that a failure part-way is finished by the retry:
   its objects (``objects/{org}/{project}/``: documents, logs, exec output, exports, demos); what
   the sandbox runner still holds for its open sandboxes; its repository and worktrees; its
   high-volume rows in batches of ``BATCH`` (one transaction each, never one long one); and last
   the project row, whose remaining children cascade. That last step and its audit entry
   (``project.purge``, actor ``system``, the counts) are one transaction.

The organization's usage history stays (05 §11 step 3.5): in the same transaction, the project's
``token_usage`` rows (the daily rollup) are folded into the organization's rows without a project
(``_KEEP_USAGE``: summed per run, day, model and role), and the organization budget keeps its spent
totals. A purged project has had no usage for the whole window, so the rollup never recomputes
those days. The per-call ``cost_records`` go with the project's budgets. Audit entries stay; they
name the project by id.
"""

from __future__ import annotations

import contextlib
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.logging import get_logger
from aifp.core.objectstore import ObjectStore
from aifp.iam import audit
from aifp.iam.audit import RequestMeta
from aifp.jobs.queue import Job, enqueue
from aifp.jobs.worker import Handler, JobContext, PermanentJobError
from aifp.projects.service import RESTORE_WINDOW
from aifp.sandbox.client import SandboxUnavailableError
from aifp.sandbox.runner import UnknownSandboxError
from aifp.sandbox.service import SandboxService
from aifp.workspace.service import WorkspaceService

log = get_logger(__name__)

PURGE_JOB = "purge_project"
LOCK_KEY = 0x41494650_0008  # 'AIFP' + task id (aifp.jobs.worker)
INTERVAL_S = 3600.0
BATCH = 10_000
DUE_PER_RUN = 100
# The children with the most rows, deleted in batches before the project row (05 §11 step 3.3).
HIGH_VOLUME = (
    "run_events",
    "agent_messages",
    "sandbox_execs",
    "test_results",
    "code_edges",
    "embeddings",
    "model_usage",
)
_PAST_WINDOW = "deleted_at IS NOT NULL AND deleted_at < now() - make_interval(secs => :window)"
_THIS = "id = :p AND organization_id = :o"
_SUMS = (
    "calls",
    "failed_calls",
    "input_tokens",
    "output_tokens",
    "cache_read_input_tokens",
    "cache_write_input_tokens",
    "cost_usd",
    "failed_cost_usd",
)
NIL = "'00000000-0000-0000-0000-000000000000'::uuid"
_KEEP_USAGE = f"""
WITH gone AS (
  DELETE FROM token_usage WHERE organization_id = :o AND project_id = :p RETURNING *
)
INSERT INTO token_usage (id, organization_id, project_id, run_id, day, model_config_id,
                         agent_role, tier, {", ".join(_SUMS)}, updated_at)
SELECT gen_random_uuid(), organization_id, NULL, run_id, day, model_config_id, agent_role,
       max(tier), {", ".join(f"sum({c})" for c in _SUMS)}, now()
FROM gone GROUP BY organization_id, run_id, day, model_config_id, agent_role
ON CONFLICT (organization_id, COALESCE(project_id, {NIL}), COALESCE(run_id, {NIL}), day,
             model_config_id, agent_role)
DO UPDATE SET tier = GREATEST(token_usage.tier, EXCLUDED.tier),
              {", ".join(f"{c} = token_usage.{c} + EXCLUDED.{c}" for c in _SUMS)},
              updated_at = now()
"""  # noqa: S608 - constants only


def _window(window: timedelta) -> float:
    return window.total_seconds()


async def queue_due(session: AsyncSession, *, window: timedelta = RESTORE_WINDOW) -> int:
    """Queue a purge for every deleted project past its restore window (``aifp_system``)."""
    rows = await session.execute(
        text(
            f"SELECT organization_id, id FROM projects WHERE {_PAST_WINDOW} "  # noqa: S608
            "ORDER BY deleted_at LIMIT :limit"
        ),
        {"window": _window(window), "limit": DUE_PER_RUN},
    )
    queued = 0
    for org, project in rows:
        if await enqueue(
            session,
            job_type=PURGE_JOB,
            payload={"project_id": str(project)},
            organization_id=org,
            queue="maintenance",
            dedupe_key=str(project),
            priority=10,
        ):
            queued += 1
    return queued


async def purge_project(job: Job, ctx: JobContext, *, window: timedelta = RESTORE_WINDOW) -> None:
    org = job.organization_id
    if org is None or ctx.system_sessions is None:
        msg = f"{PURGE_JOB} needs the job's organization and the system role"
        raise PermanentJobError(msg)
    system = ctx.system_sessions
    project = UUID(str(job.payload["project_id"]))
    params = {"p": project, "o": org, "window": _window(window)}
    async with system() as s, s.begin():
        due = await s.scalar(
            text(
                f"SELECT 1 FROM projects WHERE {_THIS} AND {_PAST_WINDOW}"  # noqa: S608
            ),
            params,
        )
        open_sandboxes = (
            await s.execute(
                text(
                    "SELECT workspace_path FROM sandbox_environments WHERE project_id = :p "
                    "AND status IN ('provisioning', 'ready', 'running') "
                    "AND workspace_path IS NOT NULL"
                ),
                {"p": project},
            )
        ).scalars()
        paths = [str(path) for path in open_sandboxes]
    if due is None:  # restored, not yet due, or purged already
        log.info("project.purge_skipped", project_id=str(project))
        return

    store: ObjectStore = ctx.services["object_store"]
    objects = await store.delete_project(org, project)
    sandboxes: SandboxService | None = ctx.services.get("sandboxes")
    if sandboxes is not None:
        for path in paths:
            with contextlib.suppress(SandboxUnavailableError, UnknownSandboxError):
                await sandboxes.client.release(Path(path))
    workspace: WorkspaceService = ctx.services["workspace"]
    repository = await workspace.delete_project(org, project)

    rows: dict[str, int] = {}
    for table in HIGH_VOLUME:
        rows[table] = 0
        while True:
            async with system() as s, s.begin():
                result = await s.execute(
                    text(
                        f"DELETE FROM {table} WHERE id IN (SELECT id FROM {table} "  # noqa: S608
                        "WHERE project_id = :p LIMIT :batch)"
                    ),
                    {"p": project, "batch": BATCH},
                )
            deleted = int(result.rowcount or 0)  # type: ignore[attr-defined]
            rows[table] += deleted
            if deleted < BATCH:
                break

    details: dict[str, Any] = {
        "objects": objects,
        "repository": repository,
        "sandboxes_released": len(paths),
        "rows": rows,
    }
    async with system() as s, s.begin():
        locked = await s.scalar(
            text(f"SELECT 1 FROM projects WHERE {_THIS} AND {_PAST_WINDOW} FOR UPDATE"),  # noqa: S608
            params,
        )
        if locked is None:
            return
        kept = await s.execute(text(_KEEP_USAGE), {"p": project, "o": org})
        details["usage_rows_kept"] = int(kept.rowcount or 0)  # type: ignore[attr-defined]
        await s.execute(text(f"DELETE FROM projects WHERE {_THIS}"), {"p": project, "o": org})  # noqa: S608
        await audit.record(
            s,
            action="project.purge",
            meta=RequestMeta(),
            actor_id="aifp.purge",
            actor_type="system",
            organization_id=org,
            project_id=project,
            target_type="project",
            target_id=project,
            details=details,
        )
    log.info("project.purged", project_id=str(project), **details)


HANDLERS: dict[str, Handler] = {PURGE_JOB: purge_project}
