"""Approvals (08 §A12, 09 SC-40). This slice builds the ``plan`` approval.

- **When.** Once the planner's graph is validated: a plan-only run waits before it completes, and
  a build run waits before its first task is dispatched. It is required when the project's
  ``settings.require_plan_approval`` says so, else the organization's, else by kind: on for
  ``feature``/``modernize``/``migrate`` (as the run kind or the project mode), off for ``build``.
  A build run made from a completed plan run is not asked again: that plan was approved, or did
  not need approval, when its plan run completed.
- **Payload.** ``details`` is exactly what the approver sees: the plan version, its tasks (key,
  role, type, title, dependencies, owned paths, gates) and its checkpoints. ``payload_sha256`` is
  the hash of that payload. An approval sent with another hash (the page showed an older payload)
  is refused.
- **Waiting.** The run is ``waiting_approval``: nothing is dispatched (08 §A12).
- **Decisions** (13 §2.13): approve → the run continues; reject → the run is cancelled
  (``plan_rejected``). Both are audit-logged and emit ``approval.decided``.
- **Expiry** (:func:`expire`, worker maintenance): a pending approval past ``expires_at``
  (7 days, 05) expires and counts as a rejection (08 §A9). A finished run's pending approvals are
  cancelled (:func:`close_for_run`).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.ids import uuid7
from aifp.events import service as events
from aifp.iam import audit
from aifp.iam.audit import RequestMeta
from aifp.iam.policy import ProjectPermission
from aifp.orchestrator.models import ExecutionRun
from aifp.orchestrator.service import (
    ensure_orchestrator,
    request_cancel,
    set_run_status,
)
from aifp.orchestrator.states import RunStatus

R = RunStatus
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
DECIDABLE = frozenset({"plan"})  # the other kinds are decided with the features that raise them


class ApprovalError(ValueError):
    """The decision does not apply (not pending, a changed payload, a kind not built yet)."""


@dataclass(frozen=True, slots=True)
class Approval:
    id: UUID
    project_id: UUID
    run_id: UUID | None
    task_id: UUID | None
    kind: str
    status: str
    payload_sha256: str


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
        }
        for t in plan.get("tasks", [])
    ]
    return {
        "plan_version": run.plan_version,
        "run_kind": run.kind,
        "tasks": tasks,
        "checkpoints": list(plan.get("checkpoints", [])),
        "notes": list(plan.get("notes", [])),
    }


async def plan_approval_required(session: AsyncSession, run: ExecutionRun) -> bool:
    row = (
        await session.execute(
            text(
                "SELECT p.settings AS project, p.mode, o.settings AS org FROM projects p "
                "JOIN organizations o ON o.id = p.organization_id WHERE p.id = :p"
            ),
            {"p": run.project_id},
        )
    ).one()
    for settings in (row.project, row.org):
        value = (settings or {}).get("require_plan_approval")
        if isinstance(value, bool):
            return value
    return run.kind in APPROVAL_BY_DEFAULT or row.mode in APPROVAL_BY_DEFAULT


async def request_plan_approval(session: AsyncSession, run: ExecutionRun) -> UUID | None:
    """Hold a freshly planned run for approval when required; returns the approval id."""
    if run.status != R.RUNNING.value or not await plan_approval_required(session, run):
        return None
    details = plan_details(run)
    approval_id = uuid7()
    title = f"Approve the plan of run {run.run_no} ({len(details['tasks'])} tasks)"
    await session.execute(
        text(
            "INSERT INTO approvals (id, organization_id, project_id, run_id, kind, title, "
            "details, payload_sha256, required_role) VALUES (:id, :org, :project, :run, 'plan', "
            ":title, CAST(:details AS jsonb), :sha, 'editor')"
        ),
        {
            "id": approval_id,
            "org": run.organization_id,
            "project": run.project_id,
            "run": run.id,
            "title": title[:200],
            "details": json.dumps(details),
            "sha": digest(details),
        },
    )
    await set_run_status(session, run, R.WAITING_APPROVAL)
    await session.execute(
        text(
            "UPDATE projects SET paused_from_status = status, status = 'paused' "
            "WHERE id = :p AND status <> 'paused'"
        ),
        {"p": run.project_id},
    )  # 08 §A4: a run waiting for approval shows the project as paused
    await _emit(session, run, "approval.requested", approval_id, kind="plan", title=title,
                required_role="editor")  # fmt: skip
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
                "SELECT id, project_id, run_id, task_id, kind, status, payload_sha256 "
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
) -> str:
    """Approve or reject a pending approval; returns the new status. ``status`` overrides it for
    the expiry path (``expired``, a rejection).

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
    if run is not None and run.status == R.WAITING_APPROVAL.value:
        if new_status == "approved":
            await set_run_status(session, run, R.RUNNING)
            await ensure_orchestrator(session, run)
        else:
            reason = "plan_rejected" if new_status == "rejected" else "plan_approval_expired"
            await request_cancel(session, run, reason)
    if run is not None:
        await _emit(session, run, "approval.decided", approval.id, kind=approval.kind,
                    status=new_status, decided_by=str(user_id) if user_id else None)  # fmt: skip
    if meta is not None:
        await audit.record(
            session,
            action=f"approval.{new_status}",
            meta=meta,
            actor_id=user_id,
            organization_id=run.organization_id if run is not None else None,
            project_id=approval.project_id,
            target_type="approval",
            target_id=approval.id,
            details={"kind": approval.kind, "note": (note or "")[:500]},
        )
    return new_status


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
        except ApprovalError:  # decided meanwhile, or a kind decided by its own feature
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
