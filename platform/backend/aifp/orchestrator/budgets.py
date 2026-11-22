"""Budgets during a run (07 §7.6, 08 §A12 ``budget_overrun``, 02 AS-08).

The gateway refuses a call that a budget has no room for (:class:`~aifp.llm.types.BudgetDenied`,
with the policy and scope of the innermost exhausted budget). This module turns that refusal, and a
budget already used up when the tick would plan or dispatch, into the state of the run:

- **Task or retry budget** (the project's ``max_tokens_per_task``, else a ceiling by the task's
  size and type, 3.6M counted tokens for a medium implementation task; retries may use 67% of
  it: :mod:`aifp.llm.ceilings`): the task is blocked (``task_budget_exhausted`` /
  ``retry_budget_exhausted``, 07 §7.5), whatever the project policy. A Claude session's turns
  count against it like gateway calls (:mod:`aifp.agents.session_spend`).
- **Project or run budget, policy** ``pause_for_approval`` (or ``downgrade_tier`` when no cheaper
  tier fits, 06 §6.8): one ``budget_overrun`` approval per run, with the spend, an estimate to
  completion and a suggested increase. The run waits in ``waiting_approval``; the task that was
  refused waits for the approval. Approve raises the limit and the run continues
  (:mod:`aifp.orchestrator.approvals`); reject or expiry makes it ``budget_exhausted``.
- **Policy** ``stop``, **or the organization's budget** (only its owner can raise it, 13 §2.21):
  the run becomes ``budget_exhausted``; the refused task returns to ``ready``. A resume after the
  budget is raised dispatches it again (:func:`require_room`).

A refused attempt is not counted. Attempts already running finish their current call and are
refused at their next reservation, which brings them here too (08 §A12: in-flight attempts stop at
their next reservation). ``budget.exhausted`` names the scope, the policy and the approval.

The estimate to completion is the run's spend so far plus, per remaining task, the run's average
spend per completed task (07 §11.4, without the history-based ranges yet).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.errors import ProblemCode, problem
from aifp.events import service as events
from aifp.llm import budget
from aifp.llm.types import BudgetDenied
from aifp.orchestrator import approvals
from aifp.orchestrator.models import ExecutionRun, ExecutionTask
from aifp.orchestrator.service import (
    AttemptOutcome,
    pause_project,
    record_outcome,
    set_run_status,
)
from aifp.orchestrator.states import TERMINAL_TASK, RunStatus

R = RunStatus
TASK_SCOPES = {"task": "task_budget_exhausted", "retry": "retry_budget_exhausted"}
APPROVABLE_SCOPES = frozenset({"project", "run"})
ASKING_POLICIES = frozenset({"pause_for_approval", "downgrade_tier"})
MIN_INCREASE_USD = Decimal(5)
INCREASE_SHARE = Decimal("0.2")  # of the limit, the least increase suggested


@dataclass(frozen=True, slots=True)
class Denial:
    """Why a budget stopped the run: the budget's policy and scope (``organization``,
    ``project``, ``run``, ``task`` or ``retry``)."""

    policy: str
    scope: str | None
    budget_id: UUID | None = None
    message: str = ""

    @classmethod
    def of(cls, exc: BudgetDenied) -> Denial:
        budget_id = exc.budget_id if isinstance(exc.budget_id, UUID) else None
        return cls(exc.policy, exc.scope, budget_id, exc.message)

    def as_dict(self) -> dict[str, Any]:
        return {
            "policy": self.policy,
            "scope": self.scope,
            "budget_id": str(self.budget_id) if self.budget_id else None,
        }


def _usd(value: Decimal | None) -> str | None:
    return None if value is None else f"{value:.6f}"


async def used_up(session: AsyncSession, run: ExecutionRun) -> Denial | None:
    """The innermost of the run's organization, project and run budgets whose spend reached its
    limit, as the denial its next call would get (07 §7.6); ``None`` when all have room."""
    rows = await budget.run_rows(
        session, org_id=run.organization_id, project_id=run.project_id, run_id=run.id
    )
    spent = [r for r in rows if r.used_up]
    if not spent:
        return None
    row = max(spent, key=lambda r: r.scope_level)
    return Denial(row.policy, row.scope_type, row.id, f"The {row.scope_type} budget is used up")


async def require_room(
    session: AsyncSession,
    *,
    organization_id: UUID,
    project_id: UUID,
    run: ExecutionRun | None = None,
    approval_path: bool = False,
) -> None:
    """``402 budget_exhausted`` when a budget the run would spend from is used up (13 §1.4).

    Starting a run passes ``approval_path=True``: a used-up project budget whose policy asks for
    an approval does not refuse the start, the run asks once it would spend."""
    rows = await budget.run_rows(
        session, org_id=organization_id, project_id=project_id, run_id=run.id if run else None
    )
    for row in rows:
        if not row.used_up:
            continue
        if approval_path and row.policy in ASKING_POLICIES and row.scope_type in APPROVABLE_SCOPES:
            continue
        raise problem(
            ProblemCode.BUDGET_EXHAUSTED,
            402,
            f"The {row.scope_type} budget is used up (USD {row.spent_usd:.2f} of "
            f"{row.limit_usd or 0:.2f}); raise it first",
            context={"scope": row.scope_type, "budget_id": str(row.id)},
        )


async def _row(session: AsyncSession, run: ExecutionRun, denial: Denial) -> budget.BudgetRow | None:
    rows = await budget.run_rows(
        session, org_id=run.organization_id, project_id=run.project_id, run_id=run.id
    )
    if denial.budget_id is not None:
        return next((r for r in rows if r.id == denial.budget_id), None)
    # The router's refusal names the binding scope only (06 §6.8).
    return next((r for r in reversed(rows) if r.scope_type == denial.scope), None)


async def _details(
    session: AsyncSession, run: ExecutionRun, row: budget.BudgetRow
) -> dict[str, Any]:
    """What the approver sees: the budget, the run's spend, an estimate and an increase."""
    run_spent = Decimal(
        await session.scalar(
            text(
                "SELECT COALESCE(sum(amount_usd), 0) FROM cost_records "
                "WHERE run_id = :r AND kind = 'settlement'"
            ),
            {"r": run.id},
        )
        or 0
    )
    rows = await session.execute(
        text("SELECT status, count(*) FROM execution_tasks WHERE run_id = :r GROUP BY status"),
        {"r": run.id},
    )
    counts: dict[str, int] = {str(status): int(n) for status, n in rows.all()}
    completed = counts.get("completed", 0)
    finished = {t.value for t in TERMINAL_TASK}
    remaining = sum(n for status, n in counts.items() if status not in finished)
    still_needed: Decimal | None = None
    if completed and remaining:
        still_needed = run_spent / completed * remaining
    elif not remaining and completed:
        still_needed = Decimal(0)
    room = max((row.limit_usd or Decimal(0)) - row.spent_usd - row.reserved_usd, Decimal(0))
    floor = max((row.limit_usd or Decimal(0)) * INCREASE_SHARE, MIN_INCREASE_USD)
    wanted = max((still_needed or Decimal(0)) - room, floor)
    return {
        "scope": row.scope_type,
        "scope_id": str(row.scope_id),
        "budget_id": str(row.id),
        "policy": row.policy,
        "limit_usd": _usd(row.limit_usd),
        "spent_usd": _usd(row.spent_usd),
        "reserved_usd": _usd(row.reserved_usd),
        "run_spent_usd": _usd(run_spent),
        "tasks": {"completed": completed, "remaining": remaining},
        "estimate_to_completion_usd": _usd(run_spent + still_needed)
        if still_needed is not None
        else None,
        "suggested_increase_usd": _usd(Decimal(math.ceil(wanted))),
    }


