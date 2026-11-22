"""Approvals (08 §A12, 09 SC-40): the ``plan`` and ``budget_overrun`` approvals.

- **When.** Once the planner's graph is validated: a plan-only run waits before it completes, and
  a build run waits before its first task is dispatched. It is required when the project's
  ``settings.require_plan_approval`` says so, else the organization's, else by kind: on for
  ``feature``/``modernize``/``migrate`` (as the run kind or the project mode), off for ``build``
  unless the build is expensive: a ``build`` (or the ``plan`` run a build is started from) whose
  estimate's upper figure (``p75_usd``) is above ``AIFP_PLAN_APPROVAL_BUILD_USD`` (default 15; 0
  turns this off) is held like a feature run.
  ``/execute`` ``options.skip_plan_approval`` (13 §2.9) skips those defaults; a requirement set
  explicitly in the project or organization settings cannot be skipped, and an explicit ``false``
  there also turns the cost threshold off.
  A build run made from a completed plan run is not asked again: that plan was approved, or did
  not need approval, when its plan run completed.
- **Payload.** ``details`` is exactly what the approver sees: the plan version, its tasks (key,
  role, type, title, dependencies, owned paths, gates), its checkpoints and the review of the
  plan (``plan_review``: features without tests, tasks without gates, the longest chain,
  bottlenecks and failure modes; :mod:`aifp.orchestrator.planreview`). ``payload_sha256`` is
  the hash of that payload. An approval sent with another hash (the page showed an older payload)
  is refused.
- **Waiting.** The run is ``waiting_approval``: nothing is dispatched (08 §A12).
- **Decisions** (13 §2.13): approve → the run continues; reject → the run is cancelled
  (``plan_rejected``). Both are audit-logged and emit ``approval.decided``.
- **Re-plans** (04 §10.5): when a run needs plan approval, a triage round's valid re-plan is not
  applied but held (:func:`hold_replan`) as a ``plan`` approval whose ``details`` carry
  ``replan: true``, the round, the summary, the diagnosis, the diff and the full report. Approve:
  the diff is checked again against the graph as it is now and applied (a diff that no longer fits
  is refused, ``ApprovalError``); the run continues. Reject or expiry: the run continues without
  it, and a run that is still stuck then fails as usual (``all_blocked``). If the run is suspended
  when the answer arrives, the round is given back and asked again after the resume.
- **Budget overrun** (07 §7.6; raised by :mod:`aifp.orchestrator.budgets`): one pending per run,
  decided by maintainers. ``details`` holds the budget, its spend, the run's spend, an estimate to
  completion and a suggested increase. Approve needs ``increase_usd`` (it may be 0 when the limit
  was already raised): the budget's limit grows by it (audited as ``budget.update``) and must then
  be above the spend; the run continues and the tasks that waited for the budget are ready again.
  Reject or expiry: the run becomes ``budget_exhausted`` and those tasks are ready for a resume.
- **Expiry** (:func:`expire`, worker maintenance): a pending approval past ``expires_at``
  (7 days, 05) expires and counts as a rejection (08 §A9). A finished run's pending approvals are
  cancelled (:func:`close_for_run`).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.ids import uuid7
from aifp.core.settings import get_settings
from aifp.events import service as events
from aifp.iam import audit
from aifp.iam.audit import RequestMeta
from aifp.iam.policy import ProjectPermission
from aifp.indexing import impact
from aifp.llm import budget
from aifp.orchestrator import replan
from aifp.orchestrator.models import ExecutionRun, ExecutionTask
from aifp.orchestrator.plan import PlanRejectedError
from aifp.orchestrator.service import (
    ensure_orchestrator,
    pause_project,
    request_cancel,
    set_run_status,
    set_task_status,
)
from aifp.orchestrator.states import RunStatus, TaskStatus

R, T = RunStatus, TaskStatus
# ``last_error.error_class`` of a task whose attempt a budget refused (07 §7.6).
BUDGET_DENIED = "budget_denied"
APPROVAL_KIND_PERMISSION = {
    "plan": ProjectPermission.APPROVE_PLAN,
    "budget_overrun": ProjectPermission.APPROVE_BUDGET_OVERRUN,
    "destructive_db_change": ProjectPermission.APPROVE_DESTRUCTIVE_DB_CHANGE,
    "dependency_major_upgrade": ProjectPermission.APPROVE_UPGRADE_OR_EGRESS,
    "network_egress": ProjectPermission.APPROVE_UPGRADE_OR_EGRESS,
    "deployment": ProjectPermission.APPROVE_DEPLOYMENT,
    "external_side_effect": ProjectPermission.APPROVE_DEPLOYMENT,
}
APPROVAL_BY_DEFAULT = frozenset({"feature", "modernize", "migrate"})
# Kinds whose plan is held only when it is expensive: a build, and the plan-only run a build is
# later started from without being asked again.
COST_HELD_KINDS = frozenset({"build", "plan"})
# Runs that change existing code: their plan approval shows what the plan reaches in it (15 §17).
IMPACT_RUN_KINDS = frozenset({"feature", "modernize"})
# The other kinds are decided with the features that raise them.
DECIDABLE = frozenset({"plan", "budget_overrun"})


class ApprovalError(ValueError):
    """The decision does not apply (not pending, a changed payload, a kind not built yet)."""


class IncreaseError(ValueError):
    """``increase_usd`` is missing, not allowed for this kind, or leaves the budget used up."""


@dataclass(frozen=True, slots=True)
class Approval:
    id: UUID
    project_id: UUID
    run_id: UUID | None
    task_id: UUID | None
    kind: str
    status: str
    payload_sha256: str
    details: dict[str, Any] = field(default_factory=dict)


def digest(details: dict[str, Any]) -> bytes:
    canonical = json.dumps(details, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).digest()


def plan_details(run: ExecutionRun) -> dict[str, Any]:
    plan = run.plan or {}
    tasks = [
        {
            "key": t.get("key"),
            "role": t.get("role"),
            "task_type": t.get("task_type"),
            "title": t.get("title"),
            "depends_on": list(t.get("depends_on") or []),
            "owned_paths": list(t.get("owned_paths") or []),
            "gates": list(t.get("gates") or []),
            # The sprint of a release built in sprints (aifp.orchestrator.sprints).
            **({"sprint": t["sprint"]} if isinstance(t.get("sprint"), int) else {}),
        }
        for t in plan.get("tasks", [])
    ]
    details: dict[str, Any] = {
        "plan_version": run.plan_version,
        "run_kind": run.kind,
        "tasks": tasks,
        "checkpoints": list(plan.get("checkpoints", [])),
        "notes": list(plan.get("notes", [])),
        "estimate": run.estimate,  # what the plan is expected to cost (07 §11.4), or None
    }
    review = (run.summary or {}).get("plan_review")
    if review:
        details["plan_review"] = review  # what a reviewer would ask about the plan (G-11)
    threshold = build_cost_threshold(run)
    if threshold is not None:
        details["cost_threshold_usd"] = str(threshold)  # why a build's plan is held
    if run.kind == "modernize":
        # What the person approves: the operations, and what the untouched code passed (15 §14).
        details["modernize"] = {
            "operations": list(run.params.get("operations") or []),
            "scope_paths": list(run.params.get("scope_paths") or []),
            "baseline": (run.summary or {}).get("baseline"),
        }
    return details


async def _plan_rule(session: AsyncSession, project_id: UUID) -> tuple[bool | None, str]:
    """The explicit ``require_plan_approval`` (project, else organization; ``None`` when unset)
    and the project's mode."""
    row = (
        await session.execute(
            text(
                "SELECT p.settings AS project, p.mode, o.settings AS org FROM projects p "
                "JOIN organizations o ON o.id = p.organization_id WHERE p.id = :p"
            ),
            {"p": project_id},
        )
    ).one()
    for settings in (row.project, row.org):
        value = (settings or {}).get("require_plan_approval")
        if isinstance(value, bool):
            return value, row.mode
    return None, row.mode


