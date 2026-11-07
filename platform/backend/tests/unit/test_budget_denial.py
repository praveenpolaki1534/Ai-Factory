"""Budget refusals during a run (07 §7.5-7.6): the parts that need no database."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, cast
from uuid import uuid4

from aifp.llm.budget import BudgetRow
from aifp.llm.types import BudgetDenied
from aifp.orchestrator import replan
from aifp.orchestrator.budgets import TASK_SCOPES, Denial
from aifp.orchestrator.models import ExecutionRun


def row(**overrides: Any) -> BudgetRow:
    values: dict[str, Any] = {
        "id": uuid4(), "scope_type": "project", "scope_id": uuid4(), "scope_level": 2,
        "project_id": None, "limit_usd": Decimal(25), "limit_tokens": None,
        "reserved_usd": Decimal(0), "spent_usd": Decimal(0), "reserved_tokens": 0,
        "spent_tokens": 0, "policy": "pause_for_approval", "warn_threshold_pct": 80,
        "last_warned_pct": None, "retry_spent_usd": Decimal(0), "retry_spent_tokens": 0,
        "max_retry_budget_pct": 30, "exhausted_at": None,
    }  # fmt: skip
    values.update(overrides)
    return BudgetRow(**values)


def test_a_budget_is_used_up_once_spend_reaches_a_limit() -> None:
    assert not row(spent_usd=Decimal("24.99")).used_up
    assert row(spent_usd=Decimal(25)).used_up
    assert not row(limit_usd=None, spent_usd=Decimal(1000)).used_up  # no limit
    tokens = row(limit_usd=None, limit_tokens=400_000, spent_tokens=400_000)
    assert tokens.used_up
    # Reservations are not spend: a run may still be refused by them, but is not "used up".
    assert not row(reserved_usd=Decimal(25)).used_up


def test_a_denial_keeps_the_policy_scope_and_budget() -> None:
    budget_id = uuid4()
    denial = Denial.of(BudgetDenied("no room", policy="stop", scope="project", budget_id=budget_id))
    assert (denial.policy, denial.scope, denial.budget_id) == ("stop", "project", budget_id)
    assert denial.as_dict() == {"policy": "stop", "scope": "project", "budget_id": str(budget_id)}
    routed = Denial.of(BudgetDenied("too dear", policy="pause_for_approval", scope="project"))
    assert routed.budget_id is None  # the router names the binding scope only (06 §6.8)
    assert TASK_SCOPES == {"task": "task_budget_exhausted", "retry": "retry_budget_exhausted"}


def run_with(state: dict[str, Any]) -> ExecutionRun:
    return cast(ExecutionRun, type("Run", (), {"summary": {"triage": state, "tasks": {"n": 1}}})())


def test_a_refused_triage_round_is_given_back() -> None:
    pending = {"round": 2, "cause": "blocked_run", "tasks": ["b"],
               "requested_at": datetime.now(UTC).isoformat()}  # fmt: skip
    state = {"rounds": 2, "seen": {"a": 3, "b": 2}, "pending": pending, "last": {"round": 1}}
    run = run_with(state)
    assert not replan.give_back(run, 1)  # not the pending round
    assert replan.give_back(run, 2)
    state = replan.state_of(run)
    assert (state["rounds"], state["pending"], state["seen"]) == (1, None, {"a": 3})
    assert state["last"] == {"round": 1}  # the history is untouched
    assert run.summary["tasks"] == {"n": 1}
    assert not replan.give_back(run, 2)  # nothing pending any more
