"""A deleted project: what stops at once, and its purge (05 §11, E9.8, P9 slices 2 and 3).

When a project is deleted (``on_project_deleted``, in the deleting transaction, 05 §11 step 1):
its active run is asked to cancel (``cancel_reason = 'project_deleted'``; the orchestrator stops
its tasks and sandboxes and releases its leases as for any cancel) and its preview is stopped
(``stop_reason = 'project_deleted'``). ``create_run`` refuses a deleted project, so nothing (a
readiness round, a resumed run) starts a new one during the restore window. A restored project
does not resume the cancelled run: it comes back ``paused`` (the orchestrator sets it when the
deletion's cancel completes, ``tick._project_status``), and a person continues that run or starts
a new one.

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

An organization (05 §11 step 4, P9 slice 9) is deleted by its owner (``delete_organization``):
in one transaction every live project's run is asked to cancel and its preview stopped
(``organization_deleted``), and the organization is marked deleted, so no member, API token or
invitation reaches it any more and ``create_run`` refuses its projects. A platform admin can
restore it for ``ORG_RESTORE_WINDOW`` (30 days, :func:`aifp.iam.service.restore_organization`).
After that ``purge_organization`` removes every project of it (deleted or not) with the same
steps as above, then anonymises its audit entries (``organization_id``, ``ip`` and
``user_agent`` NULL, ``details`` without names: :func:`aifp.iam.audit.anonymised`; migration
0031 allows exactly that update), drops its jobs and pending invitations and deletes the
organization row, whose members, tokens, providers, budgets and usage cascade. That last step
and its ``org.purge``
audit entry (kept without an organization, the organization's id as the target) are one
transaction. Its usage history goes with it: nothing is left to bill.
"""

from __future__ import annotations

import contextlib
import json
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.logging import get_logger
from aifp.core.mailer import Email
from aifp.core.objectstore import ObjectStore
from aifp.iam import audit, audit_chain
from aifp.iam.audit import RequestMeta
from aifp.iam.models import Organization
from aifp.iam.policy import OrgPermission, ProjectRole
from aifp.iam.service import ORG_RESTORE_WINDOW, now_utc, require_org
from aifp.jobs.queue import Job, enqueue
from aifp.jobs.worker import Handler, JobContext, PermanentJobError
from aifp.orchestrator import service as runs
from aifp.orchestrator.models import ExecutionRun
from aifp.orchestrator.states import NON_TERMINAL_RUN
from aifp.preview import service as previews
from aifp.projects.models import Project
from aifp.projects.service import RESTORE_WINDOW, ProjectAccess
from aifp.sandbox.client import SandboxUnavailableError
from aifp.sandbox.runner import UnknownSandboxError
from aifp.sandbox.service import SandboxService
from aifp.workspace.service import WorkspaceService

log = get_logger(__name__)

PURGE_JOB = "purge_project"
ORG_PURGE_JOB = "purge_organization"
LOCK_KEY = 0x41494650_000A  # 'AIFP' + task id (aifp.jobs.worker); 0008 is sandbox_orphans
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
_ORG_DUE = f"SELECT 1 FROM organizations WHERE id = :o AND {_PAST_WINDOW}"  # noqa: S608
_ANONYMISE = "SELECT set_config('aifp.audit_anonymise', 'on', true)"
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


async def on_project_deleted(
    session: AsyncSession, access: ProjectAccess, *, reason: str = "project_deleted"
) -> dict[str, Any]:
    """Stop what the project has going (05 §11 step 1); returns what was stopped."""
    project = access.project
    active = (
        await session.scalars(
            select(ExecutionRun)
            .where(
                ExecutionRun.project_id == project.id,
                ExecutionRun.status.in_([s.value for s in NON_TERMINAL_RUN]),
            )
            .with_for_update()
        )
    ).all()
    for run in active:
        await runs.request_cancel(session, run, reason=reason)
    preview = await previews.current(session, project.id)
    stopped = preview is not None and preview.status in previews.ACTIVE
    if stopped:
        await previews.request_stop(session, access, reason=reason)
    return {"runs_cancelled": [run.run_no for run in active], "preview_stopped": stopped}