async def plan_approval_set(session: AsyncSession, project_id: UUID) -> bool | None:
    """Whether the project or organization settings say plan approval is required."""
    return (await _plan_rule(session, project_id))[0]


def build_cost_threshold(run: ExecutionRun, limit_usd: float | None = None) -> Decimal | None:
    """The cost threshold the estimate (its ``p75_usd``) of a ``build`` run, or of the ``plan``
    run a build is started from, is above; or None: another kind of run, no estimate, at or
    under the threshold, or the threshold is off (``AIFP_PLAN_APPROVAL_BUILD_USD = 0``).
    ``limit_usd`` stands in for the setting."""
    if run.kind not in COST_HELD_KINDS:
        return None
    limit = get_settings().plan_approval_build_usd if limit_usd is None else limit_usd
    threshold = Decimal(str(limit))
    if threshold <= 0:
        return None
    try:
        upper = Decimal(str((run.estimate or {}).get("p75_usd")))
    except ArithmeticError:
        return None
    return threshold if upper.is_finite() and upper > threshold else None


async def plan_approval_required(session: AsyncSession, run: ExecutionRun) -> bool:
    explicit, mode = await _plan_rule(session, run.project_id)
    if explicit is not None:
        return explicit
    if ((run.params or {}).get("options") or {}).get("skip_plan_approval"):
        return False
    if run.kind in APPROVAL_BY_DEFAULT or mode in APPROVAL_BY_DEFAULT:
        return True
    return build_cost_threshold(run) is not None


