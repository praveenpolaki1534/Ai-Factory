"""Run limits that pause a run for a person to decide: its model calls (07 §7.7) and the tokens
of each agent role (07 §7.2).

**Model calls** (``max_llm_calls_per_run``, default 3,000):

- **Counting.** Every model call made for a run (its agents, the planner, the triage) is counted in
  ``execution_runs.llm_calls`` by the gateway's call guard (:func:`count_call`), in the transaction
  that reserves the call's budget. A call the budget refuses is not counted. A Claude session's
  model calls are counted the same way, one per assistant message, when the platform sees them
  (:mod:`aifp.agents.session_spend`); its tokens are in its task's budget, so the role limit
  below covers them too.
- **The limit.** The project setting ``max_llm_calls_per_run``. The call that would go over it is
  refused with :class:`~aifp.llm.types.CallLimitReached`. The run is then ``paused`` with
  ``paused_reason = call_limit`` (:func:`pause`), and the attempt that was refused returns to
  ``ready`` without counting (:func:`on_attempt_limited`). Attempts already running are refused at
  their next call. The tick also checks before it plans or dispatches.
- **Resuming** needs calls left: raise the project's limit first (:func:`require_calls_left`).

**Tokens per agent role** (``max_tokens_per_agent_role``: ``{role: tokens}``, no limit by default):

- **Counting.** A role's tokens in a run are what its tasks' budgets have spent and reserved
  (input plus output, every attempt; the 07 §7.1 task scope), so a call is counted from its
  reservation and corrected by its settlement. Planner and triage calls have no task and no role
  limit.
- **The limit.** The gateway's reserve guard (:func:`check_role_tokens`) runs after the call's
  reservation, in its transaction: when the role's tokens with this call are over the limit, the
  call is refused with :class:`~aifp.llm.types.RoleTokenLimitReached` and the reservation rolls
  back. Concurrent calls of one run are serialized by the project budget's row lock, so a role
  never goes over its limit. The run is ``paused`` with ``paused_reason = role_token_limit`` and
  the attempt given back, as for the call limit. Attempts of other roles finish. The tick holds
  back the role's ready tasks once its tokens are used up (:func:`roles_used_up`) and pauses the
  run when one of them is ready.
- **Resuming** needs the role's limit raised to at least what the refused call needed, recorded
  in ``summary.paused_limit`` (:func:`require_role_tokens_left`).

**The provider account's usage** (``provider_quota``): the provider refused a call because the
account's spend limit was reached or its credits ran out
(:class:`~aifp.llm.types.QuotaExhausted`). No retry helps until the account's owner acts, so the
run is ``paused`` with ``paused_reason = provider_quota`` and the provider's message in
``summary.paused_limit``; the refused attempt is given back. Resuming needs no check: a call that is
still refused pauses the run again.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.errors import ProblemCode, conflict
from aifp.llm.gateway import CallContext
from aifp.llm.types import CallLimitReached, RoleTokenLimitReached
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
ROLE_TOKEN_LIMIT = "role_token_limit"  # noqa: S105 - a pause reason, not a secret
PROVIDER_QUOTA = "provider_quota"
PAUSED_LIMIT = "paused_limit"  # the run summary key that says which limit paused the run
_LIMIT = (
    "COALESCE(CASE WHEN jsonb_typeof(p.settings->'max_llm_calls_per_run') = 'number' "
    f"THEN (p.settings->>'max_llm_calls_per_run')::int END, {DEFAULT_MAX_CALLS})"
)
_ROLE_TOKENS = (
    "SELECT t.role, COALESCE(sum(b.spent_tokens + b.reserved_tokens), 0) "
    "FROM execution_tasks t JOIN budgets b ON b.scope_type = 'task' AND b.scope_id = t.id "
    "WHERE t.run_id = :run"
)


# --- model calls -------------------------------------------------------------------------------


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


async def require_calls_left(session: AsyncSession, run: ExecutionRun) -> None:
    """``409`` when resuming a run that has no model calls left (13 §2.10)."""
    used = await usage(session, run.id)
    if used is not None and used[0] >= used[1]:
        raise conflict(
            f"The run has made its {used[1]} model calls; raise max_llm_calls_per_run in the "
            "project settings first",
            ProblemCode.INVALID_STATE_TRANSITION,
        )


# --- tokens per agent role ---------------------------------------------------------------------


async def role_limits(session: AsyncSession, project_id: UUID) -> dict[str, int]:
    """The project's ``max_tokens_per_agent_role``: roles with a numeric limit."""
    raw = await session.scalar(
        text("SELECT settings->'max_tokens_per_agent_role' FROM projects WHERE id = :p"),
        {"p": project_id},
    )
    if not isinstance(raw, dict):
        return {}
    return {
        str(role): int(limit)
        for role, limit in raw.items()
        if isinstance(limit, int | float) and not isinstance(limit, bool) and limit > 0
    }