async def suspend(
    session: AsyncSession,
    run: ExecutionRun,
    denial: Denial,
    *,
    now: datetime | None = None,
    execution_id: UUID | None = None,
) -> UUID | None:
    """Suspend a running run for its budget (the run row is locked). Returns the pending
    ``budget_overrun`` approval the run waits for, if any.

    A run that is not running, or is being cancelled, is left as it is: its next resume checks
    the budget again (:func:`used_up` in the tick)."""
    if run.status != R.RUNNING.value or run.cancel_requested_at is not None:
        return await approvals.pending_budget_approval(session, run.id)
    row = await _row(session, run, denial)
    approval_id: UUID | None = None
    if (
        row is not None
        and row.limit_usd is not None
        and denial.policy in ASKING_POLICIES
        and row.scope_type in APPROVABLE_SCOPES
    ):
        details = await _details(session, run, row)
        title = (
            f"{row.scope_type.capitalize()} budget reached: USD {row.spent_usd:.2f} "
            f"of {row.limit_usd:.2f} (run {run.run_no})"
        )
        approval_id = await approvals.request_budget_approval(
            session, run, title=title, details=details, execution_id=execution_id
        )
    else:
        await set_run_status(session, run, R.BUDGET_EXHAUSTED, now=now)
        await pause_project(session, run.project_id)
    run.paused_reason = "budget"
    pct: int | None = None
    if row is not None and row.limit_usd:
        pct = int(row.spent_usd / row.limit_usd * 100)
    await events.emit(
        session,
        organization_id=run.organization_id,
        project_id=run.project_id,
        run_id=run.id,
        type="budget.exhausted",
        data={
            "scope_type": denial.scope,
            "scope_id": str(row.scope_id) if row else None,
            "budget_id": str(row.id) if row else None,
            "policy": denial.policy,
            "approval_id": str(approval_id) if approval_id else None,
            "spent_usd": _usd(row.spent_usd) if row else None,
            "limit_usd": _usd(row.limit_usd) if row else None,
            "pct": pct,
            "run_status": run.status,
        },
    )
    return approval_id


async def on_attempt_denied(
    session: AsyncSession,
    run: ExecutionRun,
    task: ExecutionTask,
    denial: Denial,
    *,
    execution_id: UUID | None = None,
    now: datetime | None = None,
) -> None:
    """Apply a budget refusal to the running task it stopped (run row, then task, locked)."""
    error = {"message": denial.message[:1000], "budget": denial.as_dict()}
    reason = TASK_SCOPES.get(denial.scope or "")
    if reason is not None:
        await record_outcome(
            session, task, AttemptOutcome("blocked", error_class=reason, error=error), now=now
        )
        return
    approval_id = await suspend(session, run, denial, now=now, execution_id=execution_id)
    if approval_id is not None:  # the task waits for the decision
        outcome = AttemptOutcome(
            "waiting",
            wait_reason="approval",
            error_class=approvals.BUDGET_DENIED,
            error=error,
            counted=False,
        )
    else:  # dispatched again when the run resumes
        outcome = AttemptOutcome(
            "requeued", error_class=approvals.BUDGET_DENIED, error=error, counted=False
        )
    await record_outcome(session, task, outcome, now=now)
