"""What the orchestrator adds to project memory on its own evidence (gap analysis G-09, G-16).

Four hooks, each one call from the place that has the evidence:

- :func:`refresh_facts`: before a checkpoint's ``.ai-factory/`` projection, the deterministic
  ``project_summary`` and ``convention`` entries are brought up to date with the run branch's
  code index and the stack adapters' commands (:mod:`aifp.context.facts`), so the commit the
  gates validate and the checkpoint's memory snapshot carry them.
- :func:`index_codebase`: the ``index_codebase`` job, followed for ``main`` by the same
  refresh from the fresh index. ``main`` is indexed after a source import and a restored
  version, so the first plan and the first tasks on imported code already know its layout.
  Run branches are left to their checkpoints: these entries sit in every call's cached prefix.
- :func:`checkpoint_fixed`: a checkpoint that was debugging passed. The failure is the gate
  evidence its last debugging task was made from (``spec.gate_results``), the fix is that task's
  report, and the fingerprint is the one the checkpoint kept for stagnation detection.
- :func:`retry_fixed`: a task's attempt landed after its own gates had failed
  (``last_error.gates``). The failure is that evidence, the fix is this attempt's report, the
  fingerprint is the task's ``error_fingerprint``.

Memory is an aid, never a condition: each hook runs in a savepoint of the caller's transaction
and a failure is logged and dropped, so a checkpoint still passes and a task still completes.
The learnings are the platform's (``source: platform``): the texts come from gate results and a
validated report, are screened when written (:mod:`aifp.context.learnings`), and a role's own
``learnings`` stay ``agent_note`` memory.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from aifp import adapters
from aifp.context import facts, learnings, writers
from aifp.core.db import tenant_transaction
from aifp.core.logging import get_logger
from aifp.indexing import jobs as indexing_jobs
from aifp.jobs.queue import Job
from aifp.jobs.worker import Handler, JobContext
from aifp.orchestrator.models import ExecutionRun, ExecutionTask
from aifp.workspace.service import WorkspaceService, run_branch

log = get_logger(__name__)
FACTS_REF = "main"  # the ref whose fresh index rewrites the project's summary and conventions


def stack_facts(workdir: Path) -> tuple[facts.StackFact, ...]:
    """The detected backend and frontend stacks of a checked-out tree, with the unit test
    command each adapter would run (its report option left out). Reads the filesystem: call it
    in a thread. A tree that cannot be read gives no stacks."""
    report = Path("aif-test-report.xml")
    found: list[facts.StackFact] = []
    try:
        backend = adapters.detect(workdir)
        frontend = adapters.frontend(workdir)
        pairs = [("Backend", backend, ".", workdir)] if backend is not None else []
        if frontend is not None:
            pairs.append(("Frontend", frontend.adapter, frontend.root, frontend.path(workdir)))
        for label, adapter, root, path in pairs:
            argv = [
                a
                for a in adapter.test_cmd(report, "unit").argv
                if report.name not in a and a != "--no-install"
            ]
            migration = adapter.migration(path)
            found.append(
                facts.StackFact(
                    label=label,
                    key=adapter.key,
                    root=root,
                    test_command=" ".join(argv)[:200],
                    migration_tool=migration.tool if migration is not None else None,
                )
            )
    except (OSError, ValueError) as exc:  # an unreadable tree, a damaged manifest
        log.warning("remember.stack_unreadable", error_type=type(exc).__name__)
        return ()
    return tuple(found)


async def index_codebase(job: Job, ctx: JobContext) -> None:
    """``index_codebase`` (:mod:`aifp.indexing.jobs`), then the facts of ``main`` from its index.
    No checked-out tree here, so no stack commands: the next checkpoint adds them."""
    await indexing_jobs.index_codebase(job, ctx)
    if job.organization_id is None or str(job.payload.get("ref")) != FACTS_REF:
        return
    project_id = UUID(str(job.payload["project_id"]))
    try:
        async with (
            ctx.app_sessions() as session,
            tenant_transaction(session, user_id=None, org_id=job.organization_id),
        ):
            await writers.lock(session, project_id)
            await facts.refresh(
                session,
                organization_id=job.organization_id,
                project_id=project_id,
                ref=FACTS_REF,
            )
    except Exception as exc:  # the index is up to date; the memory entries can wait
        log.warning(
            "remember.facts_failed", project_id=str(project_id), error_type=type(exc).__name__
        )


async def refresh_facts(
    session: AsyncSession, workspace: WorkspaceService, run: ExecutionRun
) -> list[str]:
    """Refresh the project's summary and conventions for ``run``; the kinds that changed."""
    try:
        stacks = await asyncio.to_thread(
            stack_facts,
            workspace.run_worktree(run.organization_id, run.project_id, run.run_no),
        )
        async with session.begin_nested():
            await writers.lock(session, run.project_id)
            return await facts.refresh(
                session,
                organization_id=run.organization_id,
                project_id=run.project_id,
                ref=run_branch(run.run_no),
                stacks=stacks,
            )
    except Exception as exc:  # never a reason to fail the checkpoint
        log.warning("remember.facts_failed", run_id=str(run.id), error_type=type(exc).__name__)
        return []