async def role_tokens(
    session: AsyncSession, run_id: UUID, role: str | None = None
) -> dict[str, int]:
    """Tokens spent and reserved by the run's tasks, per role (or for one role)."""
    params: dict[str, Any] = {"run": run_id}
    sql = _ROLE_TOKENS
    if role is not None:
        sql += " AND t.role = :role"
        params["role"] = role
    rows = await session.execute(text(sql + " GROUP BY t.role"), params)
    return {str(r[0]): int(r[1]) for r in rows}


def role_limit_message(role: str, limit: int, needed: int) -> str:
    return (
        f"The {role} agents of this run need {needed:,} tokens, over their {limit:,} "
        f"(max_tokens_per_agent_role.{role})"
    )


async def check_role_tokens(session: AsyncSession, ctx: CallContext) -> None:
    """The gateway's reserve guard: refuse a call that takes its role past the run's limit. The
    task budgets already hold this call's reservation."""
    if ctx.run_id is None or ctx.task_id is None or ctx.project_id is None or not ctx.agent_role:
        return
    limit = (await role_limits(session, ctx.project_id)).get(ctx.agent_role)
    if limit is None:
        return
    needed = (await role_tokens(session, ctx.run_id, ctx.agent_role)).get(ctx.agent_role, 0)
    if needed > limit:
        raise RoleTokenLimitReached(
            role_limit_message(ctx.agent_role, limit, needed),
            role=ctx.agent_role,
            limit=limit,
            needed=needed,
        )


async def roles_used_up(session: AsyncSession, run: ExecutionRun) -> dict[str, tuple[int, int]]:
    """Roles whose tokens in the run reached their limit: ``{role: (used, limit)}``."""
    limits = await role_limits(session, run.project_id)
    if not limits:
        return {}
    used = await role_tokens(session, run.id)
    return {
        role: (used.get(role, 0), limit)
        for role, limit in limits.items()
        if used.get(role, 0) >= limit
    }


async def require_role_tokens_left(session: AsyncSession, run: ExecutionRun) -> None:
    """``409`` when resuming a run paused at a role's token limit that was not raised to what the
    refused call needed (13 §2.10)."""
    paused = (run.summary or {}).get(PAUSED_LIMIT)
    if run.paused_reason != ROLE_TOKEN_LIMIT or not isinstance(paused, dict):
        return
    role, needed = str(paused.get("role")), int(paused.get("needed_tokens") or 0)
    limit = (await role_limits(session, run.project_id)).get(role)
    if limit is not None and limit < needed:
        raise conflict(
            f"The run's {role} agents need {needed:,} tokens; raise "
            f"max_tokens_per_agent_role.{role} (now {limit:,}) in the project settings first",
            ProblemCode.INVALID_STATE_TRANSITION,
        )


# --- pausing -----------------------------------------------------------------------------------


async def pause(
    session: AsyncSession,
    run: ExecutionRun,
    *,
    now: datetime | None = None,
    reason: str = CALL_LIMIT,
    details: dict[str, Any] | None = None,
) -> None:
    """Pause a running run at a limit (the run row is locked); ``summary.paused_limit`` says which.
    A run that is suspended or being cancelled is left as it is; a resume checks again."""
    if run.status != R.RUNNING.value or run.cancel_requested_at is not None:
        return
    run.pause_requested_at = None
    run.pause_mode = None
    run.paused_reason = reason
    run.summary = {**(run.summary or {}), PAUSED_LIMIT: {"reason": reason, **(details or {})}}
    await set_run_status(session, run, R.PAUSED, now=now)
    await pause_project(session, run.project_id)


async def pause_for_role(
    session: AsyncSession,
    run: ExecutionRun,
    role: str,
    *,
    limit: int,
    needed: int,
    now: datetime | None = None,
) -> None:
    details = {"role": role, "limit_tokens": limit, "needed_tokens": needed}
    await pause(session, run, now=now, reason=ROLE_TOKEN_LIMIT, details=details)


async def pause_for_quota(
    session: AsyncSession, run: ExecutionRun, message: str, *, now: datetime | None = None
) -> None:
    """The provider account has no usage left: pause with the provider's message."""
    await pause(session, run, now=now, reason=PROVIDER_QUOTA, details={"message": message[:500]})


async def on_attempt_limited(
    session: AsyncSession,
    run: ExecutionRun,
    task: ExecutionTask,
    message: str,
    *,
    refusal: RoleTokenLimitReached | None = None,
    quota: bool = False,
    now: datetime | None = None,
) -> None:
    """The attempt's call was refused at a run limit, or by a provider account with no usage
    left: pause the run, give the attempt back."""
    if quota:
        await pause_for_quota(session, run, message, now=now)
        reason = PROVIDER_QUOTA
    elif refusal is None:
        await pause(session, run, now=now)
        reason = CALL_LIMIT
    else:
        await pause_for_role(
            session, run, refusal.role, limit=refusal.limit, needed=refusal.needed, now=now
        )
        reason = ROLE_TOKEN_LIMIT
    await record_outcome(
        session,
        task,
        AttemptOutcome(
            "requeued", error_class=reason, error={"message": message[:1000]}, counted=False
        ),
        now=now,
    )
