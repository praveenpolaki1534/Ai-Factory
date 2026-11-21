"""The task total (08 §A9): the time a task may spend across all its attempts, 2 hours by default.

- **What counts.** The wall clock of every agent execution of the task (initial attempts, retries
  and continuations), an execution still open counting until now. Time between attempts (retry
  backoff, a question waiting for its answer, an approval, a paused run) does not count, nor
  does an attempt that ended in infrastructure trouble (:data:`INFRA_CLASSES`: its gates could
  not run, the provider was away): a busy sandbox host made such attempts slow and many.
- **The limit** is ``execution_tasks.timeout_s`` (default 7,200 s).
- **Where it is enforced.** An attempt is given the time the task has left; its loop guard stops
  it before the model call that would start past it (``task_timeout``,
  :mod:`aifp.agents.guards`). A task with no time left fails before an attempt starts
  (:mod:`aifp.agents.executor`), and a failure that would retry fails instead
  (:func:`aifp.orchestrator.service.record_outcome`). ``task_timeout`` is terminal: the task is
  ``failed`` and triage may take it over (04 §10.5).
- **Reopening** a task gives it time again: a manual retry at least one attempt's wall clock
  (45 minutes) beyond the time it used, a re-planned change a fresh task total (:func:`grant`).
"""

from __future__ import annotations

import math
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.orchestrator.models import ExecutionTask

TASK_TIMEOUT = "task_timeout"
DEFAULT_TASK_TIMEOUT_S = 2 * 60 * 60  # execution_tasks.timeout_s default (08 §A9)
ATTEMPT_WALL_CLOCK_S = 45 * 60  # one attempt (08 §A9, 07 §7.7a)
# Executions that ended in infrastructure trouble: not the task's time.
INFRA_CLASSES = ("sandbox_unavailable", "provider_transient")


async def used_s(session: AsyncSession, task_id: UUID, *, now: datetime | None = None) -> float:
    """Seconds the task's executions have run, an open one counting until ``now`` (the
    database's clock by default, the one that stamped ``started_at``)."""
    used = await session.scalar(
        text(
            "SELECT COALESCE(sum(GREATEST(EXTRACT(EPOCH FROM "
            "COALESCE(completed_at, CAST(:now AS timestamptz), now()) - started_at), 0)), 0) "
            "FROM agent_executions WHERE task_id = :t "
            "AND NOT (status = 'failed' AND error_class = ANY(:infra))"
        ),
        {"t": task_id, "now": now, "infra": list(INFRA_CLASSES)},
    )
    return float(used or 0)


async def left_s(
    session: AsyncSession, task: ExecutionTask, *, now: datetime | None = None
) -> float:
    """Seconds the task may still run (negative when it is past its total)."""
    return task.timeout_s - await used_s(session, task.id, now=now)


async def grant(
    session: AsyncSession, task: ExecutionTask, seconds: int, *, now: datetime | None = None
) -> None:
    """A reopened task may run at least ``seconds`` more: its total grows when it is short."""
    needed = math.ceil(await used_s(session, task.id, now=now)) + seconds
    task.timeout_s = max(task.timeout_s, needed)


def describe(task: ExecutionTask) -> str:
    minutes = task.timeout_s // 60
    return f"the task used its {minutes} minutes across all attempts (08 §A9)"