async def request_plan_approval(session: AsyncSession, run: ExecutionRun) -> UUID | None:
    """Hold a freshly planned run for approval when required; returns the approval id."""
    if run.status != R.RUNNING.value or not await plan_approval_required(session, run):
        return None
    details = plan_details(run)
    if run.kind in IMPACT_RUN_KINDS:
        # 15 §17: what the plan may change in the existing code, shown before anyone approves.
        details["impact"] = await impact.plan_impact(session, run.project_id, details["tasks"])
    if run.kind == "migrate":
        # 15 §13: whether the golden cases were recorded on the running source, or are static.
        summary = await session.scalar(
            text("SELECT equivalence_summary FROM migration_jobs WHERE run_id = :r"),
            {"r": run.id},
        )
        golden = (summary or {}).get("golden") or {}
        details["equivalence"] = {
            "origin": golden.get("origin", "static"),
            "cases": golden.get("cases", 0),
            "recording": golden.get("recording") or {"status": "not_recorded"},
        }
    title = f"Approve the plan of run {run.run_no} ({len(details['tasks'])} tasks)"
    return await _create(session, run, kind="plan", title=title, details=details,
                         required_role="editor")  # fmt: skip


async def hold_replan(
    session: AsyncSession, run: ExecutionRun, checked: replan.CheckedReplan, round_no: int
) -> UUID | Literal["later"] | None:
    """:data:`replan.Hold`: a re-plan waits for a person when the run needs plan approval."""
    if not await plan_approval_required(session, run):
        return None
    if run.status != R.RUNNING.value or run.cancel_requested_at is not None:
        return "later"
    report = checked.report
    details = {
        "replan": True,
        "round": round_no,
        "plan_version": run.plan_version,
        "summary": report.summary,
        "diagnosis": [d.model_dump(mode="json") for d in report.diagnosis],
        "diff": report.diff(),
        "report": report.model_dump(mode="json"),
    }
    title = f"Approve the re-plan of run {run.run_no} (triage round {round_no})"
    return await _create(session, run, kind="plan", title=title, details=details,
                         required_role="editor")  # fmt: skip


async def pending_budget_approval(session: AsyncSession, run_id: UUID) -> UUID | None:
    pending: UUID | None = await session.scalar(
        text(
            "SELECT id FROM approvals WHERE run_id = :r AND kind = 'budget_overrun' "
            "AND status = 'pending' ORDER BY created_at LIMIT 1"
        ),
        {"r": run_id},
    )
    return pending


async def request_budget_approval(
    session: AsyncSession,
    run: ExecutionRun,
    *,
    title: str,
    details: dict[str, Any],
    execution_id: UUID | None = None,
) -> UUID:
    """Hold a running run until a maintainer raises its budget (one pending per run)."""
    pending = await pending_budget_approval(session, run.id)
    if pending is not None:
        return pending
    return await _create(session, run, kind="budget_overrun", title=title, details=details,
                         required_role="maintainer", execution_id=execution_id)  # fmt: skip


async def _create(
    session: AsyncSession,
    run: ExecutionRun,
    *,
    kind: str,
    title: str,
    details: dict[str, Any],
    required_role: str,
    execution_id: UUID | None = None,
) -> UUID:
    """Insert a pending run-scoped approval and suspend the run on it (08 §A12)."""
    approval_id = uuid7()
    await session.execute(
        text(
            "INSERT INTO approvals (id, organization_id, project_id, run_id, kind, title, "
            "details, payload_sha256, required_role, requested_by_agent_execution_id) VALUES "
            "(:id, :org, :project, :run, :kind, :title, CAST(:details AS jsonb), :sha, :role, "
            ":exec)"
        ),
        {
            "id": approval_id,
            "org": run.organization_id,
            "project": run.project_id,
            "run": run.id,
            "kind": kind,
            "title": title[:200],
            "details": json.dumps(details),
            "sha": digest(details),
            "role": required_role,
            "exec": execution_id,
        },
    )
    await set_run_status(session, run, R.WAITING_APPROVAL)
    await pause_project(session, run.project_id)
    await _emit(session, run, "approval.requested", approval_id, kind=kind, title=title[:200],
                required_role=required_role)  # fmt: skip
    return approval_id


