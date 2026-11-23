"""The knowledge base in an extend project's feature run (17 §4, §5.1 step 2; E2).

:func:`prepare_run` runs in the planner job, after the baseline and before the planner:

1. the knowledge base of the untouched commit (the baseline's) is built, or read when an earlier
   run built it (:mod:`aifp.knowledge.service`);
2. its summaries become project memory, which the planner and every agent read (14 §4);
3. its documents are committed on the run branch under ``.ai-factory/knowledge/`` (the platform's
   directory; agents read it and cannot write it), so they travel with the delivered code;
4. ``run.summary["knowledge"]`` records what was done, and ``run.knowledge_ready`` is emitted.

A knowledge base that cannot be built never stops the feature: the run records why and plans
without it (the impact analysis reads the code either way).
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select, text

from aifp.core.db import tenant_transaction
from aifp.core.logging import get_logger
from aifp.core.objectstore import ObjectStore
from aifp.jobs.worker import JobContext
from aifp.knowledge import documents, fit
from aifp.knowledge import service as knowledge
from aifp.orchestrator import service
from aifp.orchestrator.models import ExecutionRun
from aifp.orchestrator.plan import ValidatedPlan
from aifp.orchestrator.states import TERMINAL_RUN
from aifp.workspace.service import WorkspaceError, WorkspaceService

log = get_logger(__name__)


async def prepare_run(ctx: JobContext, org: UUID, run_id: UUID) -> dict[str, Any] | None:
    """Give an extend project's run its knowledge base; returns what was recorded, or None when
    the run needs none (another kind of project) or has it already."""
    workspace: WorkspaceService | None = ctx.services.get("workspace")
    store: ObjectStore | None = ctx.services.get("object_store")
    sessions = ctx.app_sessions
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
        run = await session.scalar(select(ExecutionRun).where(ExecutionRun.id == run_id))
        if run is None or run.status in TERMINAL_RUN or run.plan_version != 0:
            return None
        if (run.summary or {}).get("knowledge"):
            return None  # an earlier delivery of the planner job did it
        row = (
            await session.execute(
                text(
                    "SELECT p.name, p.mode, v.commit_sha FROM projects p LEFT JOIN "
                    "project_versions v ON v.id = p.current_version_id WHERE p.id = :p"
                ),
                {"p": run.project_id},
            )
        ).one()
        if row.mode != "extend":
            return None
        project_id, run_no = run.project_id, run.run_no
        baseline = (run.summary or {}).get("baseline") or {}
        commit = str(baseline.get("commit_sha") or row.commit_sha or "").strip()
        name = str(row.name)

    async def record(outcome: dict[str, Any]) -> dict[str, Any]:
        async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
            current = await session.scalar(
                select(ExecutionRun).where(ExecutionRun.id == run_id).with_for_update()
            )
            if current is not None and current.status not in TERMINAL_RUN:
                kept = {k: v for k, v in outcome.items() if k != "_knowledge"}
                current.summary = {**(current.summary or {}), "knowledge": kept}
                if outcome["status"] == "ready":
                    await knowledge.remember(session, org, project_id, outcome["_knowledge"])
                await service.emit_run(
                    session,
                    current,
                    "run.knowledge_ready",
                    status=outcome["status"],
                    commit=outcome.get("commit"),
                    reason=outcome.get("reason"),
                )
        return outcome

    if workspace is None or store is None or not commit:
        reason = "no imported commit" if not commit else "this worker has no workspace or store"
        return await record({"status": "unavailable", "reason": reason})
    try:
        async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
            previous = (
                None
                if await knowledge.stored(store, org, project_id, commit)
                else await knowledge.previous_of(session, store, org, project_id, commit)
            )
        built = await knowledge.compute(workspace, store, org, project_id, commit, name, previous)
    except (WorkspaceError, OSError, ValueError) as exc:
        log.warning("knowledge.run_failed", run_id=str(run_id), error=str(exc))
        return await record({"status": "failed", "commit": commit, "reason": str(exc)[:300]})
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
        # The project's merge lock (08 §A15.2 step 6), as for the .ai-factory/ projection.
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"merge:{project_id}"},
        )
        head = await workspace.commit_context(org, project_id, run_no, knowledge.files(built))
    outcome = {
        "status": "ready",
        "commit": commit,
        "version": knowledge.VERSION,
        "documents": [f"{knowledge.DIRECTORY}/{n}" for n in documents.NAMES],
        "summary": built.get("summary") or {},
        "branch_commit": head,
        "_knowledge": built,
    }
    recorded = await record(outcome)
    log.info("knowledge.run_ready", run_id=str(run_id), commit=commit)
    return {k: v for k, v in recorded.items() if k != "_knowledge"}


async def plan_fit(
    ctx: JobContext, org: UUID, run_id: UUID, plan: ValidatedPlan | None
) -> dict[str, Any] | None:
    """How the plan fits into the application (:mod:`aifp.knowledge.fit`), for the approval;
    None when the run has no knowledge base or no plan. Never raises: it is advice."""
    store: ObjectStore | None = ctx.services.get("object_store")
    if plan is None or store is None:
        return None
    async with ctx.app_sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
        run = await session.scalar(select(ExecutionRun).where(ExecutionRun.id == run_id))
        if run is None:
            return None
        known = (run.summary or {}).get("knowledge") or {}
        project_id, request = run.project_id, str((run.params or {}).get("prompt") or "")
    if known.get("status") != "ready" or not known.get("commit"):
        return None
    try:
        stored = await knowledge.stored(store, org, project_id, str(known["commit"]))
    except (OSError, ValueError) as exc:
        log.warning("knowledge.fit_unreadable", run_id=str(run_id), error=str(exc))
        return None
    if stored is None:
        return None
    tasks = [
        {"title": t.title, "spec": t.spec, "role": t.role, "owned_paths": list(t.owned_paths)}
        for t in plan.tasks
    ]
    return fit.fit(stored, tasks, request)