async def _learn(
    session: AsyncSession,
    scope: learnings.Scope,
    failure: learnings.Failure | None,
    fix: learnings.Fix,
    *,
    task: Mapping[str, str],
    agent_execution_id: UUID | None = None,
) -> bool:
    if failure is None:
        return False
    try:
        async with session.begin_nested():
            stored = await learnings.record(
                session, scope, failure, fix, task=task, agent_execution_id=agent_execution_id
            )
    except Exception as exc:  # never a reason to fail what was being recorded
        log.warning("remember.learning_failed", task=task.get("key"), error_type=type(exc).__name__)
        return False
    return stored is not None


async def checkpoint_fixed(
    session: AsyncSession, run: ExecutionRun, state: Mapping[str, Any]
) -> bool:
    """Record what fixed the checkpoint whose ``state`` is about to become ``passed``; True when
    a learning was stored. Nothing when it never failed, or when its last debugging task did not
    complete (the gates pass, but nothing says what made them)."""
    fingerprint, key = state.get("fingerprint"), state.get("debug_task")
    if not fingerprint or not key:
        return False
    debug = await session.scalar(
        select(ExecutionTask).where(
            ExecutionTask.run_id == run.id, ExecutionTask.task_key == str(key)
        )
    )
    if debug is None or debug.status != "completed" or not isinstance(debug.result, dict):
        return False
    spec = debug.spec or {}
    failure = learnings.failure_from_gates(
        str(fingerprint),
        [g for g in spec.get("gate_results") or [] if isinstance(g, dict)],
        [str(p) for p in spec.get("suspected_paths") or []],
    )
    return await _learn(
        session,
        learnings.Scope(run.organization_id, run.project_id),
        failure,
        learnings.Fix.of_report(debug.result),  # verified: the checkpoint's gates passed
        task={"id": str(debug.id), "key": debug.task_key},
        agent_execution_id=debug.current_agent_execution_id,
    )


async def retry_fixed(
    session: AsyncSession,
    *,
    organization_id: UUID,
    project_id: UUID,
    task_id: UUID,
    task_key: str,
    last_error: Mapping[str, Any] | None,
    report: Mapping[str, Any],
    gates_passed: tuple[str, ...] = (),
    agent_execution_id: UUID | None = None,
) -> bool:
    """Record what fixed a task whose earlier attempt failed its gates and whose attempt now
    lands; True when a learning was stored. Other failures (a provider error, a timeout, a
    refused budget) say nothing about the code and are not learnings."""
    gates = (last_error or {}).get("gates")
    if not isinstance(gates, list) or not gates:
        return False
    fingerprint = await session.scalar(
        select(ExecutionTask.error_fingerprint).where(ExecutionTask.id == task_id)
    )
    if not fingerprint:
        return False
    return await _learn(
        session,
        learnings.Scope(organization_id, project_id),
        learnings.failure_from_gates(str(fingerprint), [g for g in gates if isinstance(g, dict)]),
        learnings.Fix.of_report(report, verified=bool(gates_passed)),
        task={"id": str(task_id), "key": task_key},
        agent_execution_id=agent_execution_id,
    )


# Replaces the indexing package's own handler for the same job type (see aifp.main_worker).
HANDLERS: dict[str, Handler] = {indexing_jobs.INDEX_JOB: index_codebase}