async def _emit(
    session: AsyncSession, run: ExecutionRun, type_: str, approval_id: UUID, **data: Any
) -> None:
    await events.emit(
        session,
        organization_id=run.organization_id,
        project_id=run.project_id,
        run_id=run.id,
        type=type_,
        data={"approval_id": str(approval_id), "run_id": str(run.id), **data},
    )


async def load(session: AsyncSession, approval_id: UUID, *, lock: bool = False) -> Approval | None:
    row = (
        await session.execute(
            text(
                "SELECT id, project_id, run_id, task_id, kind, status, payload_sha256, details "
                "FROM approvals WHERE id = :a" + (" FOR UPDATE" if lock else "")
            ),
            {"a": approval_id},
        )
    ).one_or_none()
    if row is None:
        return None
    return Approval(
        id=row.id,
        project_id=row.project_id,
        run_id=row.run_id,
        task_id=row.task_id,
        kind=row.kind,
        status=row.status,
        payload_sha256=bytes(row.payload_sha256).hex(),
        details=dict(row.details or {}),
    )


async def decide(
    session: AsyncSession,
    approval_id: UUID,
    *,
    approve: bool,
    user_id: UUID | None,
    note: str | None,
    payload_sha256: str | None,
    meta: RequestMeta | None,
    now: datetime | None = None,
    status: str | None = None,
    increase_usd: Decimal | None = None,
) -> str:
    """Approve or reject a pending approval; returns the new status. ``status`` overrides it for
    the expiry path (``expired``, a rejection). ``increase_usd`` approves a ``budget_overrun``.

    Locks the run row before the approval, like the tick (which closes approvals of finished
    runs), so the two never wait on each other."""
    seen = await load(session, approval_id)
    if seen is None:
        msg = "No such approval"
        raise LookupError(msg)
    run = (
        await session.scalar(
            select(ExecutionRun).where(ExecutionRun.id == seen.run_id).with_for_update()
        )
        if seen.run_id is not None
        else None
    )
    approval = await load(session, approval_id, lock=True)
    assert approval is not None
    if approval.status != "pending":
        msg = f"This approval is already {approval.status}"
        raise ApprovalError(msg)
    if approval.kind not in DECIDABLE:
        msg = f"Deciding {approval.kind} approvals arrives with that feature"
        raise ApprovalError(msg)
    if payload_sha256 is not None and payload_sha256.lower() != approval.payload_sha256:
        msg = "The approval changed since it was shown; reload it and decide again"
        raise ApprovalError(msg)
    new_status = status or ("approved" if approve else "rejected")
    held = approval.kind == "plan" and bool(approval.details.get("replan"))
    live = (
        run is not None
        and run.status == R.WAITING_APPROVAL.value
        and run.cancel_requested_at is None
    )
    if held and new_status == "approved" and live:
        assert run is not None
        await _apply_held(session, run, approval)
    raised: budget.BudgetRow | None = None
    if approval.kind == "budget_overrun" and new_status == "approved":
        raised = await _raise_budget(session, approval, run, increase_usd, user_id, meta)
    elif increase_usd is not None:
        msg = "increase_usd applies only to approving a budget_overrun"
        raise IncreaseError(msg)
    await session.execute(
        text(
            "UPDATE approvals SET status = :s, decided_by = :u, decided_at = COALESCE(:now, "
            "now()), decision_note = :n WHERE id = :a AND status = 'pending'"
        ),
        {
            "s": new_status,
            "u": user_id,
            "now": now,
            "n": (note or None) and note[:2000],
            "a": approval.id,
        },
    )
    if run is not None and approval.kind == "budget_overrun":
        await _release_budget_waits(session, run)
    if run is not None and run.status == R.WAITING_APPROVAL.value:
        if new_status == "approved":
            run.paused_reason = None
            await set_run_status(session, run, R.RUNNING)
            await ensure_orchestrator(session, run)
        elif approval.kind == "budget_overrun":  # 07 §7.6: rejected or expired
            await set_run_status(session, run, R.BUDGET_EXHAUSTED)
        elif held:  # the run goes on without the re-plan (04 §10.5)
            round_no = int(approval.details.get("round") or 0)
            summary = str(approval.details.get("summary") or "")
            await replan.refuse_held(session, run, round_no, new_status, summary)
            await set_run_status(session, run, R.RUNNING)
            await ensure_orchestrator(session, run)
        else:
            reason = "plan_rejected" if new_status == "rejected" else "plan_approval_expired"
            await request_cancel(session, run, reason)
    if run is not None:
        await _emit(session, run, "approval.decided", approval.id, kind=approval.kind,
                    status=new_status, decided_by=str(user_id) if user_id else None)  # fmt: skip
    if meta is not None:
        details: dict[str, Any] = {"kind": approval.kind, "note": (note or "")[:500]}
        if raised is not None:
            details.update(increase_usd=str(increase_usd), limit_usd=str(raised.limit_usd))
        await audit.record(
            session,
            action=f"approval.{new_status}",
            meta=meta,
            actor_id=user_id,
            organization_id=run.organization_id if run is not None else None,
            project_id=approval.project_id,
            target_type="approval",
            target_id=approval.id,
            details=details,
        )
    return new_status


