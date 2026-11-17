"""Plan-time cost estimate (07 §11.4, FR-TOK-11): the range a run is expected to cost, shown
before the user starts it, and kept on the run to compare with what it spent.

- **History.** What finished tasks of the organization cost: ``model_usage.cost_usd`` summed
  per task (every attempt of it, so retries are in the figure), the latest
  :data:`HISTORY_LIMIT` completed tasks, by ``task_type``. Tasks that cost nothing (a backend
  without per-call cost) are left out: they would pull the estimate to zero.
- **Per task.** The p25, p50 and p75 of its task type's history when the type has at least
  :data:`MIN_SAMPLES` tasks; else of the whole organization's history; else
  :data:`DEFAULTS` by the planner's complexity (s/m/l).
- **Per run.** The sums of the per-task quartiles. A sum of quartiles is wider than the
  quartiles of the sum, which suits an estimate shown before spending money.
- ``basis`` says where the figures came from: ``history`` (the organization's finished tasks)
  or ``defaults`` (fewer than :data:`MIN_SAMPLES` of them).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

HISTORY_LIMIT = 2000
MIN_SAMPLES = 5
# USD per task by complexity when there is no history: p25, p50, p75. Calibrated on the first
# real builds (a 37-task full-stack build cost $7.10, about $0.19 a task).
DEFAULTS: dict[str, tuple[Decimal, Decimal, Decimal]] = {
    "s": (Decimal("0.06"), Decimal("0.12"), Decimal("0.22")),
    "m": (Decimal("0.12"), Decimal("0.22"), Decimal("0.40")),
    "l": (Decimal("0.25"), Decimal("0.45"), Decimal("0.80")),
}
CENT = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class PlannedCost:
    """What the estimate needs of a planned task."""

    task_type: str
    complexity: str | None


def quartiles(values: Sequence[Decimal]) -> tuple[Decimal, Decimal, Decimal]:
    """p25, p50 and p75 with linear interpolation between the closest ranks."""
    ordered = sorted(values)
    if not ordered:
        msg = "no values"
        raise ValueError(msg)

    def at(q: Decimal) -> Decimal:
        pos = (len(ordered) - 1) * q
        low = int(pos)
        high = min(low + 1, len(ordered) - 1)
        return ordered[low] + (ordered[high] - ordered[low]) * (pos - low)

    return at(Decimal("0.25")), at(Decimal("0.5")), at(Decimal("0.75"))


def estimate(
    tasks: Iterable[PlannedCost], history: Mapping[str, Sequence[Decimal]]
) -> dict[str, Any]:
    """The run's estimate: ``{p25_usd, p50_usd, p75_usd, basis, tasks, samples}``; amounts are
    strings with two decimals (JSON numbers would lose the cents)."""
    everything = [cost for costs in history.values() for cost in costs]
    overall = quartiles(everything) if len(everything) >= MIN_SAMPLES else None
    sums = [Decimal(0), Decimal(0), Decimal(0)]
    count = 0
    for task in tasks:
        count += 1
        own = history.get(task.task_type) or ()
        if len(own) >= MIN_SAMPLES:
            figures = quartiles(own)
        elif overall is not None:
            figures = overall
        else:
            figures = DEFAULTS.get(task.complexity or "m", DEFAULTS["m"])
        for i in range(3):
            sums[i] += figures[i]
    # The organization-wide fallback exists whenever any type has enough history, so a plan is
    # estimated either entirely from history or entirely from the defaults.
    basis = "history" if overall is not None else "defaults"
    p25, p50, p75 = (s.quantize(CENT, rounding=ROUND_HALF_UP) for s in sums)
    return {
        "p25_usd": str(p25),
        "p50_usd": str(p50),
        "p75_usd": str(p75),
        "basis": basis,
        "tasks": count,
        "samples": len(everything),
    }


async def load_history(session: AsyncSession, organization_id: UUID) -> dict[str, list[Decimal]]:
    """What the organization's latest completed tasks cost, by task type."""
    rows = (
        await session.execute(
            text(
                """
                SELECT t.task_type, SUM(u.cost_usd) AS cost
                  FROM execution_tasks t
                  JOIN model_usage u ON u.task_id = t.id
                 WHERE t.organization_id = :org AND t.status = 'completed'
                 GROUP BY t.id, t.task_type, t.completed_at
                HAVING SUM(u.cost_usd) > 0
                 ORDER BY t.completed_at DESC NULLS LAST
                 LIMIT :limit
                """
            ),
            {"org": organization_id, "limit": HISTORY_LIMIT},
        )
    ).all()
    history: dict[str, list[Decimal]] = {}
    for task_type, cost in rows:
        history.setdefault(str(task_type), []).append(Decimal(cost))
    return history


def to_completion(
    estimate: Mapping[str, Any] | None, spent: Decimal, *, completed: int, remaining: int
) -> dict[str, Any] | None:
    """Where a run is heading (07 §11.4, remaining-to-completion): what it has spent plus what
    its unfinished tasks are expected to cost. Per task, the plan's estimate divided by its
    tasks (``basis: plan``); for a run planned before estimates, the run's own average per
    completed task (``basis: run``). ``None`` when there is neither."""
    per_task: tuple[Decimal, Decimal, Decimal] | None = None
    basis = "plan"
    tasks = int((estimate or {}).get("tasks") or 0)
    if estimate and tasks > 0:
        try:
            per_task = (
                Decimal(str(estimate["p25_usd"])) / tasks,
                Decimal(str(estimate["p50_usd"])) / tasks,
                Decimal(str(estimate["p75_usd"])) / tasks,
            )
        except (KeyError, ArithmeticError):
            per_task = None
    if per_task is None and completed > 0:
        average = spent / completed
        per_task, basis = (average, average, average), "run"
    if per_task is None:
        return None
    p25, p50, p75 = (
        (spent + figure * remaining).quantize(CENT, rounding=ROUND_HALF_UP) for figure in per_task
    )
    return {
        "p25_usd": str(p25),
        "p50_usd": str(p50),
        "p75_usd": str(p75),
        "remaining_tasks": remaining,
        "basis": basis,
    }
