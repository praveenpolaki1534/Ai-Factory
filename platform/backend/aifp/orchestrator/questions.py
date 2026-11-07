"""Human questions (04 §9.4, 08 §A9): ``human.ask`` holds a task until a person answers it.

- **Asking** (:func:`ask`, in the executor's outcome transaction): a ``human_questions`` row with
  the options and, in ``context``, the default option, the impact and the blocking requirements;
  the event ``question.asked``. The task waits (``human_input``).
- **The limit.** A run has at most :data:`MAX_OPEN` open questions. A further question that has a
  default option is answered with it at once, and the choice is recorded as a decision in project
  memory (14 §5), so the run is not held up by a queue of questions. A question without a default
  is still asked.
- **Answering** (:func:`answer`, 13 §2.13): an option, a text, or both. The answer is added to
  the task's spec (``answers``), so its next attempt sees the question and the answer (L5). When
  the task has no other open question it goes back to ``ready``; that attempt is not counted.
- **Expiry** (:func:`expire`, the tick): an open question past ``expires_at`` (72 h) expires and
  its task becomes ``blocked`` (``question_timeout``). The run's triage then takes over.
- **A finished run** cancels its open questions (:func:`close_for_run`).
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.context import writers
from aifp.core.ids import uuid7
from aifp.events import service as events
from aifp.orchestrator.models import ExecutionRun, ExecutionTask
from aifp.orchestrator.service import set_task_status, wake
from aifp.orchestrator.states import TaskStatus

T = TaskStatus
MAX_OPEN = 3  # open questions per run (04 §9.4)
MAX_ATTEMPTS = 10  # an answered question adds an attempt, up to the manual retry's ceiling


class QuestionError(ValueError):
    """The answer does not fit the question."""


class QuestionClosedError(QuestionError):
    """The question is no longer open."""


@dataclass(frozen=True, slots=True)
class Question:
    id: UUID
    run_id: UUID
    task_id: UUID
    question: str
    options: list[dict[str, Any]]
    context: dict[str, Any]
    status: str


_COLUMNS = "id, run_id, task_id, question, options, context, status"


def _row(row: Any) -> Question:
    return Question(
        id=row.id,
        run_id=row.run_id,
        task_id=row.task_id,
        question=row.question,
        options=list(row.options or []),
        context=dict(row.context or {}),
        status=row.status,
    )


async def get(session: AsyncSession, question_id: UUID, *, lock: bool = False) -> Question | None:
    row = (
        await session.execute(
            text(
                f"SELECT {_COLUMNS} FROM human_questions WHERE id = :q"  # noqa: S608
                + (" FOR UPDATE" if lock else "")
            ),
            {"q": question_id},
        )
    ).one_or_none()
    return _row(row) if row is not None else None


async def _emit(session: AsyncSession, task: ExecutionTask, type_: str, **data: Any) -> None:
    await events.emit(
        session,
        organization_id=task.organization_id,
        project_id=task.project_id,
        run_id=task.run_id,
        task_id=task.id,
        type=type_,
        data={"task_id": str(task.id), "key": task.task_key, **data},
    )


async def ask(
    session: AsyncSession,
    run: ExecutionRun,
    task: ExecutionTask,
    *,
    request: dict[str, Any],
    execution_id: UUID | None,
) -> Question:
    """Store the question of a task that now waits (``human_input``). Over the run's limit, a
    question with a default option is answered with it at once."""
    options = [
        {"id": str(o.get("id", "")), "label": str(o.get("label", ""))[:200]}
        for o in request.get("options") or []
        if isinstance(o, dict) and o.get("id")
    ]
    given = request.get("default_option")
    default = given if isinstance(given, str) and given in {o["id"] for o in options} else None
    context: dict[str, Any] = {
        "impact": str(request.get("impact") or "")[:1000] or None,
        "default_option": default,
        "blocking_requirements": list(request.get("blocking_requirements") or [])[:20],
    }
    open_now = await session.scalar(
        text("SELECT count(*) FROM human_questions WHERE run_id = :r AND status = 'open'"),
        {"r": run.id},
    )
    question = Question(
        id=uuid7(),
        run_id=run.id,
        task_id=task.id,
        question=str(request.get("question") or "The agent needs your input.")[:4000],
        options=options,
        context=context,
        status="open",
    )
    await session.execute(
        text(
            "INSERT INTO human_questions (id, organization_id, project_id, run_id, task_id, "
            "agent_execution_id, question, options, context) VALUES (:id, :org, :project, :run, "
            ":task, :exec, :q, CAST(:options AS jsonb), CAST(:context AS jsonb))"
        ),
        {
            "id": question.id,
            "org": task.organization_id,
            "project": task.project_id,
            "run": run.id,
            "task": task.id,
            "exec": execution_id,
            "q": question.question,
            "options": json.dumps(options),
            "context": json.dumps(context),
        },
    )
    await _emit(
        session, task, "question.asked", question_id=str(question.id),
        question=question.question[:500], options=options,
    )  # fmt: skip
    if int(open_now or 0) >= MAX_OPEN and default is not None:
        await answer(
            session, run, task, question, option_id=default, text_=None,
            user_id=None, by_default=True,
        )  # fmt: skip
    return question


async def answer(
    session: AsyncSession,
    run: ExecutionRun,
    task: ExecutionTask,
    question: Question,
    *,
    option_id: str | None,
    text_: str | None,
    user_id: UUID | None,
    by_default: bool = False,
) -> None:
    """Answer an open question. Lock the run row first, then the task (the tick's order)."""
    if question.status != "open":
        msg = f"This question is {question.status}"
        raise QuestionClosedError(msg)
    labels = {o["id"]: o["label"] for o in question.options}
    if option_id is not None and option_id not in labels:
        msg = f"Unknown option {option_id!r}; choose one of: {', '.join(labels) or 'none'}"
        raise QuestionError(msg)
    reply = (text_ or "").strip()[:4000] or None
    if option_id is None and reply is None:
        msg = "Choose an option or write an answer"
        raise QuestionError(msg)
    record = {"option_id": option_id, "text": reply, "by_default": by_default}
    await session.execute(
        text(
            "UPDATE human_questions SET status = 'answered', answer = CAST(:a AS jsonb), "
            "answered_by = :u, answered_at = now() WHERE id = :q AND status = 'open'"
        ),
        {"a": json.dumps(record), "u": user_id, "q": question.id},
    )
    entry = {
        "question": question.question,
        "option_id": option_id,
        "label": labels.get(option_id or ""),
        "text": reply,
        "by": "default" if by_default else "user",
    }
    task.spec = {**(task.spec or {}), "answers": [*(task.spec or {}).get("answers", []), entry]}
    if by_default:
        await writers.lock(session, task.project_id)
        await writers.record_decisions(
            session,
            organization_id=task.organization_id,
            project_id=task.project_id,
            facts=writers.TaskFacts(
                task_id=task.id,
                task_key=task.task_key,
                title=task.title,
                role=task.role,
                run_no=run.run_no,
                merged_commit=None,
                gates_passed=(),
                agent_execution_id=None,
            ),
            decisions=[
                {
                    "title": question.question[:200],
                    "choice": labels.get(option_id or "", ""),
                    "rationale": f"Default answer: the run already had {MAX_OPEN} open "
                    "questions (04 §9.4).",
                }
            ],
        )
    others = await session.scalar(
        text(
            "SELECT count(*) FROM human_questions WHERE task_id = :t AND status = 'open' "
            "AND id <> :q"
        ),
        {"t": task.id, "q": question.id},
    )
    if task.status == T.WAITING.value and task.wait_reason == "human_input" and not others:
        if task.max_attempts < MAX_ATTEMPTS:
            task.max_attempts += 1  # the attempt after an answer is not counted (04 §9.4)
        await set_task_status(session, task, T.READY, reason="question_answered")
    await _emit(
        session, task, "question.answered", question_id=str(question.id),
        answered_by=str(user_id) if user_id else ("default" if by_default else None),
    )  # fmt: skip
    await session.flush()
    await wake(session, run.id)


async def answer_by_id(
    session: AsyncSession,
    question_id: UUID,
    *,
    option_id: str | None,
    text_: str | None,
    user_id: UUID,
) -> Question:
    """The API's entry: lock the run, then the question, then the task (the tick's order)."""
    seen = await get(session, question_id)
    if seen is None:
        msg = "No such question"
        raise LookupError(msg)
    run = await session.scalar(
        select(ExecutionRun).where(ExecutionRun.id == seen.run_id).with_for_update()
    )
    question = await get(session, question_id, lock=True)
    task = await session.scalar(
        select(ExecutionTask).where(ExecutionTask.id == seen.task_id).with_for_update()
    )
    if run is None or question is None or task is None:
        msg = "No such question"
        raise LookupError(msg)
    await answer(session, run, task, question, option_id=option_id, text_=text_, user_id=user_id)
    updated = await get(session, question_id)
    assert updated is not None
    return updated


async def expire(
    session: AsyncSession, run: ExecutionRun, tasks: Sequence[ExecutionTask], now: datetime
) -> list[str]:
    """Open questions past their deadline expire; their waiting tasks become ``blocked``."""
    rows = await session.execute(
        text(
            "UPDATE human_questions SET status = 'expired' WHERE run_id = :r AND status = 'open' "
            "AND expires_at <= :now RETURNING id, task_id"
        ),
        {"r": run.id, "now": now},
    )
    by_id = {t.id: t for t in tasks}
    blocked: list[str] = []
    for question_id, task_id in rows.all():
        task = by_id.get(task_id)
        if task is None:
            continue
        await _emit(session, task, "question.expired", question_id=str(question_id))
        if task.status == T.WAITING.value and task.wait_reason == "human_input":
            await set_task_status(session, task, T.BLOCKED, reason="question_timeout", now=now)
            blocked.append(task.task_key)
    return blocked


async def close_for_run(session: AsyncSession, run_id: UUID) -> None:
    """A finished run's open questions are cancelled."""
    await session.execute(
        text(
            "UPDATE human_questions SET status = 'cancelled' WHERE run_id = :r AND status = 'open'"
        ),
        {"r": run_id},
    )
