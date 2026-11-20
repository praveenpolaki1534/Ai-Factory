"""Manual checkpoints and restore (13 §2.16, 08 §A15.5, §A16, E9.4; P9 slice 1).

- ``request_checkpoint``: a person's checkpoint of ``main`` (``project:edit_code``), labelled.
- ``request_restore``: a maintainer brings ``main`` back to a version (``project:restore``).

Both are refused while a run is active (``409 run_already_active``): a run works on its own
branch and fast-forwards ``main`` when it completes, so ``main`` must not move under it. The api
checks what it can (the permission, the version, no active run), records the request in the audit
log and queues a job; the repository is the worker's (12 §3), so the worker does the git work.

The worker takes the project row lock (``create_run`` takes it too, so no run can start in
between), checks again for an active run, and then:

- checkpoint: tags ``main`` ``aif/cp/manual/<version_no>`` and records a ``manual`` version whose
  parent is the current one;
- restore: tags ``main`` ``aif/cp/pre-restore/<version_no>`` and records it as a ``pre_restore``
  version, then commits on ``main`` a new commit whose tree is the chosen version's, authored by
  the person, and records it as a ``manual`` version labelled ``restored from v<n>`` that becomes
  the project's current version (what exports and the scorecard take). Its parent is the version
  restored, whose gate summary it keeps: the files are the same. The project's memory comes back
  with the files (14 §11, FR-MEM-05, :func:`aifp.context.memory.restore`): new versions of the
  version's snapshot entries, later entries retired; ``stats.memory`` counts them. History is
  never rewritten and ``aif/baseline`` is never touched; the code index is queued for the new
  ``main``.

Each recorded version emits ``project.checkpoint_created``. A job the worker cannot carry out
(a run started in between, a git failure) emits ``project.checkpoint_failed`` with the reason and
fails without retrying. Tags are immutable, so a retried job reuses a tag it made before only when
it names the same commit.

**Redelivery (E8.4, P8 slice 7).** A worker can die after its work committed but before the job
is marked done, or (restore) after git moved ``main`` but before the database committed; the job
is then delivered again. Neither leaves a duplicate:

- the version a job records carries ``stats.job_id``; under the project lock a delivery first
  looks for it, and a job already done succeeds without doing anything again (even if a run has
  started since);
- a restore first keeps the head it starts from in ``refs/aif/jobs/<job id>``. A later delivery
  starts from that head again, and when ``main`` is already the lost delivery's restore commit
  (its parent is that head and its tree the version's) it takes that commit instead of making
  another. The ref is removed once the restore is recorded.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.context import memory
from aifp.core.db import tenant_transaction
from aifp.core.errors import ProblemCode, conflict, not_found
from aifp.core.ids import uuid7
from aifp.core.logging import get_logger
from aifp.events.service import emit
from aifp.iam import audit
from aifp.iam.audit import RequestMeta
from aifp.iam.policy import ProjectPermission
from aifp.indexing import jobs as indexing_jobs
from aifp.jobs.queue import Job, enqueue, notify_workers
from aifp.jobs.worker import Handler, JobContext, PermanentJobError
from aifp.orchestrator.models import ExecutionRun
from aifp.orchestrator.states import NON_TERMINAL_RUN
from aifp.projects.service import ProjectAccess, require
from aifp.workspace.service import WorkspaceError, WorkspaceService

log = get_logger(__name__)

CHECKPOINT_JOB = "version_checkpoint"
RESTORE_JOB = "version_restore"
MANUAL_TAG = "aif/cp/manual/{}"
PRE_RESTORE_TAG = "aif/cp/pre-restore/{}"
JOB_REF = "refs/aif/jobs/{}"  # where a restore started (a redelivery starts there again)
PRIORITY = 85  # a person is waiting to see the checkpoint


class RefusedError(Exception):
    """The worker cannot carry the job out; the message is shown to the person."""


# --- api side --------------------------------------------------------------------------------


async def _active_run(session: AsyncSession, project_id: UUID) -> int | None:
    found = await session.scalar(
        select(ExecutionRun.run_no)
        .where(
            ExecutionRun.project_id == project_id,
            ExecutionRun.status.in_([s.value for s in NON_TERMINAL_RUN]),
        )
        .limit(1)
    )
    return int(found) if found is not None else None


async def _refuse_while_running(session: AsyncSession, project_id: UUID) -> None:
    active = await _active_run(session, project_id)
    if active is not None:
        raise conflict(
            f"Run {active} is still active; checkpoints and restores wait until it ends",
            ProblemCode.RUN_ALREADY_ACTIVE,
        )


async def request_checkpoint(
    session: AsyncSession,
    access: ProjectAccess,
    *,
    user_id: UUID,
    label: str,
    description: str | None,
    meta: RequestMeta,
) -> None:
    require(access, ProjectPermission.EDIT_CODE)
    project = access.project
    await _refuse_while_running(session, project.id)
    await enqueue(
        session,
        job_type=CHECKPOINT_JOB,
        payload={
            "project_id": str(project.id),
            "user_id": str(user_id),
            "label": label,
            "description": description,
        },
        organization_id=project.organization_id,
        priority=PRIORITY,
        max_attempts=3,
    )
    await notify_workers(session)
    await audit.record(
        session,
        action="project.checkpoint_request",
        meta=meta,
        actor_id=user_id,
        organization_id=project.organization_id,
        project_id=project.id,
        target_type="project",
        target_id=project.id,
        details={"label": label},
    )


async def request_restore(
    session: AsyncSession,
    access: ProjectAccess,
    *,
    user_id: UUID,
    version_id: UUID,
    meta: RequestMeta,
) -> int:
    """Queue the restore of ``version_id``; returns its version number."""
    require(access, ProjectPermission.RESTORE)
    project = access.project
    number = await session.scalar(
        text("SELECT version_no FROM project_versions WHERE project_id = :p AND id = :id"),
        {"p": project.id, "id": version_id},
    )
    if number is None:
        raise not_found()
    await _refuse_while_running(session, project.id)
    queued = await enqueue(
        session,
        job_type=RESTORE_JOB,
        payload={
            "project_id": str(project.id),
            "user_id": str(user_id),
            "version_id": str(version_id),
        },
        organization_id=project.organization_id,
        dedupe_key=str(project.id),  # one restore of a project at a time
        priority=PRIORITY,
        max_attempts=3,
    )
    if not queued:
        raise conflict("A restore of this project is already in progress")
    await notify_workers(session)
    await audit.record(
        session,
        action="project.restore_request",
        meta=meta,
        actor_id=user_id,
        organization_id=project.organization_id,
        project_id=project.id,
        target_type="project_version",
        target_id=version_id,
        details={"version_no": int(number)},
    )
    return int(number)


# --- worker side -----------------------------------------------------------------------------


class AlreadyDoneError(Exception):
    """An earlier delivery of this job recorded its version; nothing is left to do."""


async def _locked_project(session: AsyncSession, project_id: UUID, job_id: int) -> UUID | None:
    """Lock the project row (as ``create_run`` does), stop if this job is done already, and
    check that no run is active."""
    row = (
        await session.execute(
            text(
                "SELECT current_version_id FROM projects WHERE id = :p AND deleted_at IS NULL "
                "FOR UPDATE"
            ),
            {"p": project_id},
        )
    ).one_or_none()
    if row is None:
        msg = "the project no longer exists"
        raise RefusedError(msg)
    done = await session.scalar(
        text(
            "SELECT version_no FROM project_versions WHERE project_id = :p "
            "AND stats->>'job_id' = :job"
        ),
        {"p": project_id, "job": str(job_id)},
    )
    if done is not None:
        raise AlreadyDoneError(f"v{done}")
    active = await _active_run(session, project_id)
    if active is not None:
        msg = f"run {active} started before it could be done; try again when the run ends"
        raise RefusedError(msg)
    current = row.current_version_id
    return current if isinstance(current, UUID) else None


async def _ensure_tag(
    workspace: WorkspaceService, org: UUID, project: UUID, name: str, commit: str, message: str
) -> None:
    repo = workspace.repo_dir(org, project)
    tagged = await workspace.rev_parse(repo, f"refs/tags/{name}")
    if tagged == commit:
        return  # this job's earlier attempt made it
    await workspace.tag(org, project, name, commit, message)


async def _next_number(session: AsyncSession, project_id: UUID) -> int:
    number = await session.scalar(
        text("SELECT COALESCE(max(version_no), 0) + 1 FROM project_versions WHERE project_id = :p"),
        {"p": project_id},
    )
    return int(number or 1)


async def _record(
    session: AsyncSession,
    *,
    org: UUID,
    project: UUID,
    number: int,
    kind: str,
    tag: str,
    commit: str,
    label: str,
    description: str | None,
    parent: UUID | None,
    user: UUID,
    stats: dict[str, Any],
    gate_summary: dict[str, Any],
) -> UUID:
    version_id = uuid7()
    await session.execute(
        text(
            "INSERT INTO project_versions (id, organization_id, project_id, version_no, kind, "
            "git_ref, commit_sha, parent_version_id, label, description, stats, gate_summary, "
            "memory_snapshot, created_by) VALUES (:id, :org, :p, :no, :kind, :ref, :sha, "
            ":parent, :label, :description, CAST(:stats AS jsonb), CAST(:gates AS jsonb), "
            "CAST(:memory AS jsonb), :user)"
        ),
        {
            "id": version_id,
            "org": org,
            "p": project,
            "no": number,
            "kind": kind,
            "ref": tag,
            "sha": commit,
            "parent": parent,
            "label": label,
            "description": description,
            "stats": json.dumps(stats),
            "gates": json.dumps(gate_summary),
            # The memory versions in effect at this commit (14 §11).
            "memory": json.dumps(await memory.snapshot(session, project)),
            "user": user,
        },
    )
    await emit(
        session,
        organization_id=org,
        project_id=project,
        type="project.checkpoint_created",
        data={"version_id": str(version_id), "tag": tag, "commit": commit, "kind": kind},
    )
    return version_id


async def _main(workspace: WorkspaceService, org: UUID, project: UUID) -> str:
    head = await workspace.rev_parse(workspace.repo_dir(org, project), "main")
    if head is None:
        msg = "the project has no repository yet"
        raise RefusedError(msg)
    return head


async def _checkpoint(job: Job, ctx: JobContext, org: UUID, project: UUID, user: UUID) -> None:
    workspace: WorkspaceService = ctx.services["workspace"]
    label = str(job.payload["label"])
    async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        current = await _locked_project(s, project, job.id)
        head = await _main(workspace, org, project)
        number = await _next_number(s, project)
        tag = MANUAL_TAG.format(number)
        await _ensure_tag(workspace, org, project, tag, head, label)
        await _record(
            s, org=org, project=project, number=number, kind="manual", tag=tag, commit=head,
            label=label, description=job.payload.get("description"), parent=current, user=user,
            stats={"job_id": job.id}, gate_summary={},
        )  # fmt: skip
    log.info("version.checkpoint", project_id=str(project), version_no=number, commit=head)


async def _tree(workspace: WorkspaceService, repo: Path, commit: str) -> str:
    _, out, _ = await workspace.git(repo, "rev-parse", f"{commit}^{{tree}}")
    return out.strip()


async def _restored(
    workspace: WorkspaceService, repo: Path, commit: str, *, parent: str, tree: str
) -> bool:
    """Whether ``commit`` is a restore made on ``parent`` with ``tree`` (a lost delivery's)."""
    code, out, _ = await workspace.git(
        repo, "rev-parse", "--verify", "--quiet", f"{commit}^", check=False
    )
    return code == 0 and out.strip() == parent and await _tree(workspace, repo, commit) == tree


async def _restore(job: Job, ctx: JobContext, org: UUID, project: UUID, user: UUID) -> None:
    workspace: WorkspaceService = ctx.services["workspace"]
    repo = workspace.repo_dir(org, project)
    started = JOB_REF.format(job.id)
    async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        current = await _locked_project(s, project, job.id)
        target = (
            await s.execute(
                text(
                    "SELECT id, version_no, commit_sha, gate_summary, memory_snapshot "
                    "FROM project_versions "
                    "WHERE project_id = :p AND id = :id"
                ),
                {"p": project, "id": UUID(str(job.payload["version_id"]))},
            )
        ).one_or_none()
        if target is None:
            msg = "the version no longer exists"
            raise RefusedError(msg)
        person = await s.scalar(text("SELECT display_name FROM users WHERE id = :u"), {"u": user})
        main = await _main(workspace, org, project)
        tree = await _tree(workspace, repo, str(target.commit_sha).strip())
        # Where this job started; an earlier delivery may have moved main already.
        head = await workspace.rev_parse(repo, started)
        lost = head is not None and main != head and await _restored(
            workspace, repo, main, parent=head, tree=tree
        )  # fmt: skip
        if head is None or (main != head and not lost):
            head = main  # a first delivery, or main moved on since: start from it
            await workspace.git(repo, "update-ref", started, head)

        # The current state first, so the restore can itself be undone (08 §A15.5).
        before = await _next_number(s, project)
        before_tag = PRE_RESTORE_TAG.format(before)
        label = f"before restoring v{target.version_no}"
        await _ensure_tag(workspace, org, project, before_tag, head, label)
        pre_id = await _record(
            s, org=org, project=project, number=before, kind="pre_restore", tag=before_tag,
            commit=head, label=label, description=None, parent=current, user=user, stats={},
            gate_summary={},
        )  # fmt: skip

        restored = (
            main  # the lost delivery's restore commit
            if lost
            else await workspace.restore_main(
                org,
                project,
                str(target.commit_sha).strip(),
                message=f"Restore v{target.version_no}",
                person=str(person or "a project maintainer"),
            )
        )
        # The memory comes back with the files (14 §11, FR-MEM-05): new versions of the
        # snapshot's entries, before the restored version records its own snapshot.
        remembered = await memory.restore(s, project, dict(target.memory_snapshot or {}))
        number = before + 1
        tag = MANUAL_TAG.format(number)
        label = f"restored from v{target.version_no}"
        await _ensure_tag(workspace, org, project, tag, restored, label)
        version_id = await _record(
            s, org=org, project=project, number=number, kind="manual", tag=tag, commit=restored,
            label=label, description=None, parent=target.id, user=user,
            stats={"restored_from": {"version_id": str(target.id),
                                     "version_no": target.version_no},
                   "pre_restore_version_id": str(pre_id), "memory": remembered,
                   "job_id": job.id},
            gate_summary=dict(target.gate_summary or {}),
        )  # fmt: skip
        await s.execute(
            text("UPDATE projects SET current_version_id = :v WHERE id = :p"),
            {"v": version_id, "p": project},
        )
        await indexing_jobs.request_update(s, organization_id=org, project_id=project, ref="main")
    await workspace.git(repo, "update-ref", "-d", started, check=False)
    log.info(
        "version.restored",
        project_id=str(project),
        restored=target.version_no,
        version_no=number,
        commit=restored,
    )


async def _run(job: Job, ctx: JobContext, action: str) -> None:
    org = job.organization_id
    if org is None:
        msg = f"{job.job_type} jobs are organization-scoped"
        raise PermanentJobError(msg)
    project = UUID(str(job.payload["project_id"]))
    user = UUID(str(job.payload["user_id"]))
    try:
        if action == "restore":
            await _restore(job, ctx, org, project, user)
        else:
            await _checkpoint(job, ctx, org, project, user)
    except AlreadyDoneError as exc:
        if action == "restore":
            workspace: WorkspaceService = ctx.services["workspace"]
            repo = workspace.repo_dir(org, project)
            await workspace.git(repo, "update-ref", "-d", JOB_REF.format(job.id), check=False)
        log.info("version.already_done", project_id=str(project), job_id=job.id, version=str(exc))
        return
    except RefusedError as exc:
        reason = str(exc)
    except WorkspaceError as exc:
        log.warning("version.git_failed", project_id=str(project), error=str(exc),
                    stderr=exc.stderr)  # fmt: skip
        if job.attempts < job.max_attempts:
            raise  # a transient git failure is retried
        reason = "the repository could not be updated"
    else:
        return
    async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        await emit(
            s,
            organization_id=org,
            project_id=project,
            type="project.checkpoint_failed",
            data={
                "action": action,
                "version_id": job.payload.get("version_id"),
                "reason": reason,
            },
        )
    raise PermanentJobError(reason)


async def version_checkpoint(job: Job, ctx: JobContext) -> None:
    await _run(job, ctx, "checkpoint")


async def version_restore(job: Job, ctx: JobContext) -> None:
    await _run(job, ctx, "restore")


HANDLERS: dict[str, Handler] = {
    CHECKPOINT_JOB: version_checkpoint,
    RESTORE_JOB: version_restore,
}