async def delete_organization(
    session: AsyncSession, *, user_id: UUID, org_id: UUID, meta: RequestMeta
) -> dict[str, Any]:
    """The owner deletes the organization (05 §11 step 4); returns what was stopped.

    The organization row and its live projects are locked first, so a run starting meanwhile
    either finishes starting and is cancelled here, or waits and is then refused.
    """
    _, role = await require_org(session, user_id, org_id, OrgPermission.DELETE)
    org = await session.scalar(
        select(Organization).where(Organization.id == org_id).with_for_update()
    )
    assert org is not None
    projects = (
        await session.scalars(
            select(Project)
            .where(Project.organization_id == org_id, Project.deleted_at.is_(None))
            .order_by(Project.created_at, Project.id)
            .with_for_update()
        )
    ).all()
    runs_cancelled = 0
    previews_stopped = 0
    for project in projects:
        # The owner may do anything in every project, private ones included.
        access = ProjectAccess(project=project, org_role=role, role=ProjectRole.MAINTAINER)
        stopped = await on_project_deleted(session, access, reason="organization_deleted")
        runs_cancelled += len(stopped["runs_cancelled"])
        previews_stopped += int(stopped["preview_stopped"])
    # Who to tell (sent by the api after the response): every member, the owner too.
    deleter = await session.scalar(
        text("SELECT display_name FROM users WHERE id = :u"), {"u": user_id}
    )
    members = (
        await session.execute(
            text(
                "SELECT u.email FROM organization_members m JOIN users u ON u.id = m.user_id "
                "WHERE m.organization_id = :o AND u.deleted_at IS NULL ORDER BY u.email"
            ),
            {"o": org_id},
        )
    ).scalars()
    org.deleted_at = now_utc()
    await session.flush()
    until = (org.deleted_at + ORG_RESTORE_WINDOW).date().isoformat()
    emails = [
        Email(
            to=str(address),
            subject=f"{org.name} was deleted on AI Factory",
            text=(
                f"{deleter or 'An owner'} deleted the organization {org.name} on AI Factory. "
                "Its runs and previews were stopped, and nobody can open it or its projects "
                "any more.\n\n"
                f"A platform administrator can restore it until {until}. After that it is "
                "removed for good, with its projects and their data.\n\n"
                "If you did not expect this, contact your platform administrator.\n"
            ),
        )
        for address in members
    ]
    details = {
        "projects": len(projects),
        "runs_cancelled": runs_cancelled,
        "previews_stopped": previews_stopped,
    }
    await audit.record(
        session,
        action="org.delete",
        meta=meta,
        actor_id=user_id,
        organization_id=org_id,
        target_type="organization",
        target_id=org_id,
        details=details,
    )
    return {"deleted_at": org.deleted_at, "emails": emails, **details}


async def queue_due(
    session: AsyncSession,
    *,
    window: timedelta = RESTORE_WINDOW,
    org_window: timedelta = ORG_RESTORE_WINDOW,
) -> int:
    """Queue a purge for every deleted project and organization past its restore window
    (``aifp_system``)."""
    queued = 0
    due = [
        (PURGE_JOB, "project_id", "projects", "organization_id", window),
        (ORG_PURGE_JOB, "organization_id", "organizations", "id", org_window),
    ]
    for job_type, key, table, org_column, limit_window in due:
        rows = await session.execute(
            text(
                f"SELECT {org_column}, id FROM {table} WHERE {_PAST_WINDOW} "  # noqa: S608
                "ORDER BY deleted_at LIMIT :limit"
            ),
            {"window": _window(limit_window), "limit": DUE_PER_RUN},
        )
        for org, target in rows:
            if await enqueue(
                session,
                job_type=job_type,
                payload={key: str(target)},
                organization_id=org,
                queue="maintenance",
                dedupe_key=str(target),
                priority=10,
            ):
                queued += 1
    return queued


async def _purge_one(
    ctx: JobContext,
    org: UUID,
    project: UUID,
    *,
    guard: str,
    params: dict[str, Any],
    keep_usage: bool,
) -> dict[str, Any] | None:
    """Steps 3.1 to 3.4 for one project. ``guard`` is a query that returns a row while the purge
    is still due; it is checked first and again, locking, in the last transaction. Returns the
    counts, or None when the purge is not due (nothing is touched then)."""
    system = ctx.system_sessions
    assert system is not None
    params = {**params, "p": project, "o": org}
    async with system() as s, s.begin():
        due = await s.scalar(text(guard), params)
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
    if due is None:
        return None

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
        locked = await s.scalar(text(f"{guard} FOR UPDATE"), params)
        if locked is None:
            return None
        if keep_usage:
            kept = await s.execute(text(_KEEP_USAGE), params)
            details["usage_rows_kept"] = int(kept.rowcount or 0)  # type: ignore[attr-defined]
        await s.execute(text(f"DELETE FROM projects WHERE {_THIS}"), params)  # noqa: S608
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
    return details


async def purge_project(job: Job, ctx: JobContext, *, window: timedelta = RESTORE_WINDOW) -> None:
    org = job.organization_id
    if org is None or ctx.system_sessions is None:
        msg = f"{PURGE_JOB} needs the job's organization and the system role"
        raise PermanentJobError(msg)
    project = UUID(str(job.payload["project_id"]))
    details = await _purge_one(
        ctx,
        org,
        project,
        guard=f"SELECT 1 FROM projects WHERE {_THIS} AND {_PAST_WINDOW}",  # noqa: S608
        params={"window": _window(window)},
        keep_usage=True,
    )
    if details is None:  # restored, not yet due, or purged already
        log.info("project.purge_skipped", project_id=str(project))
        return
    log.info("project.purged", project_id=str(project), **details)


