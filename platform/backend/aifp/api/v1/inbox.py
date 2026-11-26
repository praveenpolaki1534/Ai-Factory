"""/api/v1/projects/{project_id}/approvals and /questions (13 §2.13): the project's inbox.

Reads need ``project:view``. Deciding an approval needs the permission of its kind (09 §SC-40:
``project:approve_plan`` for ``plan``, editors and maintainers; ``project:approve_budget_overrun``
for ``budget_overrun``, maintainers). ``plan`` and ``budget_overrun`` approvals exist; the other
kinds are decided with the features that raise them. Answering a question needs
``project:control_run`` (editors and maintainers). Decisions and answers are audit-logged and emit
``approval.decided`` / ``question.answered``.

- **Approve** ``{note?, payload_sha256?, increase_usd?}``: send the ``payload_sha256`` that was
  shown, and an approval whose payload changed since is refused (``409``). The run continues.
  ``increase_usd`` is required for ``budget_overrun`` (``0`` when the limit was raised already)
  and raises the budget the approval names; it must leave the budget above its spend (``422``).
  It is ``422`` on other kinds.
- **Reject** ``{note?}``: a plan run is cancelled (``plan_rejected``); a budget overrun leaves the
  run ``budget_exhausted``.
- **Answer** ``{option_id?, text?}``: at least one. The task resumes with the answer in its next
  attempt, which is not counted. ``422`` for an unknown option or an empty answer, ``409`` when
  the question is no longer open.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import text

from aifp.api.deps import DbDep, MetaDep, PrincipalDep
from aifp.api.v1.schemas import RequestModel
from aifp.core.db import tenant_transaction
from aifp.core.errors import ProblemCode, conflict, field_error, not_found
from aifp.iam import audit
from aifp.iam.policy import ProjectPermission
from aifp.orchestrator import approvals, questions
from aifp.projects.service import load_access, require

router = APIRouter(tags=["inbox"])

ApprovalKind = Literal[
    "plan",
    "budget_overrun",
    "destructive_db_change",
    "deployment",
    "external_side_effect",
    "network_egress",
    "dependency_major_upgrade",
    "transformation",
]
ApprovalStatus = Literal["pending", "approved", "rejected", "expired", "cancelled"]
QuestionStatus = Literal["open", "answered", "expired", "cancelled"]


class ApprovalOut(BaseModel):
    id: UUID
    run_id: UUID | None
    task_id: UUID | None
    kind: ApprovalKind
    status: ApprovalStatus
    title: str
    details: dict[str, Any]
    payload_sha256: str
    required_role: Literal["editor", "maintainer"]
    decided_by: UUID | None
    decided_at: datetime | None
    decision_note: str | None
    expires_at: datetime
    created_at: datetime


class ApprovalListOut(BaseModel):
    items: list[ApprovalOut]


class ApproveIn(RequestModel):
    note: str | None = Field(default=None, max_length=2000)
    payload_sha256: str | None = Field(default=None, pattern=r"^[0-9a-fA-F]{64}$")
    increase_usd: Decimal | None = Field(
        default=None, ge=0, le=1_000_000, max_digits=14, decimal_places=6
    )


class RejectIn(RequestModel):
    note: str | None = Field(default=None, max_length=2000)


class QuestionOption(BaseModel):
    id: str
    label: str


class QuestionAnswer(BaseModel):
    option_id: str | None
    text: str | None
    by_default: bool


class QuestionOut(BaseModel):
    id: UUID
    run_id: UUID
    task_id: UUID
    task_key: str | None
    question: str
    options: list[QuestionOption]
    default_option: str | None
    impact: str | None
    blocking_requirements: list[str]
    status: QuestionStatus
    answer: QuestionAnswer | None
    answered_by: UUID | None
    answered_at: datetime | None
    expires_at: datetime
    created_at: datetime


class QuestionListOut(BaseModel):
    items: list[QuestionOut]


class AnswerIn(RequestModel):
    option_id: str | None = Field(default=None, pattern=r"^[a-z0-9_-]{1,40}$")
    text: str | None = Field(default=None, max_length=4000)


async def _access(
    db: DbDep, user_id: UUID, project_id: UUID, permission: ProjectPermission
) -> None:
    require(await load_access(db, user_id=user_id, project_id=project_id), permission)


_APPROVAL_COLUMNS = (
    "id, run_id, task_id, kind, status, title, details, payload_sha256, required_role, "
    "decided_by, decided_at, decision_note, expires_at, created_at"
)


def _approval(row: Any) -> ApprovalOut:
    return ApprovalOut(
        id=row.id,
        run_id=row.run_id,
        task_id=row.task_id,
        kind=row.kind,
        status=row.status,
        title=row.title,
        details=row.details,
        payload_sha256=bytes(row.payload_sha256).hex(),
        required_role=row.required_role,
        decided_by=row.decided_by,
        decided_at=row.decided_at,
        decision_note=row.decision_note,
        expires_at=row.expires_at,
        created_at=row.created_at,
    )


async def _approval_row(db: DbDep, project_id: UUID, approval_id: UUID) -> Any:
    row = (
        await db.execute(
            text(
                f"SELECT {_APPROVAL_COLUMNS} FROM approvals "  # noqa: S608 - fixed column list
                "WHERE id = :a AND project_id = :p"
            ),
            {"a": approval_id, "p": project_id},
        )
    ).one_or_none()
    if row is None:
        raise not_found()
    return row


_QUESTION_SELECT = (
    "SELECT q.id, q.run_id, q.task_id, t.task_key, q.question, q.options, q.context, q.status, "
    "q.answer, q.answered_by, q.answered_at, q.expires_at, q.created_at FROM human_questions q "
    "LEFT JOIN execution_tasks t ON t.id = q.task_id"
)


def _question(row: Any) -> QuestionOut:
    context = dict(row.context or {})
    answer = row.answer
    return QuestionOut(
        id=row.id,
        run_id=row.run_id,
        task_id=row.task_id,
        task_key=row.task_key,
        question=row.question,
        options=[QuestionOption(id=o["id"], label=o["label"]) for o in row.options or []],
        default_option=context.get("default_option"),
        impact=context.get("impact"),
        blocking_requirements=list(context.get("blocking_requirements") or []),
        status=row.status,
        answer=QuestionAnswer(
            option_id=answer.get("option_id"),
            text=answer.get("text"),
            by_default=bool(answer.get("by_default")),
        )
        if answer
        else None,
        answered_by=row.answered_by,
        answered_at=row.answered_at,
        expires_at=row.expires_at,
        created_at=row.created_at,
    )


@router.get("/projects/{project_id}/approvals", response_model=ApprovalListOut)
async def list_approvals(
    project_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    status: ApprovalStatus | None = None,
    kind: ApprovalKind | None = None,
    run_id: UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> ApprovalListOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        await _access(db, principal.user_id, project_id, ProjectPermission.VIEW)
        rows = await db.execute(
            text(
                f"SELECT {_APPROVAL_COLUMNS} FROM approvals WHERE project_id = :p "  # noqa: S608
                "AND (CAST(:s AS text) IS NULL OR status = :s) "
                "AND (CAST(:k AS text) IS NULL OR kind = :k) "
                "AND (CAST(:r AS uuid) IS NULL OR run_id = :r) "
                "ORDER BY (status = 'pending') DESC, created_at DESC LIMIT :n"
            ),
            {"p": project_id, "s": status, "k": kind, "r": run_id, "n": limit},
        )
        return ApprovalListOut(items=[_approval(r) for r in rows])


@router.get("/projects/{project_id}/approvals/{approval_id}", response_model=ApprovalOut)
async def get_approval(
    project_id: UUID, approval_id: UUID, db: DbDep, principal: PrincipalDep
) -> ApprovalOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        await _access(db, principal.user_id, project_id, ProjectPermission.VIEW)
        return _approval(await _approval_row(db, project_id, approval_id))


async def _decide(
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
    project_id: UUID,
    approval_id: UUID,
    *,
    approve: bool,
    note: str | None,
    payload_sha256: str | None,
    increase_usd: Decimal | None = None,
) -> ApprovalOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        await _access(db, principal.user_id, project_id, ProjectPermission.VIEW)
        row = await _approval_row(db, project_id, approval_id)
        permission = approvals.APPROVAL_KIND_PERMISSION[row.kind]
        await _access(db, principal.user_id, project_id, permission)
        try:
            await approvals.decide(
                db,
                approval_id,
                approve=approve,
                user_id=principal.user_id,
                note=note,
                payload_sha256=payload_sha256,
                meta=meta,
                increase_usd=increase_usd,
            )
        except approvals.ApprovalError as exc:
            raise conflict(str(exc), ProblemCode.INVALID_STATE_TRANSITION) from None
        except approvals.IncreaseError as exc:
            raise field_error("increase_usd", str(exc), "invalid_increase") from None
        return _approval(await _approval_row(db, project_id, approval_id))


@router.post("/projects/{project_id}/approvals/{approval_id}/approve", response_model=ApprovalOut)
async def approve(
    project_id: UUID,
    approval_id: UUID,
    body: ApproveIn,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
) -> ApprovalOut:
    return await _decide(
        db, principal, meta, project_id, approval_id, approve=True, note=body.note,
        payload_sha256=body.payload_sha256, increase_usd=body.increase_usd,
    )  # fmt: skip


@router.post("/projects/{project_id}/approvals/{approval_id}/reject", response_model=ApprovalOut)
async def reject(
    project_id: UUID,
    approval_id: UUID,
    body: RejectIn,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
) -> ApprovalOut:
    return await _decide(
        db, principal, meta, project_id, approval_id, approve=False, note=body.note,
        payload_sha256=None,
    )  # fmt: skip


@router.get("/projects/{project_id}/questions", response_model=QuestionListOut)
async def list_questions(
    project_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    status: QuestionStatus | None = None,
    run_id: UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> QuestionListOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        await _access(db, principal.user_id, project_id, ProjectPermission.VIEW)
        rows = await db.execute(
            text(
                f"{_QUESTION_SELECT} WHERE q.project_id = :p "
                "AND (CAST(:s AS text) IS NULL OR q.status = :s) "
                "AND (CAST(:r AS uuid) IS NULL OR q.run_id = :r) "
                "ORDER BY (q.status = 'open') DESC, q.created_at DESC LIMIT :n"
            ),
            {"p": project_id, "s": status, "r": run_id, "n": limit},
        )
        return QuestionListOut(items=[_question(r) for r in rows])


@router.post("/projects/{project_id}/questions/{question_id}/answer", response_model=QuestionOut)
async def answer_question(
    project_id: UUID,
    question_id: UUID,
    body: AnswerIn,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
) -> QuestionOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        await _access(db, principal.user_id, project_id, ProjectPermission.CONTROL_RUN)
        owner = (
            await db.execute(
                text("SELECT project_id, organization_id FROM human_questions WHERE id = :q"),
                {"q": question_id},
            )
        ).one_or_none()
        if owner is None or owner.project_id != project_id:
            raise not_found()
        try:
            await questions.answer_by_id(
                db, question_id, option_id=body.option_id, text_=body.text,
                user_id=principal.user_id,
            )  # fmt: skip
        except questions.QuestionClosedError as exc:
            raise conflict(str(exc), ProblemCode.INVALID_STATE_TRANSITION) from None
        except questions.QuestionError as exc:
            raise field_error("option_id" if body.option_id else "text", str(exc)) from None
        except LookupError:
            raise not_found() from None
        await audit.record(
            db,
            action="question.answered",
            meta=meta,
            actor_id=principal.user_id,
            organization_id=owner.organization_id,
            project_id=project_id,
            target_type="human_question",
            target_id=question_id,
            details={"option_id": body.option_id, "has_text": bool(body.text)},
        )
        row = (
            await db.execute(text(f"{_QUESTION_SELECT} WHERE q.id = :q"), {"q": question_id})
        ).one()
        return _question(row)
