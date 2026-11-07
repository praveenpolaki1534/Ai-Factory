"""The run's model-call limit (07 §7.7 ``max_llm_calls_per_run``, default 3,000).

- **Counting.** Every model call made for a run (its agents, the planner, the triage) is counted in
  ``execution_runs.llm_calls`` by the gateway's call guard (:func:`count_call`), in the transaction
  that reserves the call's budget. A call the budget refuses is not counted.
- **The limit.** The project setting ``max_llm_calls_per_run``. The call that would go over it is
  refused with :class:`~aifp.llm.types.CallLimitReached`. The run is then ``paused`` with
  ``paused_reason = call_limit`` (:func:`pause`), and the attempt that was refused returns to
  ``ready`` without counting (:func:`on_attempt_limited`). Attempts already running are refused at
  their next call. The tick also checks before it plans or dispatches.
- **Resuming** needs calls left: raise the project's limit first (:func:`require_calls_left`).
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.errors import ProblemCode, conflict
from aifp.llm.gateway import CallContext
from aifp.llm.types import CallLimitReached
from aifp.orchestrator.models import ExecutionRun, ExecutionTask
from aifp.orchestrator.service import (
    AttemptOutcome,
    pause_project,
    record_outcome,
    set_run_status,
)
from aifp.orchestrator.states import RunStatus

R = RunStatus
DEFAULT_MAX_CALLS = 3000
CALL_LIMIT = "call_limit"
_LIMIT = (
    "COALESCE(CASE WHEN jsonb_typeof(p.settings->'max_llm_calls_per_run') = 'number' "
    f"THEN (p.settings->>'max_llm_calls_per_run')::int END, {DEFAULT_MAX_CALLS})"
)


async def usage(session: AsyncSession, run_id: UUID) -> tuple[int, int] | None:
    """``(calls made, limit)`` of a run, or ``None`` when there is no such run."""
    row = (
        await session.execute(
            text(
                f"SELECT r.llm_calls, {_LIMIT} FROM execution_runs r "  # noqa: S608 - fixed SQL
                "JOIN projects p ON p.id = r.project_id WHERE r.id = :run"
            ),
            {"run": run_id},
        )
    ).one_or_none()
    return (int(row[0]), int(row[1])) if row is not None else None


async def count_call(session: AsyncSession, ctx: CallContext) -> None:
    """The gateway's call guard: count one model call of ``ctx.run_id``, or refuse it."""
    if ctx.run_id is None:
        return
    counted = await session.scalar(
        text(
            "UPDATE execution_runs r SET llm_calls = r.llm_calls + 1 FROM projects p "  # noqa: S608
            f"WHERE r.id = :run AND p.id = r.project_id AND r.llm_calls < {_LIMIT} "
            "RETURNING r.llm_calls"
        ),
        {"run": ctx.run_id},
    )
    if counted is not None:
        return
    used = await usage(session, ctx.run_id)
    if used is None:  # not a run of this organization: nothing to count
        return
    calls, limit = used
    msg = f"The run has made its {limit} model calls (max_llm_calls_per_run)"
    raise CallLimitReached(msg, limit=limit, calls=calls)


async def limit_reached(session: AsyncSession, run: ExecutionRun) -> bool:
    used = await usage(session, run.id)
    return used is not None and used[0] >= used[1]


async def pause(session: AsyncSession, run: ExecutionRun, *, now: datetime | None = None) -> None:
    """Pause a running run at its call limit (the run row is locked). A run that is suspended or
    being cancelled is left as it is; a resume checks the limit again."""
    if run.status != R.RUNNING.value or run.cancel_requested_at is not None:
        return
    run.pause_requested_at = None
    run.pause_mode = None
    run.paused_reason = CALL_LIMIT
    await set_run_status(session, run, R.PAUSED, now=now)
    await pause_project(session, run.project_id)


async def on_attempt_limited(
    session: AsyncSession,
    run: ExecutionRun,
    task: ExecutionTask,
    message: str,
    *,
    now: datetime | None = None,
) -> None:
    """The attempt's call was refused at the limit: pause the run, give the attempt back."""
    await pause(session, run, now=now)
    await record_outcome(
        session,
        task,
        AttemptOutcome(
            "requeued", error_class=CALL_LIMIT, error={"message": message[:1000]}, counted=False
        ),
        now=now,
    )


async def require_calls_left(session: AsyncSession, run: ExecutionRun) -> None:
    """``409`` when resuming a run that has no model calls left (13 §2.10)."""
    used = await usage(session, run.id)
    if used is not None and used[0] >= used[1]:
        raise conflict(
            f"The run has made its {used[1]} model calls; raise max_llm_calls_per_run in the "
            "project settings first",
            ProblemCode.INVALID_STATE_TRANSITION,
        )
