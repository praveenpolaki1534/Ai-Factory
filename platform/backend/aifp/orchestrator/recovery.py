"""Recovery of work whose job ended without settling it (08 §A14).

A job is ``dead`` once its deliveries ran out: its worker was lost on every delivery (the reaper
counted the losses), or its handler kept failing. Nothing moves the work it carried after that,
so the tick looks for the dead jobs of what it is waiting on (:func:`aifp.jobs.queue.dead_jobs`):

- **A running task's ``task_execute`` job** (:func:`recover_tasks`). The execution it left
  ``running`` is closed (``interrupted``/``worker_lost``). Lost workers make the attempt an
  infrastructure retry: not counted, with backoff, a fresh job and a fresh worktree (08 §A8);
  after five the task fails with ``infra_exhausted``. A handler that kept failing fails the task
  at once, since the same code would fail again; the run's triage takes over (04 §10.5).
  An execution that already stored its landing receipt (its gates passed, and the merge may be
  done) is kept instead: the retried job lands it from the receipt.
- **A running checkpoint's ``gate_run`` job** fails the checkpoint
  (:func:`aifp.orchestrator.checkpoints.advance`): a pass is never claimed without evidence.
- **A planning run's ``run_plan`` job** fails the run with ``planning_failed``
  (:func:`aifp.orchestrator.tick.tick`) instead of queueing the planner again on every tick.
- **A pending triage round's ``run_triage`` job** ends that round
  (:func:`aifp.orchestrator.replan.observe`).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.events import service as events
from aifp.jobs import queue
from aifp.orchestrator.models import ExecutionTask
from aifp.orchestrator.service import TASK_EXECUTE_JOB, AttemptOutcome, record_outcome
from aifp.orchestrator.states import TaskStatus


def task_job_key(task: ExecutionTask) -> str:
    """The ``task_execute`` dedupe key of the task's current attempt (08 §A6.1)."""
    return f"{task.id}:{task.attempt_count}:{task.infra_retry_count}"


def job_error(job: queue.DeadJob) -> dict[str, Any]:
    """The tenant-safe part of a dead job's error (no trace)."""
    error = job.last_error or {}
    return {k: error[k] for k in ("code", "type", "message") if k in error}


async def recover_tasks(
    session: AsyncSession, tasks: Sequence[ExecutionTask], now: datetime
) -> list[str]:
    """Settle running tasks whose ``task_execute`` job is dead; returns their keys."""
    running = {task_job_key(t): t for t in tasks if t.status == TaskStatus.RUNNING.value}
    dead = await queue.dead_jobs(session, job_type=TASK_EXECUTE_JOB, keys=list(running))
    recovered: list[str] = []
    for key, job in sorted(dead.items()):
        task = running[key]
        execution = task.current_agent_execution_id
        landing = execution is not None and bool(
            await session.scalar(
                text(
                    "SELECT output IS NOT NULL FROM agent_executions "
                    "WHERE id = :e AND status = 'running'"
                ),
                {"e": execution},
            )
        )
        if landing:
            # Its gates passed and its landing receipt is stored (the merge may even be done):
            # keep the execution, so the retried job finishes the landing instead of redoing it.
            error = {"message": f"The task's job stopped: {job.describe()}.", "job": job_error(job)}
            await record_outcome(
                session,
                task,
                AttemptOutcome("infra", error_class="worker_lost", error=error),
                now=now,
            )
            if task.status == TaskStatus.FAILED.value:  # infrastructure retries exhausted
                await session.execute(
                    text(
                        "UPDATE agent_executions SET status = 'failed', "
                        "error_class = 'infra_exhausted', completed_at = now() WHERE id = :e"
                    ),
                    {"e": execution},
                )
                task.current_agent_execution_id = None
            recovered.append(task.task_key)
            continue
        if execution is not None:
            await session.execute(
                text(
                    "UPDATE agent_executions SET status = 'interrupted', "
                    "error_class = 'worker_lost', completed_at = now() "
                    "WHERE id = :e AND status = 'running'"
                ),
                {"e": execution},
            )
            task.current_agent_execution_id = None
            await events.emit(
                session,
                organization_id=task.organization_id,
                project_id=task.project_id,
                run_id=task.run_id,
                task_id=task.id,
                type="agent.interrupted",
                data={"agent_execution_id": str(execution), "reason": "job_dead"},
            )
        error = {"message": f"The task's job stopped: {job.describe()}.", "job": job_error(job)}
        if job.lease_lost:
            outcome = AttemptOutcome("infra", error_class="worker_lost", error=error)
        else:
            outcome = AttemptOutcome(
                "failed", error_class="infra_exhausted", error=error, retryable=False
            )
        await record_outcome(session, task, outcome, now=now)
        recovered.append(task.task_key)
    return recovered