async def _apply_held(session: AsyncSession, run: ExecutionRun, approval: Approval) -> None:
    try:
        report = replan.TriageReport.model_validate(approval.details["report"])
        round_no = int(approval.details["round"])
    except (KeyError, TypeError, ValueError, ValidationError) as exc:
        msg = "This approval holds no re-plan to apply"
        raise ApprovalError(msg) from exc
    try:
        await replan.apply_approved(session, run, report, round_no)
    except PlanRejectedError as exc:
        problems = "; ".join(exc.problems[:5])
        msg = f"The re-plan no longer fits the run ({problems}); reject it to go on without it"
        raise ApprovalError(msg) from exc


async def _raise_budget(
    session: AsyncSession,
    approval: Approval,
    run: ExecutionRun | None,
    increase_usd: Decimal | None,
    user_id: UUID | None,
    meta: RequestMeta | None,
) -> budget.BudgetRow:
    if increase_usd is None:
        msg = "Approving a budget overrun needs increase_usd (0 when the limit was raised already)"
        raise IncreaseError(msg)
    try:
        budget_id = UUID(str(approval.details["budget_id"]))
    except (KeyError, ValueError) as exc:
        msg = "This approval names no budget"
        raise ApprovalError(msg) from exc
    if run is None:
        msg = "This approval has no run"
        raise ApprovalError(msg)
    row = await budget.raise_limit(session, budget_id, increase_usd=increase_usd, user_id=user_id,
                                   org_id=run.organization_id, meta=meta)  # fmt: skip
    if row.used_up:
        msg = (
            f"The budget would still be used up: USD {row.spent_usd:.2f} spent of "
            f"{row.limit_usd or 0:.2f}"
        )
        raise IncreaseError(msg)
    return row


async def _release_budget_waits(session: AsyncSession, run: ExecutionRun) -> None:
    """Tasks that waited for this budget decision become ready: dispatched now if approved, or
    when the run resumes after a raise if not (the run row is locked already)."""
    tasks = await session.scalars(
        select(ExecutionTask)
        .where(
            ExecutionTask.run_id == run.id,
            ExecutionTask.status == T.WAITING.value,
            ExecutionTask.wait_reason == "approval",
            ExecutionTask.last_error["error_class"].astext == BUDGET_DENIED,
        )
        .order_by(ExecutionTask.created_at, ExecutionTask.id)
        .with_for_update()
    )
    for task in tasks:
        await set_task_status(session, task, T.READY, reason="budget_decided")


async def expire(session: AsyncSession) -> int:
    """Worker maintenance (aifp_system): pending approvals past their deadline count as rejected
    (08 §A9). Returns how many expired."""
    rows = await session.execute(
        text(
            "SELECT id FROM approvals WHERE status = 'pending' AND expires_at <= now() "
            "ORDER BY expires_at LIMIT 100"
        )
    )
    expired = 0
    for (approval_id,) in rows.all():
        try:
            await decide(
                session, approval_id, approve=False, user_id=None, note="expired",
                payload_sha256=None, meta=None, status="expired",
            )  # fmt: skip
        except (ApprovalError, IncreaseError):  # decided meanwhile, or decided by its feature
            await session.execute(
                text(
                    "UPDATE approvals SET status = 'expired' WHERE id = :a AND status = 'pending'"
                ),
                {"a": approval_id},
            )
        expired += 1
    return expired


async def close_for_run(session: AsyncSession, run_id: UUID) -> None:
    """A finished run's pending approvals are cancelled."""
    await session.execute(
        text(
            "UPDATE approvals SET status = 'cancelled', decided_at = now() "
            "WHERE run_id = :r AND status = 'pending'"
        ),
        {"r": run_id},
    )