async def _anonymise_audit(session: AsyncSession, org: UUID, limit: int) -> int:
    """Anonymise up to ``limit`` of the organization's audit entries; returns how many."""
    await session.execute(text(_ANONYMISE))
    entries = (
        await session.execute(
            text(
                "SELECT id, details FROM audit_logs WHERE organization_id = :o "
                "ORDER BY id LIMIT :n FOR UPDATE"
            ),
            {"o": org, "n": limit},
        )
    ).all()
    if entries:
        await session.execute(
            text(
                "UPDATE audit_logs SET organization_id = NULL, ip = NULL, user_agent = NULL, "
                "details = CAST(:d AS jsonb) WHERE id = :id"
            ),
            [
                {"id": e.id, "d": json.dumps({**audit.anonymised(e.details), "anonymised": True})}
                for e in entries
            ],
        )
    return len(entries)


async def purge_organization(
    job: Job, ctx: JobContext, *, window: timedelta = ORG_RESTORE_WINDOW
) -> None:
    if ctx.system_sessions is None:
        msg = f"{ORG_PURGE_JOB} needs the system role"
        raise PermanentJobError(msg)
    system = ctx.system_sessions
    org = UUID(str(job.payload["organization_id"]))
    params = {"o": org, "window": _window(window)}
    async with system() as s, s.begin():
        due = await s.scalar(text(_ORG_DUE), params)
        projects = list(
            (
                await s.execute(
                    text("SELECT id FROM projects WHERE organization_id = :o ORDER BY id"),
                    {"o": org},
                )
            ).scalars()
        )
    if due is None:  # restored, not yet due, or purged already
        log.info("org.purge_skipped", organization_id=str(org))
        return

    totals = {"projects": 0, "objects": 0, "sandboxes_released": 0, "rows": 0}
    # Each project only while the organization is still due; the organization row goes last.
    guard = f"{_ORG_DUE} AND EXISTS (SELECT 1 FROM projects WHERE {_THIS})"  # noqa: S608
    for project in projects:
        purged = await _purge_one(ctx, org, project, guard=guard, params=params, keep_usage=False)
        if purged is None:
            continue  # gone already (a retry)
        totals["projects"] += 1
        totals["objects"] += int(purged["objects"])
        totals["sandboxes_released"] += int(purged["sandboxes_released"])
        totals["rows"] += sum(purged["rows"].values())

    # Its exported audit entries hold names too (09 SC-43 retention exports).
    store: ObjectStore = ctx.services["object_store"]
    totals["audit_exports"] = await store.delete_project(org, audit_chain.NIL)
    anonymised = 0
    while True:
        async with system() as s, s.begin():
            done = await _anonymise_audit(s, org, BATCH)
        anonymised += done
        if done < BATCH:
            break
    workspace: WorkspaceService = ctx.services["workspace"]
    async with system() as s, s.begin():
        locked = await s.scalar(text(f"{_ORG_DUE} FOR UPDATE"), params)
        if locked is None:
            return
        # Entries written since the batches above, then the organization's other jobs.
        while done := await _anonymise_audit(s, org, BATCH):
            anonymised += done
        dropped = await s.execute(
            text(
                "DELETE FROM jobs WHERE organization_id = :o AND id <> :job AND status <> 'running'"
            ),
            {"o": org, "job": job.id},
        )
        # Its invitations name it (and the invited address) only inside their payload.
        invitations = await s.execute(
            text(
                "DELETE FROM user_tokens WHERE purpose = 'org_invite' "
                "AND payload->>'organization_id' = :org"
            ),
            {"org": str(org)},
        )
        # Where its audit chain ended, kept in the nil chain: the anonymised entries can still
        # be checked against it (09 SC-43).
        chain = await audit_chain.head_of(s, org)
        await s.execute(text("DELETE FROM organizations WHERE id = :o"), {"o": org})
        details: dict[str, Any] = {
            **totals,
            "audit_chain": chain,
            "audit_anonymised": anonymised,
            "jobs_dropped": int(dropped.rowcount or 0),  # type: ignore[attr-defined]
            "invitations_dropped": int(invitations.rowcount or 0),  # type: ignore[attr-defined]
        }
        await audit.record(
            s,
            action="org.purge",
            meta=RequestMeta(),
            actor_id="aifp.purge",
            actor_type="system",
            target_type="organization",
            target_id=org,
            details=details,
        )
    details["directory"] = await workspace.delete_organization(org)
    log.info("org.purged", organization_id=str(org), **details)


HANDLERS: dict[str, Handler] = {PURGE_JOB: purge_project, ORG_PURGE_JOB: purge_organization}
